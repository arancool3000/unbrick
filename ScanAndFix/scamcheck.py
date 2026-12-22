#!/usr/bin/env python3
"""Unbrick scam and spying check (Windows, Mac, Linux). MODE=scan only reports; MODE=auto also applies the safe fixes.

Looks for: remote-control programs scammers install (and whether they allow unattended access), a hijacked hosts
file, unexpected proxy settings, planted root certificates (Mac/Linux), browser extensions forced on by policy, and
on Windows Defender exclusions / Defender switched off. Fixes are reversible: originals are backed up on the stick
(Undo/scamcheck/<time>/), remote-control programs are only stopped and switched off, never deleted.
  python3 scamcheck.py [--stick DIR]          python3 scamcheck.py undo
"""
import os, sys, re, json, glob, shutil, platform, subprocess, time

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
STICK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if "--stick" in sys.argv: STICK = sys.argv[sys.argv.index("--stick") + 1]
STAMP = time.strftime("%Y%m%d-%H%M%S"); UNDO = os.path.join(STICK, "Undo", "scamcheck")
found = 0

def say(s=""): print(s, flush=True)
def warn(s):
    global found; found += 1; say(f"  WARNING: {s}")
def fixed(s): say(f"  {time.strftime('%H:%M:%S')} FIXED {s}")
def run(cmd, timeout=20):
    try: return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, errors="replace").stdout
    except Exception: return ""
def backup(path):
    d = os.path.join(UNDO, STAMP); os.makedirs(d, exist_ok=True)
    shutil.copy2(path, os.path.join(d, path.replace("/", "__").replace("\\", "__").replace(":", "")))
    with open(os.path.join(d, "files.json"), "a") as f: f.write(json.dumps(path) + "\n")

REMOTE = {  # name shown -> words found in program/process names
    "AnyDesk": ["anydesk"], "TeamViewer": ["teamviewer"], "ScreenConnect / ConnectWise": ["screenconnect", "connectwise"],
    "RustDesk": ["rustdesk"], "UltraViewer": ["ultraviewer"], "LogMeIn": ["logmein"], "Splashtop": ["splashtop"],
    "Supremo": ["supremo"], "AeroAdmin": ["aeroadmin"], "Ammyy Admin": ["ammyy"], "NetSupport": ["netsupport", "client32"],
    "Remote Utilities": ["rutserv", "rfusclient"], "Atera": ["atera"], "GoToAssist": ["gotoassist", "g2ax"],
    "Zoho Assist": ["zohoassist", "zaservice"], "DWService": ["dwagent"], "Chrome Remote Desktop": ["remoting_host", "chromeremotedesktop"]}

def remote_tools():
    say("[Scam check] Remote-control programs")
    names = set()
    if OS == "Windows":
        out = run(["powershell", "-NoProfile", "-Command",
                   "Get-Service | ForEach-Object { $_.Name + '|' + $_.DisplayName + '|' + $_.StartType + '|' + $_.Status }; "
                   "Get-ItemProperty HKLM:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*,HKLM:\\Software\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*,HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\* -ErrorAction SilentlyContinue | ForEach-Object { 'APP|' + $_.DisplayName }"], 60)
    elif OS == "Darwin":
        out = "\n".join(["APP|" + a for a in os.listdir("/Applications")] +
                        ["SVC|" + p for d in ("/Library/LaunchDaemons", "/Library/LaunchAgents", os.path.expanduser("~/Library/LaunchAgents")) if os.path.isdir(d) for p in os.listdir(d)])
        out += "\n" + run(["ps", "-axo", "comm"])
    else:
        out = run(["systemctl", "list-unit-files", "--no-legend"]) + run(["ps", "-eo", "comm"])
    low = out.lower()
    for name, words in REMOTE.items():
        if any(w in low for w in words): names.add(name)
    if not names: say("  none found"); return
    for n in sorted(names):
        warn(f"{n} is installed. If you didn't set it up yourself (or someone on the phone told you to), "
             "it lets a stranger control this computer.")
    if MODE == "auto":
        stop_remote(names)
    else:
        say("  Fix: choose Fix to stop and switch these off (not deleted; undo switches them back on).")

