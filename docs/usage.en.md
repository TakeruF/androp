# Usage and troubleshooting

[简体中文](usage.md) · English

## Xiaomi Share

Connect both devices to the same IPv4 Wi-Fi network. For guest sharing, choose Everyone on the receiver. On the phone, open Share → Xiaomi Share and select the Mac. To send from the Mac, leave the phone’s send screen, keep Xiaomi Share on and choose Send Files in anDrop. Approve each batch once. If the sender reports a failure during final confirmation, check what was saved before retrying. Restore your usual visibility afterwards.

**Testing same-account transfers in build 14141.** In Settings → Transfers → Xiaomi Account, choose Link Account. On your phone, go to Settings → Xiaomi Account → Scan. Scan the QR code and confirm sign-in. After registration, anDrop checks the peer during each incoming account session. Verified phones and tablets follow the trusted-device auto-accept switch. Signing in alone does not guarantee compatibility. From the Mac, anDrop first tries to verify the selected device on the same Xiaomi account. If setup fails before the invitation, anDrop switches to guest mode. The phone or tablet decides whether to ask for confirmation. A declined or already submitted invitation is never retried automatically.

Registration now uses the Mac device type. If you linked this Mac before, unlink it and scan a new QR code once. According to the code of Xiaomi Share 5.5.2, a phone lists Macs on the same account only on HyperOS 2 or later. This has not been verified on a real phone.

## Send and receive

Enable Bluetooth and Wi-Fi on both devices and join the same local network. Receiving is enabled whenever anDrop is running. Quit anDrop to stop receiving.

To send from the Mac, select files in Finder → Share → anDrop, choose the receiving device and approve there. You can also choose **Send Files** in the menu bar.

If anDrop is missing from Finder’s Share menu, open anDrop, click the paper plane in the menu bar and choose **Add anDrop to Finder’s Share Menu**. Turn on anDrop in the Sharing pane that opens. You can also right-click a file in Finder and choose **Share → Edit Extensions…**. Check the status in **anDrop Settings → General → Finder Share Menu**. Turning off the extension later leaves the menu bar’s **Send Files** action available.

To receive, select files in the device's built-in compatible 互传 feature, choose the Mac and approve the request in anDrop's notification or menu bar. The default destination is Downloads itself. Files are not opened automatically.

Enable Settings → Transfers → **Automatically import pictures and videos to Photos** to add newly received pictures, videos and Live Photos to Photos. This defaults to off and requests Photos add-only permission when you enable it; the switch stays off if permission is denied. Successfully imported media is kept only in Photos, and its received copy is removed from the save folder. PDFs, ordinary archives, failed imports and unstarted media remain in the save folder. Import runs in the background without opening Photos. Permission or format failures leave the received files intact and show a notification; other eligible media continue importing.

Capture dates embedded in image EXIF or video metadata are passed to Photos, including their recorded time-zone offset. Embedded location is also passed to Photos, including location in Android MP4 user data. These corrections apply to new imports; existing Photos assets are not changed. Successful media-only import notifications offer **Open Photos**, opening **Recently Saved** on macOS 26 or later and falling back to opening Photos normally if the navigation request fails. Mixed batches, or batches with imported media and files left to import, offer both **Open Photos** and **Show in Finder**. Ordinary file-transfer notifications still offer **Show in Finder**.

Settings → General → **Show progress notifications** is on by default. Turn it off to hide transfer and Photos-import progress notifications, including those already displayed; transfer requests, completion and failure notifications remain enabled. Progress remains available inside anDrop. The setting is saved across restarts, and turning it back on resumes notifications for active transfers.

Transfer notifications display percentages directly. Progress updates silently reuse the same notification while keeping it eligible for desktop display. To keep progress on screen, open macOS System Settings → Notifications → anDrop and choose the **Persistent** alert style (called **Alerts** on some macOS versions). Temporary banners disappear after a while even if a transfer is still running. Dismissing a progress notification stops further progress alerts for that transfer. Settings shows Photos import progress only while queued or importing. Completed and stopped imports disappear from Settings; results remain available in Recent Transfers. Turn automatic import off, or choose Stop Import, to finish the current item and leave the rest in the save folder.

