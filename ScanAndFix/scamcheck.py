#!/usr/bin/env python3
"""Unbrick scam and spying check (Windows, Mac, Linux). MODE=scan only reports; MODE=auto also applies the safe fixes.

Looks for: remote-control programs scammers install (and whether they allow unattended access), a hijacked hosts
file, unexpected proxy settings, planted root certificates (Mac/Linux), browser extensions forced on by policy, and
on Windows Defender exclusions / Defender switched off. Fixes are reversible: originals are backed up on the stick
(Undo/scamcheck/<time>/). Working proxies and remote-control programs are often there on purpose, so they are only
reported; with --remote-off the remote-control programs are also stopped and switched off (never deleted).
  python3 scamcheck.py [--stick DIR] [--remote-off]          python3 scamcheck.py undo
"""
import os, sys, re, json, glob, shutil, platform, subprocess, time, ipaddress, socket

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
STICK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if "--stick" in sys.argv: STICK = sys.argv[sys.argv.index("--stick") + 1]
STAMP = time.strftime("%Y%m%d-%H%M%S"); UNDO = os.path.join(STICK, "Undo", "scamcheck")
found = 0; unchecked = 0

def say(s=""): print(s, flush=True)
def warn(s):
    global found; found += 1; say(f"  WARNING: {s}")
def couldnt(s="couldn't check this here"):
    global unchecked; unchecked += 1; say(f"  {s}")
def warn_all(items, more="more like these"):   # at most 10 lines, then a count
    for i in items[:10]: warn(i)
    if len(items) > 10: say(f"  ...and {len(items) - 10} {more}")
def fixed(s): say(f"  {time.strftime('%H:%M:%S')} FIXED {s}")
def run(cmd, timeout=20):
    try: return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, errors="replace").stdout
    except Exception: return ""
def backup_name(path): return os.path.join(UNDO, STAMP, path.replace("/", "__").replace("\\", "__").replace(":", ""))
def backup(path):
    d = os.path.join(UNDO, STAMP); os.makedirs(d, exist_ok=True)
    shutil.copyfile(path, backup_name(path))
    with open(os.path.join(d, "files.json"), "a") as f: f.write(json.dumps(path) + "\n")

REMOTE = {  # name shown -> words found in program/process names
    "AnyDesk": ["anydesk"], "TeamViewer": ["teamviewer"], "ScreenConnect / ConnectWise": ["screenconnect", "connectwise"],
    "RustDesk": ["rustdesk"], "UltraViewer": ["ultraviewer"], "LogMeIn": ["logmein"], "Splashtop": ["splashtop"],
    "Supremo": ["supremo"], "AeroAdmin": ["aeroadmin"], "Ammyy Admin": ["ammyy"], "NetSupport": ["netsupport", "client32"],
    "Remote Utilities": ["rutserv", "rfusclient"], "Atera": ["atera"], "GoToAssist": ["gotoassist", "g2ax"],
    "Zoho Assist": ["zohoassist", "zaservice"], "DWService": ["dwagent"],
    "Chrome Remote Desktop": ["remoting_host", "remoting_me2me_host", "chromeremotedesktop", "chrome-remote-desktop", "chrome remote desktop", "chromoting"]}
def has_word(words, text):   # at the start of a word, so "lateral" is not "atera"
    return any(re.search(r"(?<![a-z0-9])" + re.escape(w), text) for w in words)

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
    if not out.strip(): couldnt(); return
    low = out.lower()
    for name, words in REMOTE.items():
        if has_word(words, low): names.add(name)
    if not names: say("  none found"); return
    for n in sorted(names):
        warn(f"{n} is installed. If you didn't set it up yourself (or someone on the phone told you to), "
             "it lets a stranger control this computer.")
    if MODE == "auto" and "--remote-off" in sys.argv: stop_remote(names)
    else:
        say("  Left switched on, because many people and workplaces use these on purpose. If you don't want one, uninstall it" +
            {"Windows": " in Settings > Apps.", "Darwin": ": quit it, then move it from Applications to the Bin."}.get(OS, " in your software centre."))

