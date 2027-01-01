// SPDX-License-Identifier: AGPL-3.0-only
#![allow(dead_code, unused_imports)]
mod delivery;
mod passport;
mod qr_login;
mod tls {
    pub use interconnect_core::sdk::util::tls::*;
}
mod paths {
    pub fn default_device_name() -> String {
        crate::NAME.into()
    }
}
mod continuity {
    pub use interconnect_core::sdk::protocol::identity;
    pub mod channel_rpc {
        pub use interconnect_core::sdk::protocol::channel_rpc::{
            wire_packet::*, MAX_STREAM_FILE_LEN as MAX_MISHARE_STREAM_FILE_LEN, *,
        };
        pub use interconnect_core::sdk::protocol::p2p::P2pSocket;
    }
}
mod host {
    pub use interconnect_core::sdk::util::{atomic_file, lock_policy};
    pub mod device_profile;
    pub mod notify {
        use std::sync::atomic::{AtomicU64, Ordering};
        pub static RECEIVED: AtomicU64 = AtomicU64::new(0);
        pub fn mishare_receiving(_: &str, _: &str, _: Option<&str>) {}
        pub fn mishare_received(_: &str, _: Option<&str>, path: std::path::PathBuf) {
            crate::delivery::completed(&path);
            RECEIVED.fetch_add(1, Ordering::Relaxed);
        }
    }
}
mod services {
    pub mod file_transfer {
        pub mod channel_adapter;
        mod channel_inbound;
        mod channel_socket;
        mod channel_wire;
        pub mod confirmation;
        pub mod engine;
        pub mod protocol;
        mod receive_gate;
        pub use engine::FileTransferEngine;
        pub mod media_converter {
            pub fn postprocess_received_file(_: &std::path::Path) {}
        }
        pub use media_converter::postprocess_received_file;
    }
}

mod macbook_services;
mod network;
use host::device_profile::DeviceMode;
const NAME: &str = "Mac mini";
const PAD: DeviceMode = DeviceMode::XiaomiPad;
const MAC: DeviceMode = DeviceMode::MacBook;
mod services_list;
use anyhow::{ensure, Context, Result};
use base64::Engine;
use interconnect_core::sdk::{
    host_adapter::*,
    identity_provider::*,
    protocol::identity::{
        bootstrap::{bootstrap_account_for_device, BootstrapPaths},
        bootstrap_epoch::BootstrapEpoch,
        profile::account_hash_for_uid,
    },
    *,
};
use network::Session;
use serde_json::{json, Value};
use std::{
    fs,
    io::{self, BufRead},
    path::{Path, PathBuf},
    sync::{Arc, Mutex},
};
use uuid::Uuid;

