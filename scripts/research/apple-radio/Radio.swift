// SPDX-License-Identifier: GPL-3.0-only
import CoreBluetooth
import Observation
import SwiftUI

private enum Experiment {
    #if HONOR_LINK
    static let description = "30秒間だけ Bluetooth で「Lab」を公開し、通知登録と最初の書き込みを確認します。受信内容や端末IDは記録しません。ファイルは転送されません。"
    static let button = "接続テストを開始"
    #else
    static let description = "約30秒間、テスト用の固定データを Bluetooth で周囲に送信します。端末への接続やファイルの転送は行いません。"
    static let button = "試験送信を開始"
    #endif
    #if HONOR_DISCOVERY
    #if HONOR_LINK
    static let title = "anDrop HONOR Link Lab"
    static let heading = "HONOR の接続テスト　0.3 β"
    static let instructions = "個人情報を含まない小さなテキストを選び、スマホで「荣耀分享」を開いてください。"
    #else
    static let title = "anDrop HONOR Lab"
    static let heading = "HONOR の共有先を調べる　0.1 β"
    static let instructions = "Android の anDrop Radio 0.4 でスキャンを開始するか、HONOR で「荣耀分享」を開いてください。"
    static let finish = "送信を終了しました。「HONOR 広告一致」または共有先の「Lab」を確認してください。"
    #endif
    static let labels = ["Lab"]
    static let seconds = 30
    static func validatedSamples() -> [AdvertisingFixture] {
        let sample = AdvertisingFixture.honorDiscovery
        guard sample.ids.map(\.uuidString) == ["FCF8"],
              sample.name.utf8.elementsEqual([0x7f, 4, 0x12, 1, 65, 66, 76, 97, 98])
        else { return [] }
        return [sample]
    }
    #else
    static let title = "anDrop Radio Lab"
    static let heading = "Mac から Android への受信試験"
    static let instructions = "Android でスキャンを開始してから、下のボタンを押してください。"
    static let finish = "3種類の送信を終了しました。受信結果は Android で確認してください。"
    static let labels = ["短い名前", "分割データ", "制御文字を含む名前"]
    static let seconds = 9
    static func validatedSamples() -> [AdvertisingFixture] {
        let samples = Fixtures.make().samples
        return samples.allSatisfy { $0.ids.first?.uuidString == "FFF0" } ? samples : []
    }
    #endif
}

@Observable @MainActor
final class Radio: NSObject, @preconcurrency CBPeripheralManagerDelegate {
    #if VENDOR_BETA
    var onStop: (() -> Void)?
    #endif
    private(set) var message = Experiment.instructions
    private(set) var running = false
    private var manager: CBPeripheralManager?
    private var timer: Task<Void, Never>?
    private var samples: [AdvertisingFixture] = []
    private let labels = Experiment.labels
    private var index = 0
    private var phase: Phase = .stopped
    private enum Phase { case stopped, waiting, registering, starting, transmitting, pause }
    #if HONOR_LINK
    private var link: HonorLink?
    @ObservationIgnored var onMilestone: ((String) -> Void)?
    @ObservationIgnored var onFinished: (() -> Void)?
    private(set) var status: HonorLink.Status = .idle {
        didSet { onMilestone?(status.rawValue) }
    }

    private func finishLink(_ reason: HonorLink.Status, _ text: String) {
        if let link, [.interrupted, .invalid, .unsupported, .control].contains(reason) {
            onMilestone?("field_" + link.probe.field)
        }
        status = reason
        stop(text)
    }
    #endif

    func start() {
        guard !running else { return }
        #if HONOR_LINK
        status = .preparing
        #endif
        samples = Experiment.validatedSamples()
        guard !samples.isEmpty, samples.count == labels.count
        else { message = "試験データが一致しません。"; return }
        running = true
        phase = .waiting
        index = 0
        message = "Bluetooth の準備中…"
        timeout()
        manager = CBPeripheralManager(delegate: self, queue: .main,
                                      options: [CBPeripheralManagerOptionShowPowerAlertKey: false])
    }

