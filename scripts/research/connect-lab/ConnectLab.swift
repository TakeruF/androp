// SPDX-License-Identifier: GPL-3.0-only
import SwiftUI

private func text(_ ja: String, _ zh: String, _ en: String) -> String {
    #if VENDOR_BETA
    L(en, zh)
    #else
    Locale.preferredLanguages.first?.hasPrefix("zh") == true ? zh : ja
    #endif
}

extension HonorLink.Status {
    var explanation: String {
        switch self {
        case .idle: text("広告を開始する前です。", "尚未开始广播。", "Ready to advertise.")
        case .preparing: text("Bluetooth を準備中…", "正在准备蓝牙…", "Preparing Bluetooth…")
        case .registering: text("受信サービスを登録中…", "正在注册接收服务…", "Registering the receiving service…")
        case .advertising: text("Lab を公開中。新しく現れた Lab を一度タップしてください。", "正在广播。请点一次刚出现的 Lab。", "Advertising. Tap the new Lab entry once.")
        case .subscribed: text("通知登録を確認。最初の書き込みを待っています。", "已订阅通知，正在等待首次写入。", "Subscribed. Waiting for the first write.")
        case .fragment: text("最初の書き込みを受信中…", "正在接收首次写入…", "Receiving the first write…")
        case .permission: text("Bluetooth の使用が許可されていません。", "未获蓝牙使用权限。", "Bluetooth permission denied.")
        case .bluetooth: text("Bluetooth を利用できません。", "蓝牙不可用。", "Bluetooth is unavailable.")
        case .registrationFailed: text("Mac で受信サービスを登録できません。", "Mac 注册接收服务失败。", "Could not register the receiving service.")
        case .advertisingFailed: text("Mac で広告を開始できません。", "Mac 无法开始广播。", "Could not start advertising.")
        case .timeout: text("準備が時間切れになりました。Bluetooth を確認してください。", "准备超时，请检查蓝牙。", "Setup timed out. Check Bluetooth.")
        case .conflict: text("接続元が一致しないため停止しました。", "连接来源不一致，已停止。", "The peer changed. Test stopped.")
        case .malformed, .invalid: text("書き込みの形式または CRC が一致しません。", "写入格式或 CRC 不匹配。", "Unexpected message format or CRC.")
        case .noSubscription: text("通知登録なし。スマホ側に Lab が現れたか確認してください。", "没有收到订阅。请确认手机是否显示 Lab。", "No subscription. Check whether Lab appeared on the phone.")
        case .noWrite: text("通知登録後の書き込みがありませんでした。", "已订阅，未收到后续写入。", "Subscribed, but no write followed.")
        case .interrupted: text("最初の書き込みが途中で終了しました。", "首次写入中断。", "The first write was interrupted.")
        case .opening: text("接続開始の形式と CRC が一致。認証前に終了しました。", "连接请求格式和 CRC 匹配，已在认证前结束。", "Opening message and CRC matched. Stopped before authentication.")
        case .extendedOpening: text("機能情報付きの接続開始を確認。認証前に終了しました。", "已收到带能力信息的连接请求，已在认证前结束。", "Received a connection request with capabilities. Stopped before authentication.")
        case .control, .other: text("CRC は一致。接続開始の形式は確認できません。", "CRC 匹配，未确认连接请求格式。", "CRC matched. Could not confirm an opening message.")
        case .unsupported: text("暗号化された書き込みのため停止しました。", "收到加密写入，已停止。", "Received an encrypted write. Test stopped.")
        case .cancelled: text("中止しました。", "已停止。", "Stopped.")
        }
    }
}

