#!/usr/bin/env python3
"""Shows someone how to allow Unbrick one permission, right next to the Settings window where they do it.

  python3 settingsguide.py open full-disk        open Settings there, with Stash beside it pointing at the list
  python3 settingsguide.py status full-disk      prints one word: on, off, unknown or not-needed

Permissions: full-disk, accessibility, notifications, login-items.  Extra for open: --seconds N (close by itself).
Exit codes: 0 shown, already on or not needed; 1 Settings could not be opened (the steps are printed); 2 wrong words.

What it does: opens the right page of Settings and puts a small window beside it with the steps and, on a Mac, a box
holding the app to drag onto the list. It only shows the way. It never presses anything, never changes a setting and
never sees a password: the Mac asks for that itself.

How: on a Mac the window is drawn by osascript (JavaScript), which every Mac has, so it needs neither PyObjC nor a
permission of its own. On Windows it is a small PowerShell window. If either can't open, the same steps open as a page
(settingsguide.html, which also holds the pictures of Stash).

macOS 27.3 changed these lists: an app can no longer be dragged onto them, only added with +, and a person can allow
single folders instead of the whole disk. support.apple.com/149699
"""
import errno, json, os, platform, plistlib, re, shutil, signal, subprocess, sys, tempfile, threading, time

OS = platform.system(); HERE = os.path.dirname(os.path.abspath(__file__)); PAGE = os.path.join(HERE, "settingsguide.html")
NAMES = {"full-disk": "Full Disk Access", "accessibility": "Accessibility", "notifications": "Notifications", "login-items": "Login Items"}
LIMIT = 900                                     # the window never stays longer than 15 minutes
JOBS = ("com.unbrick.guardian", "com.unbrick.autostart")
DAEMONS = "/Library/LaunchDaemons"

def say(s): print(s, flush=True)

def out(cmd, timeout=10):
    try: return subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.SubprocessError): return None

def mac_version():
    r = out(["sw_vers", "-productVersion"]); n = re.findall(r"\d+", r.stdout if r else "")
    return (int(n[0]), int(n[1]) if len(n) > 1 else 0) if n else (13, 0)

# ---------------------------------------------------------------- who is asking
def is_root(): return hasattr(os, "geteuid") and os.geteuid() == 0

def screen_uid():
    """The person at the screen: the repair helper runs as root, and a window must not."""
    for v in (os.environ.get("UNBRICK_UID"), os.environ.get("SUDO_UID")):
        if v and v.isdigit() and v != "0": return v
    try: return str(os.stat("/dev/console").st_uid)
    except OSError: return "0"

def as_person(cmd):
    uid = screen_uid()
    return ["launchctl", "asuser", uid, "sudo", "-n", "-u", "#" + uid] + cmd if OS == "Darwin" and is_root() and uid != "0" else cmd

def home(): return os.environ.get("UNBRICK_HOME") or os.environ.get("UNBRICK_USER_HOME") or os.path.expanduser("~")

def asking_app():
    """The app macOS holds responsible for Unbrick's tools: Unbrick itself or, started by hand, Terminal. That one, and
    no other, has to be allowed."""
    r = out(["ps", "-axww", "-o", "pid=", "-o", "ppid=", "-o", "comm="]); table = {}
    for l in (r.stdout.splitlines() if r else []):
        m = re.match(r"\s*(\d+)\s+(\d+)\s+(.*)", l)
        if m: table[int(m[1])] = (int(m[2]), m[3].strip())
    pid, found = os.getpid(), None
    for _ in range(40):
        if pid not in table or pid <= 1: break
        m = re.match(r"(.*?\.app)/Contents/MacOS/", table[pid][1])
        if m and os.path.basename(m[1]) != "Python.app": found = m[1]; break
        pid = table[pid][0]
    if found and "/AppTranslocation/" not in found: return found
    # macOS runs a freshly downloaded app from a hidden copy: point at the real one
    stick = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
    for d in ("/Applications", os.path.join(home(), "Applications"), stick, os.path.dirname(stick)):
        for n in ("Unbrick.app", "Unbrick (Intel Mac).app"):
            if os.path.isdir(os.path.join(d, n)): return os.path.join(d, n)
    return found

def app_name(app):
    n = os.path.basename(app or "")[:-4]
    return "Unbrick" if n.startswith("Unbrick") else n

def workdir():
    """A new folder that both this program and the person's own window or browser can read. Root's usual one on a Mac is closed to them."""
    d = tempfile.mkdtemp(prefix="unbrick-guide-", dir="/tmp" if OS == "Darwin" and is_root() else None); os.chmod(d, 0o755); return d

