// focus-guard.swift (built and run by bin/focus-guard): stops apps that coding agents launch or drive (agent Chrome, Playwright, Electron
// dev builds, anything started under a claude/codex/gemini process) from taking keyboard focus.
// When one becomes frontmost without Lashaw clicking or cmd-tabbing to it, the app Lashaw was
// using is made frontmost again. The agent's window stays open behind it.
// Needs no macOS permissions: input timing comes from CGEventSource idle counters.
import AppKit
import CoreGraphics

let home = NSHomeDirectory()
let pauseFile = home + "/.claude/local/focus-guard/paused-until"
let logPath = home + "/Library/Logs/focus-guard.log"
// Written by ~/.claude/hooks/stamp-app-launch.sh when an agent's Bash command
// may open or activate an app (open -a, osascript, electron, ...).
let stampFile = home + "/.claude/local/focus-guard/agent-launch-at"

// Command-line markers of an agent-driven app.
let markers = [
  "--remote-debugging-port", "--enable-automation", "agent-browser/profile", "ms-playwright",
  "puppeteer", "Google Chrome for Testing", "Chromium.app", "/node_modules/electron/dist/",
  home + "/dev/", home + "/work/",
]
// An ancestor process with one of these names means an agent started the app directly.
let agentAncestors: Set<String> = ["claude", "codex", "gemini"]

func log(_ s: String) {
  let line = "\(ISO8601DateFormatter.string(from: Date(), timeZone: .current, formatOptions: [.withInternetDateTime])) \(s)\n"
  if let h = FileHandle(forWritingAtPath: logPath) { h.seekToEndOfFile(); h.write(line.data(using: .utf8)!); h.closeFile() }
  else { FileManager.default.createFile(atPath: logPath, contents: line.data(using: .utf8)) }
}

func procArgs(_ pid: pid_t) -> String {
  var mib: [Int32] = [CTL_KERN, KERN_PROCARGS2, pid]
  var size = 0
  guard sysctl(&mib, 3, nil, &size, nil, 0) == 0, size > 0 else { return "" }
  var buf = [UInt8](repeating: 0, count: size)
  guard sysctl(&mib, 3, &buf, &size, nil, 0) == 0, size > 4 else { return "" }
  // argc, exec path, padding, argv... ; join everything after argc, NULs as spaces, stop at env
  let argc = buf.withUnsafeBytes { $0.load(as: Int32.self) }
  var parts: [String] = []; var cur = [UInt8](); var i = 4; var seenArgs = -1
  while i < size, seenArgs < Int(argc) {
    if buf[i] == 0 { if !cur.isEmpty { parts.append(String(decoding: cur, as: UTF8.self)); seenArgs += 1; cur = [] } }
    else { cur.append(buf[i]) }
    i += 1
  }
  return parts.joined(separator: " ")
}

func parentAndName(_ pid: pid_t) -> (pid_t, String)? {
  var info = kinfo_proc(); var size = MemoryLayout<kinfo_proc>.stride
  var mib: [Int32] = [CTL_KERN, KERN_PROC, KERN_PROC_PID, pid]
  guard sysctl(&mib, 4, &info, &size, nil, 0) == 0, size > 0 else { return nil }
  let name = withUnsafePointer(to: info.kp_proc.p_comm) {
    $0.withMemoryRebound(to: CChar.self, capacity: Int(MAXCOMLEN) + 1) { String(cString: $0) } }
  return (info.kp_eproc.e_ppid, name)
}

func stampAge() -> Double {
  guard let s = try? String(contentsOfFile: stampFile, encoding: .utf8),
        let t = Double(s.trimmingCharacters(in: .whitespacesAndNewlines)) else { return .infinity }
  return Date().timeIntervalSince1970 - t
}

// System apps and prompts (permission dialogs, password sheets) are never pushed back.
func isSystem(_ app: NSRunningApplication) -> Bool {
  let p = app.bundleURL?.path ?? ""
  return p.hasPrefix("/System/") || p.hasPrefix("/Library/") || p.contains("CoreServices")
}

