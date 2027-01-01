// swift-tools-version: 6.2
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import PackageDescription

let package = Package(
    name: "anDropIdentity",
    platforms: [.macOS(.v14)],
    targets: [
        .target(name: "anDropIdentity", path: "Sources", exclude: ["XiaomiAccount.swift", "LicenseInfo.swift", "XiaomiService.swift", "XiaomiUnified.swift", "XiaomiSharing.swift", "VivoSuiteService.swift", "SettingsView.swift", "xiaomi_link.py", "xiaomi_identity.py", "AppUpdates.swift", "BrandLogos.swift", "FileIcons.swift", "LivePhotoConverter.swift", "main.swift", "ShareViewController.swift", "engine.py", "union_sender.py", "union_probe.py", "honor_mta_formats.py", "vivo_pc_formats.py", "ble_trace.py", "android_files.py", "sandbox_files.py", "huawei_runtime.py", "huawei_tcp.py", "received_files.py", "motion_photos.py", "live_photo_archives.py", "file_types.py", "peer_metadata.py", "photo_preview.py", "discovery.py", "network_routes.py", "honor_ble.py", "honor_contact.py", "honor_discovery.py", "honor_native.py", "lyra_account_auth.py", "lyra_account_binding.py", "lyra_account_codec.py", "lyra_account_session.py", "lyra_account_sender.py", "lyra_control.py", "lyra_discovery.py", "lyra_express.py", "lyra_incoming_batch.py", "lyra_lane.py", "lyra_listen.py", "lyra_receiver.py", "lyra_routes.py", "lyra_sender.py", "lyra_session.py", "vendor_lab.py", "vivo_archive.py", "vivo_connbase.py", "vivo_discovery.py", "vivo_native.py", "vivo_pc.py", "vivo_receive.py", "vivo_request.py", "vivo_send.py", "vivo_srp.py", "vivo_pc_upload.py", "lyra_account_link.py", "wire_trace.py", "__pycache__"], sources: ["HuaweiLANDiscovery.swift", "XiaomiDelivery.swift", "XiaomiInbox.swift", "XiaomiGuestPicker.swift", "VivoSuite.swift", "VivoSuiteProtocol.swift", "SettingsNavigation.swift", "XiaomiLink.swift", "XiaomiLinkKeychain.swift", "FileAccess.swift", "FinderReveal.swift", "FinderSharing.swift", "Peer.swift", "ReceiveAccessPolicy.swift", "TransferProgress.swift", "Diagnostics.swift", "DeveloperTrace.swift", "Localization.swift", "SharedFileStaging.swift", "PhotosImporter.swift"]),
        .testTarget(name: "anDropIdentityTests", dependencies: ["anDropIdentity"], path: "tests/swift")
    ]
)
