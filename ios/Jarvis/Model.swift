// What the phone knows. All of it comes from the Mac, is held only in memory, and goes when the app does.
import Foundation
import Observation

struct Note: Decodable, Equatable {
    let role: String
    let text: String

    init(role: String, text: String) {
        self.role = role
        self.text = text
    }

    init(from decoder: Decoder) throws {
        var pair = try decoder.unkeyedContainer()
        role = try pair.decode(String.self)
        text = try pair.decode(String.self)
    }
}

struct AgentInfo: Decodable, Identifiable, Equatable {
    var id: Int
    var name: String
    var primary = false
    var engine = ""
    var state = "ready" // working, waiting, ready, starting or offline.
    var workspace = ""
    var folder = ""
    var task = ""
    var doing: String?
    var elapsed: Int?
    var usual: Int?
    var context = 0
    var limit = 0
    var fresh = 0
    var cached = 0
    var output = 0
    var compactions = 0
    var cpu = 0
    var memory = 0 // Megabytes.
    var activity: [String]?
    var notes: [Note]?
}

struct WaitingRequest: Decodable, Identifiable, Equatable {
    var id: Int
    var agent: String
    var kind: String // approval or question.
    var title: String
    var details: String
    var mac_only: Bool
    var warning: String?
    var options: [String]
    var multi: Bool? // Several of the options may be picked.
    var custom: Bool? // The Mac also takes your own words. One that has not been restarted takes an option only.
}

/// What you are writing on a question. Kept here, so that a redraw or a dropped line does not lose it.
struct Draft: Equatable {
    var key = "" // The question it is for.
    var text = ""
    var picked: Set<String> = []
}

struct MacInfo: Decodable, Equatable {
    var running = false
    var starting: Bool?
    var linked: Bool?
    var locked: Bool?
    var problem: String?
    var cpu: Int?
    var memory: Int?
    var battery: Int?
    var charging: Bool?
    var disk: Int?
    var disk_free_gb: Int?
}

enum LinkState: Equatable {
    case unpaired, connecting, online, offline
}

enum TalkState: Equatable {
    case idle, listening, thinking, speaking
}

/// Words the Mac is not sure it heard right. Nothing is done with them until you say so.
struct Unsure: Equatable {
    var text: String
    var agent: Int?
}

@Observable
final class Model {
    var link = LinkState.unpaired
    var macName = "Mac"
    var mac = MacInfo()
    var mode = ""
    var agents: [AgentInfo] = []
    var requests: [WaitingRequest] = [] // Only the one whose turn it is.
    var later: [String] = [] // Who is in line behind it.
    var talk = TalkState.idle
    var level = 0.0 // 0 to 1: your voice while listening, Jarvis's while speaking.
    var said = "" // The last thing Jarvis said to this phone.
    var heard = ""
    var notice = ""
    var unsure: Unsure?
    var draft = Draft()

    var jarvis: AgentInfo? { agents.first { $0.primary } }
    var others: [AgentInfo] { agents.filter { !$0.primary } }
    var running: Bool { link == .online && mac.running && mac.linked == true }
}

/// The things the screens can ask for. The live link and the demo both answer them.
struct Actions {
    var talk: (Int?) -> Void = { _ in } // Tap to start, tap again to send. An agent's number, or nil for Jarvis.
    var start: () -> Void = {}
    var answer: (WaitingRequest, Bool?, String?) -> Void = { _, _, _ in }
    var reply: (WaitingRequest, [String], String) -> Void = { _, _, _ in } // Options picked, and your own words.
    var watch: (Int?) -> Void = { _ in }
    var confirm: (Bool) -> Void = { _ in } // Send what was heard unclearly, or drop it.
    var forget: () -> Void = {}
}

func short(_ number: Int) -> String {
    if number < 1000 { return "\(number)" }
    if number < 1_000_000 { return "\(Int((Double(number) / 1000).rounded()))k" }
    return String(format: "%.1fM", Double(number) / 1_000_000)
}

func clock(_ seconds: Int) -> String {
    seconds < 3600 ? String(format: "%d:%02d", seconds / 60, seconds % 60)
        : String(format: "%d:%02d:%02d", seconds / 3600, seconds / 60 % 60, seconds % 60)
}