# ---------------------------------------------------------------- is it on already
def status(perm):
    """on / off / unknown / not-needed. Looks without asking macOS to show anything."""
    if perm == "accessibility" and OS == "Darwin":
        if is_root(): return "unknown"          # root is trusted anyway, which says nothing about the app
        try:
            import ctypes
            f = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices").AXIsProcessTrusted
            f.restype = ctypes.c_ubyte
            return "on" if f() else "off"
        except (OSError, AttributeError): return "unknown"
    if guide(perm)["skip"]: return "not-needed"
    if OS != "Darwin": return "unknown"
    if perm == "full-disk":
        blocked = False; db = "Library/Application Support/com.apple.TCC/TCC.db"      # a file every Mac has and always guards
        for f in (os.path.join(home(), db), "/" + db):
            try: os.close(os.open(f, os.O_RDONLY)); return "on"          # opened, never read
            except OSError as ex: blocked |= ex.errno == errno.EPERM     # the privacy guard says EPERM, plain file rights EACCES
        return "off" if blocked and mac_version() < (27, 3) else "unknown"   # from 27.3 single folders may be allowed instead
    if perm == "login-items" and any((r := out(["launchctl", "print", "system/" + j])) and r.returncode for j in installed_jobs()): return "off"
    return "unknown"

def installed_jobs():
    """{label: name of the program that runs it} for the background helpers a person has set up."""
    d = {}
    for j in JOBS:
        try:
            with open(os.path.join(DAEMONS, j + ".plist"), "rb") as f: d[j] = os.path.basename(plistlib.load(f)["ProgramArguments"][0])
        except (OSError, KeyError, IndexError, ValueError, TypeError, plistlib.InvalidFileException): pass
    return d

# ---------------------------------------------------------------- the words
def guide(perm, app=None, ver=None, page=False):
    """Everything the window shows. skip: why nothing has to be allowed here. aim: how far down the Settings window
    (in points) Stash points. page: worded for the plain page, where the app is dragged from Finder instead."""
    g = dict(perm=perm, place=NAMES[perm], skip="", title="", why="", steps=[], note="", url="", app="", name="", aim=200, drag="")
    if OS == "Windows":
        g["skip"] = {"full-disk": "Windows has no switch for this. Unbrick asks for administrator rights when it opens, and that is enough.",
                     "accessibility": "Unbrick doesn't need this on Windows.",
                     "login-items": "Nothing to switch on. On Windows, Guardian and auto-start are scheduled tasks and don't use the Startup apps list."}.get(perm, "")
        if perm == "notifications":
            g.update(title="Let Unbrick's messages through", url="ms-settings:notifications",
                     why="Auto-start sends a message when a repair begins and ends. Repairs work without it.",
                     steps=["Turn on Notifications at the top.", "In the list below, turn on Windows PowerShell. Unbrick's messages use that name.",
                            "Not in the list yet? It appears after the first message."], note="Do not disturb hides messages too.")
        return g
    if OS != "Darwin": g["skip"] = "Nothing to allow. This is only needed on a Mac."; return g
    ver = ver or mac_version(); new = ver >= (27, 3); old = ver < (13, 0); name = app_name(app) or "the app you opened Unbrick with"
    pane = lambda anchor: "x-apple.systempreferences:" + ("com.apple.preference.security" if old else "com.apple.settings.PrivacySecurity.extension") + "?" + anchor
    lock = ["Click the padlock at the bottom left and type your Mac's password there."] if old else []
    if perm in ("full-disk", "accessibility"):
        g.update(app=app or "", name=name)
        if not app: add = [f"Press + under the list and choose {name}."]
        elif new: add = [f"Turn on {name} in the list. Not there? Press + and choose it" + (", or drag it into the window that opens." if not page else ".")]
        else: add = [f"Drag {name} " + ("from the Finder window" if page else "from the box") + f" onto the list. Already there? Just turn it on."]
        if app: g["drag"] = "Drag me into the + window" if new else "Drag me onto the list"
        pw = [] if old else ["If the Mac asks for your password, type it there. Unbrick never sees it."]
    if perm == "full-disk":
        g.update(url=pane("Privacy_AllFiles"), title="Let Unbrick check private folders",
                 why="Your Mac hides phone backups, Mail and some other folders. Unbrick skips those until you allow it. Everything else works without this.",
                 steps=lock + add + (["If you can choose folders, pick only the ones you want checked. Don't use Bypass System Protections."] if new else pw)
                 + ["If you are offered Quit & Reopen, choose it. Then run the check again."])
        g["note"] = ("On but not working after an update? Select Unbrick, press the minus button, then add it again." if name == "Unbrick" else
                     f"This covers everything you run in {name}, so turn it off when you have finished." if app else "")
        if new: g["why"] += " If you see a long list of settings, click Full Disk Access first."
    elif perm == "accessibility":
        g["place"] = "System & App Protection Override" if new else "Device Control and Data Access" if ver >= (27, 0) else "Accessibility"
        g.update(url=pane("Privacy_Accessibility"), title="Let Stash find the Wi-Fi icon",
                 why="You can skip this. Only one of Stash's desktop animations uses it. No check or repair needs it.",
                 steps=lock + add + (["If you can choose apps, pick only Control Centre."] if new else pw), note="Turn it off again here at any time.")
    elif perm == "notifications":
        g.update(url="x-apple.systempreferences:com.apple.preference.notifications?id=com.apple.ScriptEditor2", title="Let Unbrick's messages through", aim=150,
                 why="Guardian and auto-start tell you things with a message. Checks and repairs work without it.",
                 steps=["If you see a list of apps, click Script Editor. It is the part of the Mac that shows Unbrick's messages.", "Turn on Allow notifications."],
                 note="A Focus such as Do Not Disturb hides messages too.")
    else:
        jobs = installed_jobs(); names = " and ".join(sorted(set(jobs.values())))
        if old: g["skip"] = "Nothing to switch on. Your version of macOS lets Unbrick's background helpers run by themselves."
        elif not jobs: g["skip"] = "Nothing to switch on. Guardian and auto-start aren't set up on this Mac."
        else: g.update(url="x-apple.systempreferences:com.apple.LoginItems-Settings.extension", title="Let Unbrick's helpers run", aim=330,
                       why="Guardian and auto-start work in the background. The Mac stops them if they are switched off here.",
                       steps=[f"In the lower list, turn on {names}. The Mac lists Unbrick's helpers under the program that runs them.", "If the Mac asks for your password, type it there. Unbrick never sees it."],
                       note="Not sure which one it is? Leave the others as they are.")
    return g

