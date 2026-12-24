#!/usr/bin/env python3
"""Unbrick scam and spying check (Windows, Mac, Linux). MODE=scan only reports; MODE=auto also applies the safe fixes.

Looks for: remote-control programs scammers install (and whether they allow unattended access), a hijacked hosts
file, unexpected proxy settings, planted root certificates (Mac/Linux), browser extensions forced on by policy, and
on Windows Defender exclusions / Defender switched off. Fixes are reversible: originals are backed up on the stick
(Undo/scamcheck/<time>/). The last line says what is left and the one best next step. Working proxies and remote-control programs are often there on purpose, so they are only
reported; with --remote-off the remote-control programs are also stopped and switched off (never deleted).
  python3 scamcheck.py [--stick DIR] [--remote-off]          python3 scamcheck.py undo
"""
import os, sys, re, json, glob, shutil, platform, subprocess, time, ipaddress, socket

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
STICK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if "--stick" in sys.argv: STICK = sys.argv[sys.argv.index("--stick") + 1]
STAMP = time.strftime("%Y%m%d-%H%M%S"); UNDO = os.path.join(STICK, "Undo", "scamcheck")
HOME = os.environ.get("UNBRICK_HOME") or os.path.expanduser("~")   # as admin, "~" can be somebody else's
found = 0; unchecked = 0
NEXT = []   # (how urgent, what to do): the last line gives the most urgent one

def say(s=""): print(s, flush=True)
def warn(s, todo="", urgent=9):
    global found; found += 1; say(f"  WARNING: {s}")
    if todo: NEXT.append((urgent, todo))
def settled(n=1, todo=""):   # put right, so it is no longer something to look at
    global found; found -= n; NEXT[:] = [x for x in NEXT if x[1] != todo]
def stuck(s): say(f"  couldn't {s} (needs admin rights)"); NEXT.append((-1, "open Unbrick as administrator, then press Fix again."))
FIX = "press Fix in 'Scam and spying check'"
def couldnt(s="couldn't check this here"):
    global unchecked; unchecked += 1; say(f"  {s}")
def warn_all(items, more="more like these", todo="", urgent=9):   # at most 10 lines, then a count
    global found
    for i in items[:10]: warn(i, todo, urgent)
    if len(items) > 10: found += len(items) - 10; say(f"  ...and {len(items) - 10} {more}")
FIXES = []
def fixed(s): FIXES.append(s); say(f"  {time.strftime('%H:%M:%S')} FIXED {s}")
def run(cmd, timeout=20):
    try: return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, errors="replace").stdout
    except Exception: return ""
def backup_name(path): return os.path.join(UNDO, STAMP, path.replace("/", "__").replace("\\", "__").replace(":", ""))
def this_pc():   # undo belongs to one computer, and the stick moves between them ("" = can't tell)
    try: sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import slowpc; return slowpc.this_pc()
    except Exception: return ""
def mark(d):   # whose undo this is
    if this_pc():
        with open(os.path.join(d, "pc.txt"), "w") as f: f.write(this_pc())
def backup(path):
    d = os.path.join(UNDO, STAMP); os.makedirs(d, exist_ok=True); mark(d)
    shutil.copyfile(path, backup_name(path))
    with open(os.path.join(d, "files.json"), "a") as f: f.write(json.dumps(path) + "\n")

REMOTE = {  # name shown -> words found in program/process names
    "AnyDesk": ["anydesk"], "TeamViewer": ["teamviewer"], "ScreenConnect / ConnectWise": ["screenconnect", "connectwise"],
    "RustDesk": ["rustdesk"], "UltraViewer": ["ultraviewer"], "LogMeIn": ["logmein"], "Splashtop": ["splashtop"],
    "Supremo": ["supremo"], "AeroAdmin": ["aeroadmin"], "Ammyy Admin": ["ammyy"], "NetSupport": ["netsupport", "client32"],
    "Remote Utilities": ["rutserv", "rfusclient", "remote utilities"], "Atera": ["atera"], "GoToAssist": ["gotoassist", "g2ax"],
    "Zoho Assist": ["zohoassist", "zoho assist", "zaservice"], "DWService": ["dwagent"], "HopToDesk": ["hoptodesk"], "MeshCentral": ["meshagent", "mesh agent"],
    "Iperius Remote": ["iperius remote", "iperiusremote"], "LiteManager": ["litemanager"], "SimpleHelp": ["simplehelp"],
    "Chrome Remote Desktop": ["remoting_host", "remoting_me2me_host", "chromeremotedesktop", "chrome-remote-desktop", "chrome remote desktop", "chromoting"]}
