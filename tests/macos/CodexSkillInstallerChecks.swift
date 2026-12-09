import CryptoKit
import Darwin
import Foundation

@main
struct CodexSkillInstallerChecks {
    private let files = FileManager.default
    private let skill = Data("---\nname: intelligent-archive\ndescription: Read archives.\n---\n".utf8)
    private let newerSkill = Data("---\nname: intelligent-archive\ndescription: Read archives and cite source offsets.\n---\n".utf8)

    static func main() throws {
        let checks = CodexSkillInstallerChecks()
        try checks.withScratchHome(checks.checkFreshAndRepeatedInstall)
        try checks.withScratchHome(checks.checkDifferentSkill)
        try checks.withScratchHome(checks.checkLinks)
        try checks.withScratchHome(checks.checkUntrustedPermissions)
        try checks.withScratchHome(checks.checkInvalidInput)
        try checks.withScratchHome(checks.checkConcurrentInstall)
        try checks.checkCatalogue()
        try checks.withScratchHome(checks.checkMissingStatus)
        try checks.withScratchHome(checks.checkManagedUpdateKeepsSettings)
        try checks.withScratchHome(checks.checkCustomAndNewerSkill)
        try checks.withScratchHome(checks.checkConcurrentUpdate)
        print("Codex skill installer checks passed (11 cases)")
    }

    private func withScratchHome(_ check: (URL) throws -> Void) throws {
        let root = files.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try files.createDirectory(at: root, withIntermediateDirectories: false)
        defer { try? files.removeItem(at: root) }
        try check(root)
    }

    private func skillsDirectory(in home: URL) -> URL {
        home.appendingPathComponent(".agents/skills", isDirectory: true)
    }

    private func skillDirectory(in home: URL) -> URL {
        skillsDirectory(in: home).appendingPathComponent("intelligent-archive", isDirectory: true)
    }

    private func checkFreshAndRepeatedInstall(in home: URL) throws {
        try expect(CodexSkillInstaller.install(skill: skill, in: home) == .installed, "fresh install")
        let skillFile = skillDirectory(in: home).appendingPathComponent("SKILL.md")
        try expect(Data(contentsOf: skillFile) == skill, "installed bytes")
        let before = try files.attributesOfItem(atPath: skillFile.path)[.systemFileNumber] as? NSNumber
        try expect(before != nil, "installed file identity")
        try expect(CodexSkillInstaller.install(skill: skill, in: home) == .alreadyInstalled, "repeat install")
        let after = try files.attributesOfItem(atPath: skillFile.path)[.systemFileNumber] as? NSNumber
        try expect(before == after, "repeat install should not replace the file")
    }

    private func checkDifferentSkill(in home: URL) throws {
        let directory = skillDirectory(in: home)
        try files.createDirectory(at: directory, withIntermediateDirectories: true)
        let skillFile = directory.appendingPathComponent("SKILL.md")
        let original = Data("An existing skill".utf8)
        try original.write(to: skillFile)
        try expect(CodexSkillInstaller.install(skill: skill, in: home) == .conflict, "different install")
        try expect(Data(contentsOf: skillFile) == original, "preserve conflicting file")
        try expect(files.contentsOfDirectory(atPath: skillsDirectory(in: home).path) == ["intelligent-archive"],
                   "conflict should leave only the existing destination")
    }

    private func checkLinks(in home: URL) throws {
        let destination = home.appendingPathComponent("unexpected", isDirectory: true)
        try files.createDirectory(at: destination, withIntermediateDirectories: false)
        let agents = home.appendingPathComponent(".agents")
        try files.createSymbolicLink(at: agents, withDestinationURL: destination)
        try expect(CodexSkillInstaller.install(skill: skill, in: home) == .failed, "linked agent directory")
        try expect(files.contentsOfDirectory(atPath: destination.path).isEmpty, "linked agent directory untouched")
        try files.removeItem(at: agents)

        let skills = skillsDirectory(in: home)
        try files.createDirectory(at: agents, withIntermediateDirectories: false)
        try files.createSymbolicLink(at: skills, withDestinationURL: destination)
        try expect(CodexSkillInstaller.install(skill: skill, in: home) == .failed, "linked skills directory")
        try expect(files.contentsOfDirectory(atPath: destination.path).isEmpty, "linked skills directory untouched")
        try files.removeItem(at: skills)

        try files.createDirectory(at: skills, withIntermediateDirectories: false)
        let target = skillDirectory(in: home)
        try files.createSymbolicLink(at: target, withDestinationURL: destination)
        try expect(CodexSkillInstaller.install(skill: skill, in: home) == .conflict, "linked skill directory")
        try expect(files.contentsOfDirectory(atPath: destination.path).isEmpty, "linked skill directory untouched")
        try files.removeItem(at: target)

        try files.createDirectory(at: target, withIntermediateDirectories: false)
        let linkedFile = destination.appendingPathComponent("private.md")
        try skill.write(to: linkedFile)
        let link = target.appendingPathComponent("SKILL.md")
        try files.createSymbolicLink(at: link, withDestinationURL: linkedFile)
        try expect(CodexSkillInstaller.install(skill: skill, in: home) == .conflict, "linked skill file")
        try expect(files.destinationOfSymbolicLink(atPath: link.path) == linkedFile.path, "preserve linked skill")
        try expect(Data(contentsOf: linkedFile) == skill, "linked file untouched")
        let package = try release()
        try expect(CodexSkillInstaller.status(package: package, in: home).state == .unknown, "linked status unknown")
        try expect(CodexSkillInstaller.update(package: package, in: home) == .conflict, "linked update blocked")
        try expect(Data(contentsOf: linkedFile) == skill, "linked file not replaced by an update")
    }