#[derive(Default)]
struct Login {
    phase: &'static str,
    qr: Option<String>,
}
async fn enroll(dir: &Path, login: &Mutex<Login>, mode: DeviceMode) -> Result<()> {
    let device_id = Uuid::new_v4().to_string();
    let session = qr_login::create_qr_session(&device_id).await?;
    *login.lock().unwrap() = Login {
        phase: "scan",
        qr: Some(base64::engine::general_purpose::STANDARD.encode(&session.qr_image_bytes)),
    };
    let (_tx, rx) = tokio::sync::watch::channel(false);
    let result = qr_login::poll_qr_until_done(&session, &device_id, rx).await?;
    let qr_login::QrPollOutcome::Authenticated(c) = result else {
        anyhow::bail!("expired")
    };
    *login.lock().unwrap() = Login {
        phase: "register",
        qr: None,
    };
    if mode == MAC && c.user_id != fs::read_to_string(dir.join("account"))? {
        login.lock().unwrap().phase = "wrongAccount";
        anyhow::bail!("Account mismatch");
    }
    let token = ServiceToken {
        user_id: c.user_id,
        sid: session.sid,
        service_token: c.service_token,
        c_user_id: c.c_user_id,
        ssecurity: c.ssecurity,
        pass_token: Some(c.pass_token),
        user_name: None,
    };
    let epoch = Arc::new(BootstrapEpoch::default());
    if mode == PAD {
        let issued = bootstrap_account_for_device(
            &token,
            dir,
            NAME,
            &network::hardware(),
            PAD.certificate_type(),
            &epoch.begin(),
            |_| {},
        )
        .await?;
        ensure!(issued.certificate_enrolled);
        BootstrapPaths::for_data_dir(dir)
            .load_bound_identity(&token.user_id, PAD.certificate_type())?;
        fs::write(dir.join("account"), token.user_id)?;
        return Ok(());
    }
    // One user per app sandbox. A fresh QR authorizes only this additional
    // identity. Never copy the PC identity or issue into an active folder.
    let destination = dir.join("macbook");
    ensure!(!destination.try_exists()?);
    let pending = dir.join("macbook.pending");
    let uid = &token.user_id;
    let (pad, _) =
        BootstrapPaths::for_data_dir(dir).load_bound_identity(uid, PAD.certificate_type())?;
    let paths = BootstrapPaths::for_data_dir(&pending);
    if paths
        .load_bound_identity(uid, MAC.certificate_type())
        .is_err()
    {
        let issued = bootstrap_account_for_device(
            &token,
            &pending,
            NAME,
            &network::hardware(),
            MAC.certificate_type(),
            &epoch.begin(),
            |_| {},
        )
        .await?;
        ensure!(issued.certificate_enrolled);
    }
    let (native, _) = paths.load_bound_identity(uid, MAC.certificate_type())?;
    ensure!(pad.device_id_short_hex() != native.device_id_short_hex());
    ensure!(*uid == fs::read_to_string(dir.join("account"))? && !destination.try_exists()?);
    fs::rename(pending, destination)?;
    Ok(())
}

fn activate(
    session: &mut Option<Session>,
    dir: &Path,
    downloads: &Path,
    mode: DeviceMode,
) -> Result<()> {
    ensure!(session.as_ref().is_none_or(Session::idle));
    let uid = fs::read_to_string(dir.join("account"))?;
    let target = if mode == MAC {
        dir.join("macbook")
    } else {
        dir.to_owned()
    };
    BootstrapPaths::for_data_dir(&target).load_bound_identity(&uid, mode.certificate_type())?;
    let previous = session.as_ref().map(|s| s.mode);
    if previous == Some(mode) {
        return Ok(());
    }
    drop(session.take());
    let result = Session::open(dir, downloads, mode).and_then(|opened| {
        let temp = dir.join("mode.tmp");
        fs::write(&temp, if mode == MAC { "macbook" } else { "pad" })?;
        fs::rename(temp, dir.join("mode"))?;
        Ok(opened)
    });
    match result {
        Ok(next) => {
            *session = Some(next);
            Ok(())
        }
        Err(e) => {
            *session = previous.and_then(|old| Session::open(dir, downloads, old).ok());
            Err(e)
        }
    }
}