def has_word(words, text):   # at the start of a word, so "lateral" is not "atera"
    return any(re.search(r"(?<![a-z0-9])" + re.escape(w), text) for w in words)

LAUNCH = ("/Library/LaunchDaemons", "/Library/LaunchAgents", os.path.join(HOME, "Library/LaunchAgents"))
def running():   # what is open right now: scammers often use the kind that is never installed
    if OS == "Windows": return run(["powershell", "-NoProfile", "-Command", "Get-Process | ForEach-Object { $_.Name }"], 60).lower()
    return run(["ps", "-axo" if OS == "Darwin" else "-eo", "comm"]).lower()

def remote_tools():
    say("[Scam check] Remote-control programs")
    names = set()
    if OS == "Windows":
        out = run(["powershell", "-NoProfile", "-Command",
                   "Get-Process | ForEach-Object { 'PROC|' + $_.Name }; Get-Service | ForEach-Object { $_.Name + '|' + $_.DisplayName + '|' + $_.StartType + '|' + $_.Status }; "
                   "Get-ItemProperty HKLM:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*,HKLM:\\Software\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*,HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\* -ErrorAction SilentlyContinue | ForEach-Object { 'APP|' + $_.DisplayName }"], 60)
    elif OS == "Darwin":
        out = "\n".join(["APP|" + os.path.basename(a) for d in ("/Applications", os.path.join(HOME, "Applications")) for a in glob.glob(d + "/*")] +
                        ["SVC|" + p for d in LAUNCH if os.path.isdir(d) for p in os.listdir(d)])
        out += "\n" + running()
    else:
        out = run(["systemctl", "list-unit-files", "--no-legend"]) + running()
    if not out.strip(): couldnt(); return
    low = out.lower()
    for name, words in REMOTE.items():
        if has_word(words, low): names.add(name)
    if not names: say("  none found"); return
    todo = f"if you don't know {' or '.join(sorted(names)[:3])}, {FIX} to switch it off, then uninstall it. If someone on the phone asked you to install it, hang up and switch the internet off."
    for n in sorted(names):
        warn(f"{n} is on this computer. If you didn't set it up yourself, or someone on the phone told you to, "
             "it can let a stranger control this computer.", todo, 1)
    bye = "uninstall it" + {"Windows": " in Settings > Apps", "Darwin": ": quit it, then move it from Applications to the Bin"}.get(OS, " in your software centre")
    if MODE == "auto" and "--remote-off" in sys.argv:
        if not stop_remote(names): return
        time.sleep(2); up = running(); left = [n for n in sorted(names) if has_word(REMOTE[n], up)]
        settled(len(names), todo)
        for n in left: warn(f"{n} is still open. Close it, or restart the computer.", f"close {' and '.join(left[:3])}, or restart the computer. If you don't want it, {bye}.", 1)
        if not left: NEXT.append((8, f"if you don't want {' or '.join(sorted(names)[:3])} at all, {bye}."))
    else: say(f"  Left as it is, because many people and workplaces use these on purpose. If you don't want one, {bye}.")

def note(name, line):   # remember what was switched off, for undo
    d = os.path.join(UNDO, STAMP); os.makedirs(d, exist_ok=True); mark(d)
    with open(os.path.join(d, name), "a", encoding="utf-8") as f: f.write(line + "\n")

def can_undo():   # no place for the undo copy, no change
    try: os.makedirs(os.path.join(UNDO, STAMP), exist_ok=True); return True
    except OSError: say("  Nothing was changed, because there is nowhere to save the undo copy (is the stick full, or its lock switch on?)."); return False

def launch_domain(p):   # daemons belong to the system, agents to the person at the screen
    if "LaunchAgents" not in p: return "system"
    try: return f"gui/{os.stat('/dev/console').st_uid}"
    except OSError: return f"gui/{os.getuid()}"

