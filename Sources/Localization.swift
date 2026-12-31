// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import Foundation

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
@MainActor func L(_ english: String, _ chinese: String) -> String {
    // The original compatibility UI uses Downloads as its destination. The
    // integrated host chooses the save folder and prompts only when needed.
    #if XIAOMI_DEV
    if english == "Receive in Downloads?" {
        return appLanguage() == "zh" ? "接收同账号设备发来的文件？" : "Receive files from your Xiaomi device?"
    }
    #endif
    return appLanguage() == "zh" ? chinese : english
}

@MainActor func fileCountLabel(_ count: Int) -> String {
    L("\(count) \(count == 1 ? "file" : "files")", "\(count) 个文件")
}

func updateCheckTimeLabel(checkedAt date: Date, now: Date, chinese: Bool) -> String {
    // Sparkle can finish just after SwiftUI takes the timestamp for this frame.
    guard now.timeIntervalSince(date) >= 5 else {
        return chinese ? "刚刚检查过更新" : "Checked just now"
    }
    let format = RelativeDateTimeFormatter()
    format.locale = Locale(identifier: chinese ? "zh-Hans" : "en")
    let time = format.localizedString(for: date, relativeTo: now)
    return chinese ? "上次检查于 \(time)" : "Last checked \(time)"
}

/// Only fixed failure codes cross the share extension boundary.
enum ShareFailure: String {
    case empty, read, livePhoto, access, handoff

    @MainActor var message: String {
        switch self {
        case .empty: L("Choose files to share. Text and links are not supported.", "请选择文件，不支持分享文本或链接。")
        case .read: L("Couldn’t read the file. Try sending it from anDrop.", "无法读取文件，请尝试从 anDrop 发送。")
        case .livePhoto: L("Export the original photo and video, then send both.", "请导出实况照片的原始照片和视频，再一起发送。")
        case .access: L("Couldn’t access the files. Share them again.", "无法访问文件，请重新共享。")
        case .handoff: L("Open anDrop, then share the files again.", "请打开 anDrop，然后重新共享文件。")
        }
    }
}
