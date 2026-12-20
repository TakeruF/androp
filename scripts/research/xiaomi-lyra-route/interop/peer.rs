// SPDX-License-Identifier: GPL-3.0-only
//! Pipe-only codec peer. No session, account, user verdict or network listener.
#![allow(dead_code, unused_imports)]
use anyhow::{Context, ensure};
use prost::Message;
use std::{io::Read, sync::{Arc, Mutex}};
type Result<T> = anyhow::Result<T>;
type Packets = Arc<Mutex<Vec<Vec<u8>>>>;
include!(concat!(env!("OUT_DIR"), "/modules.rs"));
include!(concat!(env!("OUT_DIR"), "/link.rs"));

mod express {
    use crate::Result;
    use anyhow::{bail, ensure, Context};
    use bytes::{BufMut, BytesMut};
    use std::collections::BTreeMap;
    include!(concat!(env!("OUT_DIR"), "/control.rs"));
}

mod neko {
    use aes_gcm::{aead::Aead, Aes128Gcm, Aes256Gcm, KeyInit};
    use base64::{engine::general_purpose::STANDARD as B64, Engine};
    use prost::Message;
    use std::time::Duration;
    use tokio::{io::{AsyncReadExt, AsyncWriteExt, DuplexStream as TcpStream}, time::timeout};
    type Result<T> = std::result::Result<T, Box<dyn std::error::Error + Send + Sync>>;
    include!(concat!(env!("OUT_DIR"), "/neko/hyperclix.proto.features.rs"));
    include!(concat!(env!("OUT_DIR"), "/neko.rs"));

    pub fn control(case: &str, count: usize) -> Vec<u8> {
        if case == "stream" {
            return frame(3, &[int(0, 1), int(1, 1), long(2, 13), bytes(3, &[]),
                              bytes(4, "資料1.txt".as_bytes()), bytes(5, b"tag1")]);
        }
        let message = match case {
            "offer" => {
                let mut req = msg!(FileSendRequestBody, request_id:1,
                                    device_name:"Lab".into(), job_id:"job".into());
                for i in 1..=count {
                    req.files.push(msg!(WireFileInfo, name:format!("資料{i}.txt"),
                        id:format!("tag{i}"), size:13, mime_type:"text/plain".into()));
                }
                envelope(1, req)
            }
            "complete" => msg!(FileSendEnvelope, tag:7),
            _ => panic!("unexpected case"),
        };
        let data = message.encode_to_vec();
        assert!(data.len() <= 48000);
        frame(2, &[int(0, 0), bytes(1, &data), tlv(1, 2, &[0])])
    }

    pub fn check_offer(data: &[u8], count: usize) -> Result<()> {
        let f = Frame::parse(data)?;
        assert_eq!((f.kind, f.num(0)?, f.num(2)?), (2, 1, 0));
        let envelope = FileSendEnvelope::decode(f.get(1)?)?;
        assert_eq!((envelope.tag(), envelope.version()), (1, 1));
        let req = FileSendRequestBody::decode(envelope.body())?;
        super::check_manifest!(req, count);
        Ok(())
    }
}

fn hyper_control(case: &str, count: usize) -> Vec<u8> {
    let body = match case {
        "offer" => {
            let files = (1..=count).map(|i| mishare::WireFileInfo {
                name: Some(format!("資料{i}.txt")), id: Some(format!("tag{i}")),
                size: Some(13), mime_type: Some("text/plain".into()), ..Default::default()
            }).collect();
            mishare::request_envelope(1, "Lab".into(), "job".into(), files)
        }
        "stream" => return express::stream_send(1, 1, 13, "資料1.txt", "tag1"),
        "cancel" => mishare::cancel_request(1),
        "complete" => mishare::complete_request(1, None),
        _ => panic!("unexpected case"),
    };
    express::bytes(0, &body)
}

// Each local schema has its own generated request type.
macro_rules! check_manifest {
    ($r:ident, $n:ident) => {{
        assert_eq!(($r.request_id(), $r.device_name(), $r.job_id()), (1, "Lab", "job"));
        assert_eq!($r.files.len(), $n);
        for (i, file) in (1..).zip(&$r.files) {
            assert_eq!(file.name(), format!("資料{i}.txt"));
            assert_eq!(file.id(), format!("tag{i}"));
            assert_eq!((file.size(), file.mime_type()), (13, "text/plain"));
        }
    }};
}
use check_manifest;

