import Combine
import Foundation

@MainActor
final class ArchiveMediaSelection: ObservableObject {
    enum State {
        case idle
        case loading(ArchiveEntry)
        case ready(ArchiveEntry, PreparedArchiveMedia)
        case failed(ArchiveEntry)

        var entry: ArchiveEntry? {
            switch self {
            case .idle: nil
            case .loading(let entry), .ready(let entry, _), .failed(let entry): entry
            }
        }
    }

    @Published private(set) var state: State = .idle
    private var job: ArchiveJob?
    private var task: Task<Void, Never>?

    func select(_ entry: ArchiveEntry, in url: URL, archiveDigest: String) {
        if case .ready(let active, _) = state, active.id == entry.id { return }
        if case .loading(let active) = state, active.id == entry.id { return }
        reset()
        let job = ArchiveJob()
        self.job = job
        state = .loading(entry)
        task = Task { [weak self] in
            do {
                let worker = Task.detached(priority: .userInitiated) {
                    try await PreparedArchiveMedia.load(url: url, archiveDigest: archiveDigest, entry: entry, job: job)
                }
                let media = try await withTaskCancellationHandler {
                    try await worker.value
                } onCancel: {
                    worker.cancel()
                }
                guard !Task.isCancelled, let self, self.job === job else { return }
                state = .ready(entry, media)
            } catch {
                guard !Task.isCancelled, let self, self.job === job else { return }
                state = .failed(entry)
            }
        }
    }

    func reset() {
        job?.cancel()
        job = nil
        task?.cancel()
        task = nil
        state = .idle
    }

    deinit {
        job?.cancel()
        task?.cancel()
    }
}
