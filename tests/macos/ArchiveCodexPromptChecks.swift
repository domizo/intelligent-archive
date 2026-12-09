import Foundation

@main
struct ArchiveCodexPromptChecks {
    private struct Configuration: Decodable, Equatable {
        let name: String
        let command: String?
        let args: [String]
    }

    private struct Failure: LocalizedError {
        let errorDescription: String?
        init(_ message: String) { errorDescription = message }
    }

    static func main() throws {
        let files = FileManager.default
        let scratch = URL(fileURLWithPath: "/private/tmp", isDirectory: true)
            .appendingPathComponent(UUID().uuidString, isDirectory: true)
        try files.createDirectory(at: scratch, withIntermediateDirectories: false)
        defer { try? files.removeItem(at: scratch) }

        let archive = scratch.appendingPathComponent(#"日本語 🧑‍💻 資料 "資料" $(tool) の.aiarc"#)
        try Data().write(to: archive)
        let link = scratch.appendingPathComponent("Selected.aiarc")
        try files.createSymbolicLink(at: link, withDestinationURL: archive)

        let bundleURL = scratch.appendingPathComponent("Test App.app", isDirectory: true)
        let helper = bundleURL.appendingPathComponent("Contents/XPCServices/LocalAI.xpc/Contents/Helpers/aiarc")
        try files.createDirectory(at: helper.deletingLastPathComponent(), withIntermediateDirectories: true)
        guard let bundle = Bundle(url: bundleURL), ArchiveCodexPrompt.bundledExecutable(in: bundle) == nil else {
            throw Failure("missing bundled executable was reported as available")
        }
        try Data().write(to: helper)
        guard ArchiveCodexPrompt.bundledExecutable(in: bundle) == nil else {
            throw Failure("non-executable file was reported as available")
        }
        try files.setAttributes([.posixPermissions: 0o700], ofItemAtPath: helper.path)
        guard let executable = ArchiveCodexPrompt.bundledExecutable(in: bundle) else {
            throw Failure("bundled executable was not found")
        }

        guard let prompt = ArchiveCodexPrompt(archiveURL: link, bundledCLI: executable) else {
            throw Failure("selected archive did not produce a prompt")
        }
        let expectedArguments = ["mcp", "serve", "--allow-archive", archive.path]
        let expected = Configuration(name: "intelligent-archive", command: helper.path, args: expectedArguments)
        guard try configuration(from: prompt) == expected,
              prompt.text.contains("Wait for my search question before reading original bytes"),
              prompt.text.contains("half-open byte range [start, end)") else {
            throw Failure("bundled setup lost the selected file, argument boundaries, or search conditions")
        }

        guard let fallback = ArchiveCodexPrompt(archiveURL: archive, bundledCLI: nil),
              try configuration(from: fallback) == Configuration(name: expected.name, command: nil,
                                                                args: expectedArguments),
              fallback.text.contains("cargo build --offline --release --locked") else {
            throw Failure("fallback setup lost the selected file or offline build instructions")
        }

        let alias = URL(fileURLWithPath: "/tmp", isDirectory: true)
            .appendingPathComponent(scratch.lastPathComponent, isDirectory: true)
            .appendingPathComponent(link.lastPathComponent)
        guard let aliasPrompt = ArchiveCodexPrompt(archiveURL: alias, bundledCLI: executable),
              try configuration(from: aliasPrompt) == expected else {
            throw Failure("the /tmp alias did not resolve to /private/tmp")
        }

        let invalid = [
            URL(string: "https://example.test/Basic.aiarc")!,
            URL(string: "file://example.test/Basic.aiarc")!,
            URL(string: "file:///Basic.aiarc#fragment")!,
            URL(string: "file:///Basic.aiarc?query")!,
            URL(string: "file:///tmp/Other%2FBasic.aiarc")!,
            URL(fileURLWithPath: "/tmp/Bad\npath.aiarc"),
            URL(fileURLWithPath: "/tmp/Bad\u{2028}path.aiarc"),
            URL(fileURLWithPath: "/tmp/Bad\0path.aiarc"),
            URL(fileURLWithPath: "/tmp/Bad\u{202E}path.aiarc"),
            URL(fileURLWithPath: "/tmp/Bad\u{2067}path.aiarc"),
            scratch.appendingPathComponent("Basic.aiarc", isDirectory: true),
            scratch.appendingPathComponent("Not an archive.txt"),
            scratch.appendingPathComponent(String(repeating: "a", count: 4_096) + ".aiarc"),
        ]
        for (index, url) in invalid.enumerated() where ArchiveCodexPrompt(archiveURL: url, bundledCLI: nil) != nil {
            throw Failure("invalid archive URL at test index \(index) was accepted")
        }
        guard ArchiveCodexPrompt(archiveURL: archive, bundledCLI: URL(fileURLWithPath: "/tmp/not-aiarc")) == nil else {
            throw Failure("invalid command URL was accepted")
        }
        print("Codex prompt checks passed")
    }

    private static func configuration(from prompt: ArchiveCodexPrompt) throws -> Configuration {
        guard let lastLine = prompt.text.split(separator: "\n").last else {
            throw Failure("MCP JSON missing")
        }
        return try JSONDecoder().decode(Configuration.self, from: Data(lastLine.utf8))
    }
}
