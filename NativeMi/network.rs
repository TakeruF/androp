// SPDX-License-Identifier: AGPL-3.0-only
use super::*;
use host::device_profile::{DeviceMode, TransferPreferences};
use interconnect_core::driver_api::{BleDriver, BoxFuture};
use interconnect_driver_macos::{ble::MacosBleDriver, network};
use services::file_transfer::{
    channel_adapter, confirmation::ConfirmationReply, engine::TransferPhase, FileTransferEngine,
};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::Instant;

// The helper runs one profile at a time. A file stream outlives the confirmation
// reply and can span gaps between individual files' progress records.
static INBOUND_STREAMS: AtomicUsize = AtomicUsize::new(0);

pub(crate) struct InboundStream;

impl InboundStream {
    pub(crate) fn begin() -> Self {
        INBOUND_STREAMS.fetch_add(1, Ordering::AcqRel);
        Self
    }
    fn active() -> bool {
        INBOUND_STREAMS.load(Ordering::Acquire) != 0
    }
}
impl Drop for InboundStream {
    fn drop(&mut self) {
        INBOUND_STREAMS.fetch_sub(1, Ordering::AcqRel);
    }
}

pub fn hardware() -> HardwareDescriptor {
    HardwareDescriptor {
        hardware: std::env::consts::ARCH.into(),
        brand: "Apple".into(),
        product: "anDrop".into(),
        model: NAME.into(),
    }
}
struct Mac {
    mode: DeviceMode,
    snapshot: HostSnapshot,
    dir: PathBuf,
}
impl HostAdapter for Mac {
    fn snapshot(&self) -> HostSnapshot {
        self.snapshot.clone()
    }
    fn local_os_type(&self, _: &LocalDeviceDescriptor) -> i32 {
        self.mode.os_type()
    }
    fn hardware_descriptor(&self) -> HardwareDescriptor {
        hardware()
    }
    fn local_interfaces(&self) -> Vec<LocalInterfaceInfo> {
        network::ipv4_interfaces().unwrap_or_default()
    }
    fn network_interfaces(&self) -> Vec<NetworkInterfaceInfo> {
        network::network_interfaces().unwrap_or_default()
    }
    fn local_network_identity(&self) -> LocalNetworkIdentity {
        LocalNetworkIdentity {
            ip: protocol::lan_ip::preferred_lan_ipv4(self.local_interfaces())
                .map(|i| i.to_string())
                .unwrap_or_default(),
            wifi_mac: String::new(),
            bluetooth_mac: String::new(),
            ssid: String::new(),
        }
    }
    fn allow_p2p_upgrade(&self, _: &str, _: bool) -> bool {
        false
    }
    fn authorize_p2p_join(&self, _: &str, _: &dyn Fn() -> bool) -> bool {
        false
    }
}
impl IdentityProvider for Mac {
    fn enrolled_identity(&self, account: &AccountIdentity) -> Result<DeviceIdentity> {
        ensure!(self.snapshot.account.as_ref().map(|a| &a.user_id) == Some(&account.user_id));
        Ok(BootstrapPaths::for_data_dir(&self.dir)
            .load_bound_identity(&account.user_id, self.mode.certificate_type())?
            .1)
    }
    fn enrollment_credential(&self, _: &AccountIdentity) -> Result<ServiceToken> {
        anyhow::bail!("scan again")
    }
}
struct Bluetooth;
impl ble::BleDriverFactory for Bluetooth {
    fn open(&self) -> BoxFuture<'_, Result<Arc<dyn BleDriver>>> {
        Box::pin(async { Ok(Arc::new(MacosBleDriver::new().await?) as Arc<dyn BleDriver>) })
    }
}

