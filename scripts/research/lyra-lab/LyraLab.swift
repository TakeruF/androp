// SPDX-License-Identifier: GPL-3.0-only
import SwiftUI
import AppKit

private func text(_ ja: String, _ zh: String) -> String {
    Locale.preferredLanguages.first?.hasPrefix("zh") == true ? zh : ja
}

private struct Peer: Decodable, Identifiable {
    let id: String
    let name: String
}

private struct Stage: Decodable {
    var code: String
    var finished: Bool?
    var choices: [Peer]?
    var token: String?
    var name: String?
    var image: Data?
    var seconds: Int?

    var title: String {
        switch code {
        case "idle": text("小米・Redmi の標準共有を試す", "测试小米和 Redmi 系统互传")
        case "starting", "scanning": text("同じLANで検索中…", "正在同一局域网内查找…")
        case "choose": text("自分の端末を選択", "选择自己的设备")
        case "signing_in": text("小米の認証画面を取得中…", "正在获取小米账号授权页面…")
        case "qr": text("小米アカウントで承認", "使用小米账号扫码授权")
        case "rediscovering": text("選択した端末を再確認中…", "正在重新查找所选设备…")
        case "refreshing": text("端末の広告を再度待っています…", "正在等待设备再次广播…")
        case "ready": text("端末を再検出しました", "已再次发现设备")
        case "sending": text("接続・送信を試行中…", "正在连接并尝试发送…")
        case "waiting": text("送信完了の応答を受け取りました", "已收到发送完成响应")
        case "offer": text("テストファイルを受信しますか？", "接收测试文件？")
        case "receiving": text("受信内容を照合中…", "正在接收并核对文件…")
        case "verified": text("受信した13バイトのSHA-256が一致", "已收到 13 字节，SHA-256 一致")
        case "mismatch": text("受信内容が一致しません", "接收内容不一致")
        case "invalid": text("試験対象外のファイルを拒否しました", "已拒绝非测试文件")
        case "declined": text("転送を辞退しました", "已拒绝传输")
        case "stopping": text("終了処理中…", "正在停止…")
        case "cancelled": text("試験を終了しました", "测试已停止")
        case "no_selection": text("端末を選択せずに検索を終了しました", "查找已结束，未选择设备")
        case "no_lan": text("適切なプライベートLANが見つかりません", "找不到合适的私人局域网")
        case "expired", "timeout": text("試験時間が終了しました", "测试超时")
        case "changed": text("端末またはLANが変わりました", "设备或网络已变更")
        case "endpoint": text("未確認の認証先への接続を止めました", "已阻止连接未验证的授权地址")
        case "certificate": text("端末証明書を確認できません", "设备证书验证失败")
        case "not_approved": text("小米の認可が得られませんでした", "未获得小米授权")
        case "sign_in_failed": text("認証または端末登録に失敗しました", "账号授权或设备注册失败")
        case "send_failed": text("認証または送信に失敗しました", "设备认证或发送失败")
        default: text("接続が中断されました", "连接已中断")
        }
    }
}

@MainActor
private final class Trial: ObservableObject {
    @Published var stage = Stage(code: "idle")
    @Published var active = false
    @Published var previous = ""
    private var process: Process?
    private var input: FileHandle?