fn check_hyper(data: &[u8], count: usize) -> Result<()> {
    let express::Event::Bytes { serial: 1, data, finished: true } = express::Event::decode(data)?
        else { anyhow::bail!("expected complete offer") };
    let env = mishare::FileSendEnvelope::decode(data)?;
    ensure!((env.tag(), env.version()) == (1, 1));
    let req = mishare::FileSendRequestBody::decode(env.body())?;
    check_manifest!(req, count);
    Ok(())
}

enum Transport {
    Hyper(hyper::Kcp),
    Neko(kcp::Kcp<Output>, Packets),
}

impl Transport {
    fn new(neko: bool) -> Result<Self> {
        if neko {
            let (mut k, packets) = transport();
            k.update(0)?;
            Ok(Self::Neko(k, packets))
        } else {
            let mut k = hyper::Kcp::new()?;
            k.update(0);
            Ok(Self::Hyper(k))
        }
    }

    // Each zero-length pipe record ends a batch of actual KCP datagrams.
    fn flush(&mut self) -> Result<()> {
        let packets = match self {
            Self::Hyper(k) => { k.flush(); k.output() }
            Self::Neko(k, out) => { k.flush()?; std::mem::take(&mut *out.lock().unwrap()) }
        };
        for packet in packets { output(&packet)?; }
        output(&[])
    }

    fn exchange(&mut self, send: Option<&[u8]>, expect: bool) -> Result<Vec<u8>> {
        if let Some(data) = send {
            match self {
                Self::Hyper(k) => k.send(data)?,
                Self::Neko(k, _) => { k.send(data)?; }
            }
        }
        self.flush()?;
        loop {
            let packet = input()?;
            if packet.is_empty() { break; }
            match self {
                Self::Hyper(k) => k.input(&packet)?,
                Self::Neko(k, _) => { k.input(&packet)?; }
            }
        }
        let reply = match self {
            Self::Hyper(k) => {
                ensure!(k.wait_snd() == 0);
                let reply = k.receive()?;
                ensure!(k.receive()?.is_none());
                reply
            }
            Self::Neko(k, _) => {
                ensure!(k.wait_snd() == 0);
                let mut data = vec![0; 65535];
                let reply = match k.recv(&mut data) {
                    Ok(n) => { data.truncate(n); Some(data) }
                    Err(kcp::Error::RecvQueueEmpty) => None,
                    Err(e) => return Err(e.into()),
                };
                ensure!(matches!(k.peeksize(), Err(kcp::Error::RecvQueueEmpty)));
                reply
            }
        };
        ensure!(reply.is_some() == expect, "unexpected reply count");
        Ok(reply.unwrap_or_default())
    }
}

fn sync(k: &mut Transport, case: &str) -> Result<()> {
    use physical::{PhysicalBody, PhysicalDevice, PhysicalFrame};
    use logical::{LogicalBody, LogicalEnvelope, LogicalFrame, LogicalSync};
    let device = PhysicalDevice {
        short_id: Some(b"00000001".to_vec()), name: Some("Fixture".into()),
        device_type: Some(1), supported_medium: Some(128), ..Default::default()
    };
    let first = PhysicalFrame::sync_request(1234, device, 128).encode();
    let reply = PhysicalFrame::decode(&k.exchange(Some(&first), true)?)?;
    let PhysicalBody::SyncReply(r) = reply.body else { anyhow::bail!("physical reply") };
    ensure!(reply.id == 1 && r.timestamp() == 1234 && r.medium() == 128);
    let d = r.device.context("missing device")?;
    ensure!(d.short_id() == b"00000002" && d.device_type() == 14);
    let dest = match case {
        "android" => "com.miui.mishare.connectivity:miLyraShareTransfer",
        "networking" => "00150323",
        "apple" | "max" | "trust" => "com.xiaomi.hyperConnect:miLyraShareTransfer",
        _ => anyhow::bail!("unknown sync case"),
    };
    let ok = !matches!(case, "networking" | "trust");
    let (slot, full) = if case == "max" { (u8::MAX, u32::MAX) } else { (1, 1) };
    let second = LogicalFrame {
        local: slot, remote: 0, full, encrypted: false,
        body: LogicalBody::Sync(LogicalSync {
            timeout_ms: Some(15000), service: Some(dest.into()),
            trust: Some(if ok {48} else {16}), ..Default::default()
        }),
    }.encode();
    let reply = k.exchange(Some(&second), ok)?;
    if ok {
        let env = LogicalEnvelope::decode(&reply)?;
        ensure!(!env.encrypted && (env.local, env.remote, env.full) == (128, slot, full));
        let LogicalBody::Sync(r) = LogicalBody::decode_inner(&env.body)?
            else { anyhow::bail!("logical reply") };
        ensure!(r.trust() == 48 && r.service() == dest && r.timeout_ms() == 10000);
    }
    Ok(())
}

