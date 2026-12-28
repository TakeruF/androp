// SPDX-License-Identifier: GPL-3.0-only
import Foundation
import Testing
@testable import anDropIdentity

struct SettingsNavigationTests {
    @Test func updateTimestampNeverReadsAsAFutureCheck() {
        let checked = Date(timeIntervalSince1970: 1_800_000_000)
        for offset in [-0.25, 0, 0.1, 4.9] {
            let frame = checked.addingTimeInterval(offset)
            #expect(updateCheckTimeLabel(checkedAt: checked, now: frame, chinese: true) == "刚刚检查过更新")
            #expect(updateCheckTimeLabel(checkedAt: checked, now: frame, chinese: false) == "Checked just now")
        }
        let later = checked.addingTimeInterval(180)
        #expect(updateCheckTimeLabel(checkedAt: checked, now: later, chinese: true).contains("前"))
        #expect(updateCheckTimeLabel(checkedAt: checked, now: later, chinese: false).contains("ago"))
    }

    @Test func developerPaneIsLastAndSearchable() {
        #expect(SettingsPane.allCases.last == .developer)
        #expect(SettingsSection.developerMode.pane == .developer)
        for term in ["developer mode", "开发者", "调试", "engine"] {
            #expect(SettingsSection.matches(term, updatesAvailable: false) == [.developerMode])
        }
    }

    @Test func registrationSearchAndHistory() {
        for query in ["qr", "小米账号", "70036", "扫码", "xiaomi login"] {
            #expect(SettingsSection.matches(query, updatesAvailable: true) == [.xiaomiAccount])
        }
        #expect(SettingsPane.allCases == [.general, .transfers, .devices, .help, .developer])
        #expect(SettingsSection.xiaomiAccount.pane == .transfers)
        #expect(SettingsSection.matches("传输 扫码", updatesAvailable: true) == [.xiaomiAccount])
        #expect(SettingsSection.matches("Transfers QR", updatesAvailable: true) == [.xiaomiAccount])
        #expect(SettingsSection.matches("QR", updatesAvailable: true, xiaomiAvailable: false).isEmpty)
        #expect(SettingsSection.matches("小米互传", updatesAvailable: true, xiaomiAvailable: false) == [.requests])
        var nav = SettingsNavigation()
        nav.select(.transfers)
        nav.select(SettingsSection.xiaomiAccount.pane)
        nav.back()
        #expect(nav.pane == .general)
        nav.forward()
        #expect(nav.pane == .transfers)
    }

    @Test func navigationKeepsHistoryOnlyWhenChangingPages() {
        var nav = SettingsNavigation()
        nav.back()
        nav.forward()
        #expect(nav.pane == .general)
        #expect(!nav.canGoBack && !nav.canGoForward)
        nav.select(.transfers)
        nav.select(.help)
        nav.back()
        nav.select(.transfers)
        #expect(nav.canGoForward)
        nav.forward()
        #expect(nav.pane == .help)
        nav.back()
        nav.back()
        #expect(nav.pane == .general && !nav.canGoBack)
        nav.select(.devices)
        #expect(!nav.canGoForward)
        nav.forward()
        #expect(nav.pane == .devices)
    }

    @Test func indexesBothLanguagesAndOnlyAvailableControls() {
        #expect(SettingsSection.matches("  Finder  扩展 ", updatesAvailable: true) == [.finder])
        #expect(SettingsSection.matches("LIVE photos", updatesAvailable: true) == [.photos])
        #expect(SettingsSection.matches("调查", updatesAvailable: false) == [.compatibility])
        #expect(SettingsSection.matches("通用 更新", updatesAvailable: true) == [.updates])
        #expect(SettingsSection.updates.pane == .general)
        #expect(SettingsSection.matches("帮助 关于", updatesAvailable: true) == [.version])
        #expect(SettingsSection.matches("Help privacy", updatesAvailable: true) == [.version])
        #expect(SettingsSection.matches("帮助 兼容表", updatesAvailable: true) == [.compatibility])
        #expect(SettingsSection.matches("帮助 诊断", updatesAvailable: true) == [.support])
        #expect(SettingsSection.matches("update", updatesAvailable: false).isEmpty)
        #expect(SettingsSection.matches("   ", updatesAvailable: true).isEmpty)
        #expect(SettingsSection.matches("unrelated", updatesAvailable: true).isEmpty)
        for section in SettingsSection.allCases {
            for title in [section.labels.en, section.labels.zh] {
                #expect(SettingsSection.matches(title, updatesAvailable: true, vivoSuiteAvailable: true).contains(section))
            }
        }
    }
}
