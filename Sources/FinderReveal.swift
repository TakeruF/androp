// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import AppKit
import Carbon
import os

@MainActor
enum FinderReveal {
    private static let queue = DispatchQueue(label: "com.takeruf.anDrop.finder-reveal")
    nonisolated private static let logger = Logger(subsystem: "com.takeruf.anDrop", category: "FinderReveal")

    // Only reuse windows on the current desktop. Reusing a window on another
    // Space would take the user away from where they clicked.
    nonisolated static let scriptSource = """
    on revealFiles(folderGroups, windowBounds, visibleWindowIDs)
        repeat with folderGroup in folderGroups
            set folderPath to item 1 of folderGroup
            set selectedItems to {}
            repeat with filePath in items 2 thru -1 of folderGroup
                set end of selectedItems to (POSIX file (contents of filePath)) as alias
            end repeat
            set targetFolder to (POSIX file folderPath) as alias
            tell application "Finder"
                set matchingWindow to missing value
                repeat with candidateWindow in (get Finder windows)
                    if visibleWindowIDs contains (id of candidateWindow) then
                        try
                            if (target of candidateWindow as alias) is targetFolder then
                                set matchingWindow to candidateWindow
                                exit repeat
                            end if
                        end try
                    end if
                end repeat
                if matchingWindow is missing value then
                    set matchingWindow to make new Finder window to targetFolder
                    set bounds of matchingWindow to windowBounds
                end if
                set matchingWindowID to id of matchingWindow
                -- Finder can report an empty or stale application selection
                -- while inactive, even when this window highlights the files.
                -- Order the window on this desktop before activating Finder.
                set index of Finder window id matchingWindowID to 1
                activate
                set didSelect to false
                repeat with windowAttempt from 1 to 20
                    set index of Finder window id matchingWindowID to 1
                    if frontmost and (id of front Finder window) is matchingWindowID then
                        -- Use Finder's selection command to replace the old highlight.
                        set selection to {}
                        select selectedItems
                        -- Selection updates asynchronously, especially while a
                        -- notification is dismissing. Do not clear it again
                        -- while waiting for Finder to report the new highlight.
                        set didSelect to my waitForSelection(matchingWindowID, selectedItems)
                        exit repeat
                    end if
                    if windowAttempt < 20 then delay 0.1
                end repeat
                if not didSelect then error my selectionFailure(matchingWindowID, selectedItems) number -10000
            end tell
        end repeat
    end revealFiles

    on waitForSelection(windowID, expectedItems)
        repeat with selectionAttempt from 1 to 20
            if my windowHasExactSelection(windowID, expectedItems) then return true
            if selectionAttempt < 20 then delay 0.1
        end repeat
        return false
    end waitForSelection

    on windowHasExactSelection(windowID, expectedItems)
        tell application "Finder"
            if (id of front Finder window) is not windowID then return false
            set actualItems to selection as alias list
        end tell
        return my hasExactSelection(actualItems, expectedItems)
    end windowHasExactSelection

    on selectionFailure(windowID, expectedItems)
        tell application "Finder"
            set actualWindowID to id of front Finder window
            set finderIsFrontmost to frontmost
            set actualItems to selection as alias list
        end tell
        set actualPaths to {}
        repeat with actualItem in actualItems
            set end of actualPaths to POSIX path of (contents of actualItem)
        end repeat
        set expectedPaths to {}
        repeat with expectedItem in expectedItems
            set end of expectedPaths to POSIX path of (contents of expectedItem)
        end repeat
        return "FinderSelection targetWindow=" & windowID & "; frontWindow=" & actualWindowID & "; frontmost=" & finderIsFrontmost & "; actualCount=" & (count actualItems) & "; expectedCount=" & (count expectedItems) & "; aliasesMatch=" & my hasExactSelection(actualItems, expectedItems) & "; pathsMatch=" & my hasExactSelection(actualPaths, expectedPaths)
    end selectionFailure

    on hasExactSelection(actualItems, expectedItems)
        if (count actualItems) is not (count expectedItems) then return false
        repeat with expectedItem in expectedItems
            if actualItems does not contain (contents of expectedItem) then return false
        end repeat
        return true
    end hasExactSelection
    """