def stop_remote(names):
    """True if everything found could be switched off."""
    if not can_undo(): return False
    done = True
    words = [w for n in names for w in REMOTE[n]]
    if OS == "Darwin":
        for d in LAUNCH:
            for p in glob.glob(os.path.join(d, "*.plist")):
                if has_word(words, os.path.basename(p).lower()):
                    dst = os.path.join(UNDO, STAMP, "launch"); os.makedirs(dst, exist_ok=True); now = os.path.join(dst, p.replace("/", "__"))
                    try: shutil.copyfile(p, now); note("moved.json", json.dumps([p, now])); os.remove(p)
                    except OSError: stuck(f"switch off {os.path.basename(p)}"); done = False; continue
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
            elif line.startswith("NOT|"): stuck(f"fully switch off {line[4:]}"); done = False
    else:
        for line in run(["systemctl", "list-unit-files", "--no-legend"]).splitlines():
            unit = line.split()[0] if line.split() else ""
            if "@." in unit or not has_word(words, unit.lower()): continue
            on = run(["systemctl", "is-enabled", unit]).strip() == "enabled"; up = run(["systemctl", "is-active", unit]).strip() == "active"
            if not on and not up: continue
            note("units.txt", f"{unit} {'enabled' if on else '-'} {'active' if up else '-'}")
            run(["systemctl", "disable", "--now", unit])
            if run(["systemctl", "is-enabled", unit]).strip() != "enabled" and run(["systemctl", "is-active", unit]).strip() != "active": fixed(f"stopped and switched off {unit}")
            else: stuck(f"switch off {unit}"); done = False
    return done

# pointing these nowhere blocks updates, protection or a main sign-in page; anything else sent nowhere is a blocklist
NEVER_BLOCKED = ("windowsupdate.com", "update.microsoft.com", "swscan.apple.com", "swcdn.apple.com", "swdownload.apple.com",
                 "mesu.apple.com")
PROTECTION = ("norton.com", "mcafee.com", "malwarebytes.com", "avast.com", "kaspersky.com", "eset.com", "clamav.net", "virustotal.com",
              "bitdefender.com", "avg.com", "avira.com", "symantec.com", "sophos.com", "trendmicro.com", "f-secure.com", "drweb.com", "bleepingcomputer.com")
NEVER_BLOCKED_EXACT = {w + d for d in ("apple.com", "icloud.com", "google.com", "microsoft.com", "paypal.com") for w in ("", "www.")} | \
    {"accounts.google.com", "login.live.com", "login.microsoftonline.com", "appleid.apple.com", "definitionupdates.microsoft.com"}