def note(name, line):   # remember what was switched off, for undo
    d = os.path.join(UNDO, STAMP); os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, name), "a", encoding="utf-8") as f: f.write(line + "\n")

def launch_domain(p):   # daemons belong to the system, agents to the person at the screen
    if "LaunchAgents" not in p: return "system"
    try: return f"gui/{os.stat('/dev/console').st_uid}"
    except OSError: return f"gui/{os.getuid()}"

def stop_remote(names):
    os.makedirs(os.path.join(UNDO, STAMP), exist_ok=True)   # no place for undo notes, no change
    words = [w for n in names for w in REMOTE[n]]
    if OS == "Darwin":
        for d in ("/Library/LaunchDaemons", "/Library/LaunchAgents"):
            for p in glob.glob(os.path.join(d, "*.plist")):
                if has_word(words, os.path.basename(p).lower()):
                    dst = os.path.join(UNDO, STAMP, "launch"); os.makedirs(dst, exist_ok=True); now = os.path.join(dst, os.path.basename(p))
                    try: shutil.copyfile(p, now); note("moved.json", json.dumps([p, now])); os.remove(p)
                    except OSError: say(f"  couldn't switch off {os.path.basename(p)} (needs admin rights)"); continue
                    run(["launchctl", "bootout", launch_domain(p) + "/" + os.path.basename(p)[:-6]])
                    fixed(f"switched off the background part of {os.path.basename(p)} (it won't start on its own; restart the Mac to be sure it has stopped)")
    elif OS == "Windows":
        pat = "|".join(r"(?<![a-z0-9])" + re.escape(w) for w in words)
        ps = (f"Get-Service | Where-Object {{ ($_.Name -match '{pat}' -or $_.DisplayName -match '{pat}') -and [string]$_.StartType -ne 'Disabled' }} | ForEach-Object {{ "
              "$n=$_.Name; $t=[string]$_.StartType; $s=[string]$_.Status; 'WAS|' + $n + '|' + $t + '|' + $s; Stop-Service $n -Force -ErrorAction SilentlyContinue; "
              "Set-Service $n -StartupType Disabled -ErrorAction SilentlyContinue; $a=Get-Service $n; if ([string]$a.StartType -eq 'Disabled' -and [string]$a.Status -eq 'Stopped') { 'OFF|' + $n } else { 'NOT|' + $n } }")
        for line in run(["powershell", "-NoProfile", "-Command", ps], 90).splitlines():
            if line.startswith("WAS|"): note("services.txt", line[4:])
            elif line.startswith("OFF|"): fixed(f"stopped and switched off the remote-control service {line[4:]}")
            elif line.startswith("NOT|"): say(f"  couldn't fully switch off {line[4:]} (needs admin rights)")
    else:
        for line in run(["systemctl", "list-unit-files", "--no-legend"]).splitlines():
            unit = line.split()[0] if line.split() else ""
            if "@." in unit or not has_word(words, unit.lower()): continue
            on = run(["systemctl", "is-enabled", unit]).strip() == "enabled"; up = run(["systemctl", "is-active", unit]).strip() == "active"
            if not on and not up: continue
            note("units.txt", f"{unit} {'enabled' if on else '-'} {'active' if up else '-'}")
            run(["systemctl", "disable", "--now", unit])
            if run(["systemctl", "is-enabled", unit]).strip() != "enabled" and run(["systemctl", "is-active", unit]).strip() != "active": fixed(f"stopped and switched off {unit}")
            else: say(f"  couldn't switch off {unit} (needs admin rights)")

# pointing these nowhere blocks updates, protection or a main sign-in page; anything else sent nowhere is a blocklist
NEVER_BLOCKED = ("windowsupdate.com", "update.microsoft.com", "swscan.apple.com", "swcdn.apple.com", "swdownload.apple.com",
                 "mesu.apple.com")
PROTECTION = ("norton.com", "mcafee.com", "malwarebytes.com", "avast.com", "kaspersky.com", "eset.com", "clamav.net", "virustotal.com")
NEVER_BLOCKED_EXACT = {w + d for d in ("apple.com", "icloud.com", "google.com", "microsoft.com", "paypal.com") for w in ("", "www.")}