Show in Finder brings an existing window for the save folder on the current desktop to the front and selects the received files, preserving its size and position. If that folder is not open on the current desktop, it creates a new window on the clicked display. On first use, allow anDrop to control Finder when macOS asks. If permission was denied, enable Finder under System Settings → Privacy & Security → Automation → anDrop, then try again.

Folders should be compressed first. Send files with identical base names in separate transfers. Outgoing transfers to different devices can run concurrently. Receiving remains exclusive. Notification banners follow macOS notification and Focus settings; progress and approval remain available in the menu bar.

Sent, received and failed transfer notifications are removed from Notification Center three minutes after delivery while anDrop is running. Overdue notifications are also cleared at launch and after waking from sleep. Transfer history remains in the app; approval requests and active-transfer notifications keep their actions.

## Recognizing recipients

The recipient grid uses an official brand logo in a circle with a phone/tablet badge and the sharing name below it. A sharing name can be the account holder's name and can be identical on several devices. The badge uses explicitly recognized advertisement metadata; unknown manufacturers or types remain generic. A tooltip and accessibility label also include the device category. This is not exact model identification.

Use the device icon context menu → **Rename Device** to give a device a local name such as “Work phone” or “Travel tablet”. Names may contain up to **40 characters**, including Chinese characters; the edit dialog states the limit. Leave the field empty to return to the advertised sharing name. The name stays on this Mac and does not rename the Android device or its account.

If the sharing name and device category are both identical, a short device code appears. Make only one device discoverable initially if you need to identify which physical device to name. Devices are never merged merely because their account names match.

For the examined version-11 advertisement, the app uses its advertised device ID and refreshes the current Bluetooth connection endpoint. This prevents temporary duplicate rows when a Bluetooth address changes. Other formats fall back to the Mac's Bluetooth identifier. If the underlying device ID changes, the alias may need to be entered again; the app does not guess a match from an account name. Advertised IDs are not authentication and never grant automatic acceptance. Outgoing transfer history uses the selected name and device category; incoming requests retain the sender's own sharing name.

## Device name limit

The default name follows macOS Computer Name. Nearby names have a **15 UTF-8 byte** limit: up to 15 ASCII characters, typically 5 Chinese characters, or fewer emoji. Shortening preserves complete characters. Click the pencil beside the nearby name in Settings → Devices to set a custom sharing name of up to 15 UTF-8 bytes. Leave it blank to restore the system name; this does not rename your Mac. Transfer confirmations use the full sharing name. The settings UI also explains this limit.

## Device not found

Unlock the receiving device, enable its sharing feature and check discoverability. Some phones limit visibility to contacts/own devices or turn off everyone-visible mode automatically. The tested OPPO offers **Everyone (10 minutes)**. Expiry can explain the phone disappearing from the Mac's recipient list; re-enable visibility when needed.

This is different from the phone being unable to find the Mac because another Mac app interferes with anDrop's Bluetooth advertising. Also check the same Wi-Fi, Bluetooth, Local Network permission, and whether the network isolates clients.

## Discovery works but sending fails on public Wi-Fi

Bluetooth discovery does not establish that the file-transfer network is reachable. When sending from a Mac to OPPO, diagnostic events `lan_request` followed by `lan_rejected` mean the peer rejected the LAN connection offer before file transfer. This differs from the recipient declining the files and does not by itself prove router isolation.

Public Wi-Fi in cafés and hotels may block communication between devices, even when they can all access the internet on the same SSID. Connect the Mac and recipient to the same personal hotspot or private network that permits communication between devices, keep Bluetooth and sharing enabled, and resend the same file. If it still fails, check macOS Local Network permission, VPN routing, and other interconnect sessions.

