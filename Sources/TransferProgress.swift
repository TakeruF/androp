// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import Foundation

struct TransferProgress {
    let state: String
    let completed: Int64
    let total: Int64

    var fraction: Double? {
        if state == "complete" || state == "confirming" { return 1 }
        guard state == "transferring", total > 0 else { return nil }
        return min(1, max(0, Double(completed) / Double(total)))
    }
    var percent: Int? { fraction.map { Int(($0 * 100).rounded(.down)) } }
    var isIndeterminate: Bool { ["preparing", "waiting", "connecting", "verifying"].contains(state) || (state == "transferring" && total <= 0) }
    var showsRing: Bool { isIndeterminate || fraction != nil }
    // The engine passes localized explanations. Keep those intact for history and
    // use the generic status for unrecognized failures instead of clipping prose.
    func recipientLabel(detail: String, chinese: Bool) -> String {
        if state == "declined" { return chinese ? "对方已拒绝" : "Declined" }
        guard state == "failed" else { return label(chinese: chinese) }
        func starts(_ prefixes: String...) -> Bool { prefixes.contains { detail.hasPrefix($0) } }
        switch true {
        case starts("对方已拒绝", "The phone declined", "The recipient declined"):
            return chinese ? "对方已拒绝" : "Declined"
        case starts("对方已取消", "The phone cancelled", "The recipient cancelled"):
            return chinese ? "对方已取消" : "Cancelled"
        case starts("连接超时", "传输连接超时", "The connection timed out", "The transfer connection timed out"):
            return chinese ? "连接超时" : "Timed out"
        case starts("未收到回应", "No response"):
            return chinese ? "对方未响应" : "No response"
        case starts("未找到此设备", "此设备已无法被发现", "Could not find this device", "This device is no longer discoverable"):
            return chinese ? "未找到设备" : "Not found"
        case starts("此设备或接收服务正忙", "对方设备正忙", "This device or the receiver is busy", "The other device is busy"):
            return chinese ? "设备忙" : "Device busy"
        case starts("与手机的连接已中断", "对方设备断开", "The connection to the phone was interrupted", "The other device closed"):
            return chinese ? "连接中断" : "Disconnected"
        case starts("未找到可用的局域网", "对方无法通过局域网", "No active local network", "The other device could not reach this Mac"):
            return chinese ? "局域网不通" : "LAN unavailable"
        case starts("对方请求的 Wi-Fi", "The other device requested a direct Wi-Fi"):
            return chinese ? "直连失败" : "Direct link failed"
        case starts("无法连接", "无法与对方设备建立", "对方未完成网络协商", "连接已重新启动", "对方设备反复切换", "Could not reach", "Could not connect", "Could not establish", "The other device did not finish network", "The connection restarted", "The other device keeps changing"):
            return chinese ? "连接失败" : "Cannot connect"
        case starts("磁盘空间不足", "没有足够空间", "Not enough"):
            return chinese ? "空间不足" : "Not enough space"
        case starts("文件访问被拒绝", "请重新选择文件", "File access was denied", "Choose the files again"):
            return chinese ? "无文件权限" : "Access denied"
        case starts("请分开发送同名文件", "Send files with identical names"):
            return chinese ? "文件重名" : "Duplicate names"
        case starts("请将文件夹压缩", "Compress folders"):
            return chinese ? "请先压缩文件夹" : "Zip folder first"
        case starts("所选文件已不可用", "A selected file is no longer available"):
            return chinese ? "文件不可用" : "File unavailable"
        case starts("无法准备", "Could not prepare"):
            return chinese ? "准备失败" : "Can't prepare"
        default: return label(chinese: chinese)
        }
    }

    func label(chinese: Bool) -> String {
        switch state {
        case "preparing": return chinese ? "正在准备" : "Preparing"
        case "waiting": return chinese ? "等待接收" : "Waiting"
        case "verifying": return chinese ? "正在验证" : "Verifying"
        case "connecting": return chinese ? "正在连接" : "Connecting"
        case "transferring":
            if let percent { return chinese ? "已发送 \(percent)%" : "Sending \(percent)%" }
            return chinese ? "正在发送" : "Sending"
        case "confirming": return chinese ? "正在确认完成" : "Finishing"
        case "complete": return chinese ? "已发送" : "Sent"
        case "declined": return chinese ? "已拒绝" : "Declined"
        case "cancelled": return chinese ? "已取消" : "Cancelled"
        default: return chinese ? "发送失败" : "Failed"
        }
    }
}

struct OutgoingPresentation {
    let id: String
    let peer: Peer
    let files: [URL]
    var retryFiles: [URL]?
    var preserveOriginals = false
}

/// Progress updates share one notification and are throttled per transfer.
/// A phase change is immediate; byte/count changes are posted at most every
/// two seconds. Terminal notifications bypass this gate entirely.
struct ProgressNotificationGate {
    private struct Stamp {
        let phase: String
        let value: String
        let time: TimeInterval
    }
    private var stamps: [String: Stamp] = [:]

    mutating func update(id: String, phase: String, value: String, now: TimeInterval) -> Bool? {
        let previous = stamps[id]
        if let previous, previous.phase == phase {
            guard previous.value != value, now - previous.time >= 2 else { return nil }
        }
        stamps[id] = Stamp(phase: phase, value: value, time: now)
        return previous != nil // true means a silent update of the existing notification.
    }

    mutating func remove(_ id: String) { stamps.removeValue(forKey: id) }
}