def never_blocked(h):
    if h in NEVER_BLOCKED_EXACT: return True
    if any(h == d or h.endswith("." + d) for d in NEVER_BLOCKED): return not re.match(r"(stats|telemetry|metrics)", h)
    # well-known blocklists block the antivirus makers' own trackers (analytics.ff.avast.com), so only the site and its updates count
    return any(h == d or h.endswith("." + d) and re.match(r"(www|update|liveupdate|download|dl|database)", h) for d in PROTECTION)

def on_purpose(ip, names):
    """Lines a person, school or program adds on purpose: names on the home or work network, and forced SafeSearch."""
    if ip.startswith(("216.239.38.", "2001:4860:4802:32:")) or ip in ("204.79.197.220", "213.180.193.56"): return True   # Google, Bing, Yandex SafeSearch
    try: a = ipaddress.ip_address(ip.split("%")[0])
    except ValueError: return False
    return (a.is_private or a.is_link_local or a.is_multicast or a.is_reserved) and not any(never_blocked(h) for h in names)

def nowhere(ip):
    """True for addresses that lead nowhere, which is how ad and scam blocklists block a site."""
    ip = ip.split("%")[0]
    return ip.startswith("127.") or ip in ("0.0.0.0", "0") or (":" in ip and set(ip) <= set(":0") or ip == "::1")

def hosts():
    say("[Scam check] Hosts file (where web addresses go)")
    p = r"C:\Windows\System32\drivers\etc\hosts" if OS == "Windows" else "/etc/hosts"
    try: lines = open(p, encoding="utf-8", errors="surrogateescape").read().split("\n")   # keeps odd letters in comments intact
    except OSError: couldnt("couldn't read it"); return
    bad = []; blocked = 0
    for l in lines:
        s = l.lstrip("\ufeff").split("#")[0].strip()
        if not s: continue
        parts = s.split()
        if len(parts) < 2: continue
        ip, hostsl = parts[0], [h.lower() for h in parts[1:]]
        if all(h in ("localhost", "localhost.localdomain", "broadcasthost", "ip6-localhost", "ip6-loopback") or h.endswith(".local") for h in hostsl): continue
        if nowhere(ip):
            if not any(never_blocked(h) for h in hostsl): blocked += 1; continue   # ad and scam blocklists are left alone
        elif on_purpose(ip, hostsl): continue
        bad.append(l)
    if blocked > 20: say(f"  {blocked} addresses are blocked (an ad or scam blocklist); left alone")
    if not bad: say("  normal"); return
    warn_all([f"the hosts file sends a web address somewhere unexpected: {b.strip()[:150]}" for b in bad], f"more like these (open {p} to see them all)")
    if MODE == "auto":
        try:
            backup(p); gone = set(bad); keep = "\n".join(l for l in lines if l not in gone)
        except OSError: say("  couldn't save a copy on the stick first, so the hosts file was left alone"); return
        try:
            with open(p, "w", encoding="utf-8", errors="surrogateescape") as f: f.write(keep)
        except OSError:
            try: shutil.copyfile(backup_name(p), p)
            except OSError: pass
            say("  couldn't change the hosts file (needs admin rights)"); return
        try: ok = open(p, encoding="utf-8", errors="surrogateescape").read() == keep
        except OSError: ok = False
        if ok: fixed(f"removed {len(bad)} redirect(s) from the hosts file (backup kept)")
        else: say("  the hosts file changed back straight away; an antivirus or another program may be guarding it")

WIN_INET = r"HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings"
def dead_local(host, port):
    """True for a proxy on this very computer that nothing answers: a leftover that only breaks the internet."""
    if not (host == "localhost" or host.startswith("127.") or host == "::1"): return False
    try: socket.create_connection((host, int(port or 80)), 3).close(); return False
    except (OSError, ValueError, OverflowError): return True