    nonisolated static func groups(for urls: [URL]) -> [[String]] {
        var result: [[String]] = []
        for url in urls where url.isFileURL {
            let folder = url.deletingLastPathComponent().path
            if let index = result.firstIndex(where: { $0.first == folder }) {
                result[index].append(url.path)
            } else {
                result.append([folder, url.path])
            }
        }
        return result
    }

    static func reveal(_ urls: [URL], on screen: NSScreen, completion: @escaping @MainActor @Sendable (Int?) -> Void) {
        let groups = groups(for: urls)
        guard !groups.isEmpty else { completion(-50); return }
        let frame = screen.visibleFrame
        let width = max(1, min(900, frame.width - 40)), height = max(1, min(600, frame.height - 40))
        let left = frame.midX - width / 2
        // Finder uses coordinates measured from the top of the main display.
        let top = (NSScreen.screens.first?.frame.maxY ?? 0) - frame.midY - height / 2
        let bounds = [left, top, left + width, top + height].map { Int32($0.rounded()) }
        // Window IDs are available without reading titles or capturing the screen.
        let windows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] ?? []
        let visibleWindowIDs = windows.compactMap { ($0[kCGWindowNumber as String] as? NSNumber)?.int32Value }
        queue.async {
            let errorCode = showFiles(groups: groups, bounds: bounds, visibleWindowIDs: visibleWindowIDs)
            Task { @MainActor in completion(errorCode) }
        }
    }

    nonisolated static func makeEvent(groups: [[String]], bounds: [Int32], visibleWindowIDs: [Int32]) -> NSAppleEventDescriptor {
        let folders = NSAppleEventDescriptor.list()
        for (index, group) in groups.enumerated() {
            let paths = NSAppleEventDescriptor.list()
            for (index, path) in group.enumerated() {
                paths.insert(NSAppleEventDescriptor(string: path), at: index + 1)
            }
            folders.insert(paths, at: index + 1)
        }
        let rectangle = NSAppleEventDescriptor.list()
        for (index, value) in bounds.enumerated() {
            rectangle.insert(NSAppleEventDescriptor(int32: value), at: index + 1)
        }
        let arguments = NSAppleEventDescriptor.list()
        arguments.insert(folders, at: 1)
        arguments.insert(rectangle, at: 2)
        let windows = NSAppleEventDescriptor.list()
        for (index, id) in visibleWindowIDs.enumerated() {
            windows.insert(NSAppleEventDescriptor(int32: id), at: index + 1)
        }
        arguments.insert(windows, at: 3)
        let event = NSAppleEventDescriptor(eventClass: AEEventClass(kASAppleScriptSuite),
                                          eventID: AEEventID(kASSubroutineEvent), targetDescriptor: nil,
                                          returnID: AEReturnID(kAutoGenerateReturnID), transactionID: AETransactionID(kAnyTransactionID))
        event.setParam(NSAppleEventDescriptor(string: "revealfiles"), forKeyword: AEKeyword(keyASSubroutineName))
        event.setParam(arguments, forKeyword: AEKeyword(keyDirectObject))
        return event
    }

    nonisolated private static func showFiles(groups: [[String]], bounds: [Int32], visibleWindowIDs: [Int32]) -> Int? {
        guard let script = NSAppleScript(source: scriptSource) else { return -50 }
        // Paths are data descriptors, never interpolated into executable script.
        var error: NSDictionary?
        script.executeAppleEvent(makeEvent(groups: groups, bounds: bounds, visibleWindowIDs: visibleWindowIDs), error: &error)
        if error == nil { return nil }
        let errorCode = error?[NSAppleScript.errorNumber] as? Int ?? -1
        // Keep a persistent error code without logging filenames or script data.
        logger.error("Finder reveal failed with AppleScript error \(errorCode)")
        if errorCode == -10000, let detail = error?[NSAppleScript.errorMessage] as? String,
           detail.hasPrefix("FinderSelection targetWindow=") {
            logger.error("\(detail, privacy: .public)")
        }
        return errorCode
    }
}
