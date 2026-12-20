// swift-tools-version: 6.0
// SPDX-License-Identifier: GPL-3.0-only
import PackageDescription

// Keep radio and UI code out of the offline test process.
let package = Package(
    name: "UnionProbeTests",
    platforms: [.macOS(.v14)],
    targets: [
        .target(name: "ProbeCore", path: "Core"),
        .testTarget(name: "ProbeCoreTests", dependencies: ["ProbeCore"], path: "Tests")
    ]
)
