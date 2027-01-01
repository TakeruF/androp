# Changes from XiaomiInterconnect

anDropMi is based on [XiaomiInterconnect v0.1.0](https://github.com/YunZiA/xiaomi-interconnect/tree/652d13943ac0f30c24e37d1416797ce376a53195), commit `652d13943ac0f30c24e37d1416797ce376a53195` (AGPL-3.0-only). The modified version is also AGPL-3.0-only. `upstream-files.txt` lists the Git object ID of every upstream file used.

`prepare.py` leaves the upstream files unchanged and writes the modified copies to `build/native-mi/src`. Each modified copy starts with its origin, the date and a summary.

## 2026-12-30: first version, by marktiwnzhao and anDrop contributors

Source: [PR #10](https://github.com/TakeruF/androp/pull/10), commits `a807416`, `521881c` and `6b20148`.

| Upstream file | Change |
| --- | --- |
| `src/services/micloud/passport.rs` | Excerpt of the QR sign-in parts |
| `src/host/device_profile.rs` | Excerpt |
| `src/services/file_transfer/engine/mod.rs` | Excerpt without PC HTTP transfers |
| `src/services/file_transfer/channel_adapter.rs` | Accepts only Wi-Fi LAN connections authenticated for the same account. Tracks incoming streams |
| `src/runtime/service_registration.rs` | Service list wrapped in a function |
| `src/runtime/service_registration/macbook.rs` | Imports adapted, tests removed |
| `src/services/micloud/qr_login.rs`, other files in `src/services/file_transfer` | Copied without changes |
| `interconnect-sdk/` | Used without changes |

New files: `main.rs` (process interface over standard input and output) and `network.rs` (device identity, connections, receive confirmation, sending and progress).

## 2026-12-30: host integration in beta 14154, by anDrop contributors

- New file `delivery.rs`: passes the Mac's name and receive settings to the helper and hands completed files to anDrop.
- `main.rs` and `network.rs` call it. Automatic receiving applies only to connections that the SDK authenticated for the same account.

## 2027-01-01: source packaging, by anDrop contributors

- `prepare.py` verifies every upstream file and adds the notices described above. The program logic is unchanged.
