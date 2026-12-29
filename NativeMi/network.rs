// SPDX-License-Identifier: AGPL-3.0-only
use super::*;
use host::device_profile::{DeviceMode, TransferPreferences};
use interconnect_core::driver_api::{BleDriver, BoxFuture};
use interconnect_driver_macos::{ble::MacosBleDriver, network};
use services::file_transfer::{
    channel_adapter, confirmation::ConfirmationReply, FileTransferEngine,
};
use std::time::Instant;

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
        self.offer.lock().unwrap().is_none()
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
        let (profile, _) =
            BootstrapPaths::for_data_dir(dir).load_bound_identity(&uid, mode.certificate_type())?;
        let local_device = LocalDeviceDescriptor {
            device_id: profile.did().to_owned(),
            device_type: mode.device_type(),
            device_name: NAME.into(),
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
            "mishare.transfers" => {
                let ids = p["ids"].as_array().context("missing transfer IDs")?;
                let rows: Vec<_> = ids
                    .iter()
                    .filter_map(|id| self.files.get_progress(id.as_str()?))
                    .filter(|r| r.is_inbound != Some(true))
                    .map(|r| {
                        json!({"transfer_id":r.transfer_id,"is_complete":r.is_complete,
                        "phase":r.phase,"failed":r.failed,"rejected":r.rejected,
                        "total_bytes":r.total_bytes,"transferred_bytes":r.transferred_bytes})
                    })
                    .collect();
                Ok(json!(rows))
            }
            "mishare.cancel_transfer" => {
                self.files
                    .request_cancel(p["transfer_id"].as_str().context("id")?);
                Ok(json!({"cancelled":true}))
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
                for path in p["paths"].as_array().context("files")? {
                    let path = PathBuf::from(path.as_str().context("file")?);
                    ensure!(path.symlink_metadata()?.is_file());
                    let id = Uuid::new_v4().to_string();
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
                std::thread::spawn(move || {
                    for (path, m) in jobs {
                        let id = m.transfer_id.clone();
                        if let Err(_) =
                            files.send_file_via_native_wlan(&routes, peer, &path, m, NAME, target)
                        {
                            files.mark_failed(&id, "Transfer failed");
                        }
                    }
                });
                Ok(json!({"status":"accepted","transfer_ids":ids}))
            }
            _ => anyhow::bail!("unknown operation"),
        }
    }
}
