import Darwin
import Foundation

enum LocalAIRunner {
    private static let slot = RunSlot()

    /// Local builds embed both files in the private XPC service.
    static var isAvailable: Bool { runnerScript != nil && archiveCLI != nil }

    static func checkConfiguration(model: URL?) throws {
        _ = try configuration(model: model)
    }

    static func ask(archive: URL, model: URL? = nil, question: String) async throws -> LocalAIAnswer {
        guard archive.isFileURL, !question.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              question.utf8.count <= 16_384 else { throw LocalAIError.invalidQuestion }
        try Task.checkCancellation()
        let command = try configuration(model: model).command(archive: archive)
        let run = LocalAIRun()
        guard slot.claim(run) else { throw LocalAIError.busy }
        defer { slot.release() }
        let answer = try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { continuation in
                DispatchQueue.global(qos: .userInitiated).async {
                    continuation.resume(with: Result {
                        try run.execute(command, question: question)
                    })
                }
            }
        } onCancel: {
            run.stop()
        }
        try Task.checkCancellation()
        return answer
    }

    static func cancelAll() {
        slot.cancel()
    }

    private static var runnerScript: URL? {
        Bundle.main.url(forResource: "local_codex", withExtension: "py", subdirectory: "LocalAI")
    }

    private static var archiveCLI: URL? {
        let url = Bundle.main.bundleURL.appendingPathComponent("Contents/Helpers/aiarc")
        return FileManager.default.isExecutableFile(atPath: url.path) ? url : nil
    }

    private static func configuration(model: URL?) throws -> Configuration {
        guard let script = runnerScript, let archiveCLI else { throw LocalAIError.unavailable }
        let files = FileManager.default
        let home = files.homeDirectoryForCurrentUser
        let codexPath = "ChatGPT.app/Contents/Resources/codex-cli/bin/codex"
        let toolRoots = ["/opt/homebrew/bin", "/usr/local/bin"]
        guard let python = toolRoots.map({ "\($0)/python3" })
                .first(where: files.isExecutableFile(atPath:)) else { throw LocalAIError.runtimeMissing }
        let codexCandidates = ["/Applications", home.appendingPathComponent("Applications").path]
            .map { "\($0)/\(codexPath)" } + toolRoots.map { "\($0)/codex" }
        guard let codex = codexCandidates.first(where: files.isExecutableFile(atPath:)) else {
            throw LocalAIError.runtimeMissing
        }
        guard let llama = toolRoots.map({ "\($0)/llama-server" })
                .first(where: files.isExecutableFile(atPath:)) else { throw LocalAIError.runtimeMissing }
        let selection = model ?? home.appendingPathComponent(
            ".lmstudio/models/lmstudio-community/gpt-oss-20b-GGUF/gpt-oss-20b-MXFP4.gguf"
        )
        guard selection.isFileURL, (selection.host ?? "").isEmpty || selection.host == "localhost",
              selection.pathExtension.lowercased() == "gguf", !selection.path.contains("\0") else {
            throw LocalAIError.modelMissing
        }
        let resolvedModel = selection.resolvingSymlinksInPath()
        guard (try? resolvedModel.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile) == true,
              files.isReadableFile(atPath: resolvedModel.path) else { throw LocalAIError.modelMissing }
        return Configuration(
            python: URL(fileURLWithPath: python), script: script, model: resolvedModel,
            archiveCLI: archiveCLI, codex: codex, llama: llama,
            path: (toolRoots + ["/usr/bin", "/bin"]).joined(separator: ":")
        )
    }

    private struct Configuration {
        let python: URL
        let script: URL
        let model: URL
        let archiveCLI: URL
        let codex: String
        let llama: String
        let path: String

        func command(archive: URL) -> Command {
            Command(
                executable: python,
                arguments: ["-I", "-B", script.path, "--app-json",
                            "--model", model.path, "--aiarc", archiveCLI.path,
                            "--codex", codex, "--server", llama, "--", archive.path, "-"],
                environment: ["PATH": path, "LANG": "en_US.UTF-8"]
            )
        }
    }

    fileprivate struct Command: Sendable {
        let executable: URL
        let arguments: [String]
        let environment: [String: String]
    }
}

private final class RunSlot: @unchecked Sendable {
    private let lock = NSLock()
    private var active: LocalAIRun?

    func claim(_ run: LocalAIRun) -> Bool {
        lock.withLock {
            guard active == nil else { return false }
            active = run
            return true
        }
    }

    func release() {
        lock.withLock { active = nil }
    }

    func cancel() {
        lock.withLock { active }?.stop()
    }
}

/// Process operations run off the main actor. A lock makes launch and
/// cancellation mutually exclusive so an early cancellation cannot miss a
/// process that is about to start.
private final class LocalAIRun: @unchecked Sendable {
    private static let maximumOutput = 2 * 1024 * 1024

    private let lock = NSLock()
    private var process: Process?
    private var cancelled = false

    func stop() {
        lock.withLock {
            cancelled = true
            if let process, process.isRunning { process.terminate() }
        }
    }

    func execute(_ command: LocalAIRunner.Command, question: String) throws -> LocalAIAnswer {
        let process = Process()
        let input = Pipe()
        let output = Pipe()
        process.executableURL = command.executable
        process.arguments = command.arguments
        process.environment = command.environment
        process.standardInput = input
        process.standardOutput = output
        // The runner may include paths in diagnostics. Keep its diagnostics out
        // of the app log and report a localized, actionable error in the UI.
        process.standardError = FileHandle.nullDevice
        let writer = input.fileHandleForWriting
        let reader = output.fileHandleForReading
        defer {
            try? writer.close()
            try? reader.close()
        }
        // A cancelled subprocess can close stdin before the question is sent.
        // Let write report EPIPE instead of sending SIGPIPE to the app.
        guard fcntl(writer.fileDescriptor, F_SETNOSIGPIPE, 1) == 0 else {
            throw LocalAIError.failed
        }
        try lock.withLock {
            if cancelled { throw CancellationError() }
            do { try process.run() } catch { throw LocalAIError.failed }
            self.process = process
        }
        defer {
            if process.isRunning { process.terminate() }
            process.waitUntilExit()
            lock.withLock { self.process = nil }
        }

        var response = Data()
        do {
            try writer.write(contentsOf: Data(question.utf8))
            try writer.close()
            while let chunk = try reader.read(upToCount: 32768), !chunk.isEmpty {
                guard response.count + chunk.count <= Self.maximumOutput else {
                    throw LocalAIError.invalidResponse
                }
                response.append(chunk)
            }
        } catch {
            if lock.withLock({ cancelled }) { throw CancellationError() }
            if let failure = error as? LocalAIError { throw failure }
            throw LocalAIError.failed
        }
        process.waitUntilExit()
        if lock.withLock({ cancelled }) { throw CancellationError() }
        guard process.terminationStatus == 0 else { throw LocalAIError.failed }
        guard let decoded = try? JSONDecoder().decode(LocalAIAnswer.self, from: response),
              !decoded.answer.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              decoded.sources.count <= 128, decoded.sources.allSatisfy(\.isValid) else {
            throw LocalAIError.invalidResponse
        }
        return decoded
    }
}

private extension LocalAISource {
    var isValid: Bool {
        !path.isEmpty && path.utf8.count <= 4096 && !path.contains("\0") &&
            !path.contains("\\") && start >= 0 && end >= start &&
            path.split(separator: "/", omittingEmptySubsequences: false)
            .allSatisfy { !$0.isEmpty && $0 != "." && $0 != ".." }
    }
}
