// SPDX-License-Identifier: GPL-3.0-only
import AppKit
import CoreLocation
import CoreWLAN
import SwiftUI

private func tr(_ ja: String, _ zh: String) -> String {
    Locale.preferredLanguages.first?.hasPrefix("zh") == true ? zh : ja
}

private struct Reply: Decodable {
    let code: String
    let status: Data?
    let ssid: String?
    let secret: String?
    let finished: Bool?
}

private struct Approval: Encodable {
    let allow = true
    let original: String
    let interface: String
}

private actor Association {
    func join(interface: String, original: String, ssid: String, password: String) -> Bool {
        let bytes = Data(ssid.utf8)
        guard let wifi = CWWiFiClient.shared().interface(withName: interface),
              wifi.powerOn(), wifi.ssid() == original,
              let matches = try? wifi.scanForNetworks(withSSID: bytes),
              matches.count == 1, let network = matches.first, network.ssidData == bytes,
              wifi.ssid() == original else { return false }
        do {
            try wifi.associate(to: network, password: password)
            return wifi.ssidData() == bytes
        } catch { return false }
    }
}

@MainActor
@Observable
private final class Lab {
    var profile = "vivo"
    var fields = true
    private(set) var ad = NativeAdvertisement(seed: 1)
    private(set) var phase = "idle"
    private(set) var history = [String]()
    private(set) var network = ""
    private(set) var report = ""
    private(set) var busy = false
    private(set) var switching = false
    private var location: CLLocationManager?
    private var child: Process?
    private var input: FileHandle?
    private var radio: NativeRadio?
    private var approval: Approval?
    private var watchdog: Task<Void, Never>?

    func requestLocation() {
        if location == nil { location = CLLocationManager() }
        location?.requestWhenInUseAuthorization()
    }

    private func set(_ code: String) {
        phase = code
        history.append(code)
    }

    var title: String {
        switch phase {
        case "idle": tr("スマホからMacへの受信テスト", "测试从手机发送到 Mac")
        case "starting", "ready": tr("Bluetoothを準備中…", "正在准备蓝牙…")
        case "unavailable": tr("Bluetoothとアプリの許可を確認してください", "请检查蓝牙及应用权限")
        case "service_failed", "ad_failed": tr("広告を開始できませんでした", "无法启动蓝牙广播")
        case "advertising": tr("共有先に \(ad.name) が出たら選択", "在分享列表中选择 \(ad.name)")
        case "read": tr("スマホが受信情報を読み取りました", "手机已读取接收端信息")
        case "write": tr("接続要求を確認中…", "正在检查连接请求…")
        case "offered": tr("自分のスマホからの要求ですか？", "请求来自你自己的手机吗？")
        case "join", "associate": tr("一時ネットワークに接続中…", "正在连接临时网络…")
        case "route", "connecting", "connected": tr("転送先を確認中…", "正在检查传输连接…")
        case "request": tr("試験ファイルを受信中…", "正在接收测试文件…")
        case "verified", "ack": tr("13バイトの内容が一致しました", "已核对 13 字节的内容")
        case "restoring": tr("元のWi-Fiへ復帰中…", "正在恢复原来的 Wi-Fi…")
        case "complete": tr("内容と完了応答が一致し、Wi-Fiも復帰しました", "内容和完成响应均一致，Wi-Fi 已恢复")
        case "restore_failed": tr("元のWi-Fiへの復帰を確認できません。手動で確認してください", "无法确认 Wi-Fi 恢复，请手动检查")
        case "return_unavailable": tr("復帰先の確認に失敗。Wi-Fiは変更していません", "无法确认恢复目标，未切换 Wi-Fi")
        case "expired": tr("承認の時間が切れました", "确认超时")
        case "cancelled": tr("試験を停止しました", "测试已停止")
        case "no_read": tr("スマホからの読み取りはありませんでした", "未收到手机读取请求")
        case "no_write": tr("読み取り後、接続要求は届きませんでした", "读取后未收到连接请求")
        case "join_failed": tr("スマホのWi-Fiに参加できませんでした", "未能加入手机的 Wi-Fi")
        case "route_failed": tr("スマホへの経路を確認できませんでした", "无法确认手机的网络路径")
        case "offer_failed": tr("接続要求の形式に対応していません", "暂不支持收到的连接格式")
        case "transfer_failed": history.contains("verified")
            ? tr("内容は一致。完了応答を確認できませんでした", "内容一致，未确认完成响应")
            : tr("受信と内容の確認を完了できませんでした", "未能完成接收和内容核对")
        default: tr("試験を完了できませんでした", "未能完成测试")
        }
    }