extension Signal {
    var explanation: String {
        switch self {
        case .idle: text("開始前", "尚未开始", "Ready")
        case .waiting: text("受信を待っています…", "正在等待数据…", "Listening…")
        case .stopped: text("中止しました。", "已停止。", "Stopped.")
        case .failed: text("診断処理を完了できませんでした。", "未能完成诊断。", "The test could not finish.")
        case .timeout: text("診断処理が応答しません。", "诊断进程超时。", "The diagnostic process timed out.")
        case .unavailable: text("LAN を利用できません。Wi-Fi、権限と他の共有アプリを確認してください。", "局域网不可用，请检查 Wi-Fi、权限和其他共享应用。", "LAN unavailable. Check Wi-Fi, permissions and other sharing apps.")
        case .invalid: text("同じ Wi-Fi 上のスマホの IPv4 を確認してください。", "请检查同一 Wi-Fi 下手机的 IPv4 地址。", "Check the phone’s IPv4 address on this Wi-Fi network.")
        case .denied: text("ローカルネットワークへのアクセスが拒否されました。", "局域网访问被拒绝。", "Local network access denied.")
        case .port_busy: text("探索用のポートが使用中です。", "发现服务所需的端口已被占用。", "The discovery port is in use.")
        case .partial_denied: text("一部のネットワークでアクセスが拒否されました。", "部分网络的访问请求被拒绝。", "Access was denied on some network interfaces.")
        case .partial_busy: text("一部のネットワークで探索用のポートが使用中です。", "部分网络的发现端口已被占用。", "The discovery port is in use on some network interfaces.")
        case .partial: text("一部のネットワークでしか探索できませんでした。", "仅能在部分网络上进行检测。", "Only some network interfaces could be checked.")
        case .silent: text("対象の探索信号を観測できませんでした。", "未观察到相应的发现信号。", "No matching discovery signals.")
        case .no_query: text("指定したスマホからの PC 探索要求がありませんでした。", "未收到指定手机的电脑互传查询。", "No PC sharing query from the specified phone.")
        case .replied: text("指定したスマホに一度応答しました。Lab の表示を確認してください。", "已向指定手机回复一次，请确认是否出现 Lab。", "Replied once. Check whether Lab appeared on the phone.")
        case .no_tcp: text("探索に返信しましたが、30秒以内に接続がありませんでした。", "已回复查询，30 秒内未收到连接。", "Replied to discovery. No connection within 30 seconds.")
        case .link_changed: text("ネットワークが変わったため中止しました。", "网络已变更，测试已停止。", "Network changed. Test stopped.")
        case .frame_incomplete: text("TCP 接続後、最初のデータを最後まで受信できませんでした。", "TCP 已连接，首条消息未接收完整。", "TCP connected. The first message was incomplete.")
        case .frame_invalid: text("TCP 接続後、最初のデータの形式が一致しませんでした。", "TCP 已连接，首条消息格式不符。", "TCP connected. The first message had an unexpected format.")
        case .sender_mismatch: text("探索と接続で送信元の ID が異なるため中止しました。", "查询与连接的发送方标识不一致，已停止。", "The sender ID changed between discovery and connection. Test stopped.")
        case .other_frame: text("TCP 接続後、共有開始以外のメッセージを受信しました。", "TCP 已连接，首条消息不是互传请求。", "TCP connected. The first message was not a sharing request.")
        case .request_port: text("共有の接続要求を確認。指定されたポートには接続していません。", "已收到互传连接请求，未连接指定端口。", "Sharing request received. The suggested port was not contacted.")
        case .request_no_port: text("共有の接続要求を確認。ポート指定はありませんでした。", "已收到互传连接请求，未指定端口。", "Sharing request received without a port hint.")
        case .query: text("探索要求を受信。共有サービスは未確認です。", "收到查询，尚未确认共享服务。", "Query received. Sharing service unconfirmed.")
        case .advertisement, .txt: text("広告を受信。共有サービスは未確認です。", "收到广播，尚未确认共享服务。", "Advertisement received. Sharing service unconfirmed.")
        case .connect_info: text("Lyra 接続情報を検出しました。", "检测到 Lyra 连接信息。", "Lyra connection information detected.")
        case .share_bitmap: text("Lyra の共有フラグを検出しました。", "检测到 Lyra 共享标记。", "Lyra sharing flag detected.")
        case .share_service: text("Lyra の共有サービス情報を検出しました。", "检测到 Lyra 共享服务数据。", "Lyra sharing service detected.")
        case .mobile_pcsuite, .pad_pcsuite: text("PC 連携の広告を検出。通常共有の併記はありません。", "检测到办公套件广播，未同时声明电脑互传。", "Detected PC Suite without PC sharing.")
        case .mobile_pc_share, .pad_pc_share: text("PC 連携と通常共有の両方を検出しました。", "检测到办公套件和电脑互传两种服务。", "Detected both PC Suite and PC sharing.")
        case .pc_share: text("PC 共有の広告を検出しました。", "检测到电脑互传广播。", "PC sharing advertisement detected.")
        case .pc_share_query: text("PC 共有の探索要求を受信しました。", "收到电脑互传查询。", "PC sharing query detected.")
        }
    }
}

