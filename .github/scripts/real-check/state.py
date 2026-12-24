#!/usr/bin/env python3
"""Records this computer's settings and files, so real-check can tell whether a tool changed anything.

  python3 state.py --home /Users/me        prints {"what": "value", ...} as JSON. Reads only.

Each key is one setting or file and each value is short, so a difference names exactly what changed. Things a computer
changes by itself all the time are left out here (IGNORE); real-check also watches for a while first and leaves out
whatever moves with no tool running."""
import hashlib, json, os, platform, re, subprocess, sys

OS = platform.system()
IGNORE = re.compile("|".join((
    r"\.DS_Store$", r"/\.(config|cache|local)$", r"\.localized$", r"/etc/(mtab|\.pwd\.lock|ld\.so\.cache|adjtime|cups/(subscriptions|ppd)|resolv\.conf\.tmp|\.updated)", r"\.sw[a-z]$",
    r"/etc/cups/certs(/|$)",      # the print service makes a new key each time it starts, and takes it away when it stops
    r"\.photoslibrary/(database|private|resources|scopes|external)",      # Photos' own bookkeeping; the photos themselves are still watched
    r"/etc/(krb5\.keytab|aliases\.db|ntp_opendirectory\.conf|asl\.log)", r"\.(bash|zsh|python|node_repl)_history", r"\.lesshst$|\.viminfo$|\.zcompdump|\.zsh_sessions",
    r"(Dhcp|Lease|LastUsed|LastWrite|LastKnownGood)", r"\\(T1|T2|AddressType|IsServerNapAware)$",
    r"Services\\(bam|W32Time\\SecureTimeLimits|WinDefend|wuauserv|UsoSvc|TrustedInstaller|MpKsl\w*|edgeupdate\w*|MicrosoftEdgeElevation\w*|mana(_bus)?)\b",      # mana: the network card of Microsoft's own servers, where this runs
    r"Windows Defender\\(Signature|Scan|Diagnostics|Miscellaneous|Reporting)", r"Internet Settings\\(5\.0|Connections|Cache|ZoneMap)",
    r"ConsentStore\\[^\\]+\\[^\\]+_[0-9a-z]{13}\\",      # a Store app that Windows updated in the background; the switches for the PC, the person and desktop programs still count
    r"\\ntuser\.(dat|ini|pol)", r"PushNotifications\\Backup\\",      # Windows' own notes about each app's messages
    r"Notifications\\Settings\\Windows\.SystemToast\.StartupApp",      # written the first time Windows says "a program was added to start-up"
    r"Spynet\\LastMAPS\w+Time(String)?$",      # when Defender last reached (or didn't reach) Microsoft
    r"Printing\\PrintJobCleanupTask$",      # flips by itself, in look-only runs too; no Unbrick tool touches it
    r"Control\\Lsa\\IsPplAutoEnabled$",      # Windows switching on its own protection for passwords in memory
    r"QuietHoursTelemetryLastRun$",      # Windows' own note of when it last counted "do not disturb"
    r"NtpClient|SpecialPoll", r"SMB[A-Z0-9]*\\", r"Lsa\\(Kerberos|FipsAlgorithmPolicy)",
)), re.I)

def cmd(name, *argv, keep=None, drop=None, t=25):
    """One key per command; the value is its output with moving parts taken out."""
    try: r = subprocess.run(argv, capture_output=True, stdin=subprocess.DEVNULL, timeout=t)
    except (OSError, subprocess.SubprocessError) as e: return {f"setting: {name}": f"({type(e).__name__})"}
    out = [l.rstrip() for l in (r.stdout + r.stderr).decode("utf-8", "replace").splitlines() if l.strip()]
    if keep: out = [l for l in out if re.search(keep, l)]
    if drop: out = [l for l in out if not re.search(drop, l)]
    text = "\n".join(out)
    if len(text) > 200000: text = text[:200000] + "\n(cut)"      # never cut a list that can fit: what moves past the end would look like a change
    return {f"setting: {name}": text}

def one(p, contents=True):
    try: s = os.lstat(p)
    except OSError: return None
    if os.path.islink(p):
        try: return "link to " + os.readlink(p)
        except OSError: return "link"
    if os.path.isdir(p): return f"folder {s.st_mode & 0o7777:o} {s.st_uid}"
    h = ""
    if contents and s.st_size < 20_000_000:
        try:
            with open(p, "rb") as f: h = hashlib.sha256(f.read()).hexdigest()[:12]
        except OSError: h = "unreadable"
    return f"{s.st_size} bytes {h} {s.st_mode & 0o7777:o} {s.st_uid}"

