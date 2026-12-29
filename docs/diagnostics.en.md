# Diagnostics: developer reference

[简体中文](diagnostics.md) · English

Introduced in development1.0.1/10006 and first publicly released with 1.1.0. Failure notifications and Settings export structured JSON and use the system mail-sharing service to create an attached draft. The user reviews, completes and sends it; the app has no automatic log-upload path.

## Fields and collection boundaries

### Full diagnostics

With **Enable All Diagnostics** on, the same JSON file includes a `developer` section. `trace` holds the current recording, including captured device names and Bluetooth UUIDs, with relative times. `devices` lists the observed identities. `stages` uses recorded events for the selected transfer. `environment` covers the Mac, engine, advertising, Bluetooth and Wi-Fi power state. When available, `failure` includes the environment at failure, up to 150 events through the failure and the next 50 events within 10 seconds. Stopping early or previewing immediately may shorten that window. The timeline covers application events and excludes raw packets and file contents.

In Settings → Developer, turn on Developer Mode and Enable All Diagnostics. Use the same trusted Wi-Fi network and temporarily allow receiving from Everyone. Keep Settings open during the test and restore the previous receiving scope when done.

- **vivo / iQOO** To send from the phone, close the Mac’s recipient picker and search for a computer in vivo Share. Check the address in Transfers against the phone’s Wi-Fi settings before choosing Allow Once. Select the Mac on the phone and confirm receipt on the Mac. To send from the Mac, open the PC connection screen in vivo Share, select a small file and choose the phone in anDrop, then approve on the phone. For discovery alone, stop before selecting the phone.
- **HONOR** Test discovery and the initial authentication request from the phone, or search from the Mac. Pairing and file transfers are unavailable on this path.
- **Other** Leave Settings open and use the existing share menu. Use Mark action for phone prompts and decisions. Stop recording and use Preview Report to review the JSON in the ZIP.

**Enable All Diagnostics** turns on **Record raw control data** by default. You can turn it off. Switching replaces the current recording, so save any report you need first. Its ZIP contains JSON that may include nearby device names and identifiers, IP addresses, ports, file names and sizes, selected Bluetooth advertisement and control fields, stack frames and network interface details. File contents and recognized passwords, keys and authentication tokens are excluded. Review the preview before sending manually. Recording stops after ten minutes, at the event limit, at approximately 4 MiB of control records or when Settings closes. Starting a compatibility test may send discovery messages on the LAN. Verify the phone’s Wi-Fi address before allowing a response.

### vivo / iQOO recipient discovery

If the phone is missing, check the general report for the search. `lan_vivo_mobile_pcsuite` means the Mac observed a mobile PC Suite advertisement. A `lan_vivo_compat_*` code identifies a field handled for compatibility. A `lan_vivo_drop_*` code identifies why a reply was excluded. A `lan_vivo_withdrawn` event marks the removal of a candidate.

Compare the engine count in `lan_vivo_candidates_N` with the number of selectable recipients after UI filtering in `lan_vivo_ui_N`. Both counts range from 0 to 8. Codes such as `lan_vivo_ui_busy` explain why the UI skipped the list. Repeated events are grouped during discovery. These new events contain only fixed categories and counts.

### Standard fields

