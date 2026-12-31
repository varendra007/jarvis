// Turns text into vectors on this Mac, with Apple's own sentence embedding. Nothing leaves the Mac.
// One JSON object per line: {"texts": ["…"]} in, {"vectors": [[…]]} out. A text it cannot place gets [].
import Foundation
import NaturalLanguage

guard let model = NLEmbedding.sentenceEmbedding(for: .english) else {
    FileHandle.standardError.write(Data("No sentence embedding is installed for English.\n".utf8))
    exit(1)
}
while let line = readLine() {
    guard let request = try? JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String: Any],
          let texts = request["texts"] as? [String] else {
        print("{\"vectors\": []}")
        fflush(stdout)
        continue
    }
    let vectors = texts.map { model.vector(for: $0.lowercased()) ?? [] }
    if let data = try? JSONSerialization.data(withJSONObject: ["vectors": vectors]) {
        print(String(decoding: data, as: UTF8.self))
    } else {
        print("{\"vectors\": []}")
    }
    fflush(stdout)
}
