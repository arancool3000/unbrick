#!/usr/bin/env python3
"""Repair Stick GUI. A small local web app: opens in the browser, runs the stick's tools, shows live output.
Works on Windows (bundled Python), Mac, Linux and Raspberry Pi with only the Python standard library.

  python3 gui.py            (the Start Here launchers do this, with admin rights)

Security: listens on 127.0.0.1 only, on a random port, and every request must carry a random token that
only the page opened by this program knows, so no website can trigger repairs on this computer.
"""
import http.server, urllib.request, json, os, platform, queue, secrets, shutil, socketserver, subprocess, sys, threading, urllib.parse, webbrowser

def _find_stick():
    """The folder holding ScanAndFix/. In the packaged app that's wherever the app sits on the stick."""
    if os.environ.get("UNBRICK_STICK"): return os.environ["UNBRICK_STICK"]
    p = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
    for _ in range(8):
        if os.path.isdir(os.path.join(p, "ScanAndFix")): return p
        p = os.path.dirname(p)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STICK = _find_stick(); HERE = os.path.join(STICK, "ScanAndFix")
TOKEN = os.environ.get("UNBRICK_TOKEN") or secrets.token_urlsafe(24); OS = platform.system()   # Windows / Darwin / Linux
JOBS = {}   # job id -> {"q": Queue, "proc": Popen, "done": bool, "rc": int}

def sh(script, *args, env=None, stdin=None):
    return ["bash", os.path.join(HERE, script), *args], env, stdin

def ps(script, *args):
    return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(HERE, script), *args], None, None

def scan_cmd(mode):
    if OS == "Windows": return ps("windows-scan-fix.ps1", "-Mode", mode)
    script = "Mac - Scan and Fix.command" if OS == "Darwin" else "Linux and Pi - Scan and Fix.sh"
    return sh(script, env={"MODE": mode})

def build(action, p):
    """Turn a button press into a command. Inputs come from the page's form fields."""
    if action in ("auto", "scan"): return scan_cmd(action)
    if action == "protect": return sh("protect-heal.sh", "protect", p.get("folder", ""))
    if action == "heal":    return sh("protect-heal.sh", "heal", p.get("folder", ""))
    if action == "recover":
        return sh("recover.sh", env={"RS_DEV": p.get("drive", ""), "RS_QUERY": p.get("query", ""), "RS_TYPES": p.get("types", "")})
    if action == "live" and OS == "Linux": return [sys.executable if not getattr(sys, "frozen", False) else "python3", os.path.join(HERE, "live.py"), STICK], None, None
    if action == "activerepair": return sh("activerepair.sh", p.get("what", "status"), p.get("dest", ""))
    if action == "migrate":
        if p.get("confirm") != "MIGRATE": return None
        return sh("live-migrate.sh", p.get("drive", ""), stdin="MIGRATE\nn\n")
    if action == "guardian" and OS == "Windows": return ps("guardian.ps1", "install")
    if action == "ransomware" and OS == "Windows": return ps("ransomware.ps1", "-Mode", "ask")
    if action == "decrypt" and not p.get("encrypted"):
        # beginner path: no boxes filled -> unlock everything it can find, automatically
        homes = [h for h in (["/home/" + d for d in os.listdir("/home")] if os.path.isdir("/home") else []) +
                 (["/Users/" + d for d in os.listdir("/Users") if d not in ("Shared",)] if os.path.isdir("/Users") else []) +
                 ([os.path.join(os.environ.get("SystemDrive", "C:") + "\\", "Users")] if OS == "Windows" else []) if os.path.isdir(h)]
        return [sys.executable if not getattr(sys, "frozen", False) else "python3", os.path.join(HERE, "unlock.py"), STICK] + homes, None, None
    if action == "decrypt":
        a = [sys.executable, os.path.join(HERE, "analyze-ransomware.py"), "--encrypted", p.get("encrypted", "")]
        for k in ("original", "binary"):
            if p.get(k): a += [f"--{k}", p[k]]
        if p.get("folder"): a += ["--decrypt-dir", p["folder"]]
        return a, None, None
    if action == "disks":
        if OS == "Windows": return ["powershell", "-NoProfile", "-Command", "Get-Disk | Format-Table -AutoSize; Get-Volume | Format-Table -AutoSize"], None, None
        return (["diskutil", "list"] if OS == "Darwin" else ["lsblk", "-o", "NAME,SIZE,FSTYPE,LABEL,MOUNTPOINT,MODEL"]), None, None
    return None