WELL_KNOWN = re.compile(r"microsoft|windows|apple|icloud|google|bank|paypal|defender|virus|security")   # worth naming, even when left alone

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
    if a.version == 6:
        if int(a) >> 120: return int(a) >> 122 == 0x3f and not any(never_blocked(h) for h in names)   # fc00:: and up never leave the network
        a = ipaddress.ip_address(int(a) & 0xffffffff)   # an ordinary address in IPv6 clothing (::ffff:6.6.6.6) still leads out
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
    bad = []; blocked = 0; known = []
    for l in lines:
        s = l.lstrip("\ufeff").split("#")[0].strip()
        if not s: continue
        parts = s.split()
        if len(parts) < 2: continue
        ip, hostsl = parts[0], [h.lower() for h in parts[1:]]
        if all(h in ("localhost", "localhost.localdomain", "broadcasthost", "ip6-localhost", "ip6-loopback") or h.endswith(".local") for h in hostsl): continue
        if nowhere(ip):
            if not any(never_blocked(h) for h in hostsl): blocked += 1; known += [h for h in hostsl if blocked < 21 and WELL_KNOWN.search(h)]; continue   # ad and scam blocklists are left alone
        elif on_purpose(ip, hostsl): known += [h for h in hostsl if WELL_KNOWN.search(h)]; continue
        bad.append(l)
    if blocked > 20: say(f"  {blocked} addresses are blocked (an ad or scam blocklist); left alone")
    elif known: say(f"  Left alone: {', '.join(known[:5])}{f' and {len(known) - 5} more' if len(known) > 5 else ''}, blocked or sent to your own network. People, schools and workplaces do this on purpose. If one of these won't open and you didn't set that up, this is why: {p}")
    if not bad:
        if blocked < 21 and not known: say("  normal")
        return
    todo = f"{FIX} to take the wrong lines out of the hosts file (Undo puts them back)."
    warn_all([f"the hosts file sends a web address somewhere unexpected: {b.strip()[:150]}" for b in bad], f"more like these (open {p} to see them all)", todo, 0)
    if MODE == "auto":
        try:
            backup(p); gone = set(bad); keep = "\n".join(l for l in lines if l not in gone)
        except OSError: say("  couldn't save a copy on the stick first, so the hosts file was left alone"); return
        if OS == "Windows": run(["attrib", "-r", "-h", "-s", p])   # hijackers lock and hide it, and then even an administrator can't save it
        try:
            with open(p, "w", encoding="utf-8", errors="surrogateescape") as f: f.write(keep)
        except OSError:
            try: shutil.copyfile(backup_name(p), p)
            except OSError: pass
            stuck("change the hosts file"); return
        try: ok = open(p, encoding="utf-8", errors="surrogateescape").read() == keep
        except OSError: ok = False
        if ok: fixed(f"removed {len(bad)} redirect(s) from the hosts file (backup kept)"); settled(len(bad), todo)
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
            for kind in ("webproxy", "securewebproxy", "socksfirewallproxy", "autoproxyurl"):
                o = run(["networksetup", "-get" + kind, s])
                if not re.search(r"^Enabled:\s*Yes", o, re.M): continue
                hit = True; h = re.search(r"^Server:\s*(\S+)", o, re.M); p = re.search(r"^Port:\s*(\d+)", o, re.M)
                if kind != "autoproxyurl" and h and dead_local(h.group(1), p and p.group(1)):
                    todo = f"{FIX} to switch the broken proxy off, so websites load again."
                    warn(f"{s} sends web traffic through a proxy on this Mac that doesn't answer, so websites won't load", todo, 0)
                    if MODE == "auto" and can_undo():
                        note("proxy.json", json.dumps([kind, s])); run(["networksetup", f"-set{kind}state", s, "off"])
                        if re.search(r"^Enabled:\s*No", run(["networksetup", "-get" + kind, s]), re.M): fixed(f"switched the broken proxy off on {s}"); settled(1, todo)
                        else: stuck("switch it off")
                else:
                    way = f"System Settings > Network > {s} > Details > Proxies."; at = re.search(r"^URL:\s*(\S+)", o, re.M)
                    warn(f"{s} sends web traffic through a proxy: {at.group(1)[:100] if at else (h.group(1) if h else '?') + (':' + p.group(1) if p else '')}. {PROXY_OK}{way}", f"if you don't know the proxy on {s}, switch it off in {way}", 2)
        if not hit: say("  none")
    elif OS == "Windows":
        o = run(["powershell", "-NoProfile", "-Command", f"Get-ItemProperty '{WIN_INET}' | Select-Object ProxyEnable,ProxyServer,AutoConfigURL | ConvertTo-Json"])
        try: j = json.loads(o)
        except ValueError: couldnt(); return
        srv = str(j.get("ProxyServer") or "") if j.get("ProxyEnable") == 1 else ""
        if not srv and not j.get("AutoConfigURL"): say("  none"); return
        parts = [re.sub(r"^(\w+=)?(\w+://)?", "", x).strip("/ ") for x in srv.split(";") if x.strip()]
        if parts and all(dead_local(x.rpartition(":")[0] or x, x.rpartition(":")[2] if ":" in x else 80) for x in parts):
            todo = f"{FIX} to switch the broken proxy off, so websites load again."
            warn(f"web traffic goes through a proxy on this computer that doesn't answer ({srv[:80]}), so websites won't load", todo, 0)
            if MODE == "auto" and can_undo():
                note("proxy.json", json.dumps(["windows", srv]))
                if run(["powershell", "-NoProfile", "-Command", f"Set-ItemProperty '{WIN_INET}' ProxyEnable 0; (Get-ItemProperty '{WIN_INET}').ProxyEnable"]).strip() == "0": fixed("switched the broken proxy off"); settled(1, todo)
                else: say("  couldn't switch it off")
        else:
            way = "Settings > Network & internet > Proxy."
            warn(f"web traffic goes through a proxy: {(srv or str(j.get('AutoConfigURL')))[:120]}. {PROXY_OK}{way}", f"if you don't know the proxy, switch it off in {way}", 2)
    else:
        env = {k: v for k, v in os.environ.items() if k.lower() in ("http_proxy", "https_proxy", "all_proxy")}
        say("  none set for this session" if not env else f"  set for this session: {', '.join(env)}")