    func launch() {
        guard !active, let resources = Bundle.main.resourceURL else { return }
        let child = Process()
        let commands = Pipe()
        let events = Pipe()
        child.executableURL = resources.appendingPathComponent("Controller/LyraController")
        child.standardInput = commands
        child.standardOutput = events
        child.standardError = FileHandle.nullDevice
        child.environment = ["TMPDIR": NSTemporaryDirectory(), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"]
        previous = ""
        stage = Stage(code: "starting")
        do {
            try child.run()
            active = true
            process = child
            input = commands.fileHandleForWriting
            try input?.write(contentsOf: Data("{\"action\":\"discover\"}\n".utf8))
        } catch {
            childFailed()
            return
        }
        Task {
            do {
                for try await line in events.fileHandleForReading.bytes.lines {
                    guard line.utf8.count <= 800_000 else { break }
                    let message = try JSONDecoder().decode(Stage.self, from: Data(line.utf8))
                    if stage.code == "stopping" && message.finished != true { continue }
                    if message.finished == true {
                        if stage.code != "stopping" { previous = stage.title }
                        stage = message
                        break
                    }
                    stage = message
                }
            } catch {}
            if stage.finished != true { childFailed() }
            input = nil
            process = nil
            active = false
        }
    }

    func send(_ action: String, token: String) {
        guard active, let input else { return }
        do {
            var line = try JSONEncoder().encode(["action":action, "token":token])
            line.append(10)
            try input.write(contentsOf: line)
        } catch { stop() }
    }

    func stop() {
        guard active else { return }
        stage = Stage(code: "stopping")
        try? input?.close()
        input = nil
    }

    private func childFailed() {
        try? input?.close()
        if process?.isRunning == true { process?.terminate() }
        stage = Stage(code: "interrupted")
        active = false
    }

    // Exercise the signed process chain. Do not select a peer, request a QR
    // or print any of the received service data.
    func checkDiscovery() async -> Bool {
        launch()
        for _ in 0..<150 {
            if !active || stage.code != "starting" { break }
            try? await Task.sleep(for: .milliseconds(100))
        }
        let ready = ["scanning", "choose"].contains(stage.code)
        if !ready { print("Discovery check stopped at \(stage.code)") }
        stop()
        for _ in 0..<60 {
            if !active { break }
            try? await Task.sleep(for: .milliseconds(100))
        }
        return ready && !active && stage.code == "cancelled"
    }
}

private struct TrialView: View {
    @StateObject private var trial = Trial()
    @State private var selection: Peer?
    private var stage: Stage { trial.stage }
    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            HStack(spacing: 12) {
                Image(nsImage: NSApp.applicationIconImage).resizable().frame(width: 50, height: 50)
                VStack(alignment: .leading, spacing: 3) {
                    Text("anDrop Lyra Lab").font(.title2.bold())
                    Text("Xiaomi / Redmi   ·   0.1 β").foregroundStyle(.secondary)
                }
            }
            Divider()
            HStack {
                if trial.active && !["choose", "qr", "ready", "offer"].contains(stage.code) {
                    ProgressView().controlSize(.small)
                }
                Text(stage.title).font(.headline)
            }
            if !trial.active {
                if !trial.previous.isEmpty {
                    Text(text("直前の段階　", "上一阶段　") + trial.previous).foregroundStyle(.secondary)
                }
                Text(text("信頼できる同じWi-Fiに接続し、スマホのBluetoothと小米互伝をオンにします。検索は60秒間です。", "请连接同一个可信的 Wi-Fi，开启手机蓝牙和小米互传。查找持续 60 秒。"))
                Text(text("検索にはログイン不要です。端末を選ぶと、小米アカウントの認証手順を確認できます。", "查找无需登录。选择设备后可以查看小米账号授权步骤。"))
            } else if let choices = stage.choices, !choices.isEmpty {
                Text(text("名前は未認証です。同名の端末がある場合は中止してください。", "名称未经认证。如果有同名设备，请停止测试。")).foregroundStyle(.secondary)
                ScrollView {
                    VStack(alignment: .leading, spacing: 8) {
                        ForEach(choices) { peer in
                            Button { selection = peer } label: {
                                HStack {
                                    Image(systemName: "iphone")
                                    Text(verbatim: peer.name).lineLimit(1)
                                    Spacer()
                                    Image(systemName: "chevron.right")
                                }.padding(6).contentShape(Rectangle())
                            }.disabled(choices.filter { $0.name == peer.name }.count != 1)
                        }
                    }
                }.frame(height: min(180, CGFloat(choices.count) * 44))
            } else if stage.code == "qr", let data = stage.image, let image = NSImage(data: data) {
                Image(nsImage: image).resizable().interpolation(.none).scaledToFit()
                    .frame(width: 240, height: 240).frame(maxWidth: .infinity).privacySensitive()
                Text(text("スマホの小米アカウント画面から読み取ります。QR画像は共有しないでください。", "请在手机的小米账号页面扫码。请勿分享二维码。"))
            } else if let token = stage.token, stage.code == "ready" {
                Text(verbatim: stage.name ?? "")
                Text(text("Macから送信するか、スマホの小米互伝で anDrop Lab を選びます。接続時に同じアカウントかを照合します。", "从 Mac 发送，或在手机的小米互传中选择 anDrop Lab。连接时会验证双方是否属于同一账号。"))
                Button(text("13バイトを送信", "发送 13 字节")) { trial.send("send", token: token) }
            } else if let token = stage.token, stage.code == "offer" {
                Text(verbatim: stage.name ?? "")
                Text("anDropFixture.txt   ·   13 B").monospaced()
                HStack {
                    Button(text("辞退", "拒绝")) { trial.send("decline", token: token) }
                    Button(text("受信して照合", "接收并核对")) { trial.send("accept", token: token) }
                        .buttonStyle(.borderedProminent)
                }
            } else if stage.code == "waiting" {
                Text(text("スマホで受け取った anDropFixture.txt を小米互伝で anDrop Lab へ送り返してください。", "请在手机上用小米互传将收到的 anDropFixture.txt 发回 anDrop Lab。"))
            }
            Text(text("対象は anDropFixture.txt（13バイト）のみ。受信データは試験終了時に削除します。", "仅测试 anDropFixture.txt（13 字节）。测试结束时删除本地接收数据。"))
                .font(.callout).foregroundStyle(.secondary)
            Divider()
            HStack {
                Text("Lyra  ·  mDNS  /  NekoDrop").font(.caption).foregroundStyle(.secondary)
                Spacer()
                if trial.active {
                    Button(text("停止", "停止")) { trial.stop() }.disabled(stage.code == "stopping")
                } else {
                    Button(text("端末を検索", "查找设备")) { trial.launch() }
                        .buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction)
                }
            }
        }
        .padding(24).frame(width: 460).fixedSize(horizontal: false, vertical: true)
        .alert(item: $selection) { peer in
            Alert(title: Text(verbatim: peer.name),
                  message: Text(text("本人の端末であることを確認してください。小米に接続し、QRを承認するとアカウントに試験用PCを登録します。両端は同じアカウントが必要です。端末鍵は試験終了時にMacから削除しますが、小米側に登録が残る場合があります。", "请确认是自己的设备。将连接小米服务，扫码授权后在账号中注册测试电脑。两端需要使用同一账号。测试结束时从 Mac 删除设备密钥，小米账号中可能保留设备记录。")),
                  primaryButton: .default(Text(text("小米のQRを取得", "获取小米二维码"))) { trial.send("authorize", token: peer.id) },
                  secondaryButton: .cancel(Text(text("キャンセル", "取消"))))
        }
        .onDisappear { trial.stop() }
        .task {
            if CommandLine.arguments.contains("--check-discovery") {
                let ok = await trial.checkDiscovery()
                print(ok ? "Lyra discovery started and stopped" : "Discovery check failed")
                exit(ok ? 0 : 1)
            }
        }
        .disabled(CommandLine.arguments.contains("--check-discovery"))
    }
}

private final class Delegate: NSObject, NSApplicationDelegate {
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
    func applicationSupportsSecureRestorableState(_ app: NSApplication) -> Bool { false }
}

@main
struct LyraLab: App {
    @NSApplicationDelegateAdaptor(Delegate.self) private var delegate
    var body: some Scene {
        Window("anDrop Lyra Lab", id: "lab") {
            TrialView()
        }.windowResizability(.contentSize)
    }
}