PROXY_OK = "Normal if your work, school, VPN or ad blocker set it. If you don't know it, switch it off in "
def proxy():
    say("[Scam check] Proxy (a middleman for all web traffic)")
    if OS == "Darwin":
        o = run(["networksetup", "-listallnetworkservices"])
        if not o.strip(): couldnt(); return
        hit = False
        for s in [s for s in o.splitlines()[1:] if s and not s.startswith("*")]:
            for kind in ("webproxy", "securewebproxy", "autoproxyurl"):
                o = run(["networksetup", "-get" + kind, s])
                if not re.search(r"^Enabled:\s*Yes", o, re.M): continue
                hit = True; h = re.search(r"^Server:\s*(\S+)", o, re.M); p = re.search(r"^Port:\s*(\d+)", o, re.M)
                if kind != "autoproxyurl" and h and dead_local(h.group(1), p and p.group(1)):
                    warn(f"{s} sends web traffic through a proxy on this Mac that doesn't answer, so websites won't load")
                    if MODE == "auto":
                        note("proxy.json", json.dumps([kind, s])); run(["networksetup", f"-set{kind}state", s, "off"])
                        if re.search(r"^Enabled:\s*No", run(["networksetup", "-get" + kind, s]), re.M): fixed(f"switched the broken proxy off on {s}")
                        else: say("  couldn't switch it off (needs admin rights)")
                else: warn(f"{s} sends web traffic through a proxy: {' '.join(o.split())[:120]}. {PROXY_OK}System Settings > Network > {s} > Details > Proxies.")
        if not hit: say("  none")
    elif OS == "Windows":
        o = run(["powershell", "-NoProfile", "-Command", f"Get-ItemProperty '{WIN_INET}' | Select-Object ProxyEnable,ProxyServer,AutoConfigURL | ConvertTo-Json"])
        try: j = json.loads(o)
        except ValueError: couldnt(); return
        srv = str(j.get("ProxyServer") or "") if j.get("ProxyEnable") == 1 else ""
        if not srv and not j.get("AutoConfigURL"): say("  none"); return
        parts = [re.sub(r"^(\w+=)?(\w+://)?", "", x).strip("/ ") for x in srv.split(";") if x.strip()]
        if parts and all(dead_local(x.rpartition(":")[0] or x, x.rpartition(":")[2] if ":" in x else 80) for x in parts):
            warn(f"web traffic goes through a proxy on this computer that doesn't answer ({srv[:80]}), so websites won't load")
            if MODE == "auto":
                note("proxy.json", json.dumps(["windows", srv]))
                if run(["powershell", "-NoProfile", "-Command", f"Set-ItemProperty '{WIN_INET}' ProxyEnable 0; (Get-ItemProperty '{WIN_INET}').ProxyEnable"]).strip() == "0": fixed("switched the broken proxy off")
                else: say("  couldn't switch it off")
        else: warn(f"web traffic goes through a proxy: {(srv or str(j.get('AutoConfigURL')))[:120]}. {PROXY_OK}Settings > Network & internet > Proxy.")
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
            warn_all([f"a certificate was added and trusted by hand: {c}. Unless your work, school or antivirus added it, it can read your secure web traffic (antivirus leftovers after uninstalling are common)." for c in names])
        elif not n: couldnt()
        else: say(f"  none added by hand ({n} built-in or app certificates)")
    elif OS == "Windows":
        o = run(["powershell", "-NoProfile", "-Command", "Get-ChildItem Cert:\\LocalMachine\\Root,Cert:\\CurrentUser\\Root | Where-Object { $_.NotBefore -gt (Get-Date).AddDays(-60) } | ForEach-Object { $_.Subject }; 'DONE'"])
        if "DONE" not in o: couldnt(); return
        new = [l for l in dict.fromkeys(o.splitlines()) if l.strip() and l.strip() != "DONE"]   # each store lists the same one again
        warn_all([f"a root certificate was made in the last 60 days: {c[:100]}. Unless your work, school or antivirus added it, it can read your secure web traffic." for c in new])
        if not new: say("  none added recently")
    else:
        d = "/usr/local/share/ca-certificates"
        extra = [f for f in glob.glob(d + "/**/*.crt", recursive=True)]
        warn_all([f"a certificate was added by hand: {c}. Fine if you, your work or school added it; if not, it can read your secure web traffic." for c in extra])
        if not extra: say("  none added by hand")

