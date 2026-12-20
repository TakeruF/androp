// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import Foundation

#if VENDOR_BETA || XIAOMI_BETA
let shareURLScheme = "androp-beta"
#else
let shareURLScheme = "androp"
#endif

@MainActor func appLanguage() -> String {
    let selected = UserDefaults.standard.string(forKey: "language") ?? "zh"
    return selected == "system" ? (Locale.preferredLanguages.first?.hasPrefix("zh") == true ? "zh" : "en") : selected
}
// Override only this process's localization lookup, never the system language.
@MainActor func configureBundleLanguage() {
    let selected = UserDefaults.standard.string(forKey: "language") ?? "zh"
    var arguments = UserDefaults.standard.volatileDomain(forName: UserDefaults.argumentDomain)
    if selected == "system" { arguments.removeValue(forKey: "AppleLanguages") }
    else { arguments["AppleLanguages"] = [selected == "zh" ? "zh-Hans" : "en"] }
    UserDefaults.standard.setVolatileDomain(arguments, forName: UserDefaults.argumentDomain)
}
@MainActor func L(_ english: String, _ chinese: String) -> String { appLanguage() == "zh" ? chinese : english }

@MainActor func fileCountLabel(_ count: Int) -> String {
    L("\(count) \(count == 1 ? "file" : "files")", "\(count) 个文件")
}

func savedFilesMessage(saved: Int, total: Int, language: String, compact: Bool = false) -> String {
    let code = language == "system" ? Locale.preferredLanguages.first ?? "en" : language
    switch code.split(separator: "-").first {
    case "ja":
        if compact { return "\(total)件中\(saved)件を保存" }
        return "このMacに\(total)件中\(saved)件を保存しました。重複を避けるため、Finderで保存済みのファイルを確認してください。"
    case "zh":
        if compact { return "已保存 \(saved)/\(total)" }
        return "已在这台 Mac 上保存 \(saved)/\(total) 个文件。请在访达中查看已保存的文件，以免重复接收。"
    default:
        if compact { return "\(saved)/\(total) saved" }
        return "Saved \(saved) of \(total) \(total == 1 ? "file" : "files") on this Mac. Check Finder to avoid duplicates."
    }
}

#if VENDOR_BETA
// Keep the concrete cause from engine.transfer_error_detail after a partial save.
// Its generic retry instructions could lead to a second copy of the saved files.
func vivoSaveFailureReason(_ detail: String?) -> String? {
    guard let detail else { return nil }
    for cause in ["Not enough free disk space.", "磁盘空间不足。",
                  "File access was denied.", "文件访问被拒绝。",
                  "The save folder is unavailable.", "保存文件夹不可用。",
                  "The connection timed out.", "连接超时。",
                  "The other device closed the connection.", "对方设备断开了连接。",
                  "Could not reach the other device.", "无法连接到对方设备。",
                  "The other device sent invalid or unsupported file information.", "对方发送的文件信息无效或暂不支持。"] {
        if detail.hasPrefix(cause) { return cause }
    }
    return nil
}

enum VivoRequestStatus: String {
    case connecting, sent, accepted, declined, busy
    case phoneBusy = "phone_busy"
    case phoneCloudBusy = "phone_cloud_busy"
    case phoneAuthFailed = "phone_auth_failed"
    case expired, refused, permission, timeout, closed, cancelled, unexpected, mismatch, invalid, unavailable
    case noReply = "no_reply"

    var isPending: Bool { self == .connecting || self == .sent }

    @MainActor var message: String {
        switch self {
        case .connecting: L("Connecting…", "正在连接…")
        case .sent: L("Request sent. Check your device for a prompt.", "已发送请求，请查看设备是否出现确认提示。")
        case .accepted: L("Device agreed. Pairing and file transfer are not available yet.", "设备已同意，暂不支持后续配对和文件传输。")
        case .declined: L("The recipient declined the connection request.", "对方拒绝了连接请求。")
        case .busy: L("Another request is pending on this Mac.", "这台 Mac 正在处理另一个请求。")
        case .phoneBusy: L("The device is busy. Try again later.", "对方设备正忙，请稍后再试。")
        case .phoneCloudBusy: L("The device is busy with a cloud transfer. Try again later.", "对方设备正在进行云传输，请稍后再试。")
        case .phoneAuthFailed: L("Authentication failed on the device.", "对方设备提示认证失败。")
        case .expired: L("Device expired. Reopen the picker.", "设备已过期，请重新打开设备列表。")
        case .refused: L("Connection refused. Open PC sharing on your device.", "连接被拒绝，请在设备上打开连接电脑的页面。")
        case .permission: L("Check Local Network access in System Settings.", "请在系统设置中检查本地网络权限。")
        case .timeout: L("Connection timed out.", "连接超时。")
        case .noReply: L("No reply within 35 seconds.", "35 秒内没有收到回复。")
        case .closed: L("Connection closed without a reply.", "连接已关闭，未收到回复。")
        case .cancelled: L("Stopped waiting.", "已停止等待。")
        case .unexpected, .mismatch, .invalid: L("Could not verify the reply.", "无法确认设备的回复。")
        case .unavailable: L("Connection unavailable. Check Wi-Fi.", "无法连接，请检查 Wi-Fi。")
        }
    }
}
#endif
