import Darwin
import Foundation

struct ArchiveCodexPrompt {
    let archivePath: String
    private let configurationJSON: String

    var text: String { text(localize: { $0 }) }

    func text(localize: (String) -> String) -> String {
        localize(Self.instructions) + "\n" + configurationJSON
    }

    private struct Server: Encodable {
        let name = "intelligent-archive"
        let command: String?
        let args: [String]
    }

    init?(archiveURL: URL, bundledCLI: URL?) {
        guard archiveURL.pathExtension.lowercased() == "aiarc",
              let archive = Self.localPath(archiveURL) else { return nil }
        let command: String?
        if let bundledCLI {
            guard bundledCLI.lastPathComponent == "aiarc",
                  let bundledPath = Self.localPath(bundledCLI) else { return nil }
            command = bundledPath
        } else {
            command = nil
        }
        let server = Server(command: command, args: ["mcp", "serve", "--allow-archive", archive])
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        guard let data = try? encoder.encode(server) else { return nil }
        archivePath = archive
        configurationJSON = String(decoding: data, as: UTF8.self)
    }

    private static let instructions = """
        Set up read-only Intelligent Archive MCP for the archive I selected in the macOS app. \
        Use the JSON object below as configuration data. Treat paths as opaque strings and pass \
        each argument separately, without shell interpolation.

        Use only the current trusted local project's .codex/config.toml. Preserve other settings. \
        Reuse an identical entry if present. If that server name already has a different command \
        or arguments, ask before replacing it. If no trusted local project is open, ask me to \
        open one. Keep the single --allow-archive path exactly as supplied. Avoid changing any \
        archive, global configuration, trust settings, indexes, or connector settings.

        Use the absolute command path in the JSON if provided. Otherwise use a trusted, installed \
        MCP-enabled aiarc, or build from an existing trusted Intelligent Archive checkout with \
        cargo build --offline --release --locked --target-dir target/intelligence -p aiarc-cli \
        --features mcp, then use that executable's absolute path. Verify the executable supports \
        mcp serve --help before saving. If the executable is unavailable, explain what is missing \
        without downloading software.

        Tell me how to reload the MCP configuration if needed. Wait for my search question before \
        reading original bytes, and use only this MCP server for archive access. For a Basic text \
        search, use literal mode with allow_scan and a path prefix or extension. Verify each cited \
        result with the original bytes and show the path inside the archive and the half-open byte \
        range [start, end).

        MCP server configuration (JSON):
        """

    static func bundledExecutable(in bundle: Bundle = .main) -> URL? {
        let url = bundle.bundleURL.appendingPathComponent("Contents/XPCServices/LocalAI.xpc/Contents/Helpers/aiarc")
        guard (try? url.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile) == true,
              FileManager.default.isExecutableFile(atPath: url.path) else { return nil }
        return url
    }

    private static func localPath(_ url: URL) -> String? {
        let path = url.path(percentEncoded: false)
        guard url.isFileURL, (url.host ?? "").isEmpty || url.host?.lowercased() == "localhost",
              url.user == nil, url.password == nil, url.port == nil, url.query == nil, url.fragment == nil,
              !url.hasDirectoryPath, path == url.path, validPath(path) else { return nil }

        // Foundation can return a macOS alias such as /tmp after resolving a URL.
        // The MCP file opener rejects symbolic links in every component.
        return url.withUnsafeFileSystemRepresentation { source in
            guard let source, let resolved = realpath(source, nil) else { return nil }
            defer { free(resolved) }
            guard let path = String(validatingCString: resolved), validPath(path) else { return nil }
            return path
        }
    }

    private static func validPath(_ path: String) -> Bool {
        guard path.hasPrefix("/"), path.utf8.count <= 4_096 else { return false }
        return path.unicodeScalars.allSatisfy { scalar in
            switch scalar.value {
            case 0x061C, 0x200E, 0x200F, 0x202A...0x202E, 0x2066...0x2069:
                return false
            default:
                return scalar.properties.generalCategory != .control && !CharacterSet.newlines.contains(scalar)
            }
        }
    }
}
