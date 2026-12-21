// swift-tools-version: 6.2
// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import PackageDescription

let identityExcluded = ["AppUpdates.swift", "BrandLogos.swift", "FileIcons.swift", "HuaweiLANDiscovery.swift", "TransferTrial.swift", "transfer_trial.py", "union_probe.py", "union_sender.py", "direct_receive.py", "native_discovery.py", "lyra_transfer.py", "lyra_receive.py", "lyra_advertise.py", "lyra_channel.py", "lyra_kcp.py", "honor_native.py", "honor_contact.py", "vivo_native.py", "vivo_request.py", "vivo_vdfs.py", "vivo_receive.py", "vivo_apple.py", "LivePhotoConverter.swift", "main.swift", "ShareViewController.swift", "engine.py", "android_files.py", "sandbox_files.py", "huawei_runtime.py", "huawei_onehop.py", "huawei_tcp.py", "received_files.py", "motion_photos.py", "live_photo_archives.py", "file_types.py", "peer_metadata.py", "discovery.py", "network_routes.py", "vendor_lan.py", "vivo_discovery.py", "union_handoff.py", "vivo_pc.py", "vivo_pc_upload.py", "vivo_connbase.py", "vivo_srp.py", "honor_discovery.py", "honor_ble.py", "honor_route.py", "dtcp_preview.py", "huawei_dtcp.py", "huawei_ccmp.py", "huawei_nearby_p2p.py", "huawei_gatt.py", "huawei_nearby_probe.py", "honor_mta_formats.py", "vivo_pc_formats.py", "xiaomi_mta_formats.py", "trial_samples.py", "photo_preview.py", "honor_dtcp.py", "honor_dtcp_files.py", "lyra_discovery.py", "__pycache__"]
let identitySources = ["DirectWiFi.swift", "DirectContact.swift", "AdvertisementRotation.swift", "RadioTrialBeacon.swift", "FileAccess.swift", "FinderReveal.swift", "Peer.swift", "ReceiveAccessPolicy.swift", "TransferProgress.swift", "Diagnostics.swift", "DiagnosticTrace.swift", "Localization.swift", "SharedFileStaging.swift", "PhotosImporter.swift", "XiaomiLinkKeychain.swift", "XiaomiLink.swift"]

let package = Package(
    name: "anDropIdentity",
    platforms: [.macOS(.v14)],
    targets: [
        .target(name: "anDropIdentity", path: "Sources", exclude: identityExcluded, sources: identitySources),
        .target(
            name: "LAN",
            path: "Sources",
            exclude: identitySources + identityExcluded.filter { $0 != "HuaweiLANDiscovery.swift" },
            sources: ["HuaweiLANDiscovery.swift"],
            swiftSettings: [.defaultIsolation(MainActor.self), .define("VENDOR_BETA")]
        ),
        .testTarget(name: "LANTests", dependencies: ["LAN"], path: "tests/huawei_lan_swift"),
        .testTarget(name: "anDropIdentityTests", dependencies: ["anDropIdentity"], path: "tests/swift")
    ]
)