    func start() {
        guard !busy, let resources = Bundle.main.resourceURL else { return }
        history = []
        report = ""
        ad = NativeAdvertisement(seed: .random(in: 1...0x00ff_ffff_ffff_ffff))
        let process = Process()
        let output = Pipe(), commands = Pipe()
        process.executableURL = resources.appendingPathComponent("Controller/UnionController")
        process.standardInput = commands
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        process.environment = ["PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "TMPDIR": NSTemporaryDirectory()]
        do { try process.run() } catch { set("failed"); return }
        child = process
        input = commands.fileHandleForWriting
        busy = true
        set("starting")
        signal(SIGPIPE, SIG_IGN)
        send(["profile": profile])
        timeout(95)
        Task {
            do {
                for try await line in output.fileHandleForReading.bytes.lines {
                    guard child === process else { return }
                    guard line.utf8.count <= 2048 else { break }
                    let message = try JSONDecoder().decode(Reply.self, from: Data(line.utf8))
                    if message.finished == true {
                        var result = message.code
                        if let approval, ["complete", "join_failed", "transfer_failed", "route_failed"].contains(result),
                           CWWiFiClient.shared().interface(withName: approval.interface)?.ssid() != approval.original {
                            result = "restore_failed"
                        }
                        finish(result)
                        return
                    }
                    await handle(message)
                }
            } catch {}
            if child === process { finish(switching ? "restore_failed" : "failed") }
        }
    }

    private func timeout(_ seconds: Int) {
        watchdog?.cancel()
        watchdog = Task {
            do { try await Task.sleep(for: .seconds(seconds)) } catch { return }
            if !switching { finish(history.contains("read") ? "no_write" : "no_read") }
        }
    }

    private func handle(_ message: Reply) async {
        set(message.code)
        switch message.code {
        case "ready":
            guard let status = message.status, (1...512).contains(status.count) else { return finish("failed") }
            let device = NativeRadio(status: status, ad: ad.payload(includeFields: fields)) { [weak self] stage, data in
                guard let self else { return }
                set(stage)
                switch stage {
                case "advertising": timeout(75)
                case "read": timeout(20)
                case "write":
                    watchdog?.cancel()
                    if let data { send(["payload": data.base64EncodedString()]) }
                default: finish(stage)
                }
            }
            radio = device
            device.start()
        case "offered":
            radio?.stop()
            radio = nil
            network = message.ssid ?? ""
        case "associate":
            guard let approval, switching, message.ssid == network, let secret = message.secret else {
                return send(["joined": false])
            }
            let ok = await Association().join(interface: approval.interface, original: approval.original,
                                             ssid: network, password: secret)
            send(["joined": ok])
        default: break
        }
    }

    private func send(_ value: some Encodable) {
        do {
            var data = try JSONEncoder().encode(value)
            data.append(10)
            try input?.write(contentsOf: data)
        } catch { finish(switching ? "restore_failed" : "failed") }
    }

    func approve() {
        guard phase == "offered" else { return }
        guard let wifi = CWWiFiClient.shared().interface(),
              let original = wifi.ssid(), let interface = wifi.interfaceName,
              !original.isEmpty, !network.isEmpty else { return finish("return_unavailable") }
        let consent = Approval(original: original, interface: interface)
        approval = consent
        switching = true
        set("join")
        send(consent)
    }

    func stop() {
        if !switching { finish("cancelled") }
    }

    func copyReport() {
        guard !report.isEmpty else { return }
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(report, forType: .string)
    }

    private func finish(_ result: String) {
        watchdog?.cancel()
        radio?.stop()
        radio = nil
        try? input?.close()
        input = nil
        child = nil
        approval = nil
        network = ""
        busy = false
        switching = false
        set(result)
        // Codes originate only from this UI and its bundled controller.
        // No phone name, UUID, MAC, group name, Wi-Fi key or task identifier.
        report = "anDrop Native Lab 0.2 β | " + profile + (fields ? " | fields" : " | name")
            + " | " + history.joined(separator: " > ")
    }
}

private struct Panel: View {
    @Bindable var lab: Lab

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            HStack {
                Image(systemName: "antenna.radiowaves.left.and.right").foregroundStyle(.teal)
                Text("anDrop Native Lab").font(.title2.bold())
                Text("0.2 β").foregroundStyle(.secondary)
                Spacer()
                Picker("", selection: $lab.profile) {
                    Text("vivo / iQOO").tag("vivo")
                    Text("HONOR").tag("HONOR")
                }.pickerStyle(.segmented).frame(width: 192).disabled(lab.busy)
            }
            Text(lab.title).font(.title3.bold()).fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 12) {
                ForEach(["advertising", "read", "write", "connected", "verified", "ack"], id: \.self) { step in
                    VStack(spacing: 6) {
                        Image(systemName: lab.history.contains(step) ? "checkmark.circle.fill" : "circle")
                            .foregroundStyle(lab.history.contains(step) ? Color.teal : .secondary)
                        Text(["advertising": tr("広告", "广播"), "read": "9954", "write": "9953", "connected": "TLS",
                              "verified": "SHA-256", "ack": "ACK"][step] ?? step)
                            .font(.caption.monospacedDigit())
                    }.frame(maxWidth: .infinity)
                }
            }.padding(14).background(.quaternary.opacity(0.5), in: RoundedRectangle(cornerRadius: 12))
            if lab.phase == "offered" {
                Text(lab.network).font(.body.monospaced()).lineLimit(1)
                Text(tr("相手の本人確認はできません。自分で送信した直後だけ許可してください。一時的にWi-Fiが切り替わり、試験後に復帰を試みます。", "无法验证对方身份。仅在你刚发起分享时允许。Mac 将暂时切换 Wi-Fi，测试结束后尝试恢复。"))
            } else {
                Text(tr("スマホで anDropFixture.txt（13バイト）を選び、vivo 互传 または 荣耀分享 を開きます。試験データは照合後に削除します。", "在手机上选择 anDropFixture.txt（13 字节），打开 vivo 互传或荣耀分享。测试数据核对后即删除。"))
                Toggle(tr("追加のBLEデータを要求する（実験）", "请求附加蓝牙数据（实验）"), isOn: $lab.fields).disabled(lab.busy)
                Text(tr("広告の開始だけではスマホに届いたかは分かりません。Wi-Fiの切り替えには、復帰先の確認用に位置情報の許可が必要です。", "开始广播并不代表手机已收到。切换 Wi-Fi 前需要定位权限以确认原网络。"))
                    .font(.callout).foregroundStyle(.secondary)
                if !lab.report.isEmpty {
                    Text(lab.report).font(.caption.monospaced()).foregroundStyle(.secondary)
                        .textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                }
            }
            HStack {
                if !lab.busy {
                    Button(tr("Wi-Fi名の確認を許可", "允许读取 Wi-Fi 名称")) { lab.requestLocation() }
                    if !lab.report.isEmpty {
                        Button(tr("結果をコピー", "复制结果")) { lab.copyReport() }
                    }
                    Spacer()
                    Button(tr("受信テストを開始", "开始接收测试")) { lab.start() }.keyboardShortcut(.defaultAction)
                } else if !lab.switching {
                    Button(tr("中止", "停止")) { lab.stop() }.keyboardShortcut(.cancelAction)
                    Spacer()
                    if lab.phase == "offered" {
                        Button(tr("一時接続して試験ファイルを受信", "临时连接并接收测试文件")) { lab.approve() }
                    }
                } else { ProgressView().controlSize(.small) }
            }
        }.frame(width: 510, alignment: .leading).padding(24)
    }
}

