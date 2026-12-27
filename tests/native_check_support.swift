// Shared by the link checks.
import Foundation

/// Stands in for the running Jarvis: a socket that keeps what it is sent and can answer.
final class FakeJarvis {
    private let server: Int32
    private var client: Int32 = -1
    private let lock = NSLock()
    private var lines: [[String: Any]] = []

    init(path: String) {
        server = socket(AF_UNIX, SOCK_STREAM, 0)
        var address = sockaddr_un()
        address.sun_family = sa_family_t(AF_UNIX)
        withUnsafeMutableBytes(of: &address.sun_path) { $0.copyBytes(from: path.utf8) }
        let size = socklen_t(MemoryLayout<sockaddr_un>.size)
        let bound = withUnsafePointer(to: &address) { pointer in
            pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(server, $0, size) }
        }
        precondition(bound == 0 && listen(server, 2) == 0, "no socket")
        Thread { [self] in
            while true {
                let accepted = accept(server, nil, nil)
                if accepted < 0 { return }
                lock.lock(); client = accepted; lock.unlock()
                var buffer = Data()
                var chunk = [UInt8](repeating: 0, count: 4096)
                while true {
                    let count = read(accepted, &chunk, chunk.count)
                    if count <= 0 { break }
                    buffer.append(contentsOf: chunk[0..<count])
                    while let end = buffer.firstIndex(of: 0x0A) {
                        let line = Data(buffer[buffer.startIndex..<end])
                        buffer = Data(buffer[buffer.index(after: end)...])
                        if let value = (try? JSONSerialization.jsonObject(with: line)) as? [String: Any] {
                            lock.lock(); lines.append(value); lock.unlock()
                        }
                    }
                }
            }
        }.start()
    }

    func received(_ type: String) -> [String: Any]? {
        lock.lock(); defer { lock.unlock() }
        return lines.first { $0["type"] as? String == type }
    }

    func send(_ message: [String: Any]) {
        lock.lock(); defer { lock.unlock() }
        var data = try! JSONSerialization.data(withJSONObject: message)
        data.append(0x0A)
        _ = data.withUnsafeBytes { write(client, $0.baseAddress, $0.count) }
    }
}

var failures = 0

func check(_ name: String, _ condition: @autoclosure () -> Bool) {
    let limit = Date().addingTimeInterval(6)
    var passed = condition()
    while !passed && Date() < limit {
        usleep(50_000)
        passed = condition()
    }
    print("\(passed ? "ok  " : "FAIL") \(name)")
    if !passed { failures += 1 }
}
