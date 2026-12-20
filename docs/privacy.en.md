# anDrop Privacy Policy

Last updated: December 19, 2026

anDrop is developed and provided by **TakeruF**. This policy covers the macOS app and its Finder Share extension, including the GitHub distribution and any Mac App Store distribution. Their update mechanisms differ as described below.

## Files and nearby devices

anDrop uses Bluetooth or local network discovery to find compatible nearby devices and your local network to send and receive files. File contents and transfer metadata, including file names and sizes, are exchanged with the other device involved in the transfer. File transfers do not pass through a developer-operated server, and anDrop does not automatically upload your files to TakeruF.

Your sharing name, which defaults to the Mac's Computer Name, is visible to nearby devices. Discovery and connection use device identifiers, device type/manufacturer information and local network addresses. The selected receiver or sender receives the information needed to complete the transfer. You can change the sharing name in Settings. Bluetooth and local-network permissions are controlled by macOS.

## Information stored on your Mac

anDrop stores settings, selected-folder access bookmarks, device aliases, hidden-device preferences, remembered devices and trust records locally. Trust records use protocol sender-ID or transfer-public-key digests. The app also stores local cryptographic identity material used for compatible transfers. These records are not an Apple, Android or manufacturer account pairing.

Local transfer history can contain device names, file names, local file paths, dates, transfer sizes and results, and Photos import progress and results. Received files remain in Downloads or the save folder you select. Temporary copies may be created inside the app's storage to stage shared files or convert Live Photos; converted files are saved or sent as part of the operation you request. The app does not scan your Photos library to build a profile of you.

Automatic import into Photos is optional and off by default. If enabled, anDrop requests add-only permission when you enable the option, then copies newly received pictures, videos and Live Photos into your system Photos library. It does not read existing library assets. After Photos confirms successful import, anDrop removes the corresponding received copies from the save folder, including generated Live Photo resources and retained motion-photo originals. PDFs, other non-media files, failed imports and unstarted media remain in the save folder. If an original has changed or cannot be removed, it is kept and the result notification offers Show in Finder. You can disable automatic import in anDrop Settings or revoke Photos permission in macOS. Photos manages its own copies and may sync them through iCloud Photos according to your Apple settings.

## Diagnostics and support

### Discovery and transfers in 1.4.0-beta (14022)

**Xiaomi Share** uses local mDNS service queries when you open the regular recipient picker. anDrop listens for Lyra announcements and responses for up to 20 seconds. It holds the advertised name, LAN address, port and network interface in memory and assigns a random handle to each candidate. Entries expire within 60 seconds of the latest refresh. Closing the picker clears the candidates. An active transfer keeps its selected connection details until it ends.

While receiving is enabled in **Everyone** mode, the send picker is closed and the Mac is idle, anDrop can advertise a receiver on a private IPv4 subnet using Bonjour. Devices on that network can see the sharing name, device type, a temporary random ID, local address and port, service capabilities, timestamp and Wi-Fi channel if available. Xiaomi Share uses the existing network without a QR code, Xiaomi sign-in or Location permission. The 互传联盟 receiver no longer joins temporary phone networks in this build.

Selecting a recipient or receiving a connection request can start an encrypted session. The offer includes file names, sizes and types. The Mac asks for approval before receiving files. The connection cannot verify device ownership. Accepting creates no trust record. Xiaomi Share diagnostics may include times, transfer stages, results and file type categories. They omit device names, file names, addresses, port values, discovery IDs, raw messages, session keys and file contents. The local history described above is separate.

**Other discovery methods** include Bluetooth service checks when you select a 互传联盟 recipient. A device offering only service `9955` receives no file. A compatible OShare service on the same connection can carry a transfer. In **Everyone** mode, anDrop can also listen for HONOR Share broadcasts, recording only times and categories without replying to those broadcasts.

**vivo and HONOR discovery** runs on one directly connected private network only while receiving is enabled for **Everyone** and the send picker is open. Nearby devices on that network can see the Mac’s local address, temporary discovery IDs and service details. These searches carry no account or file information. Closing the picker stops them. Replies cannot verify a device or authorize a transfer.