def stop_remote(names):
    words = [w for n in names for w in REMOTE[n]]
    if OS == "Darwin":
        for d in ("/Library/LaunchDaemons", "/Library/LaunchAgents"):
            for p in glob.glob(os.path.join(d, "*.plist")):
                if any(w in os.path.basename(p).lower() for w in words):
                    run(["launchctl", "bootout", "system", p]); dst = os.path.join(UNDO, STAMP, "launch"); os.makedirs(dst, exist_ok=True)
                    shutil.move(p, os.path.join(dst, os.path.basename(p)))
                    with open(os.path.join(UNDO, STAMP, "moved.json"), "a") as f: f.write(json.dumps([p, os.path.join(dst, os.path.basename(p))]) + "\n")
                    fixed(f"switched off the background part of {os.path.basename(p)} (it won't start on its own)")
    elif OS == "Windows":
        ps = "; ".join([f"Get-Service | Where-Object {{ $_.Name -match '{w}' -or $_.DisplayName -match '{w}' }} | ForEach-Object {{ Stop-Service $_.Name -Force -ErrorAction SilentlyContinue; Set-Service $_.Name -StartupType Disabled; 'OFF|' + $_.Name }}" for w in words])
        for line in run(["powershell", "-NoProfile", "-Command", ps], 90).splitlines():
            if line.startswith("OFF|"):
                os.makedirs(os.path.join(UNDO, STAMP), exist_ok=True)
                with open(os.path.join(UNDO, STAMP, "services.txt"), "a") as f: f.write(line[4:] + "\n")
                fixed(f"stopped and switched off the remote-control service {line[4:]}")
    else:
        for line in run(["systemctl", "list-unit-files", "--no-legend"]).splitlines():
            unit = line.split()[0] if line.split() else ""
            if any(w in unit.lower() for w in words):
                run(["systemctl", "disable", "--now", unit]); os.makedirs(os.path.join(UNDO, STAMP), exist_ok=True)
                with open(os.path.join(UNDO, STAMP, "units.txt"), "a") as f: f.write(unit + "\n")
                fixed(f"stopped and switched off {unit}")

# pointing these nowhere blocks updates, protection or a main sign-in page; anything else sent nowhere is a blocklist
NEVER_BLOCKED = ("windowsupdate.com", "update.microsoft.com", "swscan.apple.com", "swcdn.apple.com", "swdownload.apple.com",
                 "mesu.apple.com", "norton.com", "mcafee.com", "malwarebytes.com", "avast.com", "kaspersky.com", "eset.com",
                 "clamav.net", "virustotal.com")
NEVER_BLOCKED_EXACT = {w + d for d in ("apple.com", "icloud.com", "google.com", "microsoft.com", "paypal.com") for w in ("", "www.")}

def nowhere(ip):
    """True for addresses that lead nowhere, which is how ad and scam blocklists block a site."""
    ip = ip.split("%")[0]
    return ip.startswith("127.") or ip in ("0.0.0.0", "0") or (":" in ip and set(ip) <= set(":0") or ip == "::1")

def hosts():
    say("[Scam check] Hosts file (where web addresses go)")
    p = r"C:\Windows\System32\drivers\etc\hosts" if OS == "Windows" else "/etc/hosts"
    try: lines = open(p, errors="replace").read().splitlines()
    except OSError: say("  couldn't read it"); return
    bad = []; blocked = 0
    for l in lines:
        s = l.split("#")[0].strip()
        if not s: continue
        parts = s.split()
        if len(parts) < 2: continue
        ip, hostsl = parts[0], [h.lower() for h in parts[1:]]
        if all(h in ("localhost", "localhost.localdomain", "broadcasthost", "ip6-localhost", "ip6-loopback") or h.endswith(".local") for h in hostsl): continue
        if nowhere(ip) and not any(h in NEVER_BLOCKED_EXACT or h == d or h.endswith("." + d) for h in hostsl for d in NEVER_BLOCKED):
            blocked += 1; continue   # ad and scam blocklists are left alone
        bad.append(l)
    if blocked > 20: say(f"  {blocked} addresses are blocked (an ad or scam blocklist); left alone")
    if not bad: say("  normal"); return
    for b in bad[:10]: warn(f"the hosts file sends a web address somewhere unexpected: {b.strip()}")
    if len(bad) > 10: say(f"  ...and {len(bad) - 10} more like these (open {p} to see them all)")
    if MODE == "auto":
        try:
            backup(p); keep = [l for l in lines if l not in bad]
            open(p, "w").write("\n".join(keep) + "\n"); fixed(f"removed {len(bad)} redirect(s) from the hosts file (backup kept)")
        except OSError: say("  couldn't change the hosts file (needs admin rights)")

