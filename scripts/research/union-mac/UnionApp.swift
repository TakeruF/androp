// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors
import SwiftUI

@main
struct UnionApp: App {
    var body: some Scene {
        Window("anDrop · BLE Check", id: "probe") {
            ProbeView()
        }
        .defaultSize(width: 650, height: 610)
        .windowResizability(.contentMinSize)
    }
}

private struct ProbeView: View {
    @State private var probe = Probe()
    @State private var chinese = Locale.preferredLanguages.first?.hasPrefix("zh") == true
    @State private var copied = false
    @State private var showReport = false

    private func t(_ en: String, _ zh: String) -> String { chinese ? zh : en }

    private var message: String {
        switch probe.scan {
        case .idle: return t("Ready to scan", "等待开始扫描")
        case .waiting:
            return probe.needsFocus
                ? t("Click this window to begin scanning.", "请点击本窗口以开始扫描。")
                : t("Preparing Bluetooth…", "正在准备蓝牙…")
        case .scanning: return t("Scanning · \(probe.duration - probe.elapsed) seconds left", "扫描中 · 还剩 \(probe.duration - probe.elapsed) 秒")
        case .cancelled: return t("Scan stopped. Scan again to check a device.", "已停止扫描。请重新扫描后再检查设备。")
        case .poweredOff: return t("Turn on Bluetooth and scan again.", "请打开蓝牙后重新扫描。")
        case .unauthorized: return t("Allow BLE Check in System Settings → Privacy & Security → Bluetooth, then retry.",
                                      "请在「系统设置 → 隐私与安全性 → 蓝牙」中允许 BLE Check，然后重试。")
        case .unsupported: return t("Bluetooth LE is unavailable on this Mac.", "此 Mac 不支持低功耗蓝牙。")
        case .unavailable: return t("Bluetooth is unavailable. Try again shortly.", "蓝牙暂不可用，请稍后重试。")
        case .completed: break
        }
        if let result = probe.comparison {
            if !result.receivedAnything {
                return t("No Bluetooth callbacks in either scan. Copy the report.", "两轮均未收到蓝牙回调。请复制报告。")
            }
            return t("Comparison complete. Copy the report.", "对比完成，请复制报告。")
        }
        if probe.sawFE35 != nil { return t("FE35 scan complete.", "FE35 扫描已完成。") }
        switch probe.check.step {
        case .idle:
            if probe.candidates.isEmpty { return t("No matches. Reopen nearby sharing on your phone and retry.", "未发现匹配设备。请重新开启手机的附近分享或互传后重试。") }
            if !probe.candidates.contains(where: { $0.evidence.has3331 }) {
                return t("Scan only. You can copy the report.", "仅发现无需连接的广播，可直接复制扫描报告。")
            }
            return t("Select your own 3331 device below.", "请在下方选择您自己的 3331 设备。")
        case .connecting: return t("Connecting…", "正在连接…")
        case .services: return t("Checking service 9955…", "正在检查服务 9955…")
        case .characteristics: return t("Checking 9954 and 9953…", "正在检查 9954 和 9953…")
        case .reading: return t("Reading status…", "正在读取状态…")
        case .success:
            if probe.check.selected?.labAdvertisement == true {
                let count = probe.check.service9955Count ?? 0
                return probe.check.status?.labResponse == true
                    ? t("Lab response matched. 9955 services: \(count).", "模拟响应匹配。9955 服务数量为 \(count)。")
                    : t("Lab signal, different response. 9955 services: \(count).", "检测到模拟广播，但响应不同。9955 服务数量为 \(count)。")
            }
            return t("Status read. File transfer was not tested.", "已读取状态。未测试文件传输。")
        case .missingService: return t("Service 9955 was absent.", "未发现服务 9955。")
        case .missingStatus: return t("Characteristic 9954 was absent.", "未发现特征 9954。")
        case .notReadable: return t("9954 cannot be read.", "9954 不支持读取。")
        case .invalidResponse: return t("9954 returned an unexpected format.", "9954 返回的格式无法识别。")
        case .cancelled: return t("Check cancelled.", "已取消检查。")
        case .disconnected: return t("Connection lost.", "连接已断开。")
        case .timeout: return t("Check timed out. Keep the phone unlocked and scan again.", "检查超时。请保持手机解锁后重新扫描。")
        case .failed: return t("Bluetooth check failed. Scan again to retry.", "蓝牙检查失败，请重新扫描后重试。")
        }
    }

