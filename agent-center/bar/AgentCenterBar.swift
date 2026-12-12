// AgentCenterBar.swift: menu-bar item for agent-center. Reads the snapshot file every 3 s and shows
// "👤 N" (rows waiting on Lashaw), a dim "●" when none, or "⚠" when the snapshot is missing,
// unparseable or older than 30 s. Built by bar/build.sh; run `agent-center-bar --selftest` to check the logic.
import AppKit

struct Row { let id, account, name, lane, ask: String }
enum Snap {
  case ok(rows: [Row])
  case bad(String)  // reason shown in the title tooltip and menu
}

let maxAge = 30.0
let home = NSHomeDirectory()
let snapPath = ProcessInfo.processInfo.environment["AGENT_CENTER_SNAPSHOT"]
  ?? home + "/.claude/state/agent-center/snapshot.json"
let centerPath = home + "/.local/bin/agent-center"

// Pure: raw file bytes (nil = missing) and the current time in, a state out.
func parse(_ data: Data?, now: Double) -> Snap {
  guard let data else { return .bad("snapshot file missing") }
  guard let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
        let at = obj["written_at"] as? Double, let raw = obj["rows"] as? [[String: Any]] else {
    return .bad("snapshot parse error (need written_at and rows)")
  }
  if at - now > 5 { return .bad("snapshot from the future (clock skew)") }
  if now - at > maxAge { return .bad(String(format: "snapshot stale by %.0f s", now - at)) }
  let rows = raw.map { r in
    func s(_ k: String) -> String { (r[k] as? String) ?? "" }
    return Row(id: s("id"), account: s("account"), name: s("name"), lane: s("lane"), ask: s("ask"))
  }
  return .ok(rows: rows)
}
func count(_ s: Snap, _ lane: String) -> Int {
  if case .ok(let rows) = s { return rows.filter { $0.lane == lane }.count }
  return 0
}
func title(_ s: Snap) -> String {
  if case .bad = s { return "⚠" }
  let n = count(s, "waiting")
  return n > 0 ? "👤 \(n)" : "●"
}
func label(_ r: Row) -> String {
  let t = "\(r.account) · \(r.name) — \(r.ask)"
  return t.count > 70 ? String(t.prefix(69)) + "…" : t
}

func selftest() -> Never {
  let now = 1_000_000.0
  func j(_ at: Double, _ lanes: [String]) -> Data {
    let rows = lanes.enumerated().map { "{\"id\":\"i\($0.offset)\",\"lane\":\"\($0.element)\"}" }.joined(separator: ",")
    return "{\"written_at\":\(at),\"rows\":[\(rows)],\"fleets\":[]}".data(using: .utf8)!
  }
  let cases: [(String, Data?, String)] = [
    ("fresh, 2 waiting", j(now - 5, ["waiting", "ready", "waiting", "working"]), "👤 2"),
    ("zero waiting", j(now - 5, ["ready", "idle"]), "●"),
    ("stale", j(now - 45, ["waiting"]), "⚠"),
    ("future", j(now + 10, ["waiting"]), "⚠"),
    ("missing", nil, "⚠"),
    ("garbage", "not json".data(using: .utf8), "⚠"),
    ("no rows key", "{\"written_at\":\(now)}".data(using: .utf8), "⚠"),
  ]
  var failed = false
  for (name, data, want) in cases {
    let got = title(parse(data, now: now))
    print("\(got == want ? "PASS" : "FAIL") \(name): got \(got), want \(want)"); if got != want { failed = true }
  }
  let long = label(Row(id: "x", account: "work", name: "n", lane: "waiting", ask: String(repeating: "a", count: 200)))
  let okLen = long.count == 70; print("\(okLen ? "PASS" : "FAIL") label truncation: \(long.count) chars"); if !okLen { failed = true }
  exit(failed ? 1 : 0)
}

final class App: NSObject, NSApplicationDelegate, NSMenuDelegate {
  let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
  func read() -> Snap {
    parse(FileManager.default.contents(atPath: snapPath), now: Date().timeIntervalSince1970)
  }
  func applicationDidFinishLaunching(_ n: Notification) {
    let m = NSMenu(); m.delegate = self; item.menu = m
    refresh()
    Timer.scheduledTimer(withTimeInterval: 3, repeats: true) { [self] _ in refresh() }
  }
  func refresh() {
    let s = read(), t = title(s)
    let a = NSMutableAttributedString(string: t)
    if t == "●" { a.addAttribute(.foregroundColor, value: NSColor.secondaryLabelColor, range: NSRange(location: 0, length: 1)) }
    item.button?.attributedTitle = a
    if case .bad(let why) = s { item.button?.toolTip = why } else { item.button?.toolTip = nil }
  }
  func menuNeedsUpdate(_ menu: NSMenu) {
    menu.removeAllItems()
    let s = read()
    switch s {
    case .bad(let why):
      menu.addItem(withTitle: "⚠ \(why)", action: nil, keyEquivalent: "").isEnabled = false
      menu.addItem(withTitle: snapPath, action: nil, keyEquivalent: "").isEnabled = false
    case .ok(let rows):
      let lanes = ["waiting", "ready", "working", "idle"].map { "\(count(s, $0)) \($0)" }.joined(separator: " · ")
      menu.addItem(withTitle: lanes, action: nil, keyEquivalent: "").isEnabled = false
      for (lane, head) in [("waiting", "Waiting on you"), ("ready", "Ready")] {
        let sel = rows.filter { $0.lane == lane }
        if sel.isEmpty { continue }
        menu.addItem(.separator())
        menu.addItem(withTitle: head, action: nil, keyEquivalent: "").isEnabled = false
        for r in sel {
          let mi = NSMenuItem(title: label(r), action: #selector(jump(_:)), keyEquivalent: "")
          mi.target = self; mi.representedObject = r.id; menu.addItem(mi)
        }
      }
    }
    menu.addItem(.separator())
    menu.addItem(withTitle: "Quit", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
  }
  @objc func jump(_ sender: NSMenuItem) {
    guard let id = sender.representedObject as? String else { return }
    DispatchQueue.global().async {
      let p = Process(), err = Pipe()
      p.executableURL = URL(fileURLWithPath: centerPath); p.arguments = ["jump", id]
      p.standardError = err
      do { try p.run() } catch { return DispatchQueue.main.async { self.alert("Could not run \(centerPath): \(error)") } }
      let text = String(decoding: err.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
      p.waitUntilExit()
      DispatchQueue.main.async {
        if p.terminationStatus != 0 { self.alert("agent-center jump \(id) exited \(p.terminationStatus):\n\(text)") }
        else { NSRunningApplication.runningApplications(withBundleIdentifier: "com.googlecode.iterm2").first?.activate() }
      }
    }
  }
  func alert(_ msg: String) {
    let a = NSAlert(); a.messageText = "agent-center jump failed"; a.informativeText = msg
    NSApp.activate(); a.runModal()
  }
}

if CommandLine.arguments.contains("--selftest") { selftest() }
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let delegate = App()
app.delegate = delegate
app.run()