extension Nearby.State {
    var explanation: String {
        switch self {
        case .idle: text("開始前", "尚未开始", "Ready")
        case .preparing, .scanning: text("探索中…", "正在查找…", "Scanning…")
        case .off: text("Mac の Bluetooth がオフです。", "Mac 的蓝牙已关闭。", "Bluetooth is off on the Mac.")
        case .stopped: text("探索を中止しました。", "已停止查找。", "Scan stopped.")
        case .denied: text("Bluetooth の使用許可がありません。", "未获蓝牙使用权限。", "Bluetooth permission denied.")
        case .unavailable: text("Bluetooth を利用できません。", "蓝牙不可用。", "Bluetooth unavailable.")
        case .silent: text("FC66 を検出できませんでした。", "未检测到 FC66。", "No FC66 detected.")
        case .fc66: text("FC66 を検出しました。", "检测到 FC66。", "FC66 detected.")
        case .data: text("FC66 のサービスデータを受信しました。", "收到 FC66 服务数据。", "Received FC66 service data.")
        }
    }
}

struct ConnectView: View {
    #if VENDOR_BETA
    @ObservedObject var model: AppModel
    @Environment(\.dismiss) private var dismiss
    @State private var blocked: String?
    @State private var reportedPhone = ReportedPhone()
    private var session: Session { model.vendorSession }
    #else
    @State private var session = Session()
    #endif
    @State private var reply = false
    @State private var checkOpening = false
    @State private var phone = ""
    @State private var copied = false