import re
# a line that means "something is still wrong" (the same words the scan scripts print)
# (old kernel-log lines are history, not a live problem, so they don't count: an unfinished disk repair does)
PROBLEM = re.compile(r"FOUND:|changed file|missing file|could not unlock|repair incomplete|WARNING: the virus scan|unpacked but not yet configured|could not restart|still differ", re.I)

def run_once(job, cmd, env, stdin):
    q = JOBS[job]["q"]; e = dict(os.environ, **(env or {})); problems = 0
    # dev mode on Mac/Linux: the launcher asked for the password once (sudo -v); keep_sudo keeps it fresh
    if OS != "Windows" and os.geteuid() != 0 and cmd[0] == "bash" and shutil.which("sudo"):
        cmd = ["sudo", "-n", "env"] + [f"{k}={v}" for k, v in (env or {}).items()] + cmd
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.PIPE if stdin else subprocess.DEVNULL,
                             env=e, cwd=HERE, bufsize=1, text=True, errors="replace")
        JOBS[job]["proc"] = p
        if stdin: p.stdin.write(stdin); p.stdin.close()
        for line in p.stdout:
            line = line.rstrip("\n"); q.put(line)
            if PROBLEM.search(line): problems += 1
        rc = p.wait()
    except Exception as ex:
        q.put(f"could not start: {ex}"); rc = 1
    return rc, problems

def run(job, cmd, env, stdin, action=""):
    """'auto' doesn't stop at one pass: repair, look again, repair whatever came back, up to 3 rounds,
    then a final look that changes nothing. Markers in [[...]] drive the app's narration, not the log."""
    q = JOBS[job]["q"]
    if action != "auto":
        rc, _ = run_once(job, cmd, env, stdin); JOBS[job].update(done=True, rc=rc); q.put(None); return
    rc = 0; found = still = 1
    for n in range(1, 4):
        q.put(f"[[pass {n}]]")
        rc, found = run_once(job, cmd, env, stdin)
        if JOBS[job].get("stopped"): break
        q.put(f"[[pass-result {n} {found}]]")
        if found == 0: break
        vcmd, venv, _ = scan_cmd("scan")          # look again without changing anything
        q.put("[[verify]]")
        rc, still = run_once(job, vcmd, venv, None)
        q.put(f"[[verify-result {still}]]")
        if still == 0: break
    # healthy now? use the moment to store what a future disaster would need (Linux/Pi for now)
    if not JOBS[job].get("stopped") and OS == "Linux" and (found == 0 or still == 0):
        q.put("[[prepare]]")
        run_once(job, ["bash", os.path.join(HERE, "prepare.sh")], env, None)
    q.put("[[finished]]")
    JOBS[job].update(done=True, rc=rc); q.put(None)

