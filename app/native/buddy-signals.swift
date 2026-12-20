// Desk Buddy OS signals helper (contract section 5). JSON lines on stdout:
//   {"type":"front","app":"Safari","bundle":"com.apple.Safari","t":...}   event-driven app switch
//   {"type":"title","app":"Google Chrome","title":"YouTube - lofi","t":...} browsers, <= 1 Hz, on change
//   {"type":"idle","sec":12.3,"t":...}                                       <= 4 Hz, on change > 0.5 s
// Exits when stdin closes (parent died). Automation/Accessibility denial is tolerated.
import AppKit
import ApplicationServices
import CoreGraphics
import Foundation

setvbuf(stdout, nil, _IOLBF, 0)
signal(SIGPIPE, SIG_IGN)

func now() -> Double { Date().timeIntervalSince1970 * 1000 }

func emit(_ obj: [String: Any]) {
  guard let data = try? JSONSerialization.data(withJSONObject: obj, options: []),
    var line = String(data: data, encoding: .utf8)
  else { return }
  line += "\n"
  FileHandle.standardOutput.write(line.data(using: .utf8)!)
}

let scriptable: [String: String] = [
  "com.google.Chrome": "tell application id \"com.google.Chrome\" to get title of active tab of front window",
  "com.google.Chrome.canary":
    "tell application id \"com.google.Chrome.canary\" to get title of active tab of front window",
  "company.thebrowser.Browser":
    "tell application id \"company.thebrowser.Browser\" to get title of active tab of front window",
  "com.brave.Browser": "tell application id \"com.brave.Browser\" to get title of active tab of front window",
  "com.microsoft.edgemac":
    "tell application id \"com.microsoft.edgemac\" to get title of active tab of front window",
  "com.apple.Safari": "tell application id \"com.apple.Safari\" to get name of front document",
]
var compiled: [String: NSAppleScript] = [:]
var denied = Set<String>()  // bundles whose AppleScript failed with a permission error
var frontApp = ""
var frontBundle = ""
var frontPid: pid_t = 0
var lastTitle = ""
var lastTitleApp = ""

// Accessibility fallback: focused window title of any app (needs Accessibility permission).
func axTitle(_ pid: pid_t) -> String? {
  guard AXIsProcessTrusted(), pid > 0 else { return nil }
  let app = AXUIElementCreateApplication(pid)
  var win: CFTypeRef?
  guard AXUIElementCopyAttributeValue(app, kAXFocusedWindowAttribute as CFString, &win) == .success,
    let w = win
  else { return nil }
  var title: CFTypeRef?
  guard AXUIElementCopyAttributeValue(w as! AXUIElement, kAXTitleAttribute as CFString, &title) == .success
  else { return nil }
  return title as? String
}

func browserTitle() -> String? {
  if let src = scriptable[frontBundle], !denied.contains(frontBundle) {
    let script = compiled[frontBundle] ?? NSAppleScript(source: src)!
    compiled[frontBundle] = script
    var err: NSDictionary?
    let out = script.executeAndReturnError(&err)
    if let e = err {
      let code = (e[NSAppleScript.errorNumber] as? Int) ?? 0
      // -1743 not authorized, -1744 consent pending, -600 not running: stop asking for denial.
      if code == -1743 || code == -1744 { denied.insert(frontBundle) }
      return axTitle(frontPid)
    }
    return out.stringValue
  }
  return axTitle(frontPid)
}

func pollTitle() {
  guard scriptable[frontBundle] != nil || AXIsProcessTrusted() else { return }
  guard let title = browserTitle() else { return }
  if title != lastTitle || frontApp != lastTitleApp {
    lastTitle = title
    lastTitleApp = frontApp
    emit(["type": "title", "app": frontApp, "title": String(title.prefix(300)), "t": now()])
  }
}

func setFront(_ app: NSRunningApplication?) {
  guard let app = app else { return }
  frontApp = app.localizedName ?? ""
  frontBundle = app.bundleIdentifier ?? ""
  frontPid = app.processIdentifier
  emit(["type": "front", "app": frontApp, "bundle": frontBundle, "t": now()])
  // Title of the newly focused app right away (after the front line has gone out).
  DispatchQueue.main.async { pollTitle() }
}

NSWorkspace.shared.notificationCenter.addObserver(
  forName: NSWorkspace.didActivateApplicationNotification, object: nil, queue: .main
) { note in
  setFront(note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication)
}
setFront(NSWorkspace.shared.frontmostApplication)

// Tab titles change without app switches: poll at 1 Hz, emit on change only.
Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { _ in pollTitle() }

// Idle seconds at 4 Hz; emit when moved by >= 0.5 s (activity resets it to ~0).
var lastIdle = -10.0
let anyInput = CGEventType(rawValue: ~0)!
Timer.scheduledTimer(withTimeInterval: 0.25, repeats: true) { _ in
  let sec = CGEventSource.secondsSinceLastEventType(.combinedSessionState, eventType: anyInput)
  if abs(sec - lastIdle) >= 0.5 {
    lastIdle = sec
    emit(["type": "idle", "sec": (sec * 10).rounded() / 10, "t": now()])
  }
}

// Parent death closes stdin: exit instead of orphaning.
DispatchQueue.global().async {
  while FileHandle.standardInput.availableData.count > 0 {}
  exit(0)
}

let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
app.run()
