import SwiftUI

struct ArchiveTextPreviewView: View {
    let text: String
    var isTruncated = false

    var body: some View {
        VStack(alignment: .leading, spacing: 9) {
            if isTruncated {
                Text("Preview of the first \(String(ArchiveTextExcerpt.maximumBytes / 1024)) KiB")
                    .font(.caption).foregroundStyle(.secondary)
            }
            if text.isEmpty {
                Text("This text file is empty.")
                    .foregroundStyle(.secondary)
            } else {
                Text(verbatim: text)
                    .font(.system(.body, design: .monospaced))
                    .textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .frame(maxWidth: .infinity, alignment: .topLeading)
    }
}

extension ArchiveMediaKind {
    var previewSymbol: String {
        switch self {
        case .image: "photo"
        case .video: "film"
        case .text: "doc.text"
        case .pdf: "doc.richtext"
        }
    }
}