def drives():
    """Every disk in plain words for the drive picker: what it is, its name, size, where it's plugged in."""
    out = []
    def gb(b):
        b = float(b or 0); return f"{b/1e12:.1f} TB" if b >= 1e12 else (f"{b/1e9:.0f} GB" if b >= 1e9 else f"{b/1e6:.0f} MB")
    try:
        if OS == "Darwin":
            import plistlib
            pl = plistlib.loads(subprocess.run(["diskutil", "list", "-plist", "physical"], capture_output=True).stdout)
            for d in pl.get("AllDisksAndPartitions", []):
                dev = "/dev/" + d["DeviceIdentifier"]
                info = plistlib.loads(subprocess.run(["diskutil", "info", "-plist", dev], capture_output=True).stdout)
                names = [p.get("VolumeName") for p in d.get("Partitions", []) if p.get("VolumeName")]
                ext = not info.get("Internal", True)
                out.append({"dev": dev, "name": ", ".join(names) or info.get("MediaName", "Unnamed"),
                            "kind": ("SD card" if "SD" in info.get("MediaName", "") else "USB drive") if ext else "This computer's own disk",
                            "size": gb(d.get("Size")), "model": info.get("MediaName", ""), "external": ext,
                            "system": any(p.get("Content", "").startswith("Apple_APFS") and not ext for p in d.get("Partitions", []))})
        elif OS == "Linux":
            j = json.loads(subprocess.run(["lsblk", "-J", "-b", "-d", "-o", "NAME,SIZE,MODEL,TRAN,RM,TYPE,VENDOR"], capture_output=True, text=True).stdout)
            root = subprocess.run(["findmnt", "-n", "-o", "SOURCE", "/"], capture_output=True, text=True).stdout.strip()
            for d in j.get("blockdevices", []):
                if d.get("type") != "disk": continue
                dev = "/dev/" + d["name"]; ext = d.get("tran") == "usb" or str(d.get("rm")) in ("1", "True")
                lab = subprocess.run(["lsblk", "-n", "-o", "LABEL", dev], capture_output=True, text=True).stdout.split()
                out.append({"dev": dev, "name": ", ".join(lab) or (d.get("model") or "Unnamed").strip(),
                            "kind": ("SD card" if d["name"].startswith("mmcblk") else "USB drive") if ext else "This computer's own disk",
                            "size": gb(d.get("size")), "model": " ".join(filter(None, [(d.get("vendor") or "").strip(), (d.get("model") or "").strip()])),
                            "external": ext, "system": root.startswith(dev)})
        else:
            ps = ("Get-Disk | ForEach-Object { $d=$_; [pscustomobject]@{n=$d.Number; size=$d.Size; model=$d.FriendlyName; bus=[string]$d.BusType; "
                  "boot=$d.IsBoot; vols=((Get-Partition -DiskNumber $d.Number -ErrorAction SilentlyContinue | Get-Volume -ErrorAction SilentlyContinue | "
                  "ForEach-Object { if($_.FileSystemLabel){$_.FileSystemLabel}else{$_.DriveLetter} }) -join ', ')} } | ConvertTo-Json")
            j = json.loads(subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True).stdout or "[]")
            for d in (j if isinstance(j, list) else [j]):
                ext = d.get("bus") in ("USB", "SD", "MMC")
                out.append({"dev": f"\\\\.\\PhysicalDrive{d['n']}", "name": d.get("vols") or d.get("model") or "Unnamed",
                            "kind": ("SD card" if d.get("bus") in ("SD", "MMC") else "USB drive") if ext else "This computer's own disk",
                            "size": gb(d.get("size")), "model": d.get("model", ""), "external": ext, "system": bool(d.get("boot"))})
    except Exception as ex:
        out.append({"error": str(ex)})
    return sorted(out, key=lambda d: (not d.get("external", False), d.get("dev", "")))

def facts():
    """Real numbers about this computer for the overview screen. Anything that can't be read is left out."""
    import time, socket
    f = {"name": socket.gethostname().split(".")[0], "os": {"Darwin": "macOS"}.get(OS, OS)}
    try:
        f["os_version"] = platform.mac_ver()[0] if OS == "Darwin" else (platform.version() if OS == "Windows" else
                          next((l.split("=", 1)[1].strip().strip('"') for l in open("/etc/os-release") if l.startswith("PRETTY_NAME=")), platform.release()))
    except Exception: pass
    try:
        du = shutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\" if OS == "Windows" else "/")
        f["disk_free_gb"] = round(du.free / 1e9, 1); f["disk_total_gb"] = round(du.total / 1e9, 1)
    except Exception: pass
    try:
        if OS == "Linux": up = float(open("/proc/uptime").read().split()[0])
        elif OS == "Darwin": up = time.time() - int(subprocess.run(["sysctl", "-n", "kern.boottime"], capture_output=True, text=True).stdout.split("sec = ")[1].split(",")[0])
        else:
            import ctypes; up = ctypes.windll.kernel32.GetTickCount64() / 1000
        f["uptime_h"] = round(up / 3600, 1)
    except Exception: pass
    def count(path, pred=lambda n: True):
        p = os.path.join(STICK, path); return sum(1 for n in os.listdir(p) if pred(n)) if os.path.isdir(p) else 0
    f["reports"] = count("Reports", lambda n: n.endswith(".txt") and "-ai" not in n)
    f["quarantined"] = sum(len(fs) for _, _, fs in os.walk(os.path.join(STICK, "Quarantine")) if fs) if os.path.isdir(os.path.join(STICK, "Quarantine")) else 0
    f["protected"] = count("Protected", lambda n: not n.startswith("."))
    f["learned"] = sum(1 for _ in open(os.path.join(STICK, "Learned", "cases.jsonl"))) if os.path.isfile(os.path.join(STICK, "Learned", "cases.jsonl")) else 0
    rs = sorted(n for n in os.listdir(os.path.join(STICK, "Reports")) if n.endswith(".txt") and "-ai" not in n) if os.path.isdir(os.path.join(STICK, "Reports")) else []
    mine = [n for n in rs if n.startswith(f["name"])]
    if mine:
        last = open(os.path.join(STICK, "Reports", mine[-1]), encoding="utf-8", errors="replace").read()
        f["last_check"] = mine[-1][len(f["name"]) + 1:-4].replace("_", " ")
        f["last_found"] = sum(1 for l in last.splitlines() if any(k in l for k in ("FOUND:", "WARNING", "changed file", "missing file", "still failing", "EXT4-fs error")))
    f["guardian"] = os.path.isdir(os.path.join(os.environ.get("ProgramData", ""), "RepairStickGuardian")) if OS == "Windows" else None
    f["activerepair"] = os.path.isfile("/etc/activerepair.conf") if OS == "Linux" else None
    return f