def proxy():
    say("[Scam check] Proxy (a middleman for all web traffic)")
    if OS == "Darwin":
        svc = [s for s in run(["networksetup", "-listallnetworkservices"]).splitlines()[1:] if s and not s.startswith("*")]
        hit = False
        for s in svc:
            for kind in ("-getwebproxy", "-getsecurewebproxy", "-getautoproxyurl"):
                o = run(["networksetup", kind, s])
                if re.search(r"Enabled:\s*Yes", o):
                    hit = True; warn(f"{s} sends web traffic through a proxy: {' '.join(o.split())[:120]}")
                    if MODE == "auto":
                        off = {"-getwebproxy": "-setwebproxystate", "-getsecurewebproxy": "-setsecurewebproxystate", "-getautoproxyurl": "-setautoproxystate"}[kind]
                        run(["networksetup", off, s, "off"]); fixed(f"switched the proxy off on {s}")
        if not hit: say("  none")
    elif OS == "Windows":
        o = run(["powershell", "-NoProfile", "-Command", "Get-ItemProperty 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings' | Select-Object ProxyEnable,ProxyServer,AutoConfigURL | ConvertTo-Json"])
        try: j = json.loads(o or "{}")
        except ValueError: j = {}
        if j.get("ProxyEnable") == 1 or j.get("AutoConfigURL"):
            warn(f"web traffic goes through a proxy: {j.get('ProxyServer') or j.get('AutoConfigURL')}")
            if MODE == "auto":
                run(["powershell", "-NoProfile", "-Command", "Set-ItemProperty 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings' ProxyEnable 0; Remove-ItemProperty 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings' AutoConfigURL -ErrorAction SilentlyContinue"])
                fixed("switched the proxy off")
        else: say("  none")
    else:
        env = {k: v for k, v in os.environ.items() if k.lower() in ("http_proxy", "https_proxy", "all_proxy")}
        say("  none" if not env else f"  set for this session: {', '.join(env)}")

def certs():
    say("[Scam check] Planted security certificates")
    if OS == "Darwin":
        o = run(["security", "find-certificate", "-a", "-p", "/Library/Keychains/System.keychain"])
        n = o.count("BEGIN CERTIFICATE")
        trust = run(["security", "dump-trust-settings", "-d"])
        if "Cert" in trust:
            names = re.findall(r"Cert \d+: (.+)", trust)
            for c in names: warn(f"a certificate was added and trusted by hand: {c}. Unless your work, school or antivirus added it, it can read your secure web traffic (antivirus leftovers after uninstalling are common).")
        else: say(f"  none added by hand ({n} built-in or app certificates)")
    elif OS == "Windows":
        o = run(["powershell", "-NoProfile", "-Command", "Get-ChildItem Cert:\\LocalMachine\\Root,Cert:\\CurrentUser\\Root | Where-Object { $_.NotBefore -gt (Get-Date).AddDays(-60) } | ForEach-Object { $_.Subject }"])
        new = [l for l in o.splitlines() if l.strip()]
        for c in new: warn(f"a root certificate was added in the last 60 days: {c[:100]}. Unless your work, school or antivirus added it, it can read your secure web traffic.")
        if not new: say("  none added recently")
    else:
        d = "/usr/local/share/ca-certificates"
        extra = [f for f in glob.glob(d + "/**/*.crt", recursive=True)]
        for c in extra: warn(f"a certificate was added by hand: {c}")
        if not extra: say("  none added by hand")