@MainActor
private final class Lifecycle: NSObject, NSApplicationDelegate {
    let lab = Lab()
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if lab.switching {
            NSSound.beep()
            return .terminateCancel
        }
        lab.stop()
        return .terminateNow
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        !lab.switching
    }
}

struct NativeLab: App {
    @NSApplicationDelegateAdaptor(Lifecycle.self) private var lifecycle

    init() { signal(SIGPIPE, SIG_IGN) }

    var body: some Scene {
        Window("anDrop Native Lab", id: "main") {
            Panel(lab: lifecycle.lab)
                .onDisappear { lifecycle.lab.stop() }
                .interactiveDismissDisabled(lifecycle.lab.switching)
        }.windowResizability(.contentSize)
    }
}

@main
private enum Entry {
    static func main() {
        guard CommandLine.arguments.contains("--offline-check") else { return NativeLab.main() }
        // No peripheral manager, user defaults, network, or location permission.
        let ad = NativeAdvertisement(seed: 0x1234567890abcd)
        let suffix = "-0000-1000-8000-00805f9b34fb"
        precondition(ad.name == "anDrop-ABCD")
        precondition(ad.fields["000002ff" + suffix] == Data("123456".utf8))
        precondition(ad.fields["0000ffff" + suffix] ==
                     Data("7890abcd12anDrop-ABCD".utf8) + Data(count: 5) + Data([1]))
        precondition(ad.fields.values.map(\.count).sorted() == [6, 27])
        precondition(ad.payload(includeFields: true).count == 3)
        precondition(ad.payload(includeFields: false).count == 2)
        let reader = UUID(), other = UUID()
        let status = Data(repeating: 1, count: 157)
        var link = NativeATT(status: status)
        let packet = Data(#"{"id":"test","ssid":"a","psk":"b","key":"c","mac":"d","port":2345}"#.utf8)
        precondition(link.offer([(reader, 0, packet)]) == nil)
        precondition(link.read(from: reader, offset: 1) == nil)
        precondition(link.read(from: reader, offset: 0) == status)
        precondition(link.read(from: other, offset: 0) == nil)
        precondition(link.read(from: reader, offset: 40) == status.dropFirst(40))
        precondition(link.offer([(other, 0, packet)]) == nil)
        precondition(link.offer([(reader, 0, Data(count: 513))]) == nil)
        precondition(link.offer([(reader, 0, packet.prefix(19)), (reader, 20, packet.dropFirst(19))]) == nil)
        precondition(link.offer([(reader, 0, packet.prefix(19)), (reader, 19, packet.dropFirst(19))]) == packet)
        precondition(link.offer([(reader, 0, packet)]) == nil)
        print("Native Lab offline advertisement and ATT checks passed")
    }
}