    private var guide: String {
        switch session.vendor {
        case .xiaomi: text("同じ Wi-Fi で「小米互传」を開きます。20秒間 LAN と Bluetooth を調べます。両方検出しても同一端末とは判定しません。", "请在同一 Wi-Fi 下打开「小米互传」。检测局域网和蓝牙约 20 秒。两种信号可能来自不同设备。", "Open Mi Share on the same Wi-Fi. The 20-second test checks LAN and Bluetooth separately. Signals may come from different phones.")
        case .vivo where reply && checkOpening:
            text("開始後45秒以内に「vivo 互传」を開き、新たに現れた Lab を一度だけタップします。返信後30秒間、最初の接続要求を待ちます。ペアリングや承認を求められたら中止してください。", "开始后 45 秒内打开「vivo 互传」，只点一次新出现的 Lab。回复后等待首次连接请求 30 秒。若提示配对或确认，请取消。", "Open vivo Share within 45 seconds of starting. Tap the new Lab entry once. After replying, the Mac waits 30 seconds for the first request. Cancel any pairing or confirmation prompt.")
        case .vivo where reply:
            text("開始後45秒以内に「vivo 互传」を開き、Lab の表示だけ確認します。タップは不要です。", "开始后 45 秒内打开「vivo 互传」，只查看是否出现 Lab，无需点击。", "Open vivo Share within 45 seconds of starting. Check whether Lab appears without tapping it.")
        case .vivo: text("同じ Wi-Fi で「vivo 互传」を開きます。通常は20秒間、探索信号の受信だけを行います。", "请在同一 Wi-Fi 下打开「vivo 互传」。默认只接收发现信号，持续约 20 秒。", "Open vivo Share on the same Wi-Fi. By default the test only listens for discovery signals for 20 seconds.")
        case .honor: text("「荣耀分享」を開き、既に Lab があれば開始しないでください。開始後30秒間だけ Lab を公開します。確認画面が出たら中止してください。", "请打开「荣耀分享」。如已有 Lab 请勿开始。启动后仅广播 Lab 30 秒。如出现配对或确认提示，请停止。", "Open HONOR Share. If Lab is already listed, do not start. The test advertises Lab for 30 seconds. Stop if prompted to pair or confirm.")
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 15) {
            HStack {
                Image(systemName: "antenna.radiowaves.left.and.right")
                    .font(.title2).foregroundStyle(.teal)
                #if VENDOR_BETA
                Text(L("Connection tests", "连接测试")).font(.title2.bold())
                Text(applicationVersion).foregroundStyle(.secondary)
                #else
                Text("anDrop Connect Lab").font(.title2.bold())
                Text("0.5 β").foregroundStyle(.secondary)
                #endif
                Spacer()
                if session.running { ProgressView().controlSize(.small) }
            }
            Picker(text("メーカー", "品牌", "Brand"), selection: Binding(get: { session.vendor }, set: {
                session.select($0)
                #if VENDOR_BETA
                blocked = nil
                reportedPhone = ReportedPhone()
                #endif
                phone = ""
                reply = false
                checkOpening = false
                copied = false
            })) {
                ForEach(Vendor.allCases, id: \.self) { vendor in Text(verbatim: vendor.rawValue).tag(vendor) }
            }.labelsHidden().pickerStyle(.segmented).disabled(session.running)
            Text(guide).fixedSize(horizontal: false, vertical: true)
            #if VENDOR_BETA
            if session.vendor == .honor {
                Text(L("The OPPO advertisement pauses during this test and resumes if receiving is enabled.",
                       "测试期间暂停 OPPO 广播，结束后按原接收设置恢复。"))
                    .foregroundStyle(.secondary).font(.callout).fixedSize(horizontal: false, vertical: true)
            }
            if let blocked { Text(blocked).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true) }
            #endif
            if session.vendor == .vivo {
                Toggle(text("指定したスマホの PC 探索に一度だけ応答する", "仅回复一次指定手机的电脑互传查询", "Reply once to a PC sharing query from a specific phone"), isOn: $reply)
                    .disabled(session.running)
                    .onChange(of: reply) { _, enabled in
                        if !enabled { checkOpening = false; phone = "" }
                    }
                if reply {
                    Toggle(text("返信後に最初の接続要求だけを確認する", "回复后仅检查首次连接请求", "Check the first connection request after replying"), isOn: $checkOpening)
                        .disabled(session.running)
                    SecureField(text("スマホの IPv4（同じ信頼できる Wi-Fi 限定）", "手机 IPv4（仅限同一可信 Wi-Fi）", "Phone IPv4 on the same trusted Wi-Fi"), text: $phone)
                        .disabled(session.running)
                }
            }
            GroupBox {
                VStack(alignment: .leading, spacing: 10) {
                    if session.vendor == .honor {
                        Label(session.radio.status.explanation, systemImage: "antenna.radiowaves.left.and.right")
                    } else {
                        if session.vendor == .xiaomi {
                            Label("BLE   " + session.nearby.state.explanation, systemImage: "wave.3.right")
                        }
                        Label("LAN   " + session.signal.explanation, systemImage: "wifi")
                        if let warning = session.warning {
                            Label(warning.explanation, systemImage: "exclamationmark.triangle").foregroundStyle(.orange)
                        }
                    }
                    if session.started {
                        Text(verbatim: session.headline).font(.caption.monospaced()).foregroundStyle(.secondary)
                            .textSelection(.enabled)
                    }
                }.fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, minHeight: 62, alignment: .leading).padding(8)
            }
            Text(text("認証とファイル転送は行いません。結果には端末名や IP を含めません。", "不会认证或传输文件。结果不含设备名或 IP。", "No authentication or file transfer. Results omit names and IP addresses."))
                .font(.callout).foregroundStyle(.secondary)
            #if VENDOR_BETA
            if !session.running && session.started {
                DiagnosticPhoneFields(phone: $reportedPhone)
                    .onChange(of: reportedPhone) { _, _ in copied = false }
                Text(L("Optional details are included when you copy. Omit names, addresses and IDs.",
                       "选填内容将随结果复制。请勿填写姓名、地址或设备标识。"))
                    .font(.caption).foregroundStyle(.secondary)
            }
            #endif
            HStack {
                Button(copied ? text("コピー済み", "已复制", "Copied") : text("結果をコピー", "复制结果", "Copy result")) {
                    NSPasteboard.general.clearContents()
                    #if VENDOR_BETA
                    let mac = DiagnosticHost.current.macModel.map { " | macModel=" + $0 } ?? ""
                    copied = NSPasteboard.general.setString(session.report + mac + reportedPhone.clipboardSuffix, forType: .string)
                    #else
                    copied = NSPasteboard.general.setString(session.report, forType: .string)
                    #endif
                }.disabled(session.running || !session.started)
                #if VENDOR_BETA
                .disabled(!reportedPhone.valid)
                #endif
                Spacer()
                if session.running {
                    Button(text("中止", "停止", "Stop")) { session.stop() }.keyboardShortcut(.cancelAction)
                } else {
                    #if VENDOR_BETA
                    Button(L("Done", "完成")) { dismiss() }.keyboardShortcut(.cancelAction)
                    #endif
                    Button(text("診断を開始", "开始诊断", "Start test")) {
                        copied = false
                        #if VENDOR_BETA
                        reportedPhone = ReportedPhone()
                        blocked = model.beginVendorCheck(phone: reply ? phone : nil, opening: reply && checkOpening)
                        #else
                        session.start(phone: reply ? phone : nil, opening: reply && checkOpening)
                        #endif
                        phone = ""
                    }.buttonStyle(.borderedProminent).disabled(reply && phone.isEmpty)
                }
            }
        }
        .frame(width: 468).padding(22)
        .onDisappear { session.stop(.closing); phone = "" }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.willTerminateNotification)) { _ in session.stop() }
        #if !VENDOR_BETA
        .onReceive(NotificationCenter.default.publisher(for: NSWindow.willCloseNotification)) { _ in session.stop() }
        #endif
    }
}