- **vivo** — About half a second after the PC query, the Mac sends one discovery notice using the same temporary ID and the fixed name **anDrop**.
- **HONOR** — The Mac broadcasts a UDP query with the fixed name **anDrop** up to three times at five-second intervals. If visibility is restricted or the phone is searching for a recipient on Wi-Fi, the Mac can broadcast up to two more times, for up to 25 seconds total. The query uses WLAN type 0 on a 5 or 6 GHz connection and 1 otherwise. The Mac checks the Wi-Fi band without reading the network name (SSID). Only a phone reply on the same local network with a matching token, WLAN type 0 or 1 and no restriction flag qualifies for a direct UDP check. Hotspot types 2 and 3 are excluded. The Mac checks each eligible address once, up to four per search. Addresses and tokens stay in memory only. Logs omit their values.

While idle and receiving from **Everyone**, anDrop can listen for vivo PC sharing requests. The menu shows the phone’s private IPv4 address for 15 seconds after its latest request. **Allow Once** sends the Mac’s sharing name and a temporary ID to that address. If the selected phone connects within 30 seconds, the Mac checks its request before fetching the offer.

The Mac contacts just one file service port. It uses 8080 by default or 8081–8084 only when the phone explicitly specifies that port in a valid request. It never tries other ports. Each download needs separate approval. The initial WSS connection and the HTTPS download must use the same phone address, port and TLS certificate. This check cannot establish identity or grant trust. Logs can indicate use of an alternate port but omit the actual port, addresses, request IDs and certificates.

For Huawei Nearby, the beta may publish the Mac’s sharing name and listening port while idle and visible to **Everyone**. If a connection arrives first, the Mac may ask that same LAN address for a discovery response. The normal authentication and approval checks still apply.

### Earlier development builds

The optional transfer tests in development builds display nearby names only during selection. The built-in sharing test checks the status of the phone you choose. Beta builds starting with 14004 can offer built-in samples, including PDFs and images. A compatible phone can request a preview of the color bars before you accept. This test never reads your personal files. A phone that accepts may keep the samples.

The separate Transfer Lab test listens on a private network for up to three minutes and asks for confirmation before exchanging a fixed 13-byte file. The Mac removes its temporary test copies. Transfer Lab keeps one test copy in its Android app storage. Trial logs use fixed stage codes and times. The result you can copy includes the sample category if selected. It omits addresses, pairing numbers and device names. Tests do not add trusted devices.

When you select **Check LAN discovery**, anDrop listens for local IPv4 discovery messages for 20 seconds. For Xiaomi Lyra it also listens for link-local IPv6 messages during the same check. It records only timestamps and fixed categories for Xiaomi Lyra, vivo and HONOR, including listener availability. It does not retain packet contents, nearby addresses or device names. This check does not contact the detected devices.

### Local logs and exports

While the recipient chooser is open, local diagnostics can record the time and category of Bluetooth scan results, including a Xiaomi Share signal. Brand hints for signals without a transfer route are held in memory during discovery and cleared when the chooser closes. These events exclude nearby names, addresses, identifiers and raw advertisements.

anDrop keeps recent events and snapshots of both successful and failed transfers on your Mac. They can include file type categories and count, a size range, progress, timing, HTTP status, errors, device manufacturer and type, Mac product code, macOS and app versions, and the names and bundle identifiers of Mac apps running at the start of a transfer or when it fails. Structured logs exclude file contents and names, device display names, addresses, credentials and raw packets.

Since 1.4.0-beta (14013), the Mac continues observing Huawei Share discovery signals while ready and idle. The beta records Bluetooth and Wi-Fi status, whether another receiver is running, and the order and lengths of selected discovery fields. It keeps only approved field labels or numeric tags, with no field values. A general report can compare recent successful and failed transfers. A single transfer report can include nearby discovery activity that may have come from other devices. This beta does not collect a running-app inventory for new transfer snapshots. The feedback attachment also omits any such list from older snapshots.

