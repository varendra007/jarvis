// Made-up work, to judge the look before the app is wired to the Mac. Launch with: -demo home|talk|agent|offline|pair
import SwiftUI

enum Demo {
    static var screen: String? {
        let arguments = ProcessInfo.processInfo.arguments
        guard let index = arguments.firstIndex(of: "-demo") else { return nil }
        return index + 1 < arguments.count ? arguments[index + 1] : "home"
    }

    static func model(_ screen: String) -> Model {
        let model = Model()
        model.link = .online
        model.macName = "Studio Mac"
        model.mode = "work"
        model.mac = MacInfo(running: screen != "offline", linked: true, cpu: 37, memory: 62, battery: 84, charging: true, disk: 41,
                            disk_free_gb: 376)
        guard screen != "offline" else { return model }
        model.agents = [
            AgentInfo(id: 1, name: "Jarvis", primary: true, engine: "claude", state: "ready", workspace: "jarvis",
                      context: 41_000, limit: 100_000),
            AgentInfo(id: 2, name: "Atlas", engine: "claude", state: "working", workspace: "cloudbase",
                      folder: "~/code/cloudbase", task: "Fix the failing tests in the billing service",
                      doing: "running the tests again", elapsed: 252, usual: 420, context: 93_000, limit: 150_000,
                      fresh: 184_000, cached: 2_300_000, output: 31_000, compactions: 1, cpu: 23, memory: 612,
                      activity: ["Read billing/invoice.py", "Read tests/test_invoice.py",
                                 "Ran pytest billing -q: 3 failed", "Edited billing/rounding.py",
                                 "Edited tests/test_invoice.py", "Running pytest billing -q"],
                      notes: [Note(role: "You", text: "Fix the failing billing tests."),
                              Note(role: "Atlas", text: "Three fail on rounding. I'm changing how totals are "
                                   + "rounded and will run them again.")]),
            AgentInfo(id: 3, name: "Nova", engine: "codex", state: "waiting", workspace: "docs",
                      task: "Write the setup guide", doing: "waiting for your answer", elapsed: 131,
                      context: 28_000, limit: 150_000),
            AgentInfo(id: 4, name: "Orion", engine: "claude", state: "ready", workspace: "website",
                      task: "Tidy the landing page", context: 12_000, limit: 150_000),
        ]
        if screen != "talk" {
            model.requests = [WaitingRequest(id: 1, agent: "Nova", kind: "approval", title: "Install the doc tools?",
                                             details: "npm install --save-dev typedoc", mac_only: false, options: [])]
        }
        model.said = "Atlas is rerunning the billing tests. Nova wants to install the doc tools."
        if screen == "talk" {
            model.talk = .listening
            model.heard = "Ask Atlas how the tests are going"
            model.said = ""
        }
        return model
    }
}