# ---------------------------------------------------------------- the Mac window
MAC = r"""
ObjC.import('Cocoa'); ObjC.import('CoreGraphics'); ObjC.import('QuartzCore');
const nil = $(), W = 268, SW = 150, SH = 182, TIPX = 147, TIPY = 91;
// where everything goes, measured from the top left of the main screen. S: Settings window or null. V: usable screen.
function place(S, V, h, aim) {
  const total = SH - 7 + h, clampY = y => Math.max(V.y, Math.min(y, V.y + V.h - total));
  if (!S) { const x = V.x + V.w - W - 16, y = clampY(V.y + (V.h - total) / 2); return { side: 'right', card: { x: x, y: y + SH - 7 }, stash: { x: x + 20, y: y } }; }
  const right = V.x + V.w - S.x - S.w, y = clampY(S.y + aim - TIPY);
  // no room on the right: on the left. On a small screen that is over Settings' own list, which is better than over its switches
  const side = right >= W + 10 ? 'right' : 'left';
  const cx = side == 'right' ? Math.min(S.x + S.w + 10, V.x + V.w - W - 4) : Math.max(S.x - W - 10, V.x + 4);
  // the tip of his finger touches the edge of Settings, so his hand never covers the switches
  const sx = side == 'right' ? Math.min(S.x + S.w - 5 - (SW - TIPX), V.x + V.w - SW) : Math.max(S.x + 5 - TIPX, V.x);
  return { side: side, card: { x: cx, y: y + SH - 7 }, stash: { x: sx, y: y } };
}
function list(option, id) {      // newer Macs hand the list over directly, older ones as a bare reference
  const ref = $.CGWindowListCopyWindowInfo(option, id); let a;
  try { a = ObjC.deepUnwrap(ref); } catch (e) {}
  if (!Array.isArray(a)) try { a = ObjC.deepUnwrap(ObjC.castRefToObject(ref)); } catch (e) {}
  return Array.isArray(a) ? a : [];
}
let winId = 0;
function settingsApp() { const a = $.NSRunningApplication.runningApplicationsWithBundleIdentifier('com.apple.systempreferences'); return a.count > 0 ? a.objectAtIndex(0).processIdentifier : 0; }
function settingsWindow(search) {
  const box = w => ({ x: w.kCGWindowBounds.X, y: w.kCGWindowBounds.Y, w: w.kCGWindowBounds.Width, h: w.kCGWindowBounds.Height });
  if (winId) { const w = list(8, winId)[0]; if (w && w.kCGWindowIsOnscreen) return box(w); winId = 0; }
  const pid = search && settingsApp(); if (!pid) return null;
  let best = null;
  for (const w of list(17, 0)) if (w.kCGWindowOwnerPID == pid && !w.kCGWindowLayer && w.kCGWindowBounds.Width > 400 && w.kCGWindowBounds.Height > 250
      && (!best || w.kCGWindowBounds.Height > best.kCGWindowBounds.Height)) best = w;
  if (!best) return null;
  winId = best.kCGWindowNumber; return box(best);
}
function tell(s) { $.NSFileHandle.fileHandleWithStandardOutput.writeData($(s + '\n').dataUsingEncoding(4)); }
function leave(why) { tell(why); $.NSApp.terminate(nil); }
// methods the parent class already has are given as plain functions: a Mac refuses types that differ from its own by a hair
// (Intel and Apple silicon Macs don't even agree on what yes and no are). own: types for the ones only a protocol describes.
function subclass(name, parent, protocols, methods, own) {
  const typed = Object.assign({}, methods); for (const k in own || {}) typed[k] = { types: own[k], implementation: methods[k] };
  const tries = [{ protocols: protocols, methods: methods }, { protocols: protocols, methods: typed }, { methods: typed }]; let last;
  for (const t of tries) try { ObjC.registerSubclass(Object.assign({ name: name, superclass: parent }, t)); return; } catch (e) { last = e; }
  throw last;
}
const url = G.app ? $.NSURL.fileURLWithPath(G.app) : null, icon = G.app ? $.NSWorkspace.sharedWorkspace.iconForFile(G.app) : null;
const yes = function (e) { return true; };      // the first click counts, although Settings is the active app
let dragging = false;
subclass('UnbrickDrag', 'NSView', ['NSDraggingSource'], {
  'acceptsFirstMouse:': yes,
  'mouseDown:': function (e) { dragging = false; },
  'mouseDragged:': function (e) {
    if (dragging) return; dragging = true;
    const item = $.NSDraggingItem.alloc.initWithPasteboardWriter(url);
    item.setDraggingFrameContents($.NSMakeRect(12, 13, 48, 48), icon);
    this.beginDraggingSessionWithItemsEventSource($.NSArray.arrayWithObject(item), e, this);
  },
  // copy, link or generic only: dropped in the wrong place, the app is never moved or thrown away
  'draggingSession:sourceOperationMaskForDraggingContext:': function (s, c) { return 7; },
}, { 'draggingSession:sourceOperationMaskForDraggingContext:': ['unsigned long', ['id', 'long']] });
subclass('UnbrickButton', 'NSButton', [], { 'acceptsFirstMouse:': yes });
subclass('UnbrickGuide', 'NSObject', ['NSWindowDelegate'], {
  'tick:': { types: ['void', ['id']], implementation: t => tick() },
  'done:': { types: ['void', ['id']], implementation: s => leave('done') },
  'find:': { types: ['void', ['id']], implementation: s => $.NSWorkspace.sharedWorkspace.activateFileViewerSelectingURLs($.NSArray.arrayWithObject(url)) },
  'windowWillClose:': function (n) { leave('done'); },
}, { 'windowWillClose:': ['void', ['id']] });
$.NSApplication.sharedApplication.setActivationPolicy(1);
const boss = $.UnbrickGuide.alloc.init;

// ---- the card: laid out from the top down, then hung in a window of that height
const items = []; let top = 27;
function text(s, size, weight, colour, x, w, gap) {
  const t = $.NSTextField.wrappingLabelWithString(s); t.font = $.NSFont.systemFontOfSizeWeight(size, weight); t.textColor = colour; t.selectable = false;
  const h = Math.ceil(t.cell.cellSizeForBounds($.NSMakeRect(0, 0, w, 10000)).height); items.push([t, x, top, w, h]); if (gap !== null) top += h + gap; return t;
}
const ink = $.NSColor.labelColor, soft = $.NSColor.secondaryLabelColor, inner = W - 32, body = [];
const title = text(G.title, 15, 0.4, ink, 16, inner, 6);
body.push(text(G.why, 11.5, 0, soft, 16, inner, 11));
if (G.drag) {
  const b = $.NSBox.alloc.initWithFrame($.NSMakeRect(0, 0, inner, 74)); b.boxType = 4; b.titlePosition = 0; b.cornerRadius = 12; b.borderWidth = 1.5;
  b.borderColor = $.NSColor.controlAccentColor; b.fillColor = $.NSColor.controlBackgroundColor;
  const pic = $.NSImageView.alloc.initWithFrame($.NSMakeRect(0, 0, 48, 48)); pic.image = icon; pic.imageScaling = 3;
  items.push([b, 16, top, inner, 74], [pic, 28, top + 13, 48, 48]); body.push(b, pic);
  const at = top; top = at + 19; body.push(text(G.name, 13, 0.3, ink, 86, inner - 82, 1)); body.push(text(G.drag, 11, 0, soft, 86, inner - 82, 0));
  const d = $.UnbrickDrag.alloc.initWithFrame($.NSMakeRect(0, 0, inner, 74)); d.toolTip = G.drag; items.push([d, 16, at, inner, 74]); body.push(d); top = at + 74 + 12;
}
G.steps.forEach((s, i) => { body.push(text(String(i + 1), 12.5, 0.4, $.NSColor.controlAccentColor, 16, 16, null)); body.push(text(s, 12.5, 0, ink, 34, inner - 18, 7)); });
if (G.note) { top += 2; body.push(text(G.note, 11, 0, soft, 16, inner, 8)); }
function button(label, action, x, w) {
  const b = $.UnbrickButton.alloc.initWithFrame($.NSMakeRect(0, 0, w, 28)); b.title = label; b.bezelStyle = 1; b.target = boss; b.action = action; items.push([b, x, top, w, 28]); return b;
}
if (G.app) body.push(button('Show in Finder', 'find:', 12, 130));
button('Close', 'done:', W - 12 - 84, 84); top += 28 + 12;
const H = top, floating = 3;
const card = $.NSPanel.alloc.initWithContentRectStyleMaskBackingDefer($.NSMakeRect(0, 0, W, H), 1 | 2 | 128 | 32768, 2, false);
card.title = 'Unbrick: ' + G.title; card.titleVisibility = 1; card.titlebarAppearsTransparent = true; card.releasedWhenClosed = false; card.hidesOnDeactivate = false;
card.level = floating; card.collectionBehavior = 1 | 256; card.becomesKeyOnlyIfNeeded = true; card.delegate = boss;
for (const n of [1, 2]) card.standardWindowButton(n).hidden = true;
for (const [v, x, y, w, h] of items) { v.setFrame($.NSMakeRect(x, H - y - h, w, h)); card.contentView.addSubview(v); }

// ---- Stash, in a window of his own that lets every click and drop through to Settings
const stash = $.NSWindow.alloc.initWithContentRectStyleMaskBackingDefer($.NSMakeRect(0, 0, SW, SH), 0, 2, false);
stash.opaque = false; stash.backgroundColor = $.NSColor.clearColor; stash.hasShadow = false; stash.ignoresMouseEvents = true; stash.releasedWhenClosed = false;
stash.level = floating + 1; stash.collectionBehavior = 1 | 256;
const stage = $.NSView.alloc.initWithFrame($.NSMakeRect(0, 0, SW, SH)); stage.layer = $.CALayer.layer; stage.wantsLayer = true; stash.contentView = stage;
function layer(parent, b64, ax, ay) {     // turns about the point (ax, ay)
  const l = $.CALayer.layer; l.anchorPoint = $.CGPointMake(ax, ay); l.bounds = $.CGRectMake(0, 0, SW, SH); l.position = $.CGPointMake(ax * SW, ay * SH); l.contentsGravity = 'resizeAspect';
  if (b64) l.contents = $.NSImage.alloc.initWithData($.NSData.alloc.initWithBase64EncodedStringOptions(b64, 0)); parent.addSublayer(l); return l;
}
const him = layer(stage.layer, null, 0.5, 0), torso = layer(him, G.art.body, 0.5, 0), lid = layer(him, G.art.lid, 0.5, 0), arm = layer(him, G.art.arm, 189 / 340, 1 - 222 / 412);
lid.opacity = 0;
function swing(l, key, a, b, secs) {
  const m = $.CABasicAnimation.animationWithKeyPath(key); m.fromValue = $(a); m.toValue = $(b); m.duration = secs; m.autoreverses = true; m.repeatCount = 1e6;
  m.timingFunction = $.CAMediaTimingFunction.functionWithName('easeInEaseOut'); l.addAnimationForKey(m, key);
}
if (!$.NSWorkspace.sharedWorkspace.accessibilityDisplayShouldReduceMotion) {
  swing(arm, 'transform.rotation.z', -0.05, 0.07, 0.7); swing(him, 'transform.scale.y', 1, 1.012, 1.9);
  const k = $.CAKeyframeAnimation.animationWithKeyPath('opacity'); k.duration = 11; k.repeatCount = 1e6; k.calculationMode = 'discrete';
  k.values = $([0, 1, 0, 1, 0, 1, 0, 1, 0]); k.keyTimes = $([0, .19, .204, .55, .564, .59, .604, .87, .884, 1]); lid.addAnimationForKey(k, 'blink');
}

// ---- stay beside Settings
let n = 0, seen = false, shown = false, gone = 0, beat = '', still = 0, doneAt = 0, put = '', where = null, follow = true, told = false;
function visible(on) { if (on == shown) return; shown = on; for (const w of [card, stash]) on ? w.orderFrontRegardless : w.orderOut(nil); }
function move(S) {
  const all = $.NSScreen.screens, tall = all.objectAtIndex(0).frame.size.height; let V = null;
  for (let i = 0; i < all.count; i++) {
    const v = all.objectAtIndex(i).visibleFrame, r = { x: v.origin.x, y: tall - v.origin.y - v.size.height, w: v.size.width, h: v.size.height };
    if (!V || (S && S.x + S.w / 2 >= r.x && S.x + S.w / 2 < r.x + r.w && S.y + 40 >= r.y - 60 && S.y + 40 < r.y + r.h)) V = r;
  }
  const p = place(S, V, H, G.aim), key = JSON.stringify(p); if (key == put) return;
  if (where && Math.abs(card.frame.origin.x - where.x) + Math.abs(card.frame.origin.y - where.y) > 3) follow = false;     // someone moved the card: leave it there
  if (follow) { where = { x: p.card.x, y: tall - p.card.y - H }; card.setFrameOrigin($.NSMakePoint(where.x, where.y)); }
  stash.setFrameOrigin($.NSMakePoint(p.stash.x, tall - p.stash.y - SH)); him.setValueForKeyPath($(p.side == 'right' ? -1 : 1), 'transform.scale.x'); put = key;
}
function finish() {          // a small card that says so, then goes away by itself
  doneAt = n; for (const v of body) v.hidden = true;
  const f = card.frame, h = 104; title.stringValue = 'All done. It is on now.'; title.setFrame($.NSMakeRect(16, h - 27 - 40, inner, 40));
  card.setFrameDisplay($.NSMakeRect(f.origin.x, f.origin.y + H - h, W, h), true);
}
function tick() {
  n++;
  if (n % 10 == 0) {          // Unbrick writes here every second; when it stops, so does this window
    const s = ObjC.unwrap($.NSString.stringWithContentsOfFileEncodingError(G.state, 4, nil)) || ''; still = s == beat ? still + 1 : 0; beat = s;
    if (still > 8) return leave('left');
    if (!doneAt && s.indexOf('on ') == 0) finish();
  }
  if (doneAt && n > doneAt + 35) return leave('on');
  const S = settingsWindow(n % 5 == 1);
  if (S) { seen = true; gone = 0; }
  else if (seen && n % 5 == 1 && !settingsApp() && ++gone > 2) return leave('closed');
  if (S || (!seen && n > 30)) { if (!doneAt && (S || !put)) move(S); visible(true); if (!told) { told = true; tell('ready'); } }
  else if (seen && !winId && n % 5 == 1) visible(false);        // Settings is on another desktop or tucked away
}
$.NSTimer.scheduledTimerWithTimeIntervalTargetSelectorUserInfoRepeats(0.1, boss, 'tick:', nil, true);
$.NSApp.run;
"""

