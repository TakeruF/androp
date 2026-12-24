// swift-tools-version: 6.2
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import PackageDescription

let package = Package(
    name: "anDropIdentity",
    platforms: [.macOS(.v14)],
    targets: [
        .target(name: "anDropIdentity", path: "Sources", exclude: ["SettingsView.swift", "AppUpdates.swift", "BrandLogos.swift", "HuaweiLANDiscovery.swift", "LivePhotoConverter.swift", "main.swift", "ShareViewController.swift", "engine.py", "ble_trace.py", "android_files.py", "sandbox_files.py", "huawei_runtime.py", "huawei_tcp.py", "received_files.py", "motion_photos.py", "live_photo_archives.py", "file_types.py", "peer_metadata.py", "discovery.py", "network_routes.py", "__pycache__"], sources: ["SettingsNavigation.swift", "FileAccess.swift", "FinderReveal.swift", "FinderSharing.swift", "Peer.swift", "ReceiveAccessPolicy.swift", "TransferProgress.swift", "Diagnostics.swift", "DeveloperTrace.swift", "Localization.swift", "SharedFileStaging.swift", "PhotosImporter.swift"]),
        .testTarget(name: "anDropIdentityTests", dependencies: ["anDropIdentity"], path: "tests/swift")
    ]
)