def tree(root, depth=20, contents=True):
    out = {}
    def walk(d, n):
        try: es = sorted(os.scandir(d), key=lambda e: e.name)
        except OSError: return
        for e in es:
            if IGNORE.search(e.path): continue
            try: folder = e.is_dir(follow_symlinks=False) and not getattr(e, "is_junction", lambda: False)()      # Windows: "My Pictures" in Documents leads to Pictures
            except OSError: continue
            out[f"file: {e.path}"] = one(e.path, contents)
            if folder and n > 1: walk(e.path, n - 1)
    walk(root, depth); return out

def person(home):
    """The person's own files: everything in the usual folders, and the hidden settings at the top of the home folder."""
    out = {}
    for d in ("Documents", "Desktop", "Downloads", "Pictures", "Music", "Movies", "Videos", ".ssh", ".config/autostart", ".config/systemd"): out.update(tree(os.path.join(home, d)))
    for k, v in tree(home, 1).items():
        if v and not v.startswith("folder"): out[k] = v
        elif v: out[k] = "folder"
    return out

def linux():
    out = tree("/etc")
    for d, n in (("/boot", 2), ("/usr/local/bin", 1), ("/usr/local/sbin", 1), ("/usr/local/lib", 1), ("/opt", 1), ("/root", 1), ("/var/spool/cron", 3), ("/lib/modules-load.d", 1), ("/usr/lib/unbrick", 2)):
        out.update({k: ("folder" if (v or "").startswith("folder") else v) for k, v in tree(d, n, contents=n > 2).items()})
    for a in (("services that start by themselves", "systemctl", "list-unit-files", "--no-legend", "--no-pager", "--state=enabled,disabled,masked"),
              ("scheduled jobs (root)", "crontab", "-l"), ("firewall (nft)", "nft", "-s", "list", "ruleset"), ("name servers", "resolvectl", "dns"),
              ("routes", "ip", "route"), ("restart needed", "ls", "/run/reboot-required"), ("installed programs", "dpkg-query", "-W", "-f", "${db:Status-Abbrev} ${Package} ${Version}\n"),
              ("start-up entries", "efibootmgr"), ("computer name and clock", "timedatectl", "show", "-p", "Timezone", "-p", "NTP")): out.update(cmd(*a))
    out.update(cmd("swap", "swapon", "--show=NAME,SIZE,PRIO", "--noheadings"))
    out.update(cmd("mounted disks", "findmnt", "-rn", "-o", "TARGET,SOURCE,OPTIONS", drop=r"^/(proc|sys|run|dev|var/lib/docker|snap)|^/tmp"))
    out.update(cmd("kernel settings", "sysctl", "-a", keep=r"^(vm\.(swappiness|page-cluster|dirty|overcommit|vfs)|net\.ipv4\.(ip_forward|conf\.all)|net\.ipv6\.conf\.all|kernel\.(sysrq|yama|dmesg))"))
    for p in ("/sys/power/state", "/sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq", "/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor"): out[f"file: {p}"] = open_text(p)
    return out

def open_text(p):
    try: return open(p, errors="replace").read(500).strip()
    except OSError: return ""

