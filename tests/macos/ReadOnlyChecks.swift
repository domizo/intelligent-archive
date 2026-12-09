import Foundation

// The test runner supplies an empty temporary directory and denies filesystem
// writes to the entire process. The probe confirms that policy is effective.
@main
struct ReadOnlyChecks {
    enum Failure: Error { case arguments, writable, readOriginal, createdFiles }

    static func main() throws {
        let args = CommandLine.arguments
        guard args.count >= 3 else { throw Failure.arguments }
        let scratch = URL(fileURLWithPath: args[1], isDirectory: true)
        let probe = scratch.appendingPathComponent(UUID().uuidString)
        do {
            try Data([1]).write(to: probe, options: .withoutOverwriting)
            throw Failure.writable
        } catch let error as NSError where error.domain == NSCocoaErrorDomain &&
                                           error.code == NSFileWriteNoPermissionError {
            // The process cannot create even this one byte file.
        }
        for name in args.dropFirst(2) {
            let url = URL(fileURLWithPath: name)
            let snapshot = try ArchiveBridge.quickLook(url, job: ArchiveJob())
            guard snapshot.dataBytesRead == 0 else { throw Failure.readOriginal }
            print("\(url.lastPathComponent)\t\(snapshot.bytesRead)\t\(snapshot.dataBytesRead)")
        }
        guard try FileManager.default.contentsOfDirectory(atPath: scratch.path).isEmpty else {
            throw Failure.createdFiles
        }
    }
}
