// Stash pet: a desktop overlay. 3D Stash walks up the screen to the menu bar and kicks the Wi-Fi icon away.
//   swiftc -O StashPet.swift -o StashPet && ./StashPet <frames-folder> [--demo]
// 1. finds the real Wi-Fi icon in the menu bar (Accessibility) and lays an exact pixel copy of it on top
// 2. switches Wi-Fi off: the real icon underneath turns into the crossed-out one, hidden by the copy
// 3. Stash (rendered from the 3D model) walks up to it and kicks the copy away, revealing the real "Wi-Fi off" icon
// --demo turns Wi-Fi back on after 8 seconds.
import AppKit
import ApplicationServices

let args = CommandLine.arguments
let frames = args.count > 1 ? args[1] : "pet"
let demo = args.contains("--demo")
func img(_ n: String) -> NSImage? { NSImage(contentsOfFile: "\(frames)/\(n).png") }
let walk = (0..<8).compactMap { img("walk\($0)") }
let kick = (0..<8).compactMap { img("kick\($0)") }

func sh(_ cmd: String) { let p = Process(); p.launchPath = "/bin/sh"; p.arguments = ["-c", cmd]; try? p.run(); p.waitUntilExit() }
func wifiDevice() -> String {
    let p = Process(); let pipe = Pipe(); p.launchPath = "/usr/sbin/networksetup"; p.arguments = ["-listallhardwareports"]; p.standardOutput = pipe
    try? p.run(); p.waitUntilExit()
    let s = String(data: pipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
    var wifi = false
    for line in s.split(separator: "\n") {
        if line.contains("Wi-Fi") || line.contains("AirPort") { wifi = true; continue }
        if wifi, line.hasPrefix("Device: ") { return String(line.dropFirst(8)) }
    }
    return "en0"
}

// --- find the Wi-Fi menu bar item (top-left origin coordinates) ---
func wifiRect() -> CGRect? {
    for app in NSWorkspace.shared.runningApplications where ["com.apple.controlcenter", "com.apple.systemuiserver"].contains(app.bundleIdentifier ?? "") {
        let ax = AXUIElementCreateApplication(app.processIdentifier)
        var bar: CFTypeRef?
        guard AXUIElementCopyAttributeValue(ax, "AXExtrasMenuBar" as CFString, &bar) == .success else { continue }
        var kids: CFTypeRef?
        AXUIElementCopyAttributeValue(bar as! AXUIElement, kAXChildrenAttribute as CFString, &kids)
        for item in (kids as? [AXUIElement]) ?? [] {
            var d: CFTypeRef?; AXUIElementCopyAttributeValue(item, kAXDescriptionAttribute as CFString, &d)
            var i: CFTypeRef?; AXUIElementCopyAttributeValue(item, "AXIdentifier" as CFString, &i)
            let label = ((d as? String) ?? "") + " " + ((i as? String) ?? "")
            guard label.lowercased().contains("wi") && (label.lowercased().contains("fi") || label.contains("wifi")) else { continue }
            var pos: CFTypeRef?, size: CFTypeRef?
            AXUIElementCopyAttributeValue(item, kAXPositionAttribute as CFString, &pos)
            AXUIElementCopyAttributeValue(item, kAXSizeAttribute as CFString, &size)
            var p = CGPoint.zero, s = CGSize.zero
            AXValueGetValue(pos as! AXValue, .cgPoint, &p); AXValueGetValue(size as! AXValue, .cgSize, &s)
            return CGRect(origin: p, size: s)
        }
    }
    return nil
}

func overlay(_ frame: NSRect, _ view: NSView) -> NSWindow {
    let w = NSWindow(contentRect: frame, styleMask: .borderless, backing: .buffered, defer: false)
    w.isOpaque = false; w.backgroundColor = .clear; w.hasShadow = false; w.ignoresMouseEvents = true
    w.level = NSWindow.Level(rawValue: Int(CGWindowLevelForKey(.mainMenuWindow)) + 2)
    w.collectionBehavior = [.canJoinAllSpaces, .stationary, .ignoresCycle]
    w.contentView = view; w.orderFrontRegardless(); return w
}

class Pet: NSObject, NSApplicationDelegate {
    var wifiWin: NSWindow!, stashWin: NSWindow!, stashView = NSImageView(), dev = "en0"
    func applicationDidFinishLaunching(_ n: Notification) {
        guard AXIsProcessTrustedWithOptions([kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary) else {
            print("Allow Accessibility for this app (System Settings > Privacy & Security > Accessibility), then run again."); NSApp.terminate(nil); return }
        guard let r = wifiRect(), let screen = NSScreen.screens.first else { print("Couldn't find the Wi-Fi icon in the menu bar."); NSApp.terminate(nil); return }
        dev = wifiDevice()
        // exact pixel copy of the icon as it is now (Wi-Fi on)
        let shot = CGWindowListCreateImage(r, .optionOnScreenOnly, kCGNullWindowID, [.bestResolution])
        let copy = NSImageView(frame: NSRect(origin: .zero, size: r.size))
        if let s = shot { copy.image = NSImage(cgImage: s, size: r.size) }
        else { copy.image = NSImage(systemSymbolName: "wifi", accessibilityDescription: nil) }
        copy.wantsLayer = true
        let H = screen.frame.height
        let iconFrame = NSRect(x: r.origin.x, y: H - r.origin.y - r.height, width: r.width, height: r.height)
        wifiWin = overlay(iconFrame, copy)
        // Wi-Fi off underneath (the copy hides the change)
        DispatchQueue.global().async { sh("/usr/sbin/networksetup -setairportpower \(self.dev) off") }
        // Stash appears near the bottom right and walks up to just below the icon
        let size: CGFloat = 170
        stashView.frame = NSRect(x: 0, y: 0, width: size, height: size); stashView.imageScaling = .scaleProportionallyUpOrDown
        let start = NSPoint(x: min(iconFrame.midX + 60, screen.frame.maxX - size), y: 40)
        let end = NSPoint(x: iconFrame.midX - size * 0.62, y: iconFrame.minY - size * 0.80)
        stashWin = overlay(NSRect(origin: start, size: NSSize(width: size, height: size)), stashView)
        walk(from: start, to: end, step: 0)
    }
    func walk(from a: NSPoint, to b: NSPoint, step: Int) {
        let total = 90
        if step > total { doKick(); return }
        let t = CGFloat(step) / CGFloat(total)
        stashView.image = walk[step / 2 % max(1, walk.count)]
        stashWin.setFrameOrigin(NSPoint(x: a.x + (b.x - a.x) * t, y: a.y + (b.y - a.y) * t))
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.0 / 30) { self.walk(from: a, to: b, step: step + 1) }
    }
    func doKick(_ i: Int = 0) {
        if i < kick.count { stashView.image = kick[i] }
        if i == 4 { fly() }
        if i < kick.count - 1 { DispatchQueue.main.asyncAfter(deadline: .now() + 0.07) { self.doKick(i + 1) } }
        else { DispatchQueue.main.asyncAfter(deadline: .now() + 1.6) { self.leave() } }
    }
    func fly(_ i: Int = 0) {    // the copy spins up and away, revealing the real crossed-out icon
        let o = wifiWin.frame.origin
        wifiWin.setFrameOrigin(NSPoint(x: o.x + 14, y: o.y + 9 - CGFloat(i) * 0.9))
        wifiWin.contentView?.layer?.setAffineTransform(CGAffineTransform(rotationAngle: CGFloat(i) * 0.35))
        wifiWin.alphaValue = max(0, 1 - CGFloat(i) / 28)
        if i < 28 { DispatchQueue.main.asyncAfter(deadline: .now() + 1.0 / 30) { self.fly(i + 1) } } else { wifiWin.orderOut(nil) }
    }
    func leave(_ i: Int = 0) {
        stashWin.alphaValue = max(0, 1 - CGFloat(i) / 20)
        if i < 20 { DispatchQueue.main.asyncAfter(deadline: .now() + 1.0 / 30) { self.leave(i + 1) } ; return }
        stashWin.orderOut(nil)
        if demo { DispatchQueue.main.asyncAfter(deadline: .now() + 5) { sh("/usr/sbin/networksetup -setairportpower \(self.dev) on"); NSApp.terminate(nil) } }
        else { NSApp.terminate(nil) }
    }
}
let app = NSApplication.shared; app.setActivationPolicy(.accessory)
let d = Pet(); app.delegate = d; app.run()
