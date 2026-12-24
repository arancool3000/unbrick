import json, os, subprocess, sys, tempfile, threading, time
R = os.getcwd(); SF = os.path.join(R, "ScanAndFix"); sys.path.insert(0, SF); os.makedirs("/tmp/shots", exist_ok=True)
def sh(c, t=60): return subprocess.run(c, shell=isinstance(c, str), capture_output=True, text=True, errors="replace", timeout=t)
def shot(n): print("shot", n, sh(["screencapture", "-x", f"/tmp/shots/{n}.png"]).returncode, flush=True)
print(sh("sw_vers").stdout)
import settingsguide as g
def guide(perm):
    print(f"\n=== guide {perm}", flush=True)
    d = tempfile.mkdtemp(); state = os.path.join(d, "state"); open(state, "w").write("wait 1")
    if perm == "notifications": pass
    data = dict(g.guide(perm, "/System/Applications/TextEdit.app" if perm != "notifications" else None), art=g.pictures(), state=state)
    print({k: (v if len(str(v)) < 120 else len(str(v))) for k, v in data.items() if k != "art"}, {k: len(v or "") for k, v in (data["art"] or {}).items()})
    sh(["open", data["url"]]); time.sleep(4)
    p = subprocess.Popen(["osascript", "-l", "JavaScript", "-"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    out = []; threading.Thread(target=lambda: [out.append((round(time.time() - t0, 1), l.rstrip()[:600])) for l in p.stdout], daemon=True).start(); t0 = time.time()
    p.stdin.write("const G = " + json.dumps(data) + ";\n" + g.MAC); p.stdin.close(); beat = 1
    while time.time() - t0 < 22 and p.poll() is None:
        beat += 1; open(state, "w").write(f"off {beat}"); time.sleep(1)
        if beat in (8, 18): shot(f"guide-{perm}-{beat}")
    print("exit", p.poll(), "output", out, flush=True)
    if p.poll() is None: p.terminate()
    sh("osascript -e 'tell application \"System Settings\" to quit'")
for perm in ("notifications", "full-disk"):
    try: guide(perm)
    except Exception as e: print("ERR", type(e).__name__, e)
print("\n=== who asks for the local network", flush=True)
def look(label, cmd, secs):
    t = time.strftime("%Y-%m-%d %H:%M:%S"); env = dict(os.environ); p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env); time.sleep(secs); shot("net-" + label); p.terminate()
    try: o = p.communicate(timeout=10)[0]
    except Exception: p.kill(); o = ""
    l = sh(f"log show --start '{t}' --style compact --predicate '(process == \"nehelper\" OR process == \"UserEventAgent\" OR process == \"symptomsd\" OR subsystem == \"com.apple.networkextension\" OR subsystem == \"com.apple.network\" OR subsystem == \"com.apple.mdns\") AND (eventMessage CONTAINS[c] \"local network\" OR eventMessage CONTAINS[c] \"localnetwork\" OR eventMessage CONTAINS[c] \"multicast\")' | tail -25", 90).stdout
    print(f"--- {label}: out={o[-300:]!r}\n{l[:3500]}", flush=True)
py = sys.executable
look("bind", [py, "-c", "import http.server;s=http.server.HTTPServer(('127.0.0.1',0),http.server.BaseHTTPRequestHandler);print(s.server_name);import time;time.sleep(3)"], 5)
look("update", [py, os.path.join(SF, "selfcheck.py"), "update", "--check", "--stick", R], 10)
look("webview", [py, "-c", "import webview;webview.create_window('x','https://example.com/');webview.start()"], 10)
look("gui", [py, os.path.join(SF, "gui.py")], 22)