def mac(home):
    out = tree("/private/etc")
    for d in ("/Library/LaunchDaemons", "/Library/LaunchAgents", os.path.join(home, "Library/LaunchAgents"), "/Library/StartupItems", "/private/var/at/tabs"): out.update(tree(d))
    for d in ("/Library/PrivilegedHelperTools", "/Library/Extensions", "/Applications", os.path.join(home, "Applications"), os.path.join(home, "Library"), "/Library/Application Support", "/Library/Audio/Plug-Ins/HAL"):
        out.update({k: ("folder" if (v or "").startswith("folder") else "file") for k, v in tree(d, 1, contents=False).items()})
    out.update(cmd("network services", "networksetup", "-listallnetworkservices"))
    for s in out["setting: network services"].splitlines()[1:]:
        s = s.lstrip("*")
        for g in ("dnsservers", "webproxy", "securewebproxy", "autoproxyurl", "searchdomains"): out.update(cmd(f"{g} for {s}", "networksetup", "-get" + g, s))
    uid = os.environ.get("UNBRICK_UID") or (str(os.getuid()) if hasattr(os, "getuid") else "")
    me = ["launchctl", "asuser", uid, "sudo", "-n", "-u", "#" + uid] if os.geteuid() == 0 and uid not in ("", "0") else []   # settings belong to the person, not to root
    for a in (("power", "pmset", "-g", "custom"), ("sound volume", *me, "osascript", "-e", "get volume settings"), ("app checks (Gatekeeper)", "spctl", "--status"),
              ("disk encryption", "fdesetup", "status"), ("firewall", "/usr/libexec/ApplicationFirewall/socketfilterfw", "--getglobalstate"),
              ("scheduled jobs (root)", "crontab", "-l"), ("scheduled jobs", *me, "crontab", "-l"), ("backup disks", "tmutil", "destinationinfo"),
              ("accounts", "dscl", ".", "-list", "/Users"), ("administrators", "dscl", ".", "-read", "/Groups/admin", "GroupMembership"),
              ("trusted certificates", "security", "dump-trust-settings", "-d"), ("computer name", "scutil", "--get", "ComputerName"), ("profiles", "profiles", "list"),
              ("switched-off system services", "launchctl", "print-disabled", "system"), ("switched-off personal services", "launchctl", "print-disabled", f"gui/{uid}"),
              ("programs from others kept running", "launchctl", "list")): out.update(cmd(*a, drop=r"\tcom\.apple\.|^PID|\tapplication\.|\[0x") if a[1] == "launchctl" and a[-1] == "list" else
                    cmd(*a, drop=r"FolderActionsDispatcher") if a[1] == "launchctl" else cmd(*a))      # macOS flips that one by itself, on both Macs, also in tools that never go near it
    out["setting: programs from others kept running"] = "\n".join(sorted(l.split("\t")[-1] for l in out["setting: programs from others kept running"].splitlines()))
    out.update(cmd("mounted disks", "mount", drop=r"^(map |devfs)|/private/var/folders|/Library/Developer|\(.*nobrowse.*\)"))
    out.update(cmd("start-up settings (nvram)", "nvram", "-p", drop=r"^(LocationServicesEnabled|SystemAudioVolume|bluetooth|fmm|prev-lang|_kdp|IONVRAM|boot-(image|breadcrumbs)|BOSCatalog|AutoBootOnce)"))
    for d in ("-g", "com.apple.dock", "com.apple.finder", "com.apple.universalaccess", "com.apple.menuextra.clock", "com.apple.screensaver", "com.apple.symbolichotkeys", "com.apple.controlcenter"):
        # Finder also keeps the look and place of every window it has opened, one level down: only its own settings count
        out.update(cmd(f"preferences {d}", *me, "defaults", "read", d, keep=r"^    \S" if d == "com.apple.finder" else None,
                       drop=r"(?i)date|time|token|recent|count|bookmark|window|position|bounds|state|AKLast|= *[{(]|^\s*[(){}]"))
    for f in ("com.apple.loginwindow", "com.apple.SoftwareUpdate", "com.apple.TimeMachine", "com.apple.Bluetooth", "com.apple.commerce"):
        out.update(cmd(f"preferences /Library {f}", "defaults", "read", "/Library/Preferences/" + f, keep=r"Automatic|AutoBackup|AutoUpdate|Critical|ConfigData|Controller|LoginwindowText|GuestEnabled|autoLogin|SHOWFULL|DisableConsole"))
    return out