In 1.4.0-beta (14006), a compatible download request can also supply a self-reported Android major version and a recognized model code. The raw request header and unknown model names are discarded. You can optionally enter a phone model and OS version for one export or clipboard copy. This information is marked as user-entered. Please leave out personal names, IDs, serial numbers and account information.

The beta keeps up to 300 recent events, 20 success and 20 failure snapshots, 20 results for each of Connection tests and Transfer tests, and 10 exports. Test results can include the selected brand, sample type, Bluetooth callback counts, service availability, status field names and protocol milestones. They omit pairing codes and connection details such as IP addresses.

Diagnostics are not automatically sent. If you choose to report a problem, anDrop prepares an email draft with a report attached. You can review, edit or cancel it before sending. If you send it to **support@takeruf.com**, TakeruF receives your email address, message and attachments, including anything you add yourself. Do not include files or information you do not want to share. Your email provider also processes the message under its own terms.

Support information is used to respond to your request, investigate problems and improve anDrop. It is retained while needed for those purposes and deleted when no longer needed, except where retention is required by law or to resolve a dispute. You can request deletion by contacting the same address. TakeruF does not sell support information or use it for advertising.

## Internet connections and distribution channels

- **GitHub version:** Sparkle checks the update feed and downloads signed updates from GitHub. Automatic checks and installation are enabled by default and can be disabled in Settings → Updates. Update requests expose ordinary connection information, such as your public IP address and HTTP client/version information, to GitHub and its delivery providers. File contents, transfer history and diagnostic reports are not attached to update requests; Sparkle system profiling is disabled.
- **Mac App Store version:** Sparkle and its GitHub update checks are excluded. Updates are handled by Apple through the Mac App Store under Apple's privacy practices. This statement describes that distribution configuration and does not announce App Store availability.
- **Links you open:** Opening this policy, the repository or another external link makes your browser connect to that website, which may receive ordinary connection information. The takeruf.com policy page is separate from the app's local file-transfer function.

anDrop contains no advertising or analytics SDK and does not send automatic usage analytics to TakeruF. It does not require an anDrop account. GitHub, Apple, website hosting and email providers process information for their respective services under their own policies. See [GitHub's privacy statement](https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement) and [Apple's privacy policy](https://www.apple.com/legal/privacy/).

## Retention, deletion and your choices

You can clear transfer history in Settings, remove trust or remembered-device records, and change aliases or hidden-device preferences. Clearing history does not delete received files, trust settings, diagnostic files or reports you have copied elsewhere. Recent diagnostics rotate within fixed limits rather than being kept indefinitely by the app.

Settings and trust records remain until you change or remove them, or remove the app's stored data. Uninstalling the app does not necessarily remove its macOS container, preferences, older Application Support data or files saved outside the container. To remove remaining local data, first quit anDrop, then remove its app container/preferences and any legacy `Library/Application Support/anDrop` data from your user Library. Keep received files or exported reports you still need; delete unwanted copies from their save locations. Doing so can reset permissions, device trust and the app's local identity. macOS backups and copies on other devices are managed separately by you.

You can revoke file/folder, Bluetooth, local-network and notification permissions in macOS. Revoking a permission may prevent the related function from working. Quitting anDrop stops its discovery and transfer service. Trusted-device automatic acceptance can be disabled, and untrusted incoming transfers require approval in Everyone mode.

App Sandbox and scoped file permissions limit access to the app's storage, Downloads and files/folders you authorize. Network and device protections have limits; no software can guarantee absolute security, and a remembered device is not proof of a person's identity.

## Policy changes and contact

The current public policy is available at [takeruf.com/en/projects/androp/privacy](https://takeruf.com/en/projects/androp/privacy). Material changes to data handling will be reflected in this policy with an updated date.

For privacy questions or requests concerning information you sent to TakeruF, contact **[support@takeruf.com](mailto:support@takeruf.com)**. Describe the request without sending passwords, private keys or unnecessary personal information.
