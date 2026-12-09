import CryptoKit
import Darwin
import Foundation

struct CodexSkillRelease: Sendable {
    private struct Catalogue: Decodable {
        let version: String
        let releases: [String: String]
    }

    let skill: Data
    let version: String
    fileprivate let number: AIIntegrationReleaseVersion
    private let versionsByDigest: [String: AIIntegrationReleaseVersion]

    init?(skill: Data, catalogue: Data) {
        guard !skill.isEmpty, skill.count <= CodexSkillPackage.maximumSize,
              catalogue.count <= CodexSkillPackage.maximumSize,
              let catalogue = try? JSONDecoder().decode(Catalogue.self, from: catalogue),
              let number = AIIntegrationReleaseVersion(catalogue.version),
              !catalogue.releases.isEmpty, catalogue.releases.count <= 128,
              catalogue.releases[catalogue.version] == Self.digest(skill) else { return nil }

        var versionsByDigest: [String: AIIntegrationReleaseVersion] = [:]
        for (version, digest) in catalogue.releases {
            guard let version = AIIntegrationReleaseVersion(version), digest.utf8.count == 64,
                  digest.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }),
                  versionsByDigest[digest] == nil else { return nil }
            versionsByDigest[digest] = version
        }

        self.skill = skill
        version = number.rawValue
        self.number = number
        self.versionsByDigest = versionsByDigest
    }

    fileprivate func version(of data: Data) -> AIIntegrationReleaseVersion? {
        versionsByDigest[Self.digest(data)]
    }

    private static func digest(_ data: Data) -> String {
        SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }
}

/// Reads and writes only the user skill at the fixed Codex path. Keep parent
/// directories open so symlinks and path substitutions are not followed.
enum CodexSkillInstaller {
    private static let skillDirectory = "intelligent-archive"
    private static let skillFile = "SKILL.md"
    private static let directoryFlags = O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC

    private enum Directory {
        case open(Int32)
        case missing
        case unsafe
    }

    private struct SkillFile {
        let data: Data
        let metadata: stat
    }

    static func status(package: CodexSkillRelease, in home: URL) -> AIIntegrationVersionStatus {
        func status(_ state: AIIntegrationVersionState, installed: String? = nil) -> AIIntegrationVersionStatus {
            AIIntegrationVersionStatus(installedVersion: installed, bundledVersion: package.version, state: state)
        }

        return withSkillsDirectory(in: home, create: false,
                                   missing: status(.notInstalled), unsafe: status(.unknown)) { skills in
            switch openDirectory(skillDirectory, in: skills) {
            case .missing:
                return status(.notInstalled)
            case .unsafe:
                return status(.unknown)
            case .open(let directory):
                defer { close(directory) }
                guard let file = readSkill(skillFile, in: directory),
                      let installed = package.version(of: file.data) else { return status(.unknown) }
                if installed < package.number { return status(.updateAvailable, installed: installed.rawValue) }
                if installed > package.number { return status(.newerInstalled, installed: installed.rawValue) }
                return status(.current, installed: installed.rawValue)
            }
        }
    }

    static func install(skill: Data, in home: URL) -> CodexSkillInstallStatus {
        guard !skill.isEmpty, skill.count <= CodexSkillPackage.maximumSize else { return .failed }
        return withSkillsDirectory(in: home, create: true, missing: .failed, unsafe: .failed) { skills in
            if let status = existingSkill(skill, in: skills) { return status }
            return publish(skill, in: skills)
        }
    }

    static func update(package: CodexSkillRelease, in home: URL) -> CodexSkillInstallStatus {
        withSkillsDirectory(in: home, create: false, missing: .conflict, unsafe: .failed) { skills in
            guard case .open(let directory) = openDirectory(skillDirectory, in: skills) else { return .conflict }
            defer { close(directory) }

            // Lock the stable directory inode across helpers and app instances.
            // An unrelated holder cannot block the XPC request indefinitely.
            guard flock(directory, LOCK_EX | LOCK_NB) == 0 else { return .failed }
            defer { flock(directory, LOCK_UN) }
            guard let directoryMetadata = ownedMetadata(directory, type: S_IFDIR),
                  let existing = readSkill(skillFile, in: directory),
                  let version = package.version(of: existing.data) else { return .conflict }
            if version == package.number { return .alreadyInstalled }
            guard version < package.number else { return .conflict }

            return replace(existing, with: package.skill, in: directory,
                           directoryMetadata: directoryMetadata, skills: skills)
        }
    }

    private static func withSkillsDirectory<Result>(in home: URL, create: Bool, missing: Result, unsafe: Result,
                                                    _ body: (Int32) -> Result) -> Result {
        guard home.isFileURL, case .open(let homeDirectory) = openDirectory(home.path, in: AT_FDCWD) else {
            return unsafe
        }
        defer { close(homeDirectory) }
        switch openDirectory(".agents", in: homeDirectory, create: create) {
        case .missing:
            return missing
        case .unsafe:
            return unsafe
        case .open(let agents):
            defer { close(agents) }
            switch openDirectory("skills", in: agents, create: create) {
            case .missing:
                return missing
            case .unsafe:
                return unsafe
            case .open(let skills):
                defer { close(skills) }
                return body(skills)
            }
        }
    }

    private static func openDirectory(_ name: String, in parent: Int32, create: Bool = false) -> Directory {
        if create, mkdirat(parent, name, 0o700) != 0, errno != EEXIST { return .unsafe }
        let directory = openat(parent, name, directoryFlags)
        guard directory >= 0 else { return errno == ENOENT ? .missing : .unsafe }
        guard ownedMetadata(directory, type: S_IFDIR) != nil else {
            close(directory)
            return .unsafe
        }
        return .open(directory)
    }