Mac-to-OPPO sending currently uses LAN, with no automatic Wi-Fi Direct or cloud-relay fallback. The app cannot disable router isolation. A `lan_rejected` event alone does not call for modifying PDFs or granting file access again.

## 鸿蒙星河互联

**We recommend quitting 鸿蒙星河互联 before sharing with anDrop.** anDrop can replace 鸿蒙星河互联's Huawei Share file-sharing function and send and receive files independently. Finish any transfers in 鸿蒙星河互联 before quitting it, then retry in anDrop.

Coexistence remains experimental. macOS may merge Bluetooth advertising data from multiple apps, causing anDrop's name to disappear. Transfers have succeeded, but conflicts can recur after app updates or restarts. When a send or receive fails and 鸿蒙星河互联 is still running, anDrop shows a popup recommending that you quit 鸿蒙星河互联 and try again. It does not quit 鸿蒙星河互联 automatically, and the recommendation does not establish that 鸿蒙星河互联 caused that failure.

While 鸿蒙星河互联 runs, anDrop shortens its discovery name to **A** and keeps a Dock icon. Once 鸿蒙星河互联 quits, anDrop returns to menu-bar-only operation and its normal nearby name.

If you need to keep both apps running, **Settings → Devices → Repair Discovery with Petal** restarts 鸿蒙星河互联 and re-registers anDrop's advertisement. Finish active 鸿蒙星河互联 transfers first because restarting can interrupt them. anDrop never restarts 鸿蒙星河互联 automatically. Repair does not guarantee recovery; quitting 鸿蒙星河互联 is the recommended approach.

## Privacy on your local network

Nearby devices can see the advertised device name while sharing is enabled. The full Computer Name is used in transfer negotiation. Local transfer history includes peer names and file paths; use Settings → Transfers → Clear Transfer History to remove it. The app does not use a cloud service or analytics endpoint.

## When a recipient disappears

The chooser shows devices with a receiving advertisement heard within the last 10 seconds. It refreshes once per second, so a device normally disappears about 10–11 seconds after its last advertisement. Closing the chooser, switching anDrop off, or a scanner error clears its discovery cache. Reopening starts a fresh search. The screen also clears results if it receives no discovery updates for six seconds (checked every two seconds), or if the sharing service restarts.

A send request rechecks freshness before preparing files; an expired route is not reused. Expiry does not cancel a transfer already started. A device can still go offline between selection and connection, which produces a normal connection error.

anDrop cannot read another device's “everyone for 10 minutes” countdown. It observes Bluetooth advertisements rather than assuming that a device stays visible for a fixed ten-minute period. The exact OS visibility-switch time is not available to the Mac, so removal is not instantaneous.

## Sending progress

Click a recipient to start sending immediately. The share window stays open and keeps other nearby devices clickable. Click another recipient to send the same files there too, even while the first transfer is running. Each recipient has its own progress and result; clicking a started recipient again does not duplicate the send. A blue ring grows clockwise around that recipient's icon, and the percentage appears below its name. The percentage uses bytes written to the outgoing ZIP response, including ZIP overhead, so empty files and batches also have a defined total. It is transport progress, not a measurement of the recipient's disk writes.

Preparing, Waiting and Connecting use an indeterminate ring without a fabricated percentage. After all response bytes have been sent, the ring is full and the status is Finishing until the peer confirms completion. Only then does it say Sent. Failure and cancellation are separate terminal states.

Cancel dismisses the picker before a send starts. During sending, each active recipient has its own Cancel action; **Cancel All** stops all active sends and pending retries. A failed or declined recipient can be retried without resending to successful recipients or interrupting another send. Clicking another window keeps sending in the background; use Show Progress in the menu bar to return. The chosen recipient remains in this transfer view even if it stops advertising. It is a snapshot of the active transfer, not a discoverable recipient available for a new send. Normal discovery still expires independently.