#if !CHECK
extension Session {
    static func checkPackagedWorker() throws {
        // Exercise the signed parent and inherited sandbox after ZIP extraction.
        // No SwiftUI window, Bluetooth manager, or network listener is started.
        let worker = Process(), input = Pipe(), output = Pipe()
        worker.executableURL = Bundle.main.resourceURL?.appending(path: workerName)
        worker.arguments = workerArguments
        worker.standardInput = input
        worker.standardOutput = output
        try worker.run()
        try input.fileHandleForWriting.write(contentsOf: Data("self_check\n".utf8))
        try input.fileHandleForWriting.close()
        worker.waitUntilExit()
        guard worker.terminationStatus == 0,
              output.fileHandleForReading.readDataToEndOfFile() == Data("checked\n".utf8)
        else { exit(1) }
        print("Packaged listener passed")
    }
}

#if !VENDOR_BETA
@main
enum Launcher {
    @MainActor static func main() throws {
        guard CommandLine.arguments.dropFirst().elementsEqual(["--offline-check"]) else {
            return ConnectLab.main()
        }
        try Session.checkPackagedWorker()
    }
}

struct ConnectLab: App {
    var body: some Scene {
        Window("anDrop Connect Lab", id: "connect") { ConnectView() }
            .windowResizability(.contentSize)
    }
}
#endif
#endif
