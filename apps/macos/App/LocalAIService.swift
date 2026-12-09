import Foundation

enum LocalAIService {
    private static var workerBundleURL: URL {
        Bundle.main.bundleURL.appendingPathComponent("Contents/XPCServices/LocalAI.xpc",
                                                    isDirectory: true)
    }

    static var isAvailable: Bool {
        FileManager.default.isExecutableFile(atPath: workerBundleURL
            .appendingPathComponent("Contents/MacOS/LocalAI").path)
    }

    static func integrationVersions() async throws -> AIIntegrationVersions {
        guard isAvailable else { return .unavailable }
        return try await send(LocalAIRequest<AIIntegrationVersions>()) { worker, finish in
            worker.integrationVersions { data in
                guard let data, data.count <= 4096,
                      let versions = try? JSONDecoder().decode(AIIntegrationVersions.self, from: data) else {
                    finish(.failure(LocalAIError.invalidResponse))
                    return
                }
                finish(.success(versions))
            }
        }
    }

    static func installCodexSkill(update: Bool) async throws -> CodexSkillInstallStatus {
        let request = LocalAIRequest<CodexSkillInstallStatus>()
        return try await send(request) { worker, finish in
            let receive: (Int) -> Void = { rawStatus in
                guard let status = CodexSkillInstallStatus(rawValue: rawStatus) else {
                    finish(.failure(LocalAIError.invalidResponse))
                    return
                }
                finish(.success(status))
            }
            if update { worker.updateCodexSkill(reply: receive) }
            else { worker.installCodexSkill(reply: receive) }
        }
    }

    static func checkConfiguration(model: URL?) async throws {
        let request = LocalAIRequest<Void>()
        try await send(request) { worker, finish in
            worker.checkConfiguration(model: model) { status in
                if status == 0 {
                    finish(.success(()))
                } else {
                    finish(.failure(LocalAIError(rawValue: status) ?? LocalAIError.failed))
                }
            }
        }
    }

    static func ask(archive: URL, model: URL?, question: String) async throws -> LocalAIAnswer {
        let request = LocalAIRequest<LocalAIAnswer>()
        return try await send(request) { worker, finish in
            worker.ask(archive: archive, model: model, question: question) { data, status in
                guard status == 0 else {
                    finish(.failure(LocalAIError(rawValue: status) ?? LocalAIError.failed))
                    return
                }
                guard let data, data.count <= 512 * 1024,
                      let answer = try? JSONDecoder().decode(LocalAIAnswer.self, from: data) else {
                    finish(.failure(LocalAIError.invalidResponse))
                    return
                }
                finish(.success(answer))
            }
        }
    }

    private static func send<Value>(
        _ request: LocalAIRequest<Value>,
        _ message: (LocalAIWorkerProtocol, @escaping (Result<Value, Error>) -> Void) -> Void
    ) async throws -> Value {
        return try await withTaskCancellationHandler {
            try await request.run(message)
        } onCancel: {
            request.finish(.failure(CancellationError()))
        }
    }
}

/// One XPC connection per request. Invalidating it also tells the worker to stop a pending query.
private final class LocalAIRequest<Value>: @unchecked Sendable {
    private let lock = NSLock()
    private var connection: NSXPCConnection?
    private var completion: CheckedContinuation<Value, Error>?
    private var finished = false

    func run(
        _ message: (LocalAIWorkerProtocol, @escaping (Result<Value, Error>) -> Void) -> Void
    ) async throws -> Value {
        try await withCheckedThrowingContinuation { continuation in
            lock.lock()
            guard !finished else {
                lock.unlock()
                continuation.resume(throwing: CancellationError())
                return
            }
            let connection = NSXPCConnection(serviceName: localAIServiceName)
            self.connection = connection
            completion = continuation
            connection.remoteObjectInterface = NSXPCInterface(with: LocalAIWorkerProtocol.self)
            connection.invalidationHandler = { [weak self] in
                self?.finish(.failure(LocalAIError.unavailable))
            }
            connection.interruptionHandler = { [weak self] in
                self?.finish(.failure(LocalAIError.unavailable))
            }
            connection.resume()
            lock.unlock()

            let worker = connection.remoteObjectProxyWithErrorHandler { [weak self] _ in
                self?.finish(.failure(LocalAIError.unavailable))
            } as? LocalAIWorkerProtocol
            guard let worker else {
                finish(.failure(LocalAIError.unavailable))
                return
            }
            message(worker) { [weak self] result in
                self?.finish(result)
            }
        }
    }

    func finish(_ result: Result<Value, Error>) {
        lock.lock()
        guard !finished else {
            lock.unlock()
            return
        }
        finished = true
        let continuation = completion
        let connection = connection
        completion = nil
        self.connection = nil
        lock.unlock()
        connection?.invalidate()
        continuation?.resume(with: result)
    }
}
