// SPDX-License-Identifier: GPL-3.0-only
// The child inherits our sandbox. Only the parent holds the other pipe ends.
import Foundation
import Darwin

nonisolated final class XiaomiService: @unchecked Sendable {
    private let lock = NSLock()
    private var child: Process?
    private var input: FileHandle?
    private var output: FileHandle?
    private let executable: URL
    private let directory: URL

    init(executable: URL? = nil, directory: URL? = nil) {
        self.executable = executable ?? Bundle.main.bundleURL.appendingPathComponent("Contents/MacOS/anDropMi")
        self.directory = directory ?? FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("anDrop/Mi")
    }

    func snapshot() throws -> XiaomiSnapshot { try call("service.snapshot") }
    func login() throws { let _: Bool = try call("login") }
    func enrollMac() throws {
        let ok: Bool = try call("identity.enroll")
        guard ok else { throw XiaomiProblem.failed }
    }
    func selectMac(_ native: Bool) throws {
        let ok: Bool = try call("identity.select", ["mode": native ? "macbook" : "pad"])
        guard ok else { throw XiaomiProblem.failed }
    }
    func decide(_ id: String, accept: Bool) throws {
        let ok: Bool = try call("decide", ["id": id, "accept": accept])
        if !ok { throw XiaomiProblem.failed }
    }

    private struct Reply<T: Decodable>: Decodable {
        let version: Int
        let ok: Bool
        let result: T?
    }

    func submit(_ target: XiaomiDevice, files: [URL]) throws -> [String] {
        guard !files.isEmpty, files.allSatisfy({ url in
            guard url.isFileURL, let values = try? url.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey])
            else { return false }
            return values.isRegularFile == true && values.isSymbolicLink == false && FileManager.default.isReadableFile(atPath: url.path)
        }) else { throw XiaomiProblem.invalidFile }
        // 不使用历史记录、名称或 IP 复用已经离线的设备。
        guard try snapshot().recipients().contains(target) else { throw XiaomiProblem.offline }
        try Task.checkCancellation()
        let reply: XiaomiBatch
        do {
            reply = try call("mishare.send", ["target": target.device_id, "paths": files.map(\.path)])
        } catch XiaomiProblem.failed { throw XiaomiProblem.failed }
        catch { throw XiaomiProblem.uncertain }
        try reply.validate(count: files.count)
        return reply.transfer_ids
    }

    func progress(_ ids: [String], cancelling: Bool = false) throws -> XiaomiProgress {
        // A cancellation is a request, never a result. Read back every file's
        // actual state, including any that finished since the previous poll.
        let method = cancelling ? "mishare.cancel_pending" : "mishare.transfers"
        let rows: [XiaomiProgress.Row] = try call(method, ["ids": ids])
        return try XiaomiProgress.read(rows, for: ids)
    }

    private func call<T: Decodable>(_ method: String, _ params: [String: Any] = [:]) throws -> T {
        var request = try JSONSerialization.data(withJSONObject: ["version": 1, "method": method, "params": params])
        request.append(10)
        guard request.count < 1_048_576 else { throw XiaomiProblem.invalidFile }
        let data = try exchange(request, timeout: method == "mishare.send" ? 120 : 20)
        guard let reply = try? JSONDecoder().decode(Reply<T>.self, from: data), reply.version == 1
        else { throw XiaomiProblem.incompatible }
        guard reply.ok, let result = reply.result else { throw XiaomiProblem.failed }
        return result
    }

    private func exchange(_ request: Data, timeout: Int) throws -> Data {
        lock.lock()
        defer { lock.unlock() }
        // A stale refresh queued behind stop() must not restart the helper.
        try Task.checkCancellation()
        do {
            if child?.isRunning != true {
                let process = Process()
                process.executableURL = executable
                process.arguments = [directory.path, FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask)[0].path]
                let up = Pipe(), down = Pipe()
                process.standardInput = up
                process.standardOutput = down
                process.standardError = FileHandle.nullDevice
                try process.run()
                child = process
                input = up.fileHandleForWriting
                output = down.fileHandleForReading
                _ = fcntl(up.fileHandleForWriting.fileDescriptor, F_SETNOSIGPIPE, 1)
            }
            guard let input, let output else { throw XiaomiProblem.unavailable }
            try input.write(contentsOf: request)
            var data = Data()
            var poller = pollfd(fd: output.fileDescriptor, events: Int16(POLLIN), revents: 0)
            while data.count <= 8 * 1024 * 1024 {
                let count = poll(&poller, 1, Int32(timeout * 1000))
                if count < 0 && errno == EINTR { continue }
                guard count > 0 else { break }
                let bytes = output.availableData
                if bytes.isEmpty { break }
                data.append(bytes)
                if data.last == 10 { return data }
            }
            throw XiaomiProblem.unavailable
        } catch {
            closeChild()
            throw XiaomiProblem.unavailable
        }
    }

    private func closeChild() {
        try? input?.close()
        if let child, child.isRunning {
            child.terminate()
            child.waitUntilExit()
        }
        try? output?.close()
        input = nil
        output = nil
        child = nil
    }
    func stop(erase: Bool) throws {
        lock.lock()
        defer { lock.unlock() }
        closeChild()
        if erase && FileManager.default.fileExists(atPath: directory.path) {
            try FileManager.default.removeItem(at: directory)
        }
    }
}
