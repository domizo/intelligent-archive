// Batch Japanese text through macOS's local word tokenizer for comparison with SQLite trigram.
import Foundation
import NaturalLanguage

let texts = try JSONDecoder().decode([String].self, from: FileHandle.standardInput.readDataToEndOfFile())
let tokenizer = NLTokenizer(unit: .word)
tokenizer.setLanguage(.japanese)
let start = DispatchTime.now().uptimeNanoseconds
let words = texts.map { text in
    tokenizer.string = text
    return tokenizer.tokens(for: text.startIndex..<text.endIndex).map { String(text[$0]) }.joined(separator: " ")
}
let elapsed = Double(DispatchTime.now().uptimeNanoseconds - start) / 1_000_000
let response: [String: Any] = ["tokens": words, "ms": elapsed]
FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: response))
