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
@MainActor func L(_ english: String, _ chinese: String) -> String { appLanguage() == "zh" ? chinese : english }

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