class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def ok(self, body, ctype="application/json"):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(200); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store"); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        u = urllib.parse.urlparse(self.path); qs = dict(urllib.parse.parse_qsl(u.query))
        if qs.get("t") != TOKEN: self.send_error(403); return
        if u.path == "/":
            html = open(os.path.join(HERE, "gui.html"), encoding="utf-8").read().replace("__TOKEN__", TOKEN).replace("__OS__", {"Darwin": "macOS"}.get(OS, OS))
            self.ok(html, "text/html; charset=utf-8")
        elif u.path == "/drives":
            self.ok(json.dumps(drives()))
        elif u.path == "/info":
            self.ok(json.dumps(facts()))
        elif u.path in ("/logo.svg", "/logo.png"):
            self.ok(open(os.path.join(STICK, "brand", "unbrick-icon-1024.png"), "rb").read(), "image/png")
        elif u.path == "/reports":
            d = os.path.join(STICK, "Reports"); fs = sorted((f for f in os.listdir(d) if f.endswith(".txt")), reverse=True) if os.path.isdir(d) else []
            self.ok(json.dumps(fs[:30]))
        elif u.path == "/report":
            f = os.path.join(STICK, "Reports", os.path.basename(qs.get("f", "")))
            self.ok(open(f, encoding="utf-8", errors="replace").read() if os.path.isfile(f) else "", "text/plain; charset=utf-8")
        elif u.path == "/stream":
            j = JOBS.get(qs.get("job"));
            if not j: self.send_error(404); return
            self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.send_header("Cache-Control", "no-store"); self.end_headers()
            while True:
                line = j["q"].get()
                if line is None:
                    self.wfile.write(f"event: done\ndata: {j['rc']}\n\n".encode()); self.wfile.flush(); break
                self.wfile.write(("data: " + json.dumps(line) + "\n\n").encode()); self.wfile.flush()
        else: self.send_error(404)
    def do_POST(self):
        u = urllib.parse.urlparse(self.path); qs = dict(urllib.parse.parse_qsl(u.query))
        if qs.get("t") != TOKEN: self.send_error(403); return
        p = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)) or 2) or b"{}")
        if u.path == "/run":
            c = build(p.get("action", ""), p)
            if not c: self.ok(json.dumps({"error": "That isn't available here, or a required box is empty."})); return
            job = secrets.token_hex(6); JOBS[job] = {"q": queue.Queue(), "done": False}
            threading.Thread(target=run, args=(job, *c), kwargs={"action": p.get("action", "")}, daemon=True).start()
            self.ok(json.dumps({"job": job}))
        elif u.path == "/stop":
            j = JOBS.get(p.get("job"))
            if j: j["stopped"] = True
            if j and j.get("proc"): j["proc"].terminate()
            self.ok("{}")
        elif u.path == "/keep":
            # put recovered files on the person's Desktop (the helper runs as admin, so it is told whose Desktop)
            home = os.environ.get("UNBRICK_USER_HOME") or os.path.expanduser("~")
            name = "Recovered by Unbrick"; dest = os.path.join(home, "Desktop", name); os.makedirs(dest, exist_ok=True)
            rec = os.path.realpath(os.path.join(STICK, "Recovered"))
            for f in p.get("files", [])[:50]:
                src = os.path.realpath(f)
                if src.startswith(rec + os.sep) and os.path.isfile(src):   # only files this stick recovered
                    shutil.copy2(src, os.path.join(dest, os.path.basename(src)))
            uid = os.environ.get("UNBRICK_UID")
            if uid and hasattr(os, "chown"):
                for root, dirs, fs in os.walk(dest):
                    for n in [root] + [os.path.join(root, x) for x in fs]:
                        try: os.chown(n, int(uid), -1)
                        except OSError: pass
            self.ok(json.dumps({"dir": dest, "name": name}))
        elif u.path == "/quit":
            self.ok("{}"); threading.Thread(target=self.server.shutdown, daemon=True).start()
        else: self.send_error(404)

class S(socketserver.ThreadingMixIn, http.server.HTTPServer): daemon_threads = True