# ---------------------------------------------------------------- the Windows window
WINDOWS = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName PresentationFramework, PresentationCore, WindowsBase
$dark = 0 -eq (Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize' -ErrorAction SilentlyContinue).AppsUseLightTheme
$c = if ($dark) { @('#FF2B2B2B', '#FFF3F3F3', '#FFB8B8BE', '#FF454545') } else { @('#FFFBFBFB', '#FF1A1A1A', '#FF5D5D63', '#FFD8D8DC') }
$xaml = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation" xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
  WindowStyle="None" AllowsTransparency="True" Background="Transparent" Topmost="True" ShowActivated="False" ResizeMode="NoResize" SizeToContent="Height" Width="300" FontFamily="Segoe UI">
  <StackPanel>
    <Grid x:Name="Stash" Width="150" Height="182" HorizontalAlignment="Left" Margin="0,0,0,-14" Panel.ZIndex="2" IsHitTestVisible="False" RenderTransformOrigin="0.5,1">
      <Grid.RenderTransform><ScaleTransform x:Name="Turn" ScaleX="-1"/></Grid.RenderTransform>
      <Image x:Name="Body"/><Image x:Name="Lid" Opacity="0"/>
      <Image x:Name="Arm" RenderTransformOrigin="0.5559,0.5388"><Image.RenderTransform><RotateTransform x:Name="Swing"/></Image.RenderTransform></Image>
    </Grid>
    <Border x:Name="Card" CornerRadius="12" BorderThickness="1" Padding="16,18,16,14" Margin="8,0,8,8">
      <StackPanel x:Name="Words"/>
    </Border>
  </StackPanel>
</Window>
'@
$w = [Windows.Markup.XamlReader]::Parse($xaml); $w.Title = "Unbrick: $($g.title)"; $w.Left = -3000
$card = $w.FindName('Card'); $words = $w.FindName('Words'); $card.Background = $c[0]; $card.BorderBrush = $c[3]
function Words([string]$s, $size, $colour, $weight, $gap) {
  $t = New-Object Windows.Controls.TextBlock; $t.Text = $s; $t.FontSize = $size; $t.Foreground = $colour; $t.FontWeight = $weight; $t.TextWrapping = 'Wrap'
  $t.Margin = New-Object Windows.Thickness 0, 0, 0, $gap; [void]$words.Children.Add($t)
}
Words $g.title 16 $c[1] 'SemiBold' 6; Words $g.why 12 $c[2] 'Normal' 12
$i = 0; foreach ($s in $g.steps) { $i++; Words "$i.  $s" 13 $c[1] 'Normal' 8 }
if ($g.note) { Words $g.note 12 $c[2] 'Normal' 10 }
$b = New-Object Windows.Controls.Button; $b.Content = 'Close'; $b.Padding = New-Object Windows.Thickness 18, 5, 18, 5; $b.HorizontalAlignment = 'Right'; $b.IsCancel = $true
$b.Add_Click({ $w.Close() }); [void]$words.Children.Add($b)
foreach ($n in 'Body', 'Arm', 'Lid') {
  $p = New-Object Windows.Media.Imaging.BitmapImage; $p.BeginInit(); $p.StreamSource = New-Object IO.MemoryStream (, [Convert]::FromBase64String($g.art.($n.ToLower()))); $p.EndInit()
  $w.FindName($n).Source = $p
}
if ([Windows.SystemParameters]::ClientAreaAnimation) {     # Windows' own "show animations" switch
  $a = New-Object Windows.Media.Animation.DoubleAnimation -4, 3, (New-Object Windows.Duration ([TimeSpan]::FromSeconds(0.7))); $a.AutoReverse = $true
  $a.RepeatBehavior = [Windows.Media.Animation.RepeatBehavior]::Forever; $a.EasingFunction = New-Object Windows.Media.Animation.SineEase
  $w.FindName('Swing').BeginAnimation([Windows.Media.RotateTransform]::AngleProperty, $a)
}
$card.Add_MouseLeftButtonDown({ $w.DragMove() })
$area = [Windows.SystemParameters]::WorkArea
$w.Add_ContentRendered({
  $x = $area.Right - $w.ActualWidth - 8; $y = $area.Top + ($area.Height - $w.ActualHeight) / 2
  if ($g.at) {                                             # beside the Settings window: right of it, else left of it, else at the screen's edge
    if ($g.at[2] + $w.ActualWidth -le $area.Right) { $x = $g.at[2] - 4 }
    elseif ($g.at[0] - $w.ActualWidth -ge $area.Left) { $x = $g.at[0] - $w.ActualWidth + 4; $w.FindName('Turn').ScaleX = 1; $w.FindName('Stash').HorizontalAlignment = 'Right' }
    $y = $g.at[1] + $g.aim - 91
  }
  $w.Left = $x; $w.Top = [Math]::Max($area.Top, [Math]::Min($y, $area.Bottom - $w.ActualHeight)); [Console]::Out.WriteLine('ready'); [Console]::Out.Flush()
})
$script:beat = ''; $script:still = 0; $script:n = 0
$t = New-Object Windows.Threading.DispatcherTimer; $t.Interval = [TimeSpan]::FromMilliseconds(170)
$t.Add_Tick({
  $script:n++; $w.FindName('Lid').Opacity = [int](($script:n % 47) -in 12, 34, 37)
  if ($script:n % 6) { return }
  $s = try { [IO.File]::ReadAllText($g.state) } catch { '' }                 # Unbrick writes here every second; when it stops, so does this window
  if ($s -eq $script:beat) { $script:still++ } else { $script:still = 0; $script:beat = $s }
  if ($script:still -gt 8) { $w.Close() }
})
$t.Start(); [void]$w.ShowDialog(); [Console]::Out.WriteLine('done')
"""

def page():
    with open(PAGE, encoding="utf-8") as f: return f.read()

def pictures():
    """Stash's body, arm and closed eyes, kept inside the page so there is one copy."""
    s = page()
    return {k: re.search(r'id="%s"[^>]*src="data:image/png;base64,([^"]+)"' % k, s)[1] for k in ("body", "arm", "lid")}

def settings_place():
    """Windows: the Settings window's edges [left, top, right, bottom], or None. Waits up to 3 seconds for it."""
    try:
        import ctypes; from ctypes import wintypes
        u = ctypes.windll.user32; name = ctypes.create_unicode_buffer(64); r = wintypes.RECT(); u.GetForegroundWindow.restype = wintypes.HWND
        for _ in range(15):
            h = wintypes.HWND(u.GetForegroundWindow()); u.GetClassNameW(h, name, 64)
            if name.value == "ApplicationFrameWindow" and u.GetWindowRect(h, ctypes.byref(r)): return [r.left, r.top, r.right, r.bottom]
            time.sleep(0.2)
    except (ImportError, AttributeError, OSError, ValueError): pass
    return None

def start_window(g, state):
    """The window beside Settings, or None when it can't be shown."""
    data = dict(g, art=pictures(), state=state)
    try:
        if OS == "Darwin": cmd, kw = as_person(["osascript", "-l", "JavaScript", "-"]), {}; script = "const G = " + json.dumps(data) + ";\n" + MAC
        else:
            data["at"] = settings_place()       # sent through the pipe: a script file in a temporary folder could be swapped before it runs as administrator
            cmd = ["powershell", "-NoProfile", "-STA", "-Command", "& ([scriptblock]::Create([Console]::In.ReadToEnd()))"]
            kw = {"creationflags": 0x08000000}; script = "$g = '" + json.dumps(data).replace("'", "''") + "' | ConvertFrom-Json\n" + WINDOWS
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="ascii", errors="replace", **kw)
    except OSError: return None
    p.words = []; ready = threading.Event()
    def read():
        for l in p.stdout: p.words.append(l.strip()); ready.set()
        ready.set()
    threading.Thread(target=read, daemon=True).start()
    try: p.stdin.write(script); p.stdin.close()
    except OSError: pass
    ready.wait(12)
    if "ready" in p.words: return p
    stop(p); return None

