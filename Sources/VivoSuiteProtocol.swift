// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import Foundation

/// The complete surface of the helper outside App Sandbox. No argument may
/// ever name a job, a path or a command: both ends know the one service.
@objc(ANDVivoSuiteControl)
nonisolated protocol VivoSuiteControl {
    func status(reply: @escaping @Sendable (String) -> Void)
    func pause(reply: @escaping @Sendable (String) -> Void)
    func resume(reply: @escaping @Sendable (String) -> Void)
}

/// `absent` means there is nothing to stop or restore.
nonisolated enum VivoSuiteReply: String, Sendable {
    case running, stopped, absent, failed
}

nonisolated let vivoSuiteServiceSuffix = ".VivoPause"