- appVersion/macOS/architecture describe the app and Mac at export.
- events contain time, direction, state, phase, allowed error/exception types and errno, never arbitrary raw error text or protocol messages.
- Receive network offers retain only `networkMode` (`lan` / `direct`) and the transfer identifier; connection attempts retain a bounded `attempt` (1–4). When a connection error has no numeric errno, `connectionIssue` may distinguish `local_address_family_mismatch`, `multiple_socket_errors`, `interface_unavailable` or `errno_unavailable`. These are fixed diagnostic classifications, not proof of a particular network or app causing the failure. Addresses, interface names and raw exception text are omitted. Before the initial WebSocket is established, an unclassified plain socket error wrapped in `ClientConnectorError` with no errno also receives the existing bounded retry (up to four attempts within ten seconds). Known address-family/interface errors, aggregate socket errors, permissions, TLS/certificate failures and HTTP rejection remain fatal. Established transfers are never replayed.
- `control_message.messageType` retains only fixed WebSocket frame types, such as `text`, `binary`, `close` or `error`. `control_action.protocolAction` retains only `wlanBandwidth`, `versionNegotiation`, `sendRequest` and `status`, with other actions classified as `other`. Message bodies are omitted.
- `receive_udp_probe_result` records `probeResult` (`complete` / `partial` / `unavailable`), `probeBytes` (0–524,288), `probePackets` (0–262,144) and `probeWaitMs` (0–10,000). These describe the benchmark sample and its wait, without packet contents or addresses. The receiver waits at most 300 ms for a sample, keeps partial measurements, and answers an earlier version negotiation without waiting for UDP. Missing probes do not establish why a sender closed the connection.
- `send_offer_fields.offerFields` and `offerKind` retain only allowed BLE negotiation field names and the fixed classification `lan_request` / `lan_accepted` / `lan_rejected` / `direct_request` / `reuse_request` / `other`. Names such as `ip`, `ssid`, `psk` and `key` may appear; their values are never recorded. Unknown field names are discarded.
- Fixed error classifications now distinguish `TypeError`, `UnicodeDecodeError`, `ConnectionTimeoutError`, `SocketTimeoutError` and `ClientConnectionResetError`, among others. Unknown types remain `OtherError`. These distinguish frame handling, connection and read failures; they do not establish VPN or another connectivity app as the cause.
- Received Live Photo conversion records only the fixed result codes `live_photo_converted` / `live_photo_conversion_failed`, without filenames, paths, identifiers, images, video or raw conversion errors. Original received files are retained when conversion fails. A conversion result does not establish playback in Photos or on another phone.
- context.fileTypes/fileCount contain extension categories/count, unknown extensions as other, never filenames. fileTypesScope is all_files/first_file_only/not_available; an incoming first file is not misrepresented as the whole batch before full metadata arrives.
- peerBrand/peerKind are protocol-provided manufacturer and phone/tablet category, or unknown.
- **peerOS is always not_provided_by_protocol**: current transfer traffic does not supply Android/ColorOS versions. A protocol version is not an OS version. User mail asks for receiver OS/version if known; Settings does not expose this implementation detail.
- appsAtStart/appsAtFailure sample NSWorkspace application names and bundle IDs at first observed transfer/failure. Prohibited activation-policy background processes are excluded. This is not a full process list and contains no command lines, executable paths or window titles. Duplicate name/ID pairs are removed, maximum200. If failure is the first observation, both samples may coincide.
- selectedTransfer is a random transfer identifier, not device identity. Standard reports omit trust identifiers, device names, filenames/contents, network addresses and keys. Failure snapshots may contain nearby filtered events from other transfers, without their device/app context.

Only newly structured diagnostics are exported, never old raw status/last-transfer/last-protocol files. Retention:300 events,20 failure snapshots,10 exports; directory0700/files0600 at anDrop/Diagnostics under user Application Support. Clearing transfer history does not clear diagnostics; manage files through the diagnostic Finder entry. Older failures may lack logs, explicitly marked detailedLogAvailable.

The mail template asks for issue/reproduction, expected behavior, receiver model/OS/version and VPN/device-connectivity apps. The attachment includes running-app samples, so both UI/mail ask the user to review before sending. If mail sharing is unavailable, retain the report and advise manual attachment to support@takeruf.com.

Older reports can contain `live_photo_imported` / `live_photo_import_failed`. Current reception saves `.pvt` files without automatic Photos import. Successful OShare ZIP conversion removes the transport archive; a failed cleanup records only `live_photo_cleanup_failed`, without paths or raw errors.