def forced_extensions():
    say("[Scam check] Browser extensions forced on by policy")
    hits = []
    if OS == "Windows":
        o = run(["powershell", "-NoProfile", "-Command", "foreach($k in 'HKLM:\\SOFTWARE\\Policies\\Google\\Chrome\\ExtensionInstallForcelist','HKLM:\\SOFTWARE\\Policies\\Microsoft\\Edge\\ExtensionInstallForcelist','HKCU:\\SOFTWARE\\Policies\\Google\\Chrome\\ExtensionInstallForcelist'){ if(Test-Path $k){ (Get-ItemProperty $k).PSObject.Properties | Where-Object Name -match '^\\d+$' | ForEach-Object { $k + ' = ' + $_.Value } } }; 'DONE'"])
        if "DONE" not in o: couldnt(); return
        hits = [l for l in o.splitlines() if l.strip() and l.strip() != "DONE"]
    elif OS == "Darwin":
        for p in glob.glob("/Library/Managed Preferences/**/com.google.Chrome.plist", recursive=True) + glob.glob("/Library/Preferences/com.google.Chrome.plist"):
            if "ExtensionInstallForcelist" in run(["plutil", "-p", p]): hits.append(p)
        prof = run(["profiles", "list"])
        profiled = "attribute:" in prof   # only real profiles are listed with attributes
        if profiled and re.search(r"MDM enrollment:\s*Yes", run(["profiles", "status", "-type", "enrollment"])): say("  your work or school manages this Mac with configuration profiles; left alone")
        elif profiled: warn("configuration profiles are installed (System Settings > Privacy & Security > Profiles). Normal for work, school, a VPN or a web filter. If you know none of those, look there for one you didn't add.")
    else:
        for p in glob.glob("/etc/opt/chrome/policies/managed/*.json") + glob.glob("/etc/chromium/policies/managed/*.json"):
            try: text = open(p, errors="replace").read()
            except OSError: couldnt(f"couldn't read {p}"); continue
            if "ExtensionInstallForcelist" in text: hits.append(p)
    warn_all([f"a browser extension is forced on (it can't be removed normally): {h[:200]}. Normal if your work, school, parental controls or antivirus did it." for h in hits])
    if not hits and not (OS == "Darwin" and profiled): say("  none")

def defender():
    if OS != "Windows": return
    say("[Scam check] Microsoft Defender settings")
    o = run(["powershell", "-NoProfile", "-Command", "$p=Get-MpPreference; $s=Get-MpComputerStatus; @{ex=@($p.ExclusionPath)+@($p.ExclusionProcess)+@($p.ExclusionExtension); rt=$s.RealTimeProtectionEnabled; tp=$s.IsTamperProtected; av=@(Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct -ErrorAction SilentlyContinue | Where-Object { $_.displayName -notmatch 'Defender' } | ForEach-Object { $_.displayName })} | ConvertTo-Json"], 40)
    try: j = json.loads(o)
    except ValueError: couldnt(); return
    ex = [str(e) for e in (j.get("ex") or []) if e]
    if any(e.startswith("N/A") for e in ex): ex = []; couldnt("couldn't read what Defender skips (needs admin rights)")   # not an exclusion: what Windows says to non-admins
    warn_all([f"Defender skips this: {e[:200]}. Fine if you or a program you trust set it; malware also does this to avoid being scanned." for e in ex])
    if j.get("rt") is None: couldnt("couldn't read whether Defender is on"); return
    av = [a for a in (j.get("av") or []) if a]
    if j.get("rt") is False and av: say(f"  Defender is resting because another antivirus is installed ({', '.join(av)[:100]}); check that one is switched on")
    elif j.get("rt") is False: warn("Defender's real-time protection is OFF.")
    elif not ex: say("  real-time protection is on")