fn main() -> Result<()> {
    unsafe {
        libc::umask(0o077);
    }
    // Reserve the response pipe for framed JSON, even if the SDK prints diagnostics.
    use std::{
        io::Write,
        os::fd::{AsRawFd, FromRawFd},
    };
    let null = fs::File::options().write(true).open("/dev/null")?;
    let mut replies = unsafe {
        let fd = libc::fcntl(libc::STDOUT_FILENO, libc::F_DUPFD_CLOEXEC, 3);
        ensure!(fd >= 0);
        ensure!(libc::dup2(null.as_raw_fd(), libc::STDOUT_FILENO) >= 0);
        fs::File::from_raw_fd(fd)
    };
    tls::install_crypto_provider();
    let mut args = std::env::args_os().skip(1).map(PathBuf::from);
    let dir = args.next().context("storage")?;
    let _downloads = args.next().context("downloads")?;
    let downloads = delivery::initialize(&dir)?;
    fs::create_dir_all(&dir)?;
    let login = Arc::new(Mutex::new(Login::default()));
    let runtime = tokio::runtime::Runtime::new()?;
    let mut session = None;
    let mut attempted = false;
    for line in io::stdin().lock().lines() {
        let line = line?;
        let response = (|| -> Result<Value> {
            ensure!(line.len() <= 1048576);
            let req: Value = serde_json::from_str(&line)?;
            ensure!(req["version"] == 1);
            let method = req["method"].as_str().context("method")?;
            if !attempted && dir.join("account").exists() {
                attempted = true;
                let native =
                    fs::read_to_string(dir.join("mode")).as_deref().ok() == Some("macbook");
                session = if native {
                    Session::open(&dir, &downloads, MAC)
                        .or_else(|_| Session::open(&dir, &downloads, PAD))
                        .ok()
                } else {
                    Session::open(&dir, &downloads, PAD).ok()
                };
            }
            if method == "identity.select" {
                let mut state = login.lock().unwrap();
                ensure!(!matches!(
                    state.phase,
                    "start" | "scan" | "register" | "activate"
                ));
                let mode = match req["params"]["mode"].as_str() {
                    Some("macbook") => MAC,
                    Some("pad") => PAD,
                    _ => anyhow::bail!("mode"),
                };
                activate(&mut session, &dir, &downloads, mode)?;
                *state = Login::default();
                return Ok(json!(true));
            }
            if method == "login" || method == "identity.enroll" {
                let mut state = login.lock().unwrap();
                ensure!(!matches!(
                    state.phase,
                    "start" | "scan" | "register" | "activate"
                ));
                let mode = if method == "identity.enroll" {
                    ensure!(session.as_ref().is_some_and(|s| s.mode == PAD && s.idle()));
                    ensure!(!dir.join("macbook").try_exists()?);
                    MAC
                } else {
                    ensure!(!attempted);
                    PAD
                };
                state.phase = "start";
                let state = login.clone();
                let root = dir.clone();
                runtime.spawn(async move {
                    let res = enroll(&root, &state, mode).await;
                    let mut l = state.lock().unwrap();
                    l.phase = match res {
                        Ok(_) if mode == MAC => "activate",
                        Ok(_) => "ready",
                        Err(_) if l.phase == "wrongAccount" => "wrongAccount",
                        Err(_) if l.phase == "register" => "registrationFailed",
                        _ => "failed",
                    };
                    l.qr = None;
                });
                return Ok(json!(true));
            }
            if method == "service.snapshot" {
                let mut state = login.lock().unwrap();
                if state.phase == "activate" {
                    state.phase = if activate(&mut session, &dir, &downloads, MAC).is_ok() {
                        ""
                    } else {
                        "switchFailed"
                    };
                }
                let phase = if !state.phase.is_empty() && state.phase != "ready" {
                    state.phase
                } else if session.is_some() {
                    "ready"
                } else if attempted {
                    "broken"
                } else {
                    state.phase
                };
                let mode = session
                    .as_ref()
                    .map(|s| if s.mode == MAC { "macbook" } else { "pad" });
                let mut status = json!({"logged_in":session.is_some(),"service_running":session.is_some(),
                    "cross_device_flow_enabled":true,"phase":phase,"qr":state.qr,"devices":[],
                    "mode":mode,"has_macbook":dir.join("macbook").exists(),
                    "certificate_type":session.as_ref().map(|s|s.mode.certificate_type())});
                drop(state);
                if let Some(s) = session.as_mut() {
                    s.update(&mut status);
                }
                return Ok(status);
            }
            session
                .as_mut()
                .context("sign in")?
                .request(method, &req["params"])
        })();
        let reply = match response {
            Ok(body) => json!({"version":1,"ok":true,"result":body}),
            Err(_) => json!({"version":1,"ok":false}),
        };
        writeln!(replies, "{reply}")?;
    }
    Ok(())
}