    private func detail(_ evidence: RadioEvidence) -> String {
        let receiver = t(" receiver", " 接收端")
        var services: [String] = []
        if evidence.has3331 { services.append("3331") }
        if evidence.hasVivoShare { services.append("vivo Share") }
        if evidence.has3333 { services.append("3333" + (evidence.saw3333Receiver ? receiver : "")) }
        if evidence.has8181 { services.append("8181" + (evidence.saw8181Receiver ? receiver : "")) }
        if evidence.has8182 { services.append("8182" + (evidence.saw8182Receiver ? receiver : "")) }
        if evidence.has6667 { services.append("6667") }
        let summary = services.joined(separator: " + ")
        let brand = switch evidence.brand {
        case .other: t("Other", "其他")
        case .unknown: t("Unknown", "未知")
        default: t(evidence.brand.label + " family", evidence.brand.label + " 系列")
        }
        guard evidence.has3331 else {
            let hint = evidence.brand == .unknown ? "" : " · " + brand
            return summary + hint + t(" · Scan only", " · 仅扫描")
        }
        var fields = [summary, evidence.labAdvertisement ? "BLE Lab · " + brand : brand]
        if evidence.pairedLengthsInOneCallback {
            fields.append(evidence.sawRevisionOnePair ? "6 + 27 B · v1" : "6 + 27 B")
            if evidence.matchingPairInOneCallback { fields.append(t("Repeated token", "标记重复")) }
        } else {
            fields += [evidence.has6Bytes ? "6 B ✓" : "6 B —", evidence.has27Bytes ? "27 B ✓" : "27 B —"]
        }
        return fields.joined(separator: "   ·   ")
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Label(t("Bluetooth check 0.6", "蓝牙诊断 0.6"), systemImage: "antenna.radiowaves.left.and.right")
                    .font(.title2.weight(.semibold))
                Spacer()
                Picker("Language", selection: $chinese) {
                    Text("English").tag(false)
                    Text("中文").tag(true)
                }
                .labelsHidden().pickerStyle(.segmented).frame(width: 148)
            }
            HStack {
                Text(t("For the lab test, tap Compare in BLE Lab 0.5 first. Keep this window in front and the phone unlocked.",
                       "模拟测试请先在手机 BLE Lab 0.5 中点击 Compare。请保持本窗口在前台、手机解锁。"))
                    .fixedSize(horizontal: false, vertical: true)
                Spacer()
                Button(t("Compare Lab · 40 s", "对比测试 · 40 秒")) {
                    copied = false
                    probe.start(.compare)
                }
                .disabled(probe.busy)
                .help(t("Compares filtered and unfiltered scans. Only anonymous flags and test patterns are kept.",
                        "先按服务筛选再检查所有广播，仅保留匿名标记和模拟测试结果。"))
            }
            HStack {
                if probe.busy {
                    Button(t("Cancel", "取消")) { probe.cancel() }
                        .keyboardShortcut(.cancelAction)
                } else {
                    Button(t("Scan for 20 seconds", "扫描 20 秒")) {
                        copied = false
                        probe.start()
                    }
                    .buttonStyle(.borderedProminent)
                    Button(t("FE35 only · 20 s", "仅测 FE35 · 20 秒")) {
                        copied = false
                        probe.start(.fe35)
                    }
                    .help(t("Checks for FE35 service data across nearby advertisements. Saves only a yes/no result.",
                            "在附近广播中检查 FE35 服务数据。仅记录是否出现。"))
                }
                Text(message).foregroundStyle(.secondary).monospacedDigit()
                    .fixedSize(horizontal: false, vertical: true)
                Spacer()
                if probe.busy { ProgressView().controlSize(.small) }
            }
            if probe.scan == .scanning {
                ProgressView(value: Double(probe.elapsed), total: Double(probe.duration))
            }
            List {
                ForEach(probe.candidates.indices, id: \.self) { index in
                    let peer = probe.candidates[index]
                    Button {
                        probe.selection = index
                    } label: {
                        HStack(spacing: 12) {
                            Image(systemName: probe.selection == index ? "checkmark.circle.fill" : "circle")
                                .foregroundStyle(probe.selection == index ? Color.accentColor : .secondary)
                            VStack(alignment: .leading, spacing: 4) {
                                Text(verbatim: peer.name ?? t("Unnamed device", "未命名设备")).lineLimit(1)
                                Text(detail(peer.evidence)).font(.caption).foregroundStyle(.secondary)
                            }
                            Spacer()
                        }
                        .padding(.vertical, 5).contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .disabled(!probe.canSelect || !peer.evidence.has3331)
                }
            }
            .listStyle(.inset)
            .overlay {
                if let result = probe.comparison {
                    VStack(alignment: .leading, spacing: 8) {
                        Text(t("Lab patterns with 3331 · No connections", "含 3331 的模拟广播 · 不会连接设备"))
                        if probe.busy {
                            Text(result.phase + (probe.scan == .waiting ? t(" · Preparing", " · 准备中") :
                                (result.unfiltered ?? result.filtered).anyCallback ? t(" · Bluetooth data received", " · 已收到蓝牙数据") : t(" · Waiting for data", " · 等待蓝牙数据")))
                        }
                        Text(t("Filtered", "按服务筛选") + "   " + String(result.filtered.pairs.count) + " / 6")
                        Text(t("Unfiltered", "全部广播") + "   " + (result.unfiltered.map { String($0.pairs.count) + " / 6" } ?? "—"))
                    }
                } else if let seen = probe.sawFE35 {
                    Text(seen ? t("FE35 data seen · Device unknown", "检测到 FE35 数据 · 设备未知")
                              : t("No FE35 data seen", "暂未检测到 FE35 数据"))
                        .foregroundStyle(.secondary)
                } else if probe.candidates.isEmpty {
                    Text(t("No matching advertisements seen", "暂未检测到匹配的广播"))
                        .foregroundStyle(.secondary)
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: 9))
            .frame(minHeight: 130)
            if probe.truncated { Text(t("Showing the first 64 candidates.", "仅列出前 64 个候选设备。")) }
            HStack(spacing: 14) {
                Button(t("Connect and read once", "连接并读取一次")) {
                    copied = false
                    probe.readSelected()
                }
                .disabled(!probe.canCheck)
                Text(t("Only check a device you recognize. One status read per scan. No writes or transfers.",
                       "请仅检查您确认拥有的设备。每次扫描仅读取一次状态，不写入、不传输文件。"))
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            Divider()
            Text(t("Names stay on this screen. Reports omit identifiers, addresses and keys. Nothing is uploaded.",
                   "设备名仅显示在本窗口。报告不含设备标识、地址或密钥，不会自动上传。"))
                .foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            HStack {
                Button(t("Clear", "清除")) {
                    copied = false
                    probe.clear()
                }
                Spacer()
                if copied { Text(t("Copied", "已复制")).foregroundStyle(.secondary) }
                Button(t("Preview report", "预览报告")) { showReport = true }
                Button(t("Copy report", "复制报告")) {
                    guard let text = probe.report.json else { return }
                    NSPasteboard.general.clearContents()
                    copied = NSPasteboard.general.setString(text, forType: .string)
                }
            }
            .disabled(probe.busy || probe.scan == .idle)
        }
        .padding(22)
        .frame(minWidth: 600, minHeight: 530)
        .onDisappear { probe.clear() }
        .sheet(isPresented: $showReport) {
            VStack(alignment: .leading) {
                Text(t("Anonymous report", "匿名报告")).font(.headline)
                ScrollView {
                    Text(verbatim: probe.report.json ?? "—")
                        .font(.system(.body, design: .monospaced))
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                HStack {
                    Spacer()
                    Button(t("Done", "完成")) { showReport = false }.keyboardShortcut(.defaultAction)
                }
            }.padding(20).frame(width: 500, height: 420)
        }
    }
}