struct Offer {
    info: Value,
    reply: ConfirmationReply,
    at: Instant,
}
pub struct Session {
    pub mode: DeviceMode,
    engine: InterconnectEngine,
    files: Arc<FileTransferEngine>,
    offer: Arc<Mutex<Option<Offer>>>,
    account: [u8; 2],
    last_connect: Option<Instant>,
}
impl Drop for Session {
    fn drop(&mut self) {
        let _ = self.engine.stop();
    }
}
impl Session {
    pub fn idle(&self) -> bool {
        !InboundStream::active()
            && self.offer.lock().unwrap().is_none()
            && self
                .files
                .list_transfers()
                .iter()
                .all(|row| row.phase.is_terminal())
    }
    pub fn open(root: &Path, downloads: &Path, mode: DeviceMode) -> Result<Self> {
        let uid = fs::read_to_string(root.join("account"))?;
        let dir = if mode == DeviceMode::MacBook {
            root.join("macbook")
        } else {
            root.to_owned()
        };
        let dir = dir.as_path();
        let hash = account_hash_for_uid(&uid);
        let current_account = uid.clone();
        let (profile, _) =
            BootstrapPaths::for_data_dir(dir).load_bound_identity(&uid, mode.certificate_type())?;
        let local_device = LocalDeviceDescriptor {
            device_id: profile.did().to_owned(),
            device_type: mode.device_type(),
            device_name: delivery::display_name(),
            model_name: NAME.into(),
            local_ble_short_id: ShortDeviceId::from_hex(&profile.device_id_short_hex()).unwrap(),
            capabilities: LocalCapabilities {
                business_services: if mode == DeviceMode::MacBook {
                    macbook_services::services(Vec::new(), false)
                } else {
                    services_list::services()
                },
                mdns_extensions: vec![(0x26, vec![]), (0x26, vec![4, 0xd4, 0x20, 0x56, 0x5b])],
            },
        };
        let mac = Arc::new(Mac {
            mode,
            dir: dir.to_owned(),
            snapshot: HostSnapshot {
                revision: 1,
                identity_revision: 1,
                account: Some(AccountIdentity {
                    user_id: uid,
                    account_hash: hash,
                }),
                local_device,
            },
        });
        let engine = InterconnectEngine::new(
            EngineConfig::new(dir.to_owned()),
            mac.clone(),
            mac,
            DriverSet {
                ble: None,
                wifi_p2p: None,
            },
        )?;
        engine.register_ble_driver_factory(Arc::new(Bluetooth))?;
        let files = Arc::new(FileTransferEngine::new(downloads, dir));
        files.install_same_account_receive_policy(Arc::new(move |authenticated| {
            delivery::policy(&current_account, authenticated)
        }));
        files.set_inbound_enabled(true);
        files.set_express_enabled(mode != DeviceMode::MacBook);
        let offer = Arc::new(Mutex::new(None::<Offer>));
        let slot = offer.clone();
        files.install_confirmation_handler(Arc::new(move|p|{
            let Some(reply)=p.reply else{return};
            let mut pending=slot.lock().unwrap();
            if p.network_switch || pending.is_some(){reply.decide(false);return;}
            *pending=Some(Offer{reply,at:Instant::now(),info:json!({"id":Uuid::new_v4().to_string(),"name":p.file_name,"sender":p.sender_name,"size":p.file_size})});
        }));
        channel_adapter::register(engine.registry(), files.clone(), true)?;
        channel_adapter::configure(
            engine.registry(),
            mode,
            TransferPreferences {
                prefer_lan: true,
                prevent_wifi_switch: true,
                allow_cross_network: false,
            },
            true,
        )?;
        engine.start()?;
        Ok(Self {
            mode,
            engine,
            files,
            offer,
            account: hash,
            last_connect: None,
        })
    }
    fn devices(s: &EngineSnapshot) -> Vec<Value> {
        let mut devices = vec![];
        for active in &s.message_center_peers {
            if active.medium != MediumKind::Wlan
                || !s.authenticated_peers.contains(&active.peer.short_id)
            {
                continue;
            }
            let Some(meta) = s
                .peer_metadata
                .iter()
                .find(|m| m.peer.cert_did == active.peer.cert_did)
                .map(|m| &m.metadata)
            else {
                continue;
            };
            let kind = match meta.device_type {
                1 => "phone",
                2 => "tablet",
                _ => continue,
            };
            let name = if meta.device_name.is_empty() {
                &meta.market_name
            } else {
                &meta.device_name
            };
            devices.push(json!({"device_name":name,"device_type":kind,"device_id":active.peer.cert_did,"trust_state":"authenticated","connection_state":"connected","transport":"wlan"}));
        }
        devices
    }
    pub fn update(&mut self, v: &mut Value) {
        let s = self.engine.snapshot();
        if self.last_connect.is_none_or(|t| t.elapsed().as_secs() > 9) {
            for p in &s.peers {
                if p.matches_account_hash(self.account)
                    && p.kcp_port.is_some()
                    && !s.message_center_peers.iter().any(|m| {
                        m.medium == MediumKind::Wlan
                            && m.peer
                                .endpoint
                                .is_some_and(|e| p.ip_addresses.contains(&e.ip().to_string()))
                    })
                {
                    let _ = self.engine.connect_discovered_peer(&p.device_id);
                }
            }
            self.last_connect = Some(Instant::now());
        }
        v["received"] = json!(host::notify::RECEIVED.load(std::sync::atomic::Ordering::Relaxed));
        v["devices"] = json!(Self::devices(&s));
        let mut offer = self.offer.lock().unwrap();
        if offer
            .as_ref()
            .is_some_and(|o| o.at.elapsed().as_secs() >= 27)
        {
            offer.take().unwrap().reply.decide(false);
        }
        if let Some(o) = offer.as_ref() {
            v["offer"] = o.info.clone();
        }
        v["receiving"] = json!(offer.is_some() || InboundStream::active());
    }
    pub fn request(&mut self, method: &str, p: &Value) -> Result<Value> {
        match method {
            "decide" => {
                let mut slot = self.offer.lock().unwrap();
                ensure!(slot.as_ref().is_some_and(|o| o.info["id"] == p["id"]));
                Ok(json!(slot
                    .take()
                    .unwrap()
                    .reply
                    .decide(p["accept"] == true)))
            }
            "mishare.transfers" | "mishare.cancel_pending" => {
                let ids = p["ids"].as_array().context("missing transfer IDs")?;
                if method == "mishare.cancel_pending" {
                    // Cancel queued files first. A late click must not replace an
                    // existing result, or interrupt the final delivery receipt.
                    for id in ids.iter().rev() {
                        let id = id.as_str().context("id")?;
                        let Some(row) = self.files.get_progress(id) else { continue };
                        if row.is_inbound != Some(false) || row.phase.is_terminal()
                            || row.phase == TransferPhase::AwaitingConfirmation
                            || row.transferred_bytes >= row.total_bytes
                        {
                            continue;
                        }
                        self.files.request_cancel(id);
                    }
                }
                let rows: Vec<_> = ids
                    .iter()
                    .filter_map(|id| self.files.get_progress(id.as_str()?))
                    .filter(|r| r.is_inbound == Some(false))
                    .map(|r| {
                        json!({"transfer_id":r.transfer_id,"is_complete":r.is_complete,
                        "phase":r.phase,"failed":r.failed,"rejected":r.rejected,
                        "total_bytes":r.total_bytes,"transferred_bytes":r.transferred_bytes})
                    })
                    .collect();
                Ok(json!(rows))
            }
            "mishare.send" => {
                let s = self.engine.snapshot();
                let devices = Self::devices(&s);
                let device = devices
                    .iter()
                    .find(|d| d["device_id"] == p["target"])
                    .context("offline")?;
                let active = s
                    .message_center_peers
                    .iter()
                    .find(|m| m.medium == MediumKind::Wlan && p["target"] == m.peer.cert_did)
                    .context("offline")?;
                let peer = active.peer.short_id;
                ensure!(!s
                    .message_center_peers
                    .iter()
                    .any(|m| m.peer.short_id == peer && m.peer.cert_did != active.peer.cert_did));
                let routes = self.engine.routing_handle().context("offline")?;
                let mut jobs = vec![];
                let mut ids = vec![];
                // Keep worker-owned links to the host's private snapshots. An
                // SDK cancellation can become terminal before the sender exits.
                let stage = tempfile::tempdir()?;
                for path in p["paths"].as_array().context("files")? {
                    let path = PathBuf::from(path.as_str().context("file")?);
                    ensure!(path.symlink_metadata()?.is_file());
                    let id = Uuid::new_v4().to_string();
                    let folder = stage.path().join(&id);
                    fs::create_dir(&folder)?;
                    let snapshot = folder.join(path.file_name().context("file name")?);
                    fs::hard_link(&path, &snapshot)?;
                    let path = snapshot;
                    let meta = FileTransferEngine::prepare_outbound_meta(&path, id.clone())?;
                    ensure!(meta.file_size > 0);
                    jobs.push((path, meta));
                    ids.push(id);
                }
                let files = self.files.clone();
                for (path, m) in &jobs {
                    files.begin_outbound_progress(m);
                    files.set_transfer_context(
                        &m.transfer_id,
                        device["device_name"].as_str().unwrap_or_default(),
                        "Wi-Fi",
                        Some(path),
                    );
                }
                let target = self.mode.mishare().target;
                std::thread::Builder::new().spawn(move || {
                    let _stage = stage;
                    for (path, m) in jobs {
                        let id = m.transfer_id.clone();
                        if files.is_cancelled(&id) {
                            continue;
                        }
                        let result = files.send_file_via_native_wlan(&routes, peer, &path, m, &delivery::display_name(), target);
                        let Some(row) = files.get_progress(&id) else { continue };
                        if row.phase.is_terminal() {
                            continue;
                        }
                        // Once the phone was asked, losing the acknowledgement
                        // is not evidence that the file was never delivered.
                        if result.is_err() && row.phase == TransferPhase::Connecting {
                            files.mark_failed(&id, "Transfer failed");
                        } else {
                            files.mark_outcome_unknown(&id, "Delivery not confirmed");
                        }
                    }
                }).inspect_err(|_| {
                    for id in &ids {
                        self.files.mark_failed(id, "Could not start sender");
                    }
                })?;
                Ok(json!({"status":"accepted","transfer_ids":ids}))
            }
            _ => anyhow::bail!("unknown operation"),
        }
    }
}