def forced_extensions():
    say("[Scam check] Browser extensions forced on by policy")
    hits = []
    if OS == "Windows":
        o = run(["powershell", "-NoProfile", "-Command", "foreach($k in 'HKLM:\\SOFTWARE\\Policies\\Google\\Chrome\\ExtensionInstallForcelist','HKLM:\\SOFTWARE\\Policies\\Microsoft\\Edge\\ExtensionInstallForcelist','HKCU:\\SOFTWARE\\Policies\\Google\\Chrome\\ExtensionInstallForcelist'){ if(Test-Path $k){ (Get-ItemProperty $k).PSObject.Properties | Where-Object Name -match '^\\d+$' | ForEach-Object { $k + ' = ' + $_.Value } } }"])
        hits = [l for l in o.splitlines() if l.strip()]
    elif OS == "Darwin":
        for p in glob.glob("/Library/Managed Preferences/**/com.google.Chrome.plist", recursive=True) + glob.glob("/Library/Preferences/com.google.Chrome.plist"):
            if "ExtensionInstallForcelist" in run(["plutil", "-p", p]): hits.append(p)
        prof = run(["profiles", "list"])
        profiled = "attribute:" in prof   # only real profiles are listed with attributes
        if profiled: warn("configuration profiles are installed (System Settings > Privacy & Security > Profiles). Remove any you don't recognise.")
    else:
        for p in glob.glob("/etc/opt/chrome/policies/managed/*.json") + glob.glob("/etc/chromium/policies/managed/*.json"):
            if "ExtensionInstallForcelist" in open(p, errors="replace").read(): hits.append(p)
    for h in hits: warn(f"a browser extension is forced on (it can't be removed normally): {h}")
    if not hits and not (OS == "Darwin" and profiled): say("  none")

def defender():
    if OS != "Windows": return
    say("[Scam check] Microsoft Defender settings")
    o = run(["powershell", "-NoProfile", "-Command", "$p=Get-MpPreference; $s=Get-MpComputerStatus; @{ex=@($p.ExclusionPath)+@($p.ExclusionProcess)+@($p.ExclusionExtension); rt=$s.RealTimeProtectionEnabled; tp=$s.IsTamperProtected} | ConvertTo-Json"], 40)
    try: j = json.loads(o or "{}")
    except ValueError: j = {}
    ex = [e for e in (j.get("ex") or []) if e]
    for e in ex: warn(f"Defender skips this: {e}. Malware often adds exclusions so it isn't scanned.")
    if j.get("rt") is False: warn("Defender's real-time protection is OFF.")
    if not ex and j.get("rt") is not False: say("  normal")

def undo():
    runs = sorted(d for d in os.listdir(UNDO)) if os.path.isdir(UNDO) else []
    if not runs: say("  Nothing to undo."); return 0
    d = os.path.join(UNDO, runs[-1])
    if os.path.isfile(os.path.join(d, "files.json")):
        for l in open(os.path.join(d, "files.json")):
            p = json.loads(l); src = os.path.join(d, p.replace("/", "__").replace("\\", "__").replace(":", ""))
            if os.path.isfile(src): shutil.copy2(src, p); fixed(f"put back {p}")
    if os.path.isfile(os.path.join(d, "moved.json")):
        for l in open(os.path.join(d, "moved.json")):
            orig, now = json.loads(l); shutil.move(now, orig); run(["launchctl", "bootstrap", "system", orig]); fixed(f"switched {os.path.basename(orig)} back on")
    if os.path.isfile(os.path.join(d, "services.txt")):
        for s in open(os.path.join(d, "services.txt")).read().split():
            run(["powershell", "-NoProfile", "-Command", f"Set-Service '{s}' -StartupType Automatic; Start-Service '{s}'"]); fixed(f"switched {s} back on")
    if os.path.isfile(os.path.join(d, "units.txt")):
        for u in open(os.path.join(d, "units.txt")).read().split(): run(["systemctl", "enable", "--now", u]); fixed(f"switched {u} back on")
    os.rename(d, os.path.join(UNDO, "undone-" + runs[-1])); return 0

def main():
    if "undo" in sys.argv: return undo()
    for step in (remote_tools, hosts, proxy, certs, forced_extensions, defender):
        try: step()
        except Exception: say("  (this check couldn't run on this computer)")
        say()
    say(f"Scam check: {found} thing(s) to look at." if found else "Scam check: nothing suspicious found.")
    return 1 if found else 0

if __name__ == "__main__":
    try: sys.exit(main())
    except Exception: say("The scam check hit something unexpected and stopped. Nothing was changed after that point."); sys.exit(2)
