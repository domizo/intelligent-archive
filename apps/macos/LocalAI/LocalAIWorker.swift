import Darwin
import Foundation
import Security

@main
enum LocalAIWorker {
    static func main() {
        // An embedded service has a private launchd endpoint. Also require the
        // code hash of its enclosing app before accepting a file path.
        let app = Bundle.main.bundleURL.deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent()
        var code: SecStaticCode?
        guard SecStaticCodeCreateWithPath(app as CFURL, [], &code) == errSecSuccess, let code else { return }
        var info: CFDictionary?
        guard SecCodeCopySigningInformation(code, SecCSFlags(rawValue: kSecCSSigningInformation), &info)
                == errSecSuccess,
              let hash = (info as? [String: Any])?[kSecCodeInfoUnique as String] as? Data,
              hash.count == 20 else { return }
        let hexadecimal = hash.map { String(format: "%02x", $0) }.joined()
        let delegate = WorkerDelegate(requirement: "cdhash H\"\(hexadecimal)\"")
        let listener = NSXPCListener.service()
        listener.delegate = delegate
        withExtendedLifetime(delegate) {
            listener.resume()
        }
    }
}

private final class WorkerDelegate: NSObject, NSXPCListenerDelegate {
    let requirement: String

    init(requirement: String) {
        self.requirement = requirement
    }

    func listener(_ listener: NSXPCListener, shouldAcceptNewConnection connection: NSXPCConnection) -> Bool {
        let session = WorkerSession()
        connection.setCodeSigningRequirement(requirement)
        connection.exportedInterface = NSXPCInterface(with: LocalAIWorkerProtocol.self)
        connection.exportedObject = session
        connection.invalidationHandler = { [weak session] in session?.stop() }
        connection.interruptionHandler = { [weak session] in session?.stop() }
        connection.resume()
        return true
    }
}

private final class WorkerSession: NSObject, LocalAIWorkerProtocol {
    private let lock = NSLock()
    private var stopped = false
    private var job: Task<Void, Never>?

    func checkConfiguration(model: URL?, reply: @escaping (Int) -> Void) {
        do {
            try LocalAIRunner.checkConfiguration(model: model)
            reply(0)
        } catch let error as LocalAIError {
            reply(error.rawValue)
        } catch {
            reply(LocalAIError.failed.rawValue)
        }
    }

    func integrationVersions(reply: @escaping (Data?) -> Void) {
        let bundle = Bundle.main
        guard Self.isValid(bundle) else { reply(nil); return }
        let home = FileManager.default.homeDirectoryForCurrentUser
        let codex = Self.bundledCodexSkill(in: bundle).map { CodexSkillInstaller.status(package: $0, in: home) }
        let claude = ClaudeExtensionStatus.status(in: home, bundle: bundle)
        reply(try? JSONEncoder().encode(AIIntegrationVersions(codex: codex ?? .unavailable, claude: claude)))
    }

    func installCodexSkill(reply: @escaping (Int) -> Void) {
        changeCodexSkill(update: false, reply: reply)
    }

    func updateCodexSkill(reply: @escaping (Int) -> Void) {
        changeCodexSkill(update: true, reply: reply)
    }

    private func changeCodexSkill(update: Bool, reply: (Int) -> Void) {
        let bundle = Bundle.main
        guard Self.isValid(bundle), let package = Self.bundledCodexSkill(in: bundle) else {
            reply(CodexSkillInstallStatus.failed.rawValue)
            return
        }
        let home = FileManager.default.homeDirectoryForCurrentUser
        let status = update ? CodexSkillInstaller.update(package: package, in: home)
                            : CodexSkillInstaller.install(skill: package.skill, in: home)
        reply(status.rawValue)
    }

    private static func isValid(_ bundle: Bundle) -> Bool {
        var code: SecStaticCode?
        guard SecStaticCodeCreateWithPath(bundle.bundleURL as CFURL, [], &code) == errSecSuccess,
              let code else { return false }
        return SecStaticCodeCheckValidity(code, SecCSFlags(rawValue: kSecCSStrictValidate), nil) == errSecSuccess
    }

    private static func bundledCodexSkill(in bundle: Bundle) -> CodexSkillRelease? {
        guard let skillURL = CodexSkillPackage.resourceURL(in: bundle),
              let catalogueURL = CodexSkillPackage.catalogueURL(in: bundle),
              let skill = boundedResource(at: skillURL), let catalogue = boundedResource(at: catalogueURL) else { return nil }
        return CodexSkillRelease(skill: skill, catalogue: catalogue)
    }

    private static func boundedResource(at url: URL) -> Data? {
        let descriptor = open(url.path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK)
        guard descriptor >= 0 else { return nil }
        let file = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
        var metadata = stat()
        guard fstat(descriptor, &metadata) == 0, metadata.st_mode & S_IFMT == S_IFREG,
              metadata.st_size > 0, metadata.st_size <= CodexSkillPackage.maximumSize,
              let bytes = try? file.read(upToCount: CodexSkillPackage.maximumSize + 1),
              bytes.count == metadata.st_size else { return nil }
        return bytes
    }

    func ask(archive: URL, model: URL?, question: String, reply: @escaping (Data?, Int) -> Void) {
        lock.lock()
        guard !stopped, job == nil else {
            lock.unlock()
            reply(nil, LocalAIError.unavailable.rawValue)
            return
        }
        job = Task {
            do {
                let response = try await LocalAIRunner.ask(archive: archive, model: model, question: question)
                try Task.checkCancellation()
                reply(try JSONEncoder().encode(response), 0)
            } catch let error as LocalAIError {
                reply(nil, error.rawValue)
            } catch {
                reply(nil, LocalAIError.failed.rawValue)
            }
        }
        lock.unlock()
    }

    func stop() {
        lock.lock()
        stopped = true
        let pending = job
        lock.unlock()
        pending?.cancel()
    }
}