def stop(p):
    try: p.terminate(); p.wait(3)
    except (OSError, subprocess.SubprocessError): pass

# ---------------------------------------------------------------- the plain page
def show_page(g):
    """The same steps as a page in the browser. A copy with the words filled in, because a Mac drops what follows a file's name."""
    f = os.path.join(workdir(), "Unbrick guide.html")
    s = page(); words = json.dumps(g).replace("<", "\\u003c")
    with open(f, "w", encoding="utf-8") as o: o.write(re.sub(r'(<script id="guide"[^>]*>).*?(</script>)', lambda m: m[1] + words + m[2], s, count=1, flags=re.S))
    os.chmod(f, 0o644)
    if g["app"]: launch(["open", "-R", g["app"]])
    if OS == "Windows": return launch(f)
    return launch(["open", f])

def launch(what):
    try:
        if OS == "Windows": os.startfile(what); return True
        r = out(as_person(what), 20); return bool(r) and r.returncode == 0
    except OSError: return False

# ---------------------------------------------------------------- open
def show_steps(g):
    for i, s in enumerate(g["steps"], 1): say(f"  {i}. {s}")

def result(g, st):
    who = g["name"] or "Unbrick"
    if st == "on": return f"Done: {g['place']} is on for {who}. Run the check again to include those folders." if g["perm"] == "full-disk" else f"Done: {g['place']} is on."
    if st == "off": return f"{g['place']} is still off. That's fine, the rest of Unbrick works without it. Open this guide again whenever you like."
    return "Closed the guide. Unbrick can't see this setting from here. If you switched it on, it is done." + (f" Close {who} and open it again so it counts." if g["app"] else "")

