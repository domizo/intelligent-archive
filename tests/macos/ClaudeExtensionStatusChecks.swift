import Darwin
import Foundation

@main
enum ClaudeExtensionStatusChecks {
    static func main() throws {
        let files = FileManager.default
        let scratch = files.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        let home = scratch.appendingPathComponent("home", isDirectory: true)
        let applicationSupport = home.appendingPathComponent("Library/Application Support/Claude", isDirectory: true)
        let extensions = applicationSupport.appendingPathComponent("Claude Extensions", isDirectory: true)
        let installed = extensions.appendingPathComponent("local.mcpb.intelligent-archive.intelligent-archive",
                                                         isDirectory: true)
        let manifest = installed.appendingPathComponent("manifest.json")
        let bundled = scratch.appendingPathComponent("bundled.json")
        try files.createDirectory(at: home, withIntermediateDirectories: true)
        defer { try? files.removeItem(at: scratch) }

        try makeManifest(version: "0.10.0", at: bundled)
        check(home, bundled, .notInstalled, installed: nil)

        try files.createDirectory(at: installed, withIntermediateDirectories: true)
        // A partially installed extension must not be mistaken for a clean install.
        check(home, bundled, .unknown, installed: nil)

        let settingsDirectory = applicationSupport.appendingPathComponent("Claude Extensions Settings",
                                                                          isDirectory: true)
        try files.createDirectory(at: settingsDirectory, withIntermediateDirectories: false)
        let config = settingsDirectory.appendingPathComponent("local.mcpb.intelligent-archive.intelligent-archive.json")
        let originalConfig = Data(#"{"archive_path":"/synthetic/example.aiarc"}"#.utf8)
        try originalConfig.write(to: config)

        try makeManifest(version: "0.9.9", at: manifest)
        check(home, bundled, .updateAvailable, installed: "0.9.9")
        try makeManifest(version: "0.10.0", at: manifest)
        check(home, bundled, .current, installed: "0.10.0")
        try makeManifest(version: "0.10.1", at: manifest)
        check(home, bundled, .newerInstalled, installed: "0.10.1")

        try makeManifest(name: "another-extension", version: "0.1.0", at: manifest)
        check(home, bundled, .unknown, installed: nil)
        try makeManifest(version: "0.10.0-beta", at: manifest)
        check(home, bundled, .unknown, installed: nil)

        try Data(repeating: 32, count: 64 * 1024 + 1).write(to: manifest)
        check(home, bundled, .unknown, installed: nil)
        try files.removeItem(at: manifest)
        try files.createSymbolicLink(at: manifest, withDestinationURL: bundled)
        check(home, bundled, .unknown, installed: nil)
        try files.removeItem(at: manifest)
        precondition(mkfifo(manifest.path, 0o600) == 0)
        check(home, bundled, .unknown, installed: nil)

        let otherExtensions = scratch.appendingPathComponent("elsewhere", isDirectory: true)
        try files.moveItem(at: extensions, to: otherExtensions)
        try files.createSymbolicLink(at: extensions, withDestinationURL: otherExtensions)
        check(home, bundled, .unknown, installed: nil)
        check(home, nil, .unavailable, installed: nil, bundledVersion: nil)
        let unchanged = try Data(contentsOf: config)
        precondition(unchanged == originalConfig, "extension settings changed during version detection")
        print("Claude extension status checks passed (12 cases)")
    }

    private static func makeManifest(name: String = "intelligent-archive", version: String, at url: URL) throws {
        let bytes = try JSONEncoder().encode(["name": name, "version": version])
        try bytes.write(to: url)
    }

    private static func check(_ home: URL, _ bundled: URL?, _ state: AIIntegrationVersionState, installed: String?,
                              bundledVersion: String? = "0.10.0") {
        let result = ClaudeExtensionStatus.status(in: home, bundledManifest: bundled)
        precondition(result.state == state, "expected \(state), received \(result.state)")
        precondition(result.installedVersion == installed)
        precondition(result.bundledVersion == bundledVersion)
    }
}
