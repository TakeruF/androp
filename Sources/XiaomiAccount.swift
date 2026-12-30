// SPDX-License-Identifier: GPL-3.0-only
// 同账号设备只由内置 SDK提供。公开的 Lyra 广播不参与账号认证。
import Foundation
import CryptoKit

nonisolated enum XiaomiProblem: Error {
    case unavailable, incompatible, signIn, startSharing, offline, invalidFile, uncertain, failed
}

nonisolated struct XiaomiDevice: Decodable, Sendable, Equatable {
    let device_id: String
    let device_name: String
    let device_type: String
    let trust_state: String
    let connection_state: String
    let transport: String

    var peerID: String {
        "mi-account:" + SHA256.hash(data: Data(device_id.utf8)).map { String(format: "%02x", $0) }.joined()
    }
    var isTablet: Bool { ["xiaomi_pad", "xiaomi_tablet", "pad", "tablet"].contains(device_type.lowercased()) }
    var supported: Bool {
        guard trust_state == "authenticated", connection_state == "connected",
              transport.split(separator: "+").contains(where: { $0.trimmingCharacters(in: .whitespaces) == "wlan" }), !device_id.isEmpty, device_id.utf8.count <= 256,
              device_id.rangeOfCharacter(from: .whitespacesAndNewlines.union(.controlCharacters)) == nil,
              !device_name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              device_name.utf8.count <= 256, device_name.rangeOfCharacter(from: .controlCharacters) == nil
        else { return false }
        return isTablet || ["phone", "xiaomi_phone", "mobile"].contains(device_type.lowercased())
    }
}

nonisolated struct XiaomiSnapshot: Decodable {
    let logged_in, service_running, cross_device_flow_enabled: Bool
    struct Offer: Decodable, Sendable {
        let id, name, sender: String
        let size: Int64
    }
    let devices: [XiaomiDevice]
    let phase, qr, mode: String?
    let has_macbook: Bool?
    let certificate_type: Int?
    let offer: Offer?
    let received: Int?
    let receiving: Bool?

    func recipients() throws -> [XiaomiDevice] {
        guard logged_in else { throw XiaomiProblem.signIn }
        guard service_running, cross_device_flow_enabled else { throw XiaomiProblem.startSharing }
        let grouped = Dictionary(grouping: devices, by: { $0.device_id.lowercased() })
        return devices.filter { $0.supported && grouped[$0.device_id.lowercased()]?.count == 1 }
    }
}

nonisolated struct XiaomiBatch: Decodable, Sendable {
    let status: String
    let transfer_ids: [String]

    func validate(count: Int) throws {
        guard status == "accepted", count > 0, transfer_ids.count == count,
              Set(transfer_ids).count == count, transfer_ids.allSatisfy({ UUID(uuidString: $0) != nil })
        else { throw XiaomiProblem.uncertain }
    }
}

nonisolated struct XiaomiProgress: Equatable, Sendable {
    let state: String
    let completed, total: Int64
    // Indices in submit order. SDK progress rows may arrive in any order.
    var retryIndices: [Int] = []
    var deliveredCount: Int = 0
    var terminal: Bool { ["complete", "failed", "cancelled", "declined"].contains(state) }

    struct Row: Decodable {
        let transfer_id: String
        let phase: String
        let total_bytes, transferred_bytes: Int64
        let is_complete, failed: Bool
        let rejected, is_inbound: Bool?
    }

    // 服务可能分批登记多文件任务，缺行不能视作发送完成。
    static func read(_ rows: [Row], for ids: [String]) throws -> Self {
        let wanted = Set(ids)
        let matches = rows.filter { wanted.contains($0.transfer_id) && $0.is_inbound != true }
        guard !ids.isEmpty, wanted.count == ids.count, matches.count == ids.count, Set(matches.map(\.transfer_id)) == wanted
        else { throw XiaomiProblem.uncertain }
        var total: Int64 = 0, done: Int64 = 0
        for row in matches {
            guard row.total_bytes >= 0, row.transferred_bytes >= 0, row.total_bytes <= Int64.max - total
            else { throw XiaomiProblem.incompatible }
            total += row.total_bytes
            done += min(row.total_bytes, row.transferred_bytes)
        }
        let state: String
        let terminal = matches.allSatisfy { ["failed", "completed", "cancelled", "outcome_unknown"].contains($0.phase) }
        if !terminal {
            if matches.contains(where: { $0.phase == "transferring" }) { state = "transferring" }
            else if matches.contains(where: { $0.phase == "awaiting_acceptance" }) { state = "waiting" }
            else if matches.contains(where: { $0.phase == "awaiting_confirmation" }) { state = "confirming" }
            else { state = "connecting" }
            return Self(state: state, completed: done, total: total)
        }
        guard matches.allSatisfy({ row in
            switch row.phase {
            case "completed": row.is_complete && !row.failed && row.rejected != true
            case "failed": row.failed && !row.is_complete
            case "cancelled": !row.is_complete && row.transferred_bytes < row.total_bytes
            default: false
            }
        }) else { throw XiaomiProblem.uncertain }
        let failed = Set(matches.filter { $0.phase == "failed" }.map(\.transfer_id))
        if matches.contains(where: { $0.phase == "cancelled" }) { state = "cancelled" }
        else if failed.isEmpty { state = "complete" }
        else if matches.contains(where: { $0.rejected == true }) { state = "declined" }
        else { state = "failed" }
        return Self(state: state, completed: done, total: total,
                    retryIndices: ids.indices.filter { failed.contains(ids[$0]) },
                    deliveredCount: matches.filter { $0.phase == "completed" }.count)
    }
}