def undo():
    runs = sorted(d for d in os.listdir(UNDO) if not d.startswith("undone-") and os.listdir(os.path.join(UNDO, d))) if os.path.isdir(UNDO) else []
    if not runs: say("  Nothing to undo."); return 0
    d = os.path.join(UNDO, runs[-1]); left = 0
    def lines(name):
        try: return [l for l in open(os.path.join(d, name), encoding="utf-8", errors="replace").read().splitlines() if l.strip()]
        except FileNotFoundError: return []
    def result(ok, what):
        nonlocal left
        if ok: fixed(what[0])
        else: left += 1; say(f"  WARNING: couldn't {what[1]} (needs admin rights?)")
    for l in lines("files.json"):
        p = json.loads(l); src = os.path.join(d, p.replace("/", "__").replace("\\", "__").replace(":", ""))
        try: shutil.copyfile(src, p); ok = True   # contents only: the stick doesn't keep permissions
        except OSError: ok = False
        result(ok, (f"put back {p}", f"put back {p}"))
    for l in lines("moved.json"):
        orig, now = json.loads(l); now = os.path.join(d, "launch", os.path.basename(now))   # the stick may be mounted elsewhere now
        try:
            if os.path.exists(now): shutil.copyfile(now, orig); os.chmod(orig, 0o644); os.remove(now)   # launchd refuses files others can change
            ok = os.path.exists(orig)
        except OSError: ok = False
        if ok: run(["launchctl", "bootstrap", launch_domain(orig), orig])
        result(ok, (f"switched {os.path.basename(orig)} back on", f"switch {os.path.basename(orig)} back on"))
    for l in lines("services.txt"):
        s, start, was = (l.split("|") + ["Automatic", "Running"])[:3] if "|" not in l else l.rsplit("|", 2); q = s.replace("'", "''")
        if start not in ("Automatic", "Manual"): start = "Automatic"
        o = run(["powershell", "-NoProfile", "-Command", f"Set-Service '{q}' -StartupType {start}; " + (f"Start-Service '{q}'; " if was == "Running" else "") + f"[string](Get-Service '{q}').StartType"], 60)
        result(o.strip().endswith(start), (f"switched {s} back on", f"switch {s} back on"))
    for l in lines("units.txt"):
        u, on, up = (l.split() + ["enabled", "active"])[:3] if len(l.split()) == 1 else l.split()[:3]
        if on == "enabled": run(["systemctl", "enable", u])
        if up == "active": run(["systemctl", "start", u])
        result((on != "enabled" or run(["systemctl", "is-enabled", u]).strip() == "enabled") and (up != "active" or run(["systemctl", "is-active", u]).strip() == "active"),
               (f"switched {u} back on", f"switch {u} back on"))
    for l in lines("proxy.json"):
        kind, s = json.loads(l)
        if kind == "windows": ok = run(["powershell", "-NoProfile", "-Command", f"Set-ItemProperty '{WIN_INET}' ProxyEnable 1; (Get-ItemProperty '{WIN_INET}').ProxyEnable"]).strip() == "1"
        else: run(["networksetup", f"-set{kind}state", s, "on"]); ok = bool(re.search(r"^Enabled:\s*Yes", run(["networksetup", "-get" + kind, s]), re.M))
        result(ok, ("switched the proxy back on", "switch the proxy back on"))
    if left: say("  The rest can be tried again: run undo once more as administrator."); return 1
    os.rename(d, os.path.join(UNDO, "undone-" + runs[-1])); return 0

def main():
    if "undo" in sys.argv: return undo()
    for step in (remote_tools, hosts, proxy, certs, forced_extensions, defender):
        try: step()
        except Exception: couldnt("(this check couldn't run on this computer)")
        say()
    say(f"Scam check: {found} thing(s) to look at." if found else "Scam check: nothing suspicious found." if not unchecked else
        f"Scam check: nothing suspicious found in what could be checked, but {unchecked} part(s) couldn't be (see above).")
    return 1 if found else 0

if __name__ == "__main__":
    try: sys.stdout.reconfigure(errors="replace")   # odd letters must not stop a check
    except Exception: pass
    try: sys.exit(main())
    except Exception: say("The scam check hit something unexpected and stopped. Nothing was changed after that point."); sys.exit(2)