    func stop(_ text: String = "送信を停止しました。") {
        guard running else { return }
        #if HONOR_LINK
        switch status {
        case .preparing, .registering, .advertising, .subscribed, .fragment: status = .cancelled
        default: break
        }
        #endif
        running = false
        phase = .stopped
        timer?.cancel()
        timer = nil
        manager?.delegate = nil
        if manager?.state == .poweredOn {
            manager?.stopAdvertising()
            #if HONOR_LINK
            manager?.removeAllServices()
            #endif
        }
        #if HONOR_LINK
        link = nil
        #endif
        manager = nil
        message = text
        #if HONOR_LINK
        onFinished?()
        #endif
        #if VENDOR_BETA
        let completion = onStop
        onStop = nil
        completion?()
        #endif
    }

    private func timeout() {
        timer?.cancel()
        timer = Task { [weak self] in
            do { try await Task.sleep(for: .seconds(8)) } catch { return }
            #if HONOR_LINK
            self?.status = .timeout
            #endif
            self?.stop("開始までに時間がかかっています。Bluetooth の許可を確認してください。")
        }
    }

    func peripheralManagerDidUpdateState(_ peripheral: CBPeripheralManager) {
        guard peripheral === manager, running else { return }
        switch peripheral.state {
        case .poweredOn:
            guard phase == .waiting else { return }
            #if HONOR_LINK
            phase = .registering
            status = .registering
            let link = HonorLink()
            self.link = link
            peripheral.add(link.service)
            #else
            send()
            #endif
        case .unknown, .resetting:
            #if HONOR_LINK
            onMilestone?(peripheral.state == .resetting ? "resetting" : "unknown")
            #endif
            if phase != .waiting { stop("Bluetooth の状態が変わったため停止しました。") }
        case .unauthorized:
            #if HONOR_LINK
            status = .permission
            #endif
            stop("システム設定でこのアプリの Bluetooth 使用を許可してください。")
        default:
            #if HONOR_LINK
            onMilestone?(peripheral.state == .poweredOff ? "off" : "unavailable")
            status = .bluetooth
            #endif
            stop("Bluetooth を使用できません。Mac の設定を確認してください。")
        }
    }

    #if HONOR_LINK
    func peripheralManager(_ peripheral: CBPeripheralManager, didAdd service: CBService, error: Error?) {
        guard peripheral === manager, phase == .registering, service.uuid == link?.service.uuid else { return }
        guard error == nil else { finishLink(.registrationFailed, "接続テスト用のサービスを登録できませんでした。"); return }
        onMilestone?("registered")
        send()
    }

    func peripheralManager(_ peripheral: CBPeripheralManager, central: CBCentral,
                           didSubscribeTo characteristic: CBCharacteristic) {
        guard peripheral === manager, phase == .transmitting, let link,
              characteristic.uuid == link.output.uuid else { return }
        guard link.subscribe(central.identifier) else { finishLink(.conflict, "複数の接続があったため終了しました。"); return }
        status = .subscribed
        message = "通知登録を確認しました。最初の書き込みを待っています…"
    }

    func peripheralManager(_ peripheral: CBPeripheralManager, central: CBCentral,
                           didUnsubscribeFrom characteristic: CBCharacteristic) {
        guard peripheral === manager, phase == .transmitting, let link,
              characteristic.uuid == link.output.uuid, link.peer == central.identifier else { return }
        onMilestone?("unsubscribed")
        finishLink(link.status, link.summary)
    }

    func peripheralManager(_ peripheral: CBPeripheralManager, didReceiveRead request: CBATTRequest) {
        guard peripheral === manager else { return }
        onMilestone?("read_unsupported")
        peripheral.respond(to: request, withResult: .requestNotSupported)
    }

