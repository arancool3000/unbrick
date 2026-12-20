#!/usr/bin/env python3
"""Repair Stick GUI. A small local web app: opens in the browser, runs the stick's tools, shows live output.
Works on Windows (bundled Python), Mac, Linux and Raspberry Pi with only the Python standard library.

  python3 gui.py            (the Start Here launchers do this, with admin rights)

Security: listens on 127.0.0.1 only, on a random port, and every request must carry a random token that
only the page opened by this program knows, so no website can trigger repairs on this computer.
"""
import http.server, json, os, platform, queue, secrets, shutil, socketserver, subprocess, sys, threading, urllib.parse, webbrowser

HERE = os.path.dirname(os.path.abspath(__file__)); STICK = os.path.dirname(HERE)
TOKEN = secrets.token_urlsafe(24); OS = platform.system()   # Windows / Darwin / Linux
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
    if action == "activerepair": return sh("activerepair.sh", p.get("what", "status"), p.get("dest", ""))
    if action == "migrate":
        if p.get("confirm") != "MIGRATE": return None
        return sh("live-migrate.sh", p.get("drive", ""), stdin="MIGRATE\nn\n")
    if action == "guardian" and OS == "Windows": return ps("guardian.ps1", "install")
    if action == "ransomware" and OS == "Windows": return ps("ransomware.ps1", "-Mode", "ask")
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

def run(job, cmd, env, stdin):
    q = JOBS[job]["q"]; e = dict(os.environ, **(env or {}))
    # Mac/Linux: the launcher asked for the password once (sudo -v); keep_sudo keeps it fresh
    if OS != "Windows" and os.geteuid() != 0 and cmd[0] == "bash" and shutil.which("sudo"):
        cmd = ["sudo", "-n", "env"] + [f"{k}={v}" for k, v in (env or {}).items()] + cmd
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.PIPE if stdin else subprocess.DEVNULL,
                             env=e, cwd=HERE, bufsize=1, text=True, errors="replace")
        JOBS[job]["proc"] = p
        if stdin: p.stdin.write(stdin); p.stdin.close()
        for line in p.stdout: q.put(line.rstrip("\n"))
        rc = p.wait()
    except Exception as ex:
        q.put(f"could not start: {ex}"); rc = 1
    JOBS[job].update(done=True, rc=rc); q.put(None)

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
        elif u.path == "/info":
            self.ok(json.dumps(facts()))
        elif u.path == "/logo.svg":
            self.ok(open(os.path.join(STICK, "brand", "unbrick-mark.svg"), "rb").read(), "image/svg+xml")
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
            threading.Thread(target=run, args=(job, *c), daemon=True).start()
            self.ok(json.dumps({"job": job}))
        elif u.path == "/stop":
            j = JOBS.get(p.get("job"))
            if j and j.get("proc"): j["proc"].terminate()
            self.ok("{}")
        elif u.path == "/quit":
            self.ok("{}"); threading.Thread(target=self.server.shutdown, daemon=True).start()
        else: self.send_error(404)

class S(socketserver.ThreadingMixIn, http.server.HTTPServer): daemon_threads = True

def keep_sudo():
    import time
    while True:
        subprocess.run(["sudo", "-n", "-v"], capture_output=True); time.sleep(60)

if __name__ == "__main__":
    if OS != "Windows" and shutil.which("sudo"): threading.Thread(target=keep_sudo, daemon=True).start()
    srv = S(("127.0.0.1", 0), H); url = f"http://127.0.0.1:{srv.server_address[1]}/?t={TOKEN}"
    print(f"Unbrick is open in your browser. If it didn't open, go to:\n  {url}\nClose this window to stop.")
    if "--no-browser" not in sys.argv: threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    else: open(os.path.join(STICK, ".gui-url"), "w").write(url)
    srv.serve_forever()