// Dock, Finder and Spotlight launches record a parent app; `open` from a shell records none.
func hasParentApp(_ pid: pid_t) -> Bool {
  let p = Process(); let out = Pipe()
  p.executableURL = URL(fileURLWithPath: "/usr/bin/lsappinfo")
  p.arguments = ["info", "-only", "parentasn", "-app", "pid=\(pid)"]
  p.standardOutput = out; p.standardError = FileHandle.nullDevice
  guard (try? p.run()) != nil else { return true }
  p.waitUntilExit()
  return String(decoding: out.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self).contains("parentASN=")
}

var verdicts: [pid_t: String?] = [:]  // pid -> reason it is agent-driven, or nil

func agentReason(_ app: NSRunningApplication) -> String? {
  let pid = app.processIdentifier
  if let v = verdicts[pid] { return v }
  var reason: String? = nil
  let args = procArgs(pid) + " " + (app.bundleURL?.path ?? "")
  if let m = markers.first(where: { args.contains($0) }) { reason = "marker \(m)" }
  if reason == nil, !isSystem(app), let launched = app.launchDate,
     Date().timeIntervalSince(launched) < 30, stampAge() < 15 + Date().timeIntervalSince(launched),
     !hasParentApp(pid) { reason = "launched by an agent command" }
  var p = pid; var hops = 0
  while reason == nil, p > 1, hops < 30, let (pp, _) = parentAndName(p) {
    if pp > 1, let (_, n) = parentAndName(pp), agentAncestors.contains(n) { reason = "started by \(n)" }
    p = pp; hops += 1
  }
  verdicts[pid] = reason
  return reason
}

func since(_ t: CGEventType) -> Double { CGEventSource.secondsSinceLastEventType(.hidSystemState, eventType: t) }

// The app whose window was under the pointer at each click, read the moment the click happens
// (before any activation reorders windows). Mouse monitoring needs no macOS permission.
// The Dock also keeps an invisible window over the whole screen, above every app (seen on macOS 27,
// 2026-12-22), so "topmost window under the pointer" named the Dock for every click. That window
// counts as the Dock only where the Dock bar is; anywhere else, look at the window beneath it.
// (Mission Control draws more Dock windows under it, so clicks there still count as the Dock.)
func onDockBar(_ pt: CGPoint, screen r: CGRect) -> Bool {
  let d = UserDefaults(suiteName: "com.apple.dock")
  let tile = max(d?.double(forKey: "tilesize") ?? 0, 48)  // unset means the system default size
  let big = d?.bool(forKey: "magnification") == true ? max(d?.double(forKey: "largesize") ?? 0, tile) : tile
  let depth = CGFloat(big + 30)  // tile plus the bar's padding and gap from the screen edge
  switch d?.string(forKey: "orientation") ?? "bottom" {
  case "left": return pt.x < r.minX + depth
  case "right": return pt.x > r.maxX - depth
  default: return pt.y > r.maxY - depth  // CGWindow coordinates: y grows downward
  }
}
func isDockOverlay(_ r: CGRect, _ owner: String) -> Bool {
  guard owner == "Dock" else { return false }
  var n: UInt32 = 0; var ids = [CGDirectDisplayID](repeating: 0, count: 16)
  guard CGGetActiveDisplayList(16, &ids, &n) == .success else { return false }
  return ids.prefix(Int(n)).contains { CGDisplayBounds($0) == r }
}
var lastClick: (at: Date, ownerPid: pid_t, owner: String)? = nil
func windowOwner(at pt: CGPoint) -> (pid_t, String)? {
  guard let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID)
          as? [[String: Any]] else { return nil }
  var skippedOverlay = false
  for w in list {  // front to back
    guard let b = w[kCGWindowBounds as String] as? [String: CGFloat],
          let r = CGRect(dictionaryRepresentation: b as CFDictionary), r.contains(pt),
          (w[kCGWindowAlpha as String] as? Double ?? 1) > 0,
          let pid = w[kCGWindowOwnerPID as String] as? pid_t else { continue }
    let owner = w[kCGWindowOwnerName as String] as? String ?? "?"
    if !skippedOverlay, isDockOverlay(r, owner), !onDockBar(pt, screen: r) { skippedOverlay = true; continue }
    return (pid, owner)
  }
  // No window there: the bare desktop, which belongs to Finder (its window is excluded above).
  guard let f = NSRunningApplication.runningApplications(withBundleIdentifier: "com.apple.finder").first else { return nil }
  return (f.processIdentifier, "Finder")
}
// `focus-guard-bin --owner-at x y`: print which app a click there would count for, and exit.
if CommandLine.arguments.count == 4, CommandLine.arguments[1] == "--owner-at",
   let x = Double(CommandLine.arguments[2]), let y = Double(CommandLine.arguments[3]) {
  print(windowOwner(at: CGPoint(x: x, y: y)).map { "\($0.1) \($0.0)" } ?? "none"); exit(0)
}
if CommandLine.arguments.count > 1 {
  FileHandle.standardError.write("focus-guard-bin: bad arguments; usage: focus-guard-bin [--owner-at x y]\n".data(using: .utf8)!); exit(2)
}
let clickMonitor = NSEvent.addGlobalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown, .otherMouseDown]) { _ in
  guard let pt = CGEvent(source: nil)?.location, let (pid, owner) = windowOwner(at: pt) else { return }
  lastClick = (Date(), pid, owner)
}

