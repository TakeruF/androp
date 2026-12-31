// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors
import Darwin
import Foundation

/// The helper reports a completed basename. Only the host holds the user's
/// save-folder grant. Keep both directories pinned throughout delivery.
nonisolated enum XiaomiInbox {
    static func deliver(name: String, from inbox: URL, to destination: URL) throws -> URL {
        guard !name.isEmpty, name != ".", name != "..",
              !name.utf8.contains(where: { $0 == 0 || $0 == 47 || $0 == 92 }) else {
            throw CocoaError(.fileReadInvalidFileName)
        }
        let from = try directory(inbox)
        defer { close(from) }
        let to = try directory(destination)
        defer { close(to) }
        let root = try attributes(from), folder = try attributes(to)
        guard root.st_dev != folder.st_dev || root.st_ino != folder.st_ino else {
            throw CocoaError(.fileWriteInvalidFileName)
        }

        // Never follow a link or wait for a pipe. The SDK may reuse this name
        // after delivery, so read the opened inode and only remove that inode.
        let source = openat(from, name, O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK | O_EXLOCK)
        guard source >= 0 else { throw failure() }
        defer { close(source) }
        let original = try attributes(source)
        guard original.st_mode & S_IFMT == S_IFREG, original.st_nlink == 1,
              original.st_uid == geteuid() else { throw CocoaError(.fileReadCorruptFile) }

        // Clone on APFS. Across volumes, copy to a hidden file in the target
        // directory so a short write can never publish a partial download.
        let temporary = ".anDrop-\(UUID().uuidString).part"
        let cloned = fclonefileat(source, to, temporary, 0) == 0
        let flags = O_WRONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK
        let output = cloned ? openat(to, temporary, flags)
            : openat(to, temporary, flags | O_CREAT | O_EXCL, 0o600)
        guard output >= 0 else {
            let error = failure()
            if cloned { unlinkat(to, temporary, 0) }
            throw error
        }
        var renamed = false
        defer {
            close(output)
            if !renamed { unlinkat(to, temporary, 0) }
        }
        if !cloned, fcopyfile(source, output, nil, UInt32(COPYFILE_DATA)) != 0 { throw failure() }
        try markDownload(output)
        guard fsync(output) == 0 else { throw failure() }
        let staged = try attributes(output)
        guard staged.st_size == original.st_size, matches(from, name, original),
              matches(to, temporary, staged) else { throw CocoaError(.fileReadCorruptFile) }

        let published = try publish(temporary, as: name, in: to, renamed: &renamed)
        // A successful commit must not be retried if cleanup alone fails.
        if matches(from, name, original) { unlinkat(from, name, 0) }
        return destination.appendingPathComponent(published, isDirectory: false)
    }

    private static func directory(_ url: URL) throws -> Int32 {
        guard url.isFileURL else { throw CocoaError(.fileReadUnsupportedScheme) }
        let fd = open(url.path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
        guard fd >= 0 else { throw failure() }
        return fd
    }

    private static func attributes(_ fd: Int32) throws -> stat {
        var result = stat()
        guard fstat(fd, &result) == 0 else { throw failure() }
        return result
    }

    private static func matches(_ directory: Int32, _ name: String, _ expected: stat) -> Bool {
        var current = stat()
        return fstatat(directory, name, &current, AT_SYMLINK_NOFOLLOW) == 0 &&
            current.st_mode & S_IFMT == S_IFREG && current.st_nlink == 1 &&
            current.st_dev == expected.st_dev && current.st_ino == expected.st_ino &&
            current.st_size == expected.st_size &&
            current.st_mtimespec.tv_sec == expected.st_mtimespec.tv_sec &&
            current.st_mtimespec.tv_nsec == expected.st_mtimespec.tv_nsec
    }

    private static func failure(_ code: Int32 = errno) -> POSIXError {
        POSIXError(POSIXErrorCode(rawValue: code) ?? .EIO)
    }

    private static func markDownload(_ fd: Int32) throws {
        // Preserve quarantine flags already set by the sandbox.
        let key = "com.apple.quarantine"
        if fgetxattr(fd, key, nil, 0, 0, 0) > 0 { return }
        let value = "0083;\(String(time(nil), radix: 16));anDrop;"
        guard fsetxattr(fd, key, value, value.utf8.count, 0, XATTR_CREATE) == 0 || errno == EEXIST
        else { throw failure() }
    }

    private static func publish(_ temporary: String, as name: String, in directory: Int32,
                                renamed: inout Bool) throws -> String {
        let ext = (name as NSString).pathExtension
        let suffix = ext.isEmpty ? "" : "." + ext
        let base = ext.isEmpty ? name : (name as NSString).deletingPathExtension
        var limited = false
        var attempt = 0
        while attempt < 10_000 {
            let index = attempt == 0 ? "" : " (\(attempt))"
            var candidate = attempt == 0 ? name : base + index + suffix
            if limited {
                // Preserve whole characters and the media extension. Try the
                // original first: APFS can store more than 255 UTF-8 bytes.
                let end = index + (suffix.utf8.count <= 240 ? suffix : "")
                let budget = 255 - end.utf8.count
                var prefix = ""
                for character in base {
                    if prefix.utf8.count + character.utf8.count > budget { break }
                    prefix.append(character)
                }
                candidate = (prefix.isEmpty ? "File" : prefix) + end
            }
            if renameatx_np(directory, temporary, directory, candidate, UInt32(RENAME_EXCL)) == 0 {
                renamed = true
                return candidate
            }
            if errno == ENOTSUP || errno == EINVAL {
                if linkat(directory, temporary, directory, candidate, 0) == 0 { return candidate }
            }
            switch errno {
            case EEXIST, EISDIR, ENOTEMPTY: attempt += 1
            case ENAMETOOLONG where !limited: limited = true
            default: throw failure()
            }
        }
        throw CocoaError(.fileWriteFileExists)
    }
}