// Four-byte lengths are private pipe framing, outside the KCP datagrams.
fn read_word() -> Result<u32> {
    let mut b = [0; 4];
    std::io::stdin().read_exact(&mut b)?;
    Ok(u32::from_be_bytes(b))
}

fn input() -> Result<Vec<u8>> {
    let n = read_word()? as usize;
    ensure!(n <= 17 * 1024 * 1024);
    let mut data = vec![0; n];
    std::io::stdin().read_exact(&mut data)?;
    Ok(data)
}

fn output(data: &[u8]) -> Result<()> {
    let mut w = std::io::stdout().lock();
    w.write_all(&u32::try_from(data.len())?.to_be_bytes())?;
    w.write_all(data)?;
    w.flush()?;
    Ok(())
}

// Codec-level AES-GCM vectors only. The lane key is generated anew by the test.
// No pairing state, user decision, file or network endpoint is involved.
async fn chunks(encode: bool) -> Result<()> {
    use tokio::io::{duplex, AsyncReadExt, AsyncWriteExt};
    let mut key = [0u8; 16];
    std::io::stdin().read_exact(&mut key)?;
    let data = input()?;
    let (mut tx, mut rx) = duplex(data.len() + 4096);
    if encode {
        neko::chunk(&mut tx, &key, 83, 0x1_0000_0001, &data).await
            .map_err(|_| anyhow::anyhow!("chunk encoding failed"))?;
        drop(tx);
        let mut packet = Vec::new();
        rx.read_to_end(&mut packet).await?;
        output(&packet)?;
    } else {
        tx.write_all(&data).await?;
        drop(tx);
        let parsed = neko::read_chunk(&mut rx, &key).await;
        match parsed {
            Ok(Some(c)) => {
                ensure!(c.id == 83 && c.offset == 0x1_0000_0001);
                ensure!(matches!(neko::read_chunk(&mut rx, &key).await, Ok(None)));
                output(b"ok")?;
                output(&c.data)?;
            }
            Err(e) if e.to_string() == "invalid authentication tag" => output(b"invalid-tag")?,
            _ => anyhow::bail!("unexpected chunk result"),
        }
    }
    Ok(())
}

fn main() -> Result<()> {
    let mut args = std::env::args().skip(1);
    let mode = args.next().context("mode")?;
    if matches!(mode.as_str(), "encode" | "decode") {
        return tokio::runtime::Builder::new_current_thread().enable_time().build()?
            .block_on(chunks(mode == "encode"));
    }
    let neko = mode == "neko";
    ensure!(neko || mode == "hyper");
    let mut k = Transport::new(neko)?;
    let case = args.next().context("case")?;
    if let Some(kind) = case.strip_prefix("sync-") {
        ensure!(!neko);
        sync(&mut k, kind)?;
    } else {
        let n = args.next().context("file count")?.parse()?;
        ensure!((1..=257).contains(&n));
        if case == "out" {
            let msg = k.exchange(None, true)?;
            if neko {
                neko::check_offer(&msg, n).map_err(|e| anyhow::anyhow!("{e}"))?;
            } else {
                check_hyper(&msg, n)?;
            }
        } else {
            let msg = if neko { neko::control(&case, n) } else { hyper_control(&case, n) };
            k.exchange(Some(&msg), false)?;
        }
    }
    k.flush()
}