def open_guide(perm, seconds=LIMIT):
    app = asking_app() if OS == "Darwin" and perm in ("full-disk", "accessibility") else None
    g = guide(perm, app)
    if g["skip"]: say(g["skip"]); return 0
    if status(perm) == "on": say(f"{g['place']} is already on for {g['name'] or 'Unbrick'}. Nothing to do."); return 0
    say(f"[1/2] Opening Settings at {g['place']}")
    if OS == "Darwin" and perm == "notifications":        # an app is only in the list once it has sent a message
        out(as_person(["osascript", "-e", 'display notification "This is what a message from Unbrick looks like." with title "Unbrick"']), 10)
    if not launch(g["url"] if OS == "Windows" else ["open", g["url"]]):
        say(f"Settings didn't open. Open it yourself, go to {g['place']}, then:"); show_steps(g); return 1
    d = workdir(); state = os.path.join(d, "state"); p = None; st = "unknown"; beat = 0
    def pulse(word):
        nonlocal beat; beat += 1
        with open(state + ".new", "w") as f: f.write(f"{word} {beat}")
        os.chmod(state + ".new", 0o644)
        try: os.replace(state + ".new", state)
        except OSError: pass                    # Windows: the window is reading it this very moment
    def told_to_stop(*_): raise KeyboardInterrupt
    for s in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, s) and threading.current_thread() is threading.main_thread(): signal.signal(getattr(signal, s), told_to_stop)
    try:
        pulse("wait"); p = start_window(g, state)
        if not p:
            if show_page(guide(perm, app, page=True)): say("[2/2] The steps are open in your browser. Follow them in the Settings window.")
            else: say("[2/2] Do this in the Settings window:"); show_steps(guide(perm, app, page=True))
            return 0
        say("[2/2] Stash is next to Settings and shows you what to press. Close his window when you're done.")
        end = time.time() + seconds
        while p.poll() is None and time.time() < end:
            st = status(perm); pulse(st)
            if st == "on":
                try: p.wait(6)
                except subprocess.TimeoutExpired: pass
                break
            time.sleep(1)
        say(result(g, status(perm))); return 0
    except KeyboardInterrupt: say("Closed the guide. Nothing was changed."); return 0
    finally:
        if p: stop(p)
        shutil.rmtree(d, ignore_errors=True)

def main(a):
    same = {"full-disk-access": "full-disk", "loginitems": "login-items", "login": "login-items"}; perm = same.get(a[1], a[1]) if len(a) > 1 else ""
    try: seconds = max(1, min(LIMIT, int(a[a.index("--seconds") + 1]))) if "--seconds" in a else LIMIT
    except (ValueError, IndexError): perm = ""
    if perm not in NAMES or a[0] not in ("open", "status"):
        say("Use: settingsguide.py open full-disk   (or accessibility, notifications, login-items; status instead of open only looks)"); return 2
    if a[0] == "status": say(status(perm)); return 0
    return open_guide(perm, seconds)

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