def certs():
    say("[Scam check] Planted security certificates")
    if OS == "Darwin":
        o = run(["security", "find-certificate", "-a", "-p", "/Library/Keychains/System.keychain"])
        n = o.count("BEGIN CERTIFICATE")
        trust = run(["security", "dump-trust-settings", "-d"])
        if "Cert" in trust:
            names = re.findall(r"Cert \d+: (.+)", trust)
            warn_all([f"a certificate was added and trusted by hand: {c}. Unless your work, school or antivirus added it, it can read your secure web traffic (antivirus leftovers after uninstalling are common)." for c in names],
                     todo="open Keychain Access > System and delete the certificates you don't know.", urgent=3)
        elif not n: couldnt()
        else: say(f"  none added by hand ({n} built-in or app certificates)")
    elif OS == "Windows":
        o = run(["powershell", "-NoProfile", "-Command", "Get-ChildItem Cert:\\LocalMachine\\Root,Cert:\\CurrentUser\\Root | Where-Object { $_.NotBefore -gt (Get-Date).AddDays(-60) } | ForEach-Object { $_.Subject }; 'DONE'"])
        if "DONE" not in o: couldnt(); return
        new = [l for l in dict.fromkeys(o.splitlines()) if l.strip() and l.strip() != "DONE"]   # each store lists the same one again
        warn_all([f"a root certificate was made in the last 60 days: {c[:100]}. Unless your work, school or antivirus added it, it can read your secure web traffic." for c in new],
                 todo="press Windows+R, type certmgr.msc and look under Trusted Root Certification Authorities for the ones you don't know.", urgent=3)
        if not new: say("  none made in the last 60 days (this can't tell about older ones)")
    else:
        extra = sorted(f for d in ("/usr/local/share/ca-certificates", "/etc/pki/ca-trust/source/anchors", "/etc/ca-certificates/trust-source/anchors")   # Debian, Fedora, Arch
                       for f in glob.glob(d + "/**/*", recursive=True) if os.path.isfile(f))
        warn_all([f"a certificate was added by hand: {c}. Fine if you, your work or school added it; if not, it can read your secure web traffic." for c in extra],
                 todo="delete the certificates you don't know, then run update-ca-certificates (or update-ca-trust) in a terminal.", urgent=3)
        if not extra: say("  none added by hand")

PROFILES = "System Settings > General > Device Management, or Privacy & Security > Profiles on older Macs"
def forced_extensions():
    say("[Scam check] Browser extensions forced on by policy")
    hits = []
    if OS == "Windows":
        o = run(["powershell", "-NoProfile", "-Command", "foreach($k in 'HKLM:\\SOFTWARE\\Policies\\Google\\Chrome\\ExtensionInstallForcelist','HKLM:\\SOFTWARE\\Policies\\Microsoft\\Edge\\ExtensionInstallForcelist','HKCU:\\SOFTWARE\\Policies\\Google\\Chrome\\ExtensionInstallForcelist','HKCU:\\SOFTWARE\\Policies\\Microsoft\\Edge\\ExtensionInstallForcelist'){ if(Test-Path $k){ (Get-ItemProperty $k).PSObject.Properties | Where-Object Name -match '^\\d+$' | ForEach-Object { $k + ' = ' + $_.Value } } }; 'DONE'"])
        if "DONE" not in o: couldnt(); return
        hits = [l for l in o.splitlines() if l.strip() and l.strip() != "DONE"]
    elif OS == "Darwin":
        for p in [f for b in ("com.google.Chrome", "com.microsoft.Edge") for f in glob.glob(f"/Library/Managed Preferences/**/{b}.plist", recursive=True) + glob.glob(f"/Library/Preferences/{b}.plist")]:
            if "ExtensionInstallForcelist" in run(["plutil", "-p", p]): hits.append(p)
        prof = run(["profiles", "list"])
        profiled = "attribute:" in prof   # only real profiles are listed with attributes
        if profiled and re.search(r"MDM enrollment:\s*Yes", run(["profiles", "status", "-type", "enrollment"])): say(f"  This Mac is managed by an organisation, normally your work or school; left alone. If it's your own Mac and you never agreed to that, look in {PROFILES}.")
        elif profiled: warn(f"configuration profiles are installed ({PROFILES}). Normal for work, school, a VPN or a web filter. If you know none of those, look there for one you didn't add.", f"look in {PROFILES}, and remove any profile you don't know.", 4)
    else:
        for p in glob.glob("/etc/opt/chrome/policies/managed/*.json") + glob.glob("/etc/chromium/policies/managed/*.json"):
            try: text = open(p, errors="replace").read()
            except OSError: couldnt(f"couldn't read {p}"); continue
            if "ExtensionInstallForcelist" in text: hits.append(p)
    warn_all([f"a browser extension is forced on (it can't be removed normally): {h[:200]}. Normal if your work, school, parental controls or antivirus did it." for h in hits],
             todo="if no work, school or antivirus put that browser extension there, run a full virus scan: an unwanted program did.", urgent=4)
    if not hits and not (OS == "Darwin" and profiled): say("  none")