    private func checkUntrustedPermissions(in home: URL) throws {
        let skills = skillsDirectory(in: home)
        try files.createDirectory(at: skills, withIntermediateDirectories: true)
        try files.setAttributes([.posixPermissions: 0o777], ofItemAtPath: skills.path)
        try expect(CodexSkillInstaller.install(skill: skill, in: home) == .failed, "other users can write parent")
        try expect(files.contentsOfDirectory(atPath: skills.path).isEmpty, "untrusted directory untouched")
    }

    private func checkInvalidInput(in home: URL) throws {
        try expect(CodexSkillInstaller.install(skill: Data(), in: home) == .failed, "empty packaged skill")
        let excessiveSkill = Data(repeating: 0, count: CodexSkillPackage.maximumSize + 1)
        try expect(CodexSkillInstaller.install(skill: excessiveSkill, in: home) == .failed, "oversized packaged skill")
        try expect(files.contentsOfDirectory(atPath: home.path).isEmpty, "invalid skill should not create directories")
    }

    private func checkConcurrentInstall(in home: URL) throws {
        let outcomes = Outcomes()
        let packagedSkill = skill
        DispatchQueue.concurrentPerform(iterations: 12) { _ in
            outcomes.append(CodexSkillInstaller.install(skill: packagedSkill, in: home))
        }
        try expect(outcomes.count(.installed) == 1, "only one concurrent caller publishes")
        try expect(outcomes.count(.alreadyInstalled) == 11, "other callers see the complete installation")
        let skills = skillsDirectory(in: home)
        try expect(files.contentsOfDirectory(atPath: skills.path) == ["intelligent-archive"], "no staging leftovers")
        try expect(Data(contentsOf: skillDirectory(in: home).appendingPathComponent("SKILL.md")) == skill,
                   "concurrent install preserves exact contents")
    }

    private func catalogue(version: String, releases: [String: Data]) throws -> Data {
        let digests = releases.mapValues { data in
            SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
        }
        return try JSONSerialization.data(withJSONObject: ["version": version, "releases": digests])
    }

    private func release(newer: Bool = true) throws -> CodexSkillRelease {
        let metadata = try catalogue(version: newer ? "0.1.1" : "0.1.0",
                                     releases: ["0.1.0": skill, "0.1.1": newerSkill])
        guard let package = CodexSkillRelease(skill: newer ? newerSkill : skill, catalogue: metadata) else {
            throw CheckError.failed("valid release catalogue")
        }
        return package
    }

    private func checkCatalogue() throws {
        let metadata = try catalogue(version: "0.1.1", releases: ["0.1.1": newerSkill])
        try expect(CodexSkillRelease(skill: skill, catalogue: metadata) == nil, "reject mismatched bundled digest")
        let unversioned = try catalogue(version: "1.0", releases: ["1.0": skill])
        try expect(CodexSkillRelease(skill: skill, catalogue: unversioned) == nil, "reject ambiguous version")
        let duplicated = try catalogue(version: "0.1.1", releases: ["0.1.0": skill, "0.1.1": skill])
        try expect(CodexSkillRelease(skill: skill, catalogue: duplicated) == nil, "reject duplicated fingerprints")
    }

    private func checkMissingStatus(in home: URL) throws {
        let package = try release()
        let status = CodexSkillInstaller.status(package: package, in: home)
        try expect(status == AIIntegrationVersionStatus(installedVersion: nil, bundledVersion: "0.1.1",
                                                       state: .notInstalled), "missing status and package version")
        try expect(CodexSkillInstaller.update(package: package, in: home) == .conflict, "explicit update cannot install")
        try expect(files.contentsOfDirectory(atPath: home.path).isEmpty, "inspection and update create no directories")
    }

