// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import AppKit
import UniformTypeIdentifiers

#if PR4_MULTI_BETA
private let shareURLScheme = "androp-beta"
#else
private let shareURLScheme = "androp"
#endif

@objc(ShareViewController)
@MainActor final class ShareViewController: NSViewController {
    private var started = false

    // Zero can be interpreted as "no preferred size" by the host.
    override var preferredMinimumSize: NSSize { NSSize(width: 1, height: 1) }

    override func loadView() {
        preferredContentSize = preferredMinimumSize
        view = NSView(frame: NSRect(origin: .zero, size: preferredContentSize))
        view.alphaValue = 0
    }

    override func viewWillAppear() {
        super.viewWillAppear()
        startIfReady()
    }

    override func viewDidAppear() {
        super.viewDidAppear()
        // Some hosts attach the extension context late.
        startIfReady()
    }

    private func startIfReady() {
        guard !started, let context = extensionContext else { return }
        started = true
        Task { await share(context) }
    }

    private var containingApp: URL? {
        let bundle = Bundle(for: ShareViewController.self).bundleURL
        let app = bundle.deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        return bundle.pathExtension == "appex" && app.pathExtension == "app" ? app : nil
    }

    private static func report(_ failure: ShareFailure, to app: URL) async {
        guard let url = URL(string: "\(shareURLScheme)://share-failed/\(failure.rawValue)") else { return }
        let configuration = NSWorkspace.OpenConfiguration()
        configuration.activates = false
        _ = try? await NSWorkspace.shared.open([url], withApplicationAt: app, configuration: configuration)
    }

    private func share(_ context: NSExtensionContext) async {
        var urls: [URL] = []
        let app = containingApp
        func fail(_ failure: ShareFailure) async {
            // Finish cleanup and notify the containing app before cancellation
            // lets macOS terminate this extension.
            for url in urls { try? FileManager.default.removeItem(at: url.deletingLastPathComponent()) }
            if let app { await Self.report(failure, to: app) }
            context.cancelRequest(withError: NSError(
                domain: "com.takeruf.anDrop.Share", code: 1,
                userInfo: [NSLocalizedDescriptionKey: failure.message]
            ))
        }

        for item in context.inputItems as? [NSExtensionItem] ?? [] {
            for provider in item.attachments ?? [] {
                let livePhotoTypes = ["com.apple.live-photo-bundle", "com.apple.private.live-photo-bundle"]
                if let type = livePhotoTypes.first(where: { provider.hasItemConformingToTypeIdentifier($0) }) {
                    // The provider's URL may disappear when its callback returns.
                    // Copy both resources while access is valid, before dismissing
                    // Photos' share sheet. Bookmarks grant the host cache access.
                    let bundle: URL? = await withCheckedContinuation { continuation in
                        provider.loadFileRepresentation(forTypeIdentifier: type) { url, _ in
                            guard let url else { continuation.resume(returning: nil); return }
                            continuation.resume(returning: try? SharedFileStaging.copyLivePhoto(url))
                        }
                    }
                    guard let bundle else {
                        await fail(.livePhoto)
                        return
                    }
                    urls.append(bundle)
                    continue
                }
                let url: URL
                do {
                    url = try await SharedFileStaging.loadFile(from: provider)
                } catch {
                    await fail(.read)
                    return
                }
                urls.append(url)
            }
        }
        guard !urls.isEmpty else { await fail(.empty); return }
        var components = URLComponents(); components.scheme = shareURLScheme; components.host = "share"
        do { components.queryItems = try urls.map { URLQueryItem(name: "bookmark", value: try FileBookmarks.encode($0)) } }
        catch { await fail(.access); return }
        // Send grants only to this extension's containing app. Another installed
        // build (or another URL-scheme handler) must not receive the bookmarks.
        guard let url = components.url, let application = app else { await fail(.handoff); return }
        // Dismissing the host's share sheet restores its focus. Finish that
        // handoff before opening our recipient window, otherwise Finder can
        // immediately cover the window we just activated.
        let copies = urls
        context.completeRequest(returningItems: nil) { expired in
            guard !expired else {
                for copy in copies { try? FileManager.default.removeItem(at: copy.deletingLastPathComponent()) }
                return
            }
            Task { @MainActor in
                do {
                    _ = try await NSWorkspace.shared.open([url], withApplicationAt: application, configuration: NSWorkspace.OpenConfiguration())
                } catch {
                    for copy in copies { try? FileManager.default.removeItem(at: copy.deletingLastPathComponent()) }
                    await Self.report(.handoff, to: application)
                }
            }
        }
    }
}