## Share popup behavior

The recipient popup has no title bar or traffic-light window buttons. Its footer has Cancel before sending, Cancel All during sending, and Done after all recipients have a terminal result. Clicking a device starts sending without a separate Send button. Escape performs the same action. While a transfer is active, clicking another window moves the popup into the background and the transfer continues. After all recipients succeed, clicking outside the popup or switching focus to another window dismisses it. Failed and cancelled transfers retain their result until dismissed.

## Receive connection errors

A compatible sender may label the recipient as having rejected a transfer when anDrop aborts after a connection failure. That message alone does not mean the Mac user pressed Decline. anDrop now briefly retries transient failures while opening the initial connection. It does not retry certificate/protocol failures or resume partial files automatically.

If receiving still fails, keep the sender's sharing screen open and verify both devices use the same Wi-Fi, then send again. Notifications show an actionable explanation; local diagnostics identify the failing stage without putting IP addresses or internal Python objects into the notification.

The name is centered below the avatar and wraps to at most two lines. The popup grows to a bounded height, then scrolls only the recipient list with fixed header/actions. The compact rename sheet has no app-icon header. Earlier pencil controls described in [validation](testing.en.md) were replaced by the icon context menu. Hide from Candidates filters only outgoing candidates; Settings → Devices → Hidden Devices → Manage restores them, including offline records.

## Receive scope and trusted devices

Choose **Trusted Devices Only** or **Everyone** in the menu bar or Settings → Transfers. **Automatically accept from trusted devices** defaults to on in both modes. Turn it off in Settings to approve every transfer from trusted devices. Untrusted devices always need approval in Everyone mode.

**Visibility is different from AirDrop Contacts Only.** Other devices can still see this Mac in their sharing picker. **Trusted Devices Only rejects transfer requests from devices that are not in the trusted list; it does not hide anDrop from them.** AirDrop Contacts Only performs contact matching before responding during discovery ([Apple Platform Security](https://support.apple.com/guide/security/airdrop-security-sec2261183f4/web)); anDrop’s current alliance discovery uses a public Bluetooth advertisement. See [discovery limits and receive filtering](trusted-discovery.en.md).

Open **Settings → Devices → Trusted Devices → Manage** to add devices from previous transfers even when they are offline. New devices need one transfer in Everyone mode first. Device rows use manufacturer artwork with a phone/tablet badge. Verify the requesting device yourself. Different local identifier suffixes distinguish devices with identical names. Remove trust or forget a remembered device at any time.

Alliance devices use a hash of the self-reported protocol sender ID. Huawei devices use a SHA-256 fingerprint of the transfer public key, checked after the peer proves possession of its private key. Neither uses account names, device names or IP addresses for authorization. To enroll Huawei after updating, receive a file in Everyone mode and add its new record; older Huawei history has no key and cannot be migrated. Receive and enroll again if the key or identifier changes. Nearby advertisements remain visible. Trusted-only mode rejects unlisted requests before showing approval or downloading files. Enrolled devices are accepted automatically when the setting is on; otherwise each transfer requires approval. Removing trust does not interrupt an already-started transfer.

Version 1.3.2 removes the former Huawei product limits (16 files; sending: 4 GiB per file / 16 GiB total; receiving: 16 MiB total), uses disk-backed receipt and opens one source file at a time during send preparation. DFile wire-format limits, available disk space and peer-device limits still apply. Large-batch Huawei-device stability remains unverified. See [validation notes](huawei-unlimited-test.md).

Control Center integration is no longer included. Use the menu bar or Settings for receiving options. The former panel is preserved as an [independent UI prototype](../Prototypes/ReceivePanel/README.en.md), outside the installed app. If an old control remains after upgrading, remove that anDrop item in Edit Controls.

Version 1.3.2 (13200) includes incremental receipt and one-source-at-a-time preparation. See [receipt and disk I/O](android-streaming.en.md).