def windows(home):
    import winreg
    out = {}
    HK = {"HKLM": winreg.HKEY_LOCAL_MACHINE, "HKCU": winreg.HKEY_CURRENT_USER}
    def val(key, v):
        if "Windows Defender\\MpEngine\\" in key and v == 0: return None      # 0 is the same as not being there: Windows' own setting
        if isinstance(v, bytes): return hashlib.sha256(v).hexdigest()[:12] if len(v) > 24 else v.hex()
        return str(v)[:300]
    def reg(hive, path, deep=True, only=None, names=False):
        try: k = winreg.OpenKey(HK[hive], path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
        except OSError: return
        with k:
            i = 0
            while not names:
                try: n, v, _ = winreg.EnumValue(k, i)
                except OSError: break
                i += 1; key = f"registry: {hive}\\{path}\\{n or '(default)'}"
                if (not only or n in only) and not IGNORE.search(key) and val(key, v) is not None: out[key] = val(key, v)
            i = 0
            while deep or names:
                try: s = winreg.EnumKey(k, i)
                except OSError: break
                i += 1; sub = f"{path}\\{s}"
                if IGNORE.search(sub): continue
                if names: out[f"registry: {hive}\\{sub}"] = "there"
                else: reg(hive, sub, True, only)
    CV = r"SOFTWARE\Microsoft\Windows\CurrentVersion"
    for h in ("HKLM", "HKCU"):
        for p in ("Run", "RunOnce", "Policies", r"Explorer\StartupApproved", "Internet Settings"): reg(h, f"{CV}\\{p}")
        reg(h, r"SOFTWARE\Policies")
        reg(h, r"SOFTWARE\Microsoft\SystemCertificates\ROOT\Certificates", names=True)
    for p in (r"Control Panel\Desktop", r"Control Panel\Accessibility", r"Control Panel\International", r"Control Panel\Mouse", "Environment", r"SOFTWARE\Microsoft\Multimedia\Audio",
              CV + r"\Explorer\Advanced", CV + r"\Notifications\Settings", CV + r"\PushNotifications", CV + r"\Themes\Personalize", CV + r"\GameDVR", CV + r"\CapabilityAccessManager\ConsentStore"): reg("HKCU", p)
    NT = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"; CC = r"SYSTEM\CurrentControlSet"
    for p in (NT + r"\Winlogon", NT + r"\Image File Execution Options", NT + r"\SystemRestore", CV + r"\CapabilityAccessManager\ConsentStore", r"SOFTWARE\Microsoft\Windows Defender\Exclusions",
              r"SOFTWARE\Microsoft\Windows Defender\Real-Time Protection", r"SOFTWARE\Microsoft\Windows Defender\Windows Defender Exploit Guard", r"SOFTWARE\Microsoft\Windows Defender\Spynet",
              r"SOFTWARE\Microsoft\Windows Defender\MpEngine", CC + r"\Control\Session Manager\Environment", CC + r"\Control\TimeZoneInformation", CC + r"\Control\Power\User\PowerSchemes",
              CC + r"\Control\Terminal Server\WinStations\RDP-Tcp", CC + r"\Services\Tcpip\Parameters", CC + r"\Services\Tcpip6\Parameters", CC + r"\Services\W32Time\Parameters",
              CC + r"\Services\SharedAccess\Parameters\FirewallPolicy"): reg("HKLM", p)
    reg("HKLM", CC + r"\Control\Power", deep=False); reg("HKLM", CC + r"\Control\Lsa", deep=False); reg("HKLM", CC + r"\Control\Terminal Server", deep=False)
    try:
        with winreg.OpenKey(HK["HKLM"], CC + r"\Services") as k:
            for i in range(winreg.QueryInfoKey(k)[0]):
                s = winreg.EnumKey(k, i)
                if re.search(r"_[0-9a-f]{4,8}$", s): continue      # one copy per signed-in person: the name changes every time
                reg("HKLM", f"{CC}\\Services\\{s}", deep=False, only=("Start", "DelayedAutostart", "ImagePath"))
    except OSError: pass
    root = os.environ.get("SystemRoot", r"C:\Windows")
    out.update(tree(os.path.join(root, "System32", "drivers", "etc")))
    for d in (os.environ.get("ProgramData", ""), os.environ.get("APPDATA", "")): out.update(tree(os.path.join(d, r"Microsoft\Windows\Start Menu\Programs\Startup")))
    for d in (os.environ.get("ProgramData", ""), os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", ""), os.environ.get("SystemDrive", "C:") + "\\"):
        if d: out.update({k: ("folder" if (v or "").startswith("folder") else "file") for k, v in tree(d, 1, contents=False).items()})
    tasks = os.path.join(root, "System32", "Tasks")
    for d, _, fs in os.walk(tasks):
        for f in fs:
            p = os.path.join(d, f)
            try: t = open(p, "rb").read().decode("utf-16", "replace")
            except OSError: continue
            # Windows rewrites its own tasks all the time, so for those only "switched off or not" counts
            off = bool(re.search(r"<Settings>.*<Enabled>false", t, re.S)); own = os.sep + "Microsoft" + os.sep in p[len(tasks):]
            out[f"scheduled task: {p[len(tasks):]}"] = ("off" if off else "on") + ("" if own else " " + hashlib.sha256(t.encode()).hexdigest()[:12])
    for a in (("start-up settings (bcdedit)", "bcdedit", "/enum", "all"), ("power plan", "powercfg", "/getactivescheme"), ("accounts", "net", "user"), ("administrators", "net", "localgroup", "administrators"),
              ("disks", "mountvol"), ("system proxy", "netsh", "winhttp", "show", "proxy")): out.update(cmd(*a, drop=r"resumeobject"))
    return out

def take(home):
    out = person(home); out.update({"Linux": linux, "Darwin": lambda: mac(home), "Windows": lambda: windows(home)}[OS]())
    return {k: v for k, v in out.items() if not IGNORE.search(k)}

if __name__ == "__main__":
    home = sys.argv[sys.argv.index("--home") + 1] if "--home" in sys.argv else os.path.expanduser("~")
    sys.stdout.buffer.write(json.dumps(take(home)).encode("utf-8", "replace"))
