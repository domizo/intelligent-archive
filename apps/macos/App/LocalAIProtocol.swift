import Foundation

let localAIServiceName = "dev.domizo.intelligentarchive.local-ai-worker"

@objc protocol LocalAIWorkerProtocol {
    func checkConfiguration(model: URL?, reply: @escaping (Int) -> Void)
    func ask(archive: URL, model: URL?, question: String, reply: @escaping (Data?, Int) -> Void)
    func integrationVersions(reply: @escaping (Data?) -> Void)
    func installCodexSkill(reply: @escaping (Int) -> Void)
    func updateCodexSkill(reply: @escaping (Int) -> Void)
}

enum CodexSkillInstallStatus: Int, Sendable {
    case installed = 0
    case alreadyInstalled = 1
    case conflict = 2
    case failed = 3
    case updated = 4
}

enum AIIntegrationVersionState: String, Codable, Sendable {
    case notInstalled, current, updateAvailable, newerInstalled, unknown, unavailable
}

struct AIIntegrationVersionStatus: Codable, Equatable, Sendable {
    let installedVersion: String?
    let bundledVersion: String?
    let state: AIIntegrationVersionState

    static let unavailable = Self(installedVersion: nil, bundledVersion: nil, state: .unavailable)
}

struct AIIntegrationVersions: Codable, Sendable {
    let codex: AIIntegrationVersionStatus
    let claude: AIIntegrationVersionStatus

    static let unavailable = Self(codex: .unavailable, claude: .unavailable)
}

struct AIIntegrationReleaseVersion: Comparable, Hashable, Sendable {
    let rawValue: String
    private let components: [UInt32]

    init?(_ string: String) {
        guard string.utf8.count <= 32 else { return nil }
        let parts = string.split(separator: ".", omittingEmptySubsequences: false)
        guard parts.count == 3 else { return nil }
        let numbers = parts.compactMap { UInt32($0) }
        guard numbers.count == 3, numbers.map({ String($0) }).joined(separator: ".") == string else { return nil }
        rawValue = string
        components = numbers
    }

    static func < (lhs: Self, rhs: Self) -> Bool {
        lhs.components.lexicographicallyPrecedes(rhs.components)
    }
}

enum CodexSkillPackage {
    static let maximumSize = 64 * 1024

    static func resourceURL(in bundle: Bundle) -> URL? {
        bundle.url(forResource: "SKILL", withExtension: "md", subdirectory: "LocalAI/CodexSkill")
    }

    static func catalogueURL(in bundle: Bundle) -> URL? {
        bundle.url(forResource: "releases", withExtension: "json", subdirectory: "LocalAI/CodexSkill")
    }
}

struct LocalAIAnswer: Codable, Sendable {
    let answer: String
    let sources: [LocalAISource]
}

struct LocalAISource: Codable, Equatable, Hashable, Sendable {
    let path: String
    let start: Int
    let end: Int
}

enum LocalAIError: Int, LocalizedError, Sendable {
    case unavailable = 1
    case runtimeMissing
    case invalidQuestion
    case failed
    case invalidResponse
    case busy
    case modelMissing

    var errorDescription: String? {
        switch self {
        case .unavailable:
            return "Could not connect to Local AI. Reopen the app with Local AI included."
        case .runtimeMissing:
            return "Install Python 3.10 or later and llama-server, then place ChatGPT.app in Applications. See the DMG for setup instructions."
        case .invalidQuestion:
            return "Your question can be up to 16,384 bytes."
        case .failed:
            return "Could not get an answer from Local AI. Check the model and try again."
        case .invalidResponse:
            return "Could not read the Local AI response."
        case .busy:
            return "The previous request is still stopping. Try again shortly."
        case .modelMissing:
            return "Could not load the model. Get gpt-oss-20b in LM Studio or use Choose Model… to select its GGUF file."
        }
    }
}