def keep_sudo():
    import time
    while True:
        subprocess.run(["sudo", "-n", "-v"], capture_output=True); time.sleep(60)

if __name__ == "__main__":
    # --serve PORTFILE : the admin helper. Runs the repair engine with admin rights, no window.
    # (default, packaged app): the window. Asks for admin rights the native way, starts the helper, shows the UI.
    # --no-browser / --browser : the old dev modes.
    if "--serve" in sys.argv:
        portfile = sys.argv[sys.argv.index("--serve") + 1]
        srv = S(("127.0.0.1", 0), H)
        tmp = portfile + ".tmp"; open(tmp, "w").write(str(srv.server_address[1])); os.chmod(tmp, 0o644); os.replace(tmp, portfile)
        srv.serve_forever()
    elif "--no-browser" in sys.argv or "--browser" in sys.argv:
        if OS != "Windows" and shutil.which("sudo"): threading.Thread(target=keep_sudo, daemon=True).start()
        srv = S(("127.0.0.1", int(os.environ.get("UNBRICK_PORT", "0"))), H); url = f"http://127.0.0.1:{srv.server_address[1]}/?t={TOKEN}"
        if "--browser" in sys.argv: threading.Timer(0.5, lambda: webbrowser.open(url)).start()
        else: open(os.path.join(STICK, ".gui-url"), "w").write(url)
        srv.serve_forever()
    else:
        import tempfile, time, shlex
        portfile = os.path.join(tempfile.mkdtemp(prefix="unbrick-"), "port")
        me = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, os.path.abspath(__file__)]
        cmd = me + ["--serve", portfile]
        env = {"UNBRICK_TOKEN": TOKEN, "UNBRICK_STICK": STICK, "UNBRICK_USER_HOME": os.path.expanduser("~")}
        if hasattr(os, "getuid"): env["UNBRICK_UID"] = str(os.getuid())
        if OS == "Windows":   # the packaged exe already asked for admin (UAC) when it opened
            helper = subprocess.Popen(cmd, env=dict(os.environ, **env), creationflags=0x08000000)
        elif os.geteuid() == 0 or os.environ.get("UNBRICK_PREVIEW"):   # preview: no admin, countdown frozen
            helper = subprocess.Popen(cmd, env=dict(os.environ, **env))
        elif OS == "Darwin":  # the Mac's own password dialog; the helper keeps running in the background
            line = " ".join(f"{k}={shlex.quote(v)}" for k, v in env.items()) + " " + " ".join(shlex.quote(c) for c in cmd) + " >/dev/null 2>&1 &"
            script = f'do shell script {json.dumps(line)} with prompt "Unbrick needs your password to check and repair this Mac." with administrator privileges'
            if subprocess.run(["osascript", "-e", script]).returncode != 0: sys.exit(0)   # cancelled
            helper = None
        else:                 # Linux: the desktop's own admin prompt
            helper = subprocess.Popen(["pkexec", "env"] + [f"{k}={v}" for k, v in env.items()] + cmd)
        for _ in range(1200):   # up to 2 minutes: the person may still be typing their password
            if os.path.exists(portfile): break
            time.sleep(0.1)
        port = open(portfile).read().strip()
        url = f"http://127.0.0.1:{port}/?t={TOKEN}" + ("&preview=1" if os.environ.get("UNBRICK_PREVIEW") else "")
        def bye():
            try: urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/quit?t={TOKEN}", data=b"{}", method="POST"), timeout=2)
            except Exception: pass
        try:
            import webview   # the system's own web engine: WebView2 / WebKit / WebKitGTK
            class Api:
                def close(self): bye(); win.destroy()
            win = webview.create_window("Unbrick", url, js_api=Api(), width=1180, height=780, min_size=(760, 520), background_color="#FFFFFF")
            win.events.closed += bye
            webview.start()
        except Exception:
            # No system web engine for Python (common on Linux and Raspberry Pi OS): an app window from the
            # installed Chromium/Chrome/Edge, with no tabs or address bar, and its own profile so it stays separate.
            prof = os.path.join(tempfile.gettempdir(), "unbrick-window")
            for b in ("chromium", "chromium-browser", "google-chrome", "microsoft-edge", "brave-browser"):
                if shutil.which(b):
                    subprocess.run([b, f"--app={url}", f"--user-data-dir={prof}", "--window-size=1180,780", "--no-first-run", "--class=Unbrick"]); bye(); break
            else:
                webbrowser.open(url); print(f"Unbrick is open at {url}. Close this window to stop."); input()
