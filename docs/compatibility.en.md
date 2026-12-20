# Compatibility

[简体中文](compatibility.md) · English

Updated **2026-12-19**. Beta notes refer to 1.4.0-beta (14022). The last confirmed OPPO device results below date from 2026-10-17.

Official Huawei Share support is the headline feature of the 1.2.0 release. Model coverage and transfer limits describe the scope of this support. 鸿蒙星河互联 coexistence remains experimental.

Reports of both successful and unsuccessful transfers are welcome: [Device compatibility survey (Chinese)](https://docs.qq.com/form/page/DR2VPakpsTG1uUXFa). User reports are distinct from developer-verified test results.

| Device or feature | Status | Evidence / limitation |
| --- | --- | --- |
| OPPO Find X9 Pro, Chinese ColorOS 17 / Android 17, 互传 17.2.36 | **Physically tested** | Multiple physical test scenarios, including same-Wi-Fi transfers in both directions; matching hashes |
| OPPO Pad 4 Pro | **Physically tested in both directions** | Multiple physical test scenarios, including discovery, tablet identification and same-Wi-Fi transfers in both directions; model and broader coverage confirmed by the developer on 2026-10-17 |
| Other OPPO models | **Untested** | No compatibility guarantee from the tested model |
| Xiaomi / REDMI / POCO | **Local simulations only** | Build 14022 can try Xiaomi Share over Lyra in both directions on the same trusted Wi-Fi. This path awaits testing on physical Xiaomi, REDMI and POCO phones. |
| OnePlus / realme | **Local simulations only** | Both directions tested on a simulated OShare connection, including a 100 MiB file and refusal. The phone must support the matching LAN service. |
| HONOR / 荣耀 | **Discovery under test** | The picker can recheck replies on ordinary Wi-Fi and retry when visibility is restricted or the phone is still looking for a recipient. HONOR Share first-time authentication (CCMP) remains unavailable. A separate compatible OShare receiver may work. |
| vivo / iQOO | **PC sharing under test** | Mac reception can use the port specified by the selected phone and accept consecutive transfers with fresh approval. Mac-to-phone VDFS authentication remains unavailable. Both directions await device tests. |
| Other participating brands | **Untested** | Model, region and software version may matter |
| Apple Silicon Mac, macOS 27.0.1 | **Tested** | Native host, Python engine, Finder extension |
| Intel Mac / earlier macOS | **Untested** | 1.2.0 targets macOS 14 with bundled-binary checks; no physical older-OS validation. Published DMG is arm64 only |
| 鸿蒙星河互联 running concurrently | **Experimental** | Quit 鸿蒙星河互联 after finishing its transfers and use anDrop for Huawei Share file sharing. Discovery or transfer conflicts may occur while both apps run. |
| Notification Center action buttons | **Not physically verified** | Implemented; incoming files were accepted through the app during tests |
| Open at Login after reboot | **Untested** | Implemented; reboot not tested |
| Wi-Fi Direct | **Disabled for 互传联盟 reception in build 14022** | The Mac stays on the current network and does not join a temporary phone network. |
| Google Quick Share | **Not implemented** | Different sharing system |
| Huawei Share | **Official support in 1.2.0** | Same-LAN transfers in both directions verified on Huawei Pura 70 running HarmonyOS 7, including empty files, Japanese filenames and 8 MiB files with content verification. See [testing](testing.en.md) for subsequent fixes and current limits. |
| HarmonyOS 4.2 and earlier | **Local simulation only** | The beta can announce Huawei Share while idle and handle an incoming connection before a discovery reply. A simulated LAN peer transferred 100 MiB both ways. The phone must support this discovery and authentication path. [Diagnostics](diagnostics.en.md#huawei-share-discovery-in-build-14022) |
| Other Huawei / HarmonyOS models | **Untested** | Official protocol support does not establish physical compatibility with every model or OS version |

**Xiaomi Share** uses the ordinary recipient picker. Choose the device marked **Wi-Fi · Unverified**. To receive, close the send picker and select **Everyone**. The LAN must allow multicast discovery and traffic between devices. The Mac needs an available private IPv4 subnet to receive. No QR code, Xiaomi sign-in or Location permission is required. Review each file offer. Accepting creates no trust record. See [usage](usage.en.md).

**Bluetooth discovery** can identify some Xiaomi, HONOR and vivo tablets from 互传联盟 advertisements. With only service `9955`, anDrop stops before sending a file. On HONOR and Xiaomi it also skips the `9954` read to avoid triggering Wi-Fi Direct standby. If service `9999` on the same connection passes the OShare checks, anDrop can try that LAN service. Bluetooth signals alone cannot establish Lyra support. See [discovery logs](diagnostics.en.md#bluetooth-sharing-vivo-and-honor).

The [official HONOR guide](https://www.honor.com/cn/support/content/zh-cn15883773/) documents cross-brand 互传联盟 sharing. It does not validate anDrop on those devices.

For a new compatibility report, include only device model, OS/share-service versions, direction, general network setup and outcome. Remove serial numbers, personal device names, account identifiers, IP addresses and filenames from logs or screenshots.

## Manufacturer and model metadata

A follow-up read-only investigation confirmed passive OPPO brand identification and distinguished a phone and tablet sharing the same account name. Exact model information was not obtained through the examined wireless sharing path. See [the device-identification report](device-identification.en.md); this is separate from cross-brand transfer compatibility.