def defender():
    if OS != "Windows": return
    say("[Scam check] Microsoft Defender settings")
    o = run(["powershell", "-NoProfile", "-Command", "$p=Get-MpPreference; $s=Get-MpComputerStatus; @{ex=@($p.ExclusionPath)+@($p.ExclusionProcess)+@($p.ExclusionExtension); rt=$s.RealTimeProtectionEnabled; tp=$s.IsTamperProtected; av=@(Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct -ErrorAction SilentlyContinue | Where-Object { $_.displayName -notmatch 'Defender' } | ForEach-Object { $_.displayName })} | ConvertTo-Json"], 40)
    try: j = json.loads(o)
    except ValueError: couldnt(); return
    ex = [str(e) for e in (j.get("ex") or []) if e]
    if any(e.startswith("N/A") for e in ex): ex = []; couldnt("couldn't read what Defender skips (needs admin rights)")   # not an exclusion: what Windows says to non-admins
    warn_all([f"Defender skips this: {e[:200]}. Fine if you or a program you trust set it; malware also does this to avoid being scanned." for e in ex],
             todo="look at Windows Security > Virus & threat protection > Manage settings > Exclusions, and remove any you don't know.", urgent=5)
    if j.get("rt") is None: couldnt("couldn't read whether Defender is on"); return
    av = [a for a in (j.get("av") or []) if a]
    if j.get("rt") is False and av: say(f"  Defender is resting because another antivirus is installed ({', '.join(av)[:100]}); check that one is switched on")
    elif j.get("rt") is False: warn("Defender's real-time protection is OFF.", "switch real-time protection on in Windows Security > Virus & threat protection > Manage settings.", 1.5)
    elif not ex: say("  real-time protection is on")

def undo():
    runs = sorted(d for d in (os.listdir(UNDO) if os.path.isdir(UNDO) else []) if re.match(r"\d{8}-\d{6}", d) and os.path.isdir(os.path.join(UNDO, d)) and os.listdir(os.path.join(UNDO, d)))   # not the hidden files a Mac leaves on sticks
    def pc(r):
        try: return open(os.path.join(UNDO, r, "pc.txt")).read().strip()
        except OSError: return ""
    here = [r for r in runs if not pc(r) or not this_pc() or pc(r) == this_pc()]
    if runs and not here: say("Undo: the saved changes were made on another computer, so nothing was touched. Run Undo there."); return 0
    runs = here
    if not runs: say("Undo: there is nothing to put back."); return 0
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
            if os.path.exists(now):
                shutil.copyfile(now, orig); os.chmod(orig, 0o644); st = os.stat(os.path.dirname(orig))   # launchd refuses files others can change
                if os.geteuid() == 0: os.chown(orig, st.st_uid, st.st_gid)   # back to the person, in their own folder
                os.remove(now)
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
    if left: say(f"Undo: {left} change(s) couldn't be put back. Open Unbrick as administrator and press Undo again."); return 1
    os.rename(d, os.path.join(UNDO, "undone-" + runs[-1])); say("Undo: everything the last fix changed is back as it was."); return 0

def main():
    if "undo" in sys.argv: return undo()
    for step in (remote_tools, hosts, proxy, certs, forced_extensions) + ((defender,) if OS == "Windows" else ()):
        try: step()
        except Exception: couldnt("(this check couldn't run on this computer)")
        say()
    if FIXES and not found: say("Scam check: what it found is put right (see FIXED above); Undo takes that back." + (f" Next: {min(NEXT, key=lambda x: x[0])[1]}" if NEXT else ""))
    elif found: say(f"Scam check: {found} thing{'s' * (found > 1)} to look at. Next: {min(NEXT, key=lambda x: x[0])[1]}" if NEXT else f"Scam check: {found} thing{'s' * (found > 1)} to look at, listed above.")
    elif unchecked: say(f"Scam check: nothing suspicious found in what could be checked, but {unchecked} part{'s' * (unchecked > 1)} couldn't be (see above).")
    else: say("Scam check: nothing suspicious found.")
    return 1 if found else 0

if __name__ == "__main__":
    try: sys.stdout.reconfigure(errors="replace")   # odd letters must not stop a check
    except Exception: pass
    try: sys.exit(main())
    except Exception: say("The scam check hit something unexpected and stopped. Nothing was changed after that point."); sys.exit(2)
