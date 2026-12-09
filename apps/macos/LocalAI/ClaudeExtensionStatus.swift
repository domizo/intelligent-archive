import Darwin
import Foundation

enum ClaudeExtensionStatus {
    private static let extensionName = "intelligent-archive"
    // The locally distributed MCPB keeps this Claude ID across releases.
    private static let installedDirectories = [
        "Library", "Application Support", "Claude", "Claude Extensions",
        "local.mcpb.intelligent-archive.intelligent-archive",
    ]
    private static let directoryFlags = O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC
    private static let maximumManifestSize = 64 * 1024

    static func status(in home: URL, bundle: Bundle) -> AIIntegrationVersionStatus {
        status(in: home, bundledManifest: bundle.url(forResource: "ClaudeExtension", withExtension: "json",
                                                      subdirectory: "LocalAI"))
    }

    static func status(in home: URL, bundledManifest: URL?) -> AIIntegrationVersionStatus {
        guard let bundledManifest, bundledManifest.isFileURL,
              let bundled = version(at: bundledManifest.path, relativeTo: AT_FDCWD) else {
            return .unavailable
        }
        let installed: AIIntegrationReleaseVersion?
        let state: AIIntegrationVersionState
        switch installedManifest(in: home) {
        case .missing:
            installed = nil
            state = .notInstalled
        case .unknown:
            installed = nil
            state = .unknown
        case let .valid(version):
            installed = version
            if version < bundled {
                state = .updateAvailable
            } else {
                state = version == bundled ? .current : .newerInstalled
            }
        }
        return AIIntegrationVersionStatus(installedVersion: installed?.rawValue, bundledVersion: bundled.rawValue,
                                          state: state)
    }

    private enum InstalledManifest {
        case missing
        case unknown
        case valid(AIIntegrationReleaseVersion)
    }

    private static func installedManifest(in home: URL) -> InstalledManifest {
        guard home.isFileURL else { return .unknown }
        var directory = open(home.path, directoryFlags)
        guard directory >= 0 else { return .unknown }
        defer { close(directory) }
        for component in installedDirectories {
            let child = openat(directory, component, directoryFlags)
            guard child >= 0 else { return errno == ENOENT ? .missing : .unknown }
            close(directory)
            directory = child
        }
        // A directory can exist while Claude is installing or removing its extension.
        // Only a validated manifest permits an upgrade.
        guard let installed = version(at: "manifest.json", relativeTo: directory) else { return .unknown }
        return .valid(installed)
    }

    private struct Manifest: Decodable {
        let name: String
        let version: String
    }

    private static func version(at path: String, relativeTo directory: Int32) -> AIIntegrationReleaseVersion? {
        let descriptor = openat(directory, path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
        guard descriptor >= 0 else { return nil }
        let file = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
        var metadata = stat()
        guard fstat(descriptor, &metadata) == 0, metadata.st_mode & S_IFMT == S_IFREG,
              metadata.st_size > 0, metadata.st_size <= maximumManifestSize,
              let bytes = try? file.read(upToCount: maximumManifestSize + 1), bytes.count == metadata.st_size,
              let manifest = try? JSONDecoder().decode(Manifest.self, from: bytes), manifest.name == extensionName else {
            return nil
        }
        return AIIntegrationReleaseVersion(manifest.version)
    }
}