// cmd-tab: macOS holds back the key and modifier counters until after the switch, so
// "time since the last key" reads stale. The live key state does not: sample 20 times a second
// for Tab down while cmd is held (measured 2026-12-05). Typing never does that.
var lastCmdTab = Date.distantPast
let sampler = Timer(timeInterval: 0.05, repeats: true) { _ in
  if CGEventSource.flagsState(.hidSystemState).contains(.maskCommand),
     CGEventSource.keyState(.hidSystemState, key: 0x30) { lastCmdTab = Date() }  // 0x30 = Tab
}
sampler.tolerance = 0.01
RunLoop.main.add(sampler, forMode: .common)

// Input ages, sampled the moment an activation arrives (before any slow lookups).
struct Input {
  let click = min(since(.leftMouseDown), since(.rightMouseDown), since(.otherMouseDown))
  let cmdTab = Date().timeIntervalSince(lastCmdTab)
  let clicked = lastClick
  // A click picks app X only if it landed on X's window or on system UI (Dock, the cmd-tab
  // switcher, Mission Control, a notification). A click inside the app Lashaw is working in
  // (Messages, Sublime, their own Chrome...) never lets another app take over.
  func clickPicks(_ pid: pid_t) -> Bool {
    guard let c = clicked, Date().timeIntervalSince(c.at) < click + 0.5 else { return true }  // no monitor data: trust timing
    if c.ownerPid == pid { return true }
    return NSRunningApplication(processIdentifier: c.ownerPid)?.activationPolicy != .regular
  }
  // Lashaw chose this app: a click on it (window, Dock, switcher) or a cmd-tab just before it
  // came forward.
  func chose(_ pid: pid_t) -> Bool { (click < 2.0 && clickPicks(pid)) || cmdTab < 1.5 }
  // Looser test for a second try at an app just pushed back.
  func retried(_ pid: pid_t) -> Bool { (click < 4.0 && clickPicks(pid)) || cmdTab < 4.0 }
  var text: String {
    String(format: "click %.1fs ago", click) + (clicked.map { " on \($0.owner)" } ?? "")
      + String(format: ", cmd-tab %.1fs ago", min(cmdTab, 999))
  }
}

func paused() -> Bool {
  guard let s = try? String(contentsOfFile: pauseFile, encoding: .utf8),
        let until = Double(s.trimmingCharacters(in: .whitespacesAndNewlines)) else { return false }
  return Date().timeIntervalSince1970 < until
}