    private func checkManagedUpdateKeepsSettings(in home: URL) throws {
        try expect(CodexSkillInstaller.install(skill: skill, in: home) == .installed, "managed older skill fixture")
        let directory = skillDirectory(in: home)
        let path = directory.appendingPathComponent("SKILL.md")
        let sibling = directory.appendingPathComponent("local-notes.txt")
        let settings = home.appendingPathComponent(".codex/config.toml")
        try files.createDirectory(at: settings.deletingLastPathComponent(), withIntermediateDirectories: true)
        let untouched = Data("User content".utf8)
        try untouched.write(to: sibling)
        try untouched.write(to: settings)
        let oldInode = try files.attributesOfItem(atPath: directory.path)[.systemFileNumber] as? NSNumber
        let siblingInode = try files.attributesOfItem(atPath: sibling.path)[.systemFileNumber] as? NSNumber

        let package = try release()
        let available = CodexSkillInstaller.status(package: package, in: home)
        try expect(available == AIIntegrationVersionStatus(installedVersion: "0.1.0", bundledVersion: "0.1.1",
                                                          state: .updateAvailable), "owned older release detected")
        try expect(Data(contentsOf: path) == skill, "status does not update the skill")
        try expect(CodexSkillInstaller.update(package: package, in: home) == .updated, "update a recognized older release")
        try expect(Data(contentsOf: path) == newerSkill, "installed new release exactly")
        try expect(Data(contentsOf: sibling) == untouched, "adjacent skill asset preserved")
        try expect(Data(contentsOf: settings) == untouched, "Codex settings preserved")
        try expect(files.attributesOfItem(atPath: directory.path)[.systemFileNumber] as? NSNumber == oldInode,
                   "skill directory identity preserved")
        try expect(files.attributesOfItem(atPath: sibling.path)[.systemFileNumber] as? NSNumber == siblingInode,
                   "adjacent file identity preserved")
        try expect(Set(files.contentsOfDirectory(atPath: directory.path)) == ["SKILL.md", "local-notes.txt"],
                   "no temporary files left behind")
        let current = CodexSkillInstaller.status(package: package, in: home)
        try expect(current == AIIntegrationVersionStatus(installedVersion: "0.1.1", bundledVersion: "0.1.1",
                                                        state: .current), "up-to-date version detected")
        try expect(CodexSkillInstaller.update(package: package, in: home) == .alreadyInstalled, "repeating update is safe")
    }

    private func checkCustomAndNewerSkill(in home: URL) throws {
        let custom = skill + Data("\nversion: 0.1.0\nUser edit".utf8)
        try expect(CodexSkillInstaller.install(skill: custom, in: home) == .installed, "modified fixture")
        let package = try release()
        let path = skillDirectory(in: home).appendingPathComponent("SKILL.md")
        try expect(CodexSkillInstaller.status(package: package, in: home).state == .unknown, "custom version is unknown")
        try expect(CodexSkillInstaller.update(package: package, in: home) == .conflict, "custom version is protected")
        try expect(Data(contentsOf: path) == custom, "custom bytes preserved")
        try newerSkill.write(to: path)
        let older = try release(newer: false)
        try expect(CodexSkillInstaller.status(package: older, in: home).state == .newerInstalled,
                   "recognized newer release detected")
        try expect(CodexSkillInstaller.update(package: older, in: home) == .conflict, "downgrade blocked")
        try expect(Data(contentsOf: path) == newerSkill, "newer bytes preserved")
    }

    private func checkConcurrentUpdate(in home: URL) throws {
        try expect(CodexSkillInstaller.install(skill: skill, in: home) == .installed, "older concurrent fixture")
        let package = try release()
        let outcomes = Outcomes()
        DispatchQueue.concurrentPerform(iterations: 12) { _ in
            outcomes.append(CodexSkillInstaller.update(package: package, in: home))
        }
        try expect(outcomes.count(.updated) == 1, "only one concurrent caller updates")
        try expect(outcomes.count(.alreadyInstalled) + outcomes.count(.failed) == 11,
                   "other callers see the update or decline a busy lock")
        let directory = skillDirectory(in: home)
        try expect(files.contentsOfDirectory(atPath: directory.path) == ["SKILL.md"], "no partial update remained")
        try expect(Data(contentsOf: directory.appendingPathComponent("SKILL.md")) == newerSkill,
                   "concurrent update preserves exact contents")
    }

    private func expect(_ condition: @autoclosure () throws -> Bool, _ description: String) throws {
        if try !condition() { throw CheckError.failed(description) }
    }

    private enum CheckError: Error {
        case failed(String)
    }

    private final class Outcomes: @unchecked Sendable {
        private let lock = NSLock()
        private var statuses: [CodexSkillInstallStatus] = []

        func append(_ status: CodexSkillInstallStatus) {
            lock.lock()
            defer { lock.unlock() }
            statuses.append(status)
        }

        func count(_ status: CodexSkillInstallStatus) -> Int {
            lock.lock()
            defer { lock.unlock() }
            return statuses.filter { $0 == status }.count
        }
    }
}
