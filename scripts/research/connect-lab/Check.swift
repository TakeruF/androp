// SPDX-License-Identifier: GPL-3.0-only
import Foundation

@main
enum Check {
    @MainActor static func main() throws {
        let sample = Session()
        var delivered: [ConnectionTestResult] = []
        sample.onResult = { delivered.append($0) }
        precondition(!sample.started && !sample.running)
        sample.select(.vivo)
        sample.start(phone: "invalid-address")
        precondition(sample.signal == .invalid && !sample.running && !sample.report.contains("address"))
        sample.stop()
        precondition(delivered.count == 1 && delivered[0].mode == "vivo_reply")
        precondition(sample.report.contains("macOS=") && sample.report.contains("invalid_input:"))
        sample.blocked(.conflict, phone: "192.0.2.1", opening: true)
        precondition(sample.report.contains("blocked_conflict") && !sample.report.contains("invalid_input"))
        precondition(delivered.count == 2 && delivered[1].mode == "vivo_opening")
        let encoded = try JSONEncoder().encode(delivered)
        let decoded = try JSONDecoder().decode([ConnectionTestResult].self, from: encoded)
        precondition(decoded == delivered && !String(decoding: encoded, as: UTF8.self).contains("192.0.2.1"))
        sample.select(.honor)
        precondition(!sample.started && !sample.replying && sample.result == nil)
        precondition(Signal.decode("replied", vendor: .vivo, reply: false) == .failed)
        precondition(Signal.decode("replied", vendor: .vivo, reply: true) == .replied)
        for code in ["no_tcp", "link_changed", "frame_incomplete", "frame_invalid", "sender_mismatch",
                     "other_frame", "request_port", "request_no_port"] {
            precondition(Signal.decode(code, vendor: .vivo, reply: true, opening: true).rawValue == code)
            precondition(Signal.decode(code, vendor: .vivo, reply: true) == .failed)
            precondition(Signal.decode(code, vendor: .vivo, reply: false, opening: true) == .failed)
            precondition(Signal.decode(code, vendor: .xiaomi, reply: true, opening: true) == .failed)
            precondition(Signal.decodeReport(code + "+partial", vendor: .vivo, reply: true,
                                            opening: true) == (.failed, nil))
        }
        precondition(Signal.decode("replied", vendor: .vivo, reply: true, opening: true) == .failed)
        precondition(Signal.decode("192.0.2.10", vendor: .xiaomi, reply: false) == .failed)
        precondition(Signal.decode("share_service", vendor: .xiaomi, reply: false) == .share_service)
        precondition(Signal.decode("mobile_pcsuite", vendor: .xiaomi, reply: false) == .failed)
        precondition(Signal.decode("pc_share", vendor: .vivo, reply: false) == .pc_share)
        precondition(Signal.decode("mobile_pc_share", vendor: .vivo, reply: false) == .mobile_pc_share)
        precondition(Signal.decodeReport("share_service+partial_denied", vendor: .xiaomi, reply: false)
                     == (.share_service, .partial_denied))
        precondition(Signal.decodeReport("pc_share+port_busy", vendor: .vivo, reply: false)
                     == (.pc_share, .port_busy))
        for malformed in ["silent+partial", "query+private", "share_service+partial+query", "query+",
                          "query+query", "pc_share+partial", "+denied", "partial+denied"] {
            precondition(Signal.decodeReport(malformed, vendor: .xiaomi, reply: false) == (.failed, nil))
        }
        func parsed(_ raw: String, vendor: Vendor = .xiaomi, reply: Bool = false,
                    opening: Bool = false) -> ListenerResult? {
            ListenerResult(Data((raw + "\n").utf8), vendor: vendor, reply: reply, opening: opening)
        }
        let lyra = parsed("query+partial_denied|interfaces:0|v4_join_denied:2|v6_listening:3|v6_query:123")
        precondition(lyra?.signal == .query && lyra?.warning == .partial_denied && lyra?.marks.last?.ms == 123)
        precondition(parsed("pc_share|v4_pc_share:3", vendor: .vivo)?.signal == .pc_share)
        let frame = "frame_incomplete|route:0|reply_sent:1|accepted:4|body:9|eof:20"
        precondition(parsed(frame, vendor: .vivo, reply: true, opening: true)?.marks.last?.code == "eof")
        precondition(parsed(frame, vendor: .vivo, reply: true) == nil)
        precondition(parsed("replied|accepted:12", vendor: .vivo, reply: true) == nil)
        precondition(parsed("silent|v6_query:1", vendor: .vivo) == nil)
        for raw in ["query|192.0.2.1:0", "query|interfaces:-1", "query|interfaces:120001",
                    "query|interfaces:3.1", "query|interfaces:3|no_link:1", "query|interfaces:1|interfaces:2",
                    "query|v4_pc_share:2", "query|reply_sent:5", "query|unknown:2", "query|",
                    "query|interfaces:2\nprivate", "invalid", "query|interfaces:" + String(repeating: "9", count: 1024)] {
            precondition(parsed(raw) == nil)
        }
        let link = HonorLink(), id = UUID()
        precondition(link.status == .noSubscription && link.subscribe(id))
        precondition(link.status == .noWrite && !link.subscribe(UUID()))
        precondition(link.accept(id, offset: 0, value: Data([0x7f])) == .success)
        precondition(link.status == .interrupted)
        precondition(link.accept(id, offset: 0, value: Data([0x80, 0x82])) == .requestNotSupported)
        precondition(link.status == .unsupported)
        precondition(link.probe.field == "mode")
        var bad = HonorFrameProbe()
        bad.append(Data([0x7f, 0x80, 0x80, 0x80, 0x81, 0, 0, 0]))
        precondition(bad.result == .invalid && bad.field == "crc")
        var control = HonorFrameProbe()
        control.append(Data([0x7f, 0x80, 0x80, 0x80, 0x83, 0x85, 0x81, 0x02, 0x01, 0x4e]))
        precondition(control.result == .control && control.field == "control_version")
        print("Connect Lab offline checks passed")
    }
}
