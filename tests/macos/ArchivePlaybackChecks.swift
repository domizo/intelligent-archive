import AVFoundation
import CoreVideo
import Foundation

enum ArchivePlaybackChecks {
    private struct Failure: LocalizedError {
        let errorDescription: String?
        init(_ message: String) { errorDescription = message }
    }

    @MainActor
    private final class SeekResult {
        var completed: Bool?
    }

    @MainActor
    static func waitUntil(_ description: String, check: () throws -> Bool) async throws {
        let clock = ContinuousClock()
        let deadline = clock.now.advanced(by: .seconds(12))
        while try !check() {
            if clock.now >= deadline { throw Failure("timed out waiting for \(description)") }
            try await Task.sleep(for: .milliseconds(30))
        }
    }

    @MainActor
    static func check(_ source: ArchiveVideoSource) async throws -> (start: Double, seek: Double) {
        let player = source.makePlayer()
        player.isMuted = true
        defer {
            player.pause()
            player.replaceCurrentItem(with: nil)
            source.cancel()
        }
        guard let item = player.currentItem else { throw Failure("player has no item") }
        let output = AVPlayerItemVideoOutput(pixelBufferAttributes: [
            kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA,
        ])
        item.add(output)
        try await waitUntil("playable movie") {
            if item.status == .failed { throw item.error ?? Failure("AVPlayerItem failed") }
            return item.status == .readyToPlay
        }
        guard abs(item.duration.seconds - 24) < 0.1 else { throw Failure("movie duration does not match 24 s") }
        player.play()
        let start = try await decodedFrame(player: player, output: output, after: 0.5)
        player.pause()

        let destination = CMTime(seconds: 19, preferredTimescale: 600)
        let result = SeekResult()
        player.seek(to: destination, toleranceBefore: .zero, toleranceAfter: .zero) { completed in
            Task { @MainActor in result.completed = completed }
        }
        try await waitUntil("seek completion") { result.completed != nil }
        guard result.completed == true, abs(player.currentTime().seconds - 19) < 0.25 else {
            throw Failure("player did not seek to 19 s")
        }
        player.play()
        let seek = try await decodedFrame(player: player, output: output, after: 19.25)
        return (start, seek)
    }

    @MainActor
    private static func decodedFrame(player: AVPlayer, output: AVPlayerItemVideoOutput, after seconds: Double) async throws -> Double {
        var time = CMTime.invalid
        try await waitUntil("decoded frame after \(seconds) s") {
            if player.status == .failed { throw player.error ?? Failure("AVPlayer failed") }
            let requested = player.currentTime()
            guard requested.seconds >= seconds,
                  let frame = output.copyPixelBuffer(forItemTime: requested, itemTimeForDisplay: &time) else { return false }
            guard CVPixelBufferGetWidth(frame) == 960, CVPixelBufferGetHeight(frame) == 540 else {
                throw Failure("decoded video dimensions did not match 960×540")
            }
            return time.seconds >= seconds - 0.1
        }
        return time.seconds
    }
}