var lastUserApp: NSRunningApplication? = NSWorkspace.shared.frontmostApplication
var lastBlock: (pid: pid_t, at: Date)? = nil      // the app pushed back most recently
var lastChoice: (pid: pid_t, at: Date)? = nil     // the agent app Lashaw chose most recently

// Hand focus back by process, not bundle id: the agent's Chrome and Lashaw's own Chrome share
// com.google.Chrome, so `open -b` alone could pick the wrong one. activate(from:) is the
// cooperative-activation call a background process may make on macOS 14 and later.
func restore(_ target: NSRunningApplication, from thief: NSRunningApplication) {
  if !target.activate(from: thief, options: []) { target.activate(options: []) }
  DispatchQueue.main.asyncAfter(deadline: .now() + 0.15) {
    guard NSWorkspace.shared.frontmostApplication?.processIdentifier == thief.processIdentifier,
          !target.isTerminated else { return }
    guard let id = target.bundleIdentifier,
          NSRunningApplication.runningApplications(withBundleIdentifier: id).count == 1 else {
      log("could not return focus to \(target.localizedName ?? "?") (pid \(target.processIdentifier))"); return
    }
    let p = Process(); p.executableURL = URL(fileURLWithPath: "/usr/bin/open"); p.arguments = ["-b", id]
    try? p.run()
  }
}

// A windowless background app is a candidate for App Nap, which can hold activation
// notifications for seconds; by then Lashaw's own cmd-tab or click looks stale and gets
// pushed back. This assertion keeps delivery immediate.
let noNap = ProcessInfo.processInfo.beginActivity(
  options: [.userInitiatedAllowingIdleSystemSleep, .latencyCritical], reason: "focus-guard watches app activations")

let debug = ProcessInfo.processInfo.environment["FOCUS_GUARD_DEBUG"] != nil
let nc = NSWorkspace.shared.notificationCenter
nc.addObserver(forName: NSWorkspace.didActivateApplicationNotification, object: nil, queue: .main) { n in
  let input = Input()
  guard let app = n.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication else { return }
  let name = app.localizedName ?? "?", pid = app.processIdentifier
  if debug { log("activated \(name) pid \(pid); \(input.text)") }
  var reason = agentReason(app)
  // An agent command just ran `open -a`/osascript: an already-running app it brings forward too.
  if reason == nil, stampAge() < 5, !isSystem(app) { reason = "activated by an agent command" }
  guard let reason else { lastUserApp = app; return }
  // Allowed: Lashaw's click or cmd-tab; a second try at the app just pushed back; the agent
  // app Lashaw chose seconds ago coming forward again (Chrome re-activates when a window opens).
  let retry = lastBlock.map { $0.pid == pid && Date().timeIntervalSince($0.at) < 10 } ?? false
  let recent = lastChoice.map { $0.pid == pid && Date().timeIntervalSince($0.at) < 3 } ?? false
  let chose = input.chose(pid), retried = retry && input.retried(pid)
  if chose || retried || recent || paused() {
    log("allowed \(name) (pid \(pid), \(reason)): \(chose ? "chosen" : retried ? "second try" : recent ? "chosen just before" : "paused"); \(input.text)")
    if chose || retried { lastChoice = (pid, Date()) }
    lastBlock = nil; lastUserApp = app; return
  }
  // lastUserApp is whatever Lashaw was on: any app they chose, agent-launched or not.
  guard let back = lastUserApp, !back.isTerminated, back.processIdentifier != app.processIdentifier else {
    if debug { log("not restoring for \(name): back=\(lastUserApp?.localizedName ?? "nil")") }
    return
  }
  log("blocked \(name) (pid \(pid), \(reason)); returned focus to \(back.localizedName ?? "?"); \(input.text)")
  lastBlock = (pid, Date())
  restore(back, from: app)
}
nc.addObserver(forName: NSWorkspace.didTerminateApplicationNotification, object: nil, queue: .main) { n in
  if let app = n.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication {
    verdicts.removeValue(forKey: app.processIdentifier)
  }
}
log("started (pid \(getpid()))")
NSApplication.shared.setActivationPolicy(.prohibited)
NSApplication.shared.run()