    private static func ownedMetadata(_ descriptor: Int32, type: mode_t) -> stat? {
        var info = stat()
        guard fstat(descriptor, &info) == 0, info.st_uid == geteuid(),
              info.st_mode & S_IFMT == type, info.st_mode & (S_IWGRP | S_IWOTH) == 0 else { return nil }
        return info
    }

    private static func sameEntry(_ entry: stat, as expected: stat) -> Bool {
        entry.st_dev == expected.st_dev && entry.st_ino == expected.st_ino
    }

    private static func sameNamedEntry(_ name: String, in parent: Int32, as expected: stat) -> Bool {
        var info = stat()
        return fstatat(parent, name, &info, AT_SYMLINK_NOFOLLOW) == 0 && sameEntry(info, as: expected)
    }

    private static func readSkill(_ name: String, in directory: Int32) -> SkillFile? {
        let descriptor = openat(directory, name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
        guard descriptor >= 0 else { return nil }
        defer { close(descriptor) }
        guard let info = ownedMetadata(descriptor, type: S_IFREG),
              info.st_size > 0, info.st_size <= CodexSkillPackage.maximumSize else { return nil }
        let file = FileHandle(fileDescriptor: descriptor, closeOnDealloc: false)
        guard let data = try? file.read(upToCount: CodexSkillPackage.maximumSize + 1),
              data.count == info.st_size else { return nil }
        return SkillFile(data: data, metadata: info)
    }

    private static func existingSkill(_ skill: Data, in skills: Int32) -> CodexSkillInstallStatus? {
        switch openDirectory(skillDirectory, in: skills) {
        case .missing:
            return nil
        case .unsafe:
            return .conflict
        case .open(let directory):
            defer { close(directory) }
            return readSkill(skillFile, in: directory)?.data == skill ? .alreadyInstalled : .conflict
        }
    }

    private static func publish(_ skill: Data, in skills: Int32) -> CodexSkillInstallStatus {
        let stageName = ".intelligent-archive-" + UUID().uuidString
        guard mkdirat(skills, stageName, 0o700) == 0 else { return .failed }
        guard case .open(let stage) = openDirectory(stageName, in: skills) else {
            unlinkat(skills, stageName, AT_REMOVEDIR)
            return .failed
        }
        var published = false
        defer {
            if !published {
                unlinkat(stage, skillFile, 0)
                unlinkat(skills, stageName, AT_REMOVEDIR)
            }
            close(stage)
        }
        guard write(skill, named: skillFile, in: stage) != nil else { return .failed }

        if renameatx_np(skills, stageName, skills, skillDirectory, UInt32(RENAME_EXCL)) == 0 {
            published = true
            return .installed
        }
        if errno == EEXIST || errno == ENOTEMPTY {
            return existingSkill(skill, in: skills) ?? .conflict
        }
        return .failed
    }

    private static func replace(_ existing: SkillFile, with skill: Data, in directory: Int32,
                                directoryMetadata: stat, skills: Int32) -> CodexSkillInstallStatus {
        let stagedName = ".SKILL.md.update-" + UUID().uuidString
        guard let stagedMetadata = write(skill, named: stagedName, in: directory) else { return .failed }
        defer {
            if sameNamedEntry(stagedName, in: directory, as: stagedMetadata) {
                unlinkat(directory, stagedName, 0)
            }
        }

        guard sameNamedEntry(skillDirectory, in: skills, as: directoryMetadata),
              sameNamedEntry(skillFile, in: directory, as: existing.metadata) else { return .conflict }

        // Keep the displaced entry until it has been checked. If we observe a
        // concurrent edit, restore it while our file is still at the target.
        // If a rollback fails, leave the displaced entry at the staging name.
        guard renameatx_np(directory, stagedName, directory, skillFile, UInt32(RENAME_SWAP)) == 0 else {
            return .failed
        }
        guard sameNamedEntry(skillDirectory, in: skills, as: directoryMetadata),
              sameNamedEntry(skillFile, in: directory, as: stagedMetadata),
              let displaced = readSkill(stagedName, in: directory),
              sameEntry(displaced.metadata, as: existing.metadata), displaced.data == existing.data else {
            if sameNamedEntry(skillFile, in: directory, as: stagedMetadata) {
                _ = renameatx_np(directory, stagedName, directory, skillFile, UInt32(RENAME_SWAP))
            }
            return .conflict
        }

        // The managed older file just verified above is the only displaced
        // entry we can remove. Keep it if its identity changed.
        if sameNamedEntry(stagedName, in: directory, as: displaced.metadata) {
            unlinkat(directory, stagedName, 0)
        }
        return .updated
    }

    private static func write(_ skill: Data, named name: String, in directory: Int32) -> stat? {
        let descriptor = openat(directory, name, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0o600)
        guard descriptor >= 0 else { return nil }
        var metadata: stat?
        defer {
            if metadata == nil { unlinkat(directory, name, 0) }
            close(descriptor)
        }
        let file = FileHandle(fileDescriptor: descriptor, closeOnDealloc: false)
        do {
            try file.write(contentsOf: skill)
            if fsync(descriptor) == 0 { metadata = ownedMetadata(descriptor, type: S_IFREG) }
            return metadata
        } catch {
            return nil
        }
    }
}
