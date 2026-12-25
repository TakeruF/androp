# anDrop Privacy Policy

Last updated: December 25, 2026

anDrop is developed and provided by **TakeruF**. This policy covers the macOS app and its Finder Share extension, including the GitHub distribution and any Mac App Store distribution. Their update mechanisms differ as described below.

## Files and nearby devices

When the sender provides them, the confirmation window can show file names, sizes and a thumbnail of the first image. When you send images via OPPO Share or a compatible service, the selected device can request a thumbnail of the first image before accepting the transfer (up to 256 pixels on the longest side and 32 KiB). Previewing it does not require downloading the original.

anDrop uses Bluetooth to discover compatible nearby devices and your local network to send and receive files. File contents and transfer metadata, including file names and sizes, are exchanged with the other device involved in the transfer. File transfers do not pass through a developer-operated server, and anDrop does not automatically upload your files to TakeruF.

Xiaomi Share uses Bonjour (mDNS) on the local network. When available to Everyone, anDrop advertises the sharing name, a service identifier and a port. Trusted Devices Only blocks guest transfers. While receiving with an active registration, this Mac advertises its sharing name, a stable short device identifier, port and anDrop service on the LAN, including in Trusted Devices Only mode.

Your sharing name, which defaults to the Mac's Computer Name, is visible to nearby devices. Discovery and connection use device identifiers, device type/manufacturer information and local network addresses. The selected receiver or sender receives the information needed to complete the transfer. You can change the sharing name in Settings. Bluetooth and local-network permissions are controlled by macOS.

## Information stored on your Mac

anDrop stores settings, selected-folder access bookmarks, device aliases, hidden-device preferences, remembered devices and trust records locally. Trust records use protocol sender-ID or transfer-public-key digests. The app also stores local cryptographic identity material used for compatible transfers. These records are not an Apple, Android or manufacturer account pairing.

Local transfer history can contain device names, file names, local file paths, dates, transfer sizes and results, and Photos import progress and results. Received files remain in Downloads or the save folder you select. Temporary copies may be created inside the app's storage to stage shared files or convert Live Photos; converted files are saved or sent as part of the operation you request. The app does not scan your Photos library to build a profile of you.

Automatic import into Photos is optional and off by default. If enabled, anDrop requests add-only permission when you enable the option, then copies newly received pictures, videos and Live Photos into your system Photos library. It does not read existing library assets. After Photos confirms successful import, anDrop removes the corresponding received copies from the save folder, including generated Live Photo resources and retained motion-photo originals. PDFs, other non-media files, failed imports and unstarted media remain in the save folder. If an original has changed or cannot be removed, it is kept and the result notification offers Show in Finder. You can disable automatic import in anDrop Settings or revoke Photos permission in macOS. Photos manages its own copies and may sync them through iCloud Photos according to your Apple settings.

## Diagnostics and support

anDrop keeps a bounded recent diagnostic log and failure snapshots on your Mac to help investigate transfer problems. They can include transfer stages, error codes, file types and counts, device manufacturer/type, app and macOS versions, and the names and bundle identifiers of Mac apps running when a transfer starts or fails. Standard diagnostic reports exclude file contents, file names, device names, network addresses and cryptographic keys.

Developer Mode has a separate, opt-in discovery and transfer log. Recording stops after 10 minutes or when Settings closes. During normal recording, the latest 500 events stay in memory until you clear them, start another recording, disable Developer Mode or quit. You can opt in to seeing device names and Bluetooth UUIDs on this Mac before starting. Exported text uses session numbers and omits names, device identifiers and raw payloads. It can include device type, manufacturer, signal strength, protocol flags, byte counts, timing and errors. You choose where to save the file. Nothing is sent automatically.

**Enable All Diagnostics** starts a new recording and includes nearby device names and Bluetooth UUIDs in reports, including identifiers of devices outside the selected transfer. The screen shows the most recent 500 events. The attachment includes all recorded events up to preview time, transfer stages, Mac and radio status, and any saved context for the selected failure. Recording stops after 10 minutes, 10,000 events or when Settings closes. The last 20 failure logs and 10 generated reports can remain on this Mac after you clear the on-screen log. Turn off this option to return to standard reports. Review the attachment before sending.

**Enable All Diagnostics** turns on **Record raw control data** by default. You can turn it off. Switching replaces the current recording, so save any report you need first. Its ZIP contains JSON that may include nearby device names and identifiers, IP addresses, ports, file names and sizes, selected Bluetooth advertisement and control fields, stack frames and network interface details. File contents and recognized passwords, keys and authentication tokens are excluded. Review the preview before sending manually. Recording stops after ten minutes, at the event limit, at approximately 4 MiB of control records or when Settings closes. Starting a compatibility test may send discovery messages on the LAN. Verify the phone’s Wi-Fi address before allowing a response.

Diagnostics are not automatically sent. If you choose to report a problem, anDrop prepares an email draft with a report attached. You can review, edit or cancel it before sending. If you send it to **support@takeruf.com**, TakeruF receives your email address, message and attachments, including anything you add yourself. Do not include files or information you do not want to share. Your email provider also processes the message under its own terms.

Support information is used to respond to your request, investigate problems and improve anDrop. It is retained while needed for those purposes and deleted when no longer needed, except where retention is required by law or to resolve a dispute. You can request deletion by contacting the same address. TakeruF does not sell support information or use it for advertising.

## Internet connections and distribution channels

**Optional Xiaomi registration.** After you agree to register this Mac, anDrop contacts Xiaomi to request a QR code. If you approve on your phone, anDrop uses the Xiaomi session to request a PC certificate. Xiaomi receives a generated device identifier, the device type and a certificate request containing a public key. The private key stays on this Mac. The macOS login Keychain stores the Xiaomi account ID, certificates and private key. anDrop does not save the QR code, login cookies or session token. Unlinking removes the local record. Xiaomi may retain the PC registration even after cancellation or unlinking. The signed local engine rechecks the registration. During account verification the devices exchange account and device identifier digests, certificates and signatures. The Mac can automatically receive files from verified devices on the same account when automatic acceptance is enabled. From the Mac, anDrop first tries to verify the selected device on the same Xiaomi account. If setup fails before the invitation, anDrop switches to guest mode. The phone or tablet decides whether to ask for confirmation. A declined or already submitted invitation is never retried automatically. In guest mode the selected device can see file names and sizes before accepting, and anDrop cannot verify the recipient’s account.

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