    func peripheralManager(_ peripheral: CBPeripheralManager, didReceiveWrite requests: [CBATTRequest]) {
        guard peripheral === manager, let first = requests.first else { return }
        guard phase == .transmitting, let link else {
            onMilestone?("write_early")
            peripheral.respond(to: first, withResult: .writeNotPermitted)
            return
        }
        onMilestone?("write")
        var status: CBATTError.Code = .success
        for request in requests {
            guard request.characteristic.uuid == link.input.uuid else {
                status = .writeNotPermitted
                break
            }
            status = link.accept(request.central.identifier, offset: request.offset, value: request.value)
            if status != .success { break }
        }
        // ATT acknowledgement only. Never send an application-level approval.
        peripheral.respond(to: first, withResult: status)
        if status == .insufficientAuthorization {
            onMilestone?(link.peer == nil ? "not_subscribed" : "peer_changed")
            finishLink(.conflict, "通知登録と一致しない書き込みがあり、終了しました。")
        } else if link.probe.result != .partial {
            finishLink(link.status, link.summary)
        } else if status != .success {
            switch status {
            case .invalidOffset: onMilestone?("offset")
            case .writeNotPermitted: onMilestone?("characteristic")
            default: onMilestone?("length")
            }
            finishLink(.malformed, "書き込みあり。受信できない形式のため終了しました。")
        } else {
            self.status = .fragment
            message = "書き込みを確認しました。残りのデータを待っています…"
        }
    }
    #endif

    private func send() {
        guard running, let manager, manager.state == .poweredOn else { stop(); return }
        phase = .starting
        message = "送信を準備中…"
        timeout()
        manager.startAdvertising(samples[index].dictionary)
    }

    func peripheralManagerDidStartAdvertising(_ peripheral: CBPeripheralManager, error: Error?) {
        guard peripheral === manager, phase == .starting else { return }
        guard error == nil else {
            #if HONOR_LINK
            status = .advertisingFailed
            #endif
            stop("広告を開始できませんでした。")
            return
        }
        phase = .transmitting
        #if HONOR_LINK
        status = .advertising
        message = "「Lab」を公開中です。スマホの共有先に新しく現れた「Lab」を一度だけタップしてください。"
        #else
        message = labels.count == 1
            ? "「Lab」を30秒間送信中…　共有先に表示されてもタップは不要です。"
            : "\(index + 1) / \(labels.count)　\(labels[index]) を送信中…"
        #endif
        timer?.cancel()
        timer = Task { [weak self] in
            do { try await Task.sleep(for: .seconds(Experiment.seconds)) } catch { return }
            guard let self, self.phase == .transmitting else { return }
            #if HONOR_LINK
            self.onMilestone?("window_end")
            self.finishLink(self.link?.status ?? .malformed, self.link?.summary ?? "接続テストを終了しました。")
            #else
            self.index += 1
            guard self.index < self.labels.count else {
                self.stop(Experiment.finish)
                return
            }
            self.manager?.stopAdvertising()
            self.phase = .pause
            self.message = "次の試験に切り替え中…"
            do { try await Task.sleep(for: .seconds(1)) } catch { return }
            self.send()
            #endif
        }
    }
}

#if !CONNECT_LAB
@main
struct RadioApp: App {
    @State private var radio = Radio()

    var body: some Scene {
        Window(Experiment.title, id: "radio") {
            VStack(alignment: .leading, spacing: 18) {
                Label(Experiment.heading, systemImage: "antenna.radiowaves.left.and.right")
                    .font(.title2.bold())
                Text(Experiment.description)
                    .foregroundStyle(.secondary)
                Divider()
                Text(radio.message).frame(minHeight: 44, alignment: .leading)
                HStack {
                    Spacer()
                    if radio.running {
                        Button("停止") { radio.stop() }.keyboardShortcut(.cancelAction)
                    } else {
                        Button(Experiment.button) { radio.start() }.buttonStyle(.borderedProminent)
                    }
                }
            }
            .padding(24).frame(width: 450)
            .onDisappear { radio.stop() }
            .onReceive(NotificationCenter.default.publisher(for: NSApplication.willTerminateNotification)) { _ in
                radio.stop()
            }
            .onReceive(NotificationCenter.default.publisher(for: NSWindow.willCloseNotification)) { _ in
                radio.stop()
            }
        }
        .windowResizability(.contentSize)
    }
}
#endif
