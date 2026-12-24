#!/usr/bin/env python3
"""Unbrick "Privacy and trust": says exactly what Unbrick reads, keeps and contacts, and lets a person check it.

  python3 privacy.py            the facts below, in plain words
  python3 privacy.py watch      list every network connection Unbrick's own programs have, for 15 seconds
  python3 privacy.py guide      print Guides/Privacy and trust.md (tests/test_privacy.py keeps the two the same)

The facts live here once: the app's page, the guide and the terminal all read this file. tests/test_privacy.py fails
if a script that uses the network isn't listed in CONTACTS, so a new contact can't be added without telling people.
`watch` only looks. It sends nothing, not even a name lookup. If it can't look, it says so; it never guesses "none".
Standard library only. Exit 0 = looked, 2 = couldn't look.
"""
import ipaddress, json, os, platform, re, subprocess, sys, time

OS = platform.system()
HERE = os.path.dirname(os.path.abspath(__file__))
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)

PROMISE = ("Unbrick doesn't send your files or passwords anywhere unless you choose to, with one exception to know about: on Windows, "
           "switching Guardian on lets Microsoft Defender send Microsoft samples of suspicious files. "
           "Unbrick has no account, no adverts and no usage tracking.")

# (when, what happens, who is contacted, what they get, scripts that do it)
CONTACTS = [
    ("By itself", "Checks for a newer Unbrick each time it opens", "GitHub (api.github.com)",
     "Nothing about your computer. Like any website, GitHub sees your internet address.", ["selfcheck.py"]),
    ("By itself", "Downloads extras missing from the stick, in the background, when you open Unbrick with a Start Here file. On a Mac it also fetches the part that draws Unbrick's own window",
     "The makers of those tools, GitHub, and the Python package site (pypi.org)", "Which file is wanted.",
     ["finish-stick.sh", "finish-stick.ps1", "Start Here (Mac).command"]),
    ("During a repair or check", "Tests that the internet works, and sets a wrong clock right", "Cloudflare (1.1.1.1), Google (8.8.8.8, www.google.com), Quad9 (9.9.9.9), Apple, Microsoft or Firefox's test page, Apple's or Microsoft's time server, and any proxy set on the computer",
     "An empty test. They see your internet address.",
     ["netdoctor.py", "drivers.py", "netdrivers.py", "Linux and Pi - Scan and Fix.sh", "Mac - Scan and Fix.command", "windows-scan-fix.ps1",
      "thirdparty.ps1", "prepare.sh", "prepare-mac.sh", "fixers/apps/apps-common.sh", "fixers/apps/apps-linux.sh", "fixers/apps/apps-mac.sh", "fixers/apps/apps-windows.ps1", "fixers/apps/browsers.py"]),
    ("During a repair or check", "Fetches fresh virus definitions, and replacement or spare copies of system software",
     "ClamAV, Microsoft, Apple or your Linux system's own software servers",
     "Which updates or packages are wanted. After a healthy repair on Linux, spare copies are saved to the stick.",
     ["selfcheck.py", "prepare.sh", "prepare-mac.sh", "windows-scan-fix.ps1", "Linux and Pi - Scan and Fix.sh", "servermode.sh", "guardian-unix.sh", "live.py"]),
    ("During a repair or check", "Asks which system updates are waiting (Slow computer doctor)", "Apple, or your Linux system's own software servers",
     "What Apple's or Linux's own update check always sends.", ["slowpc.py"]),
    ("If you switch it on", "Guardian on Windows turns up Microsoft Defender's cloud protection", "Microsoft",
     "Details of suspicious programs and samples of suspicious files, sent by Defender itself. Defender is set to ask first if a file may hold personal details. Switching Guardian off puts your own Defender settings back.", ["guardian.ps1"]),
    ("If you switch it on", "Server mode fetches virus definitions every night and security updates every day", "ClamAV and your Linux system's own software servers",
     "Which updates are wanted.", ["servermode.sh"]),
    ("Only if you add your own key", "Fetches fingerprints of recent malware", "abuse.ch (mb-api.abuse.ch)",
     "Your abuse.ch key.", ["extra-sigs.py"]),
    ("Only when you press it", "Updates or finishes the stick", "GitHub and the makers of the tools it downloads",
     "Which file is wanted.", ["selfcheck.py", "finish-stick.sh", "finish-stick.ps1"]),
    ("Only when you press it", "Tool shop, louder speakers, missing drivers, Chromebook, console, TV, BIOS, printer and board downloads, a fresh copy of macOS, and firmware updates on Linux",
     "That tool's or device's maker, GitHub, SourceForge, Google, Apple, Linux's firmware service (fwupd), or Microsoft's update catalogue",
     "Which file is wanted; for drivers, the part number of the hardware.",
     ["thirdparty.py", "thirdparty-fetch.py", "thirdparty.ps1", "netdrivers-fetch.py", "chromeos.py", "rescuekit.py", "printerdoctor.py",
      "mcureviver.py", "fixers/undo/undo.py", "fixers/brokenfiles/build-untrunc.sh", "reinstall.py", "secureboot2026.py", "drivers.py"]),
    ("Only when you press it", "Fetches new outbreak fixes", "Unbrick's own server (unbrick-community.arancool3000.workers.dev)",
     "Nothing about your computer.", ["outbreak.py"]),
    ("Only when you press it", "Ask Claude, with your own key", "Anthropic (api.anthropic.com)",
     "The problem you typed, plus the system version, processor type, free space, time since restart and matching guides.", ["fixhelper.py"]),
    ("Only when you pick it", "The AI helper in the terminal menu", "The AI you pick: Claude or ChatGPT (api.anthropic.com, api.openai.com)",
     "A cleaned copy of the scan report and of fixes the stick has learned: names, addresses, serial numbers, keys and personal file names are taken out first, and you can read the copy before it goes. If cleaning fails, nothing is sent. "
     "Cleaning can miss something. The output of commands you approve is sent as it is, and an AI program already installed on the computer can read files there while it works.", ["ai-help.sh"]),
    ("Off unless you switch it on by hand", "Community sharing (\"share\": true in settings.json). The shared list of known malware can also be fetched by hand without it", "Unbrick's own server (unbrick-community.arancool3000.workers.dev), and GitHub for the list",
     "For the list, nothing about your computer. For sharing: fingerprints and sizes of malware found, counts, technical words from the problems found, the type of system, a random stick number and cleaned-up fix steps. No files, file names or people's names.", ["community.py"]),
    ("Only on a kiosk you set up", "Kiosk alerts, if you add a web address for them", "The address you typed",
     "The kiosk PC's name and what went wrong.", ["kioskguard.ps1"]),
    ("On your own network", "Finds and tests printers, a car adapter and your own servers", "Those devices",
     "Status questions. These stay on your network, except a test of your own site's public address.",
     ["bambudoctor.py", "paperprinter.py", "cardoctor.py", "fixers/selfhosted/selfhosted.py"]),
    ("On the computer itself", "Checks whether a web proxy set to this same computer still answers, because a dead one stops websites loading", "This computer only",
     "Nothing leaves the computer.", ["scamcheck.py"]),
    ("On the computer itself", "Checks whether the helper program for Android phones (adb) is already running, so it can be closed again afterwards", "This computer only",
     "Nothing leaves the computer.", ["phonereviver.py", "phones.sh"]),
]

PASSWORDS = [
    "Unbrick doesn't show, decrypt or send your saved passwords.",
    "BitLocker: before a repair that could make Windows ask for the recovery key, Unbrick may offer to show you that key in its own window so you can write it down. It never saves or sends it.",
    "Three kinds of tool can copy saved logins. \"Copy my files off\" rescues a dying disk, so it copies the browsers' password files, and on a Mac "
    "the login keychain, onto the stick. It doesn't unlock them, but anyone holding the stick would have those files: keep it safe, "
    "and delete the copy once you've moved it.",
    "The other is the browser repair in Everyday fixes: before it resets a browser, it backs up the whole profile, saved logins included.",
    "And anything that copies a whole disk or a whole system (cloning, Live Migrate) copies everything on it.",
    "Wi-Fi: \"Forgot a password?\" opens your computer's own settings and never sees the password. Other tools read only the names of saved "
    "networks; on Linux that means opening the settings files that also hold the Wi-Fi passwords.",
    "If you type a password or recovery key (Wi-Fi in the rescue system, a locked disk, a Bambu printer), it goes only to that network, disk "
    "or printer. Unbrick doesn't save it on the stick; in the rescue system, the system remembers the Wi-Fi network you joined.",
    "Your computer's admin password is typed into the computer's own prompt. Unbrick never sees it.",
]

KEEPS = [
    "Reports: what was found and fixed. They can include the computer's name, user names and file names. The cleaned copies made for an AI are in Reports/ai-safe.",
    "Quarantine: suspicious files moved off the computer. If ransomware is caught in the act, also a copy of that program's memory, which can hold parts of your files.",
    "Vault: harmless test files that show up ransomware, and, if you switch Guardian on on Windows, a few copies of your own documents and photos, kept to help unlock files after a ransomware attack. "
    "The password on those copies is the same on every stick, so anyone holding the stick could open them.",
    "Backups: copies of system files taken before a repair. On a Linux disk with encryption this includes its encryption header: keep that private.",
    "Recovered, Protected, Prepared and Undo: files you rescued, repair data and copies of settings, so changes can be put back.",
    "Unbrick Boost (Mac, only if you press Fix on Louder speakers) hears the sound your Mac is playing, to make it louder. It never records, saves or sends it, and Undo removes it.",
    "Learned: fixes that worked before. settings.json: your choices.",
    "To remove any of it, delete the folder from the stick. Empty Undo and Quarantine only once the computer is working well.",
]

LIMITS = [
    "The connection check sees Unbrick's own programs, only while it is looking. Jobs handed to the system, such as Windows Update or "
    "Defender, belong to the system and aren't listed.",
    "If Unbrick has to open its window in Chrome, Edge or Brave, that browser may contact its own maker.",
    "The file check compares the stick with the list it was built with. It catches damage and careless tampering, but someone who changed "
    "both the files and the list could fool it. Update checks the new list's signature.",
    "Don't take our word for it: unplug the internet and most repairs still work, or watch Unbrick with your own firewall. "
    "The code is public at github.com/arancool3000/unbrick.",
]


def facts():
    return {"promise": PROMISE, "contacts": [list(c[:4]) for c in CONTACTS], "passwords": PASSWORDS, "keeps": KEEPS, "limits": LIMITS}


def guide():
    o = ["# Privacy and trust", "", PROMISE, "", "In the app: **Settings > Privacy and trust**. The two buttons there let you check for yourself.", "",
         "## What Unbrick contacts", "", "| When | What for | Who | What they get |", "|---|---|---|---|"]
    o += ["| " + " | ".join(c[:4]) + " |" for c in CONTACTS]
    for t, items in (("Passwords", PASSWORDS), ("What stays on the stick", KEEPS)): o += ["", "## " + t, ""] + ["- " + i for i in items]
    o += ["", "## Check it yourself", "",
          "- **Show connections** lists every network connection Unbrick's own programs have over 15 seconds.",
          "- **Check the files** compares the stick's files with the list it was built with.",
          "- In a terminal: `python3 ScanAndFix/privacy.py watch` and `python3 ScanAndFix/selfcheck.py verify`.", "",
          "What these checks can't show:", ""] + ["- " + i for i in LIMITS]
    return "\n".join(o) + "\n"


# ---------------------------------------------------------------- which programs are Unbrick's?

class CantLook(Exception):
    """The computer wouldn't show us. Never reported as "no connections"."""


def _run(cmd, t=30):
    kw = {"creationflags": 0x08000000} if OS == "Windows" else {}
    try: return subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=t, **kw)
    except (OSError, subprocess.SubprocessError) as e: raise CantLook(type(e).__name__)


def ours(procs, app=None, stick=STICK, me=None):
    """procs: {pid: (parent, command line)} -> {pid: command line} of Unbrick's programs: anything run from the stick,
    the app and its window, and everything those started. This check itself is left out."""
    mark = [os.path.normcase(os.path.join(stick, "ScanAndFix")), "unbrick-window"]
    app_exe = re.compile(r"(?i)(^|[\\/\"])unbrick(\.exe|\.app[\\/]contents[\\/]macos[\\/]unbrick)\b")
    keep = {p for p, (_, c) in procs.items() if p == app or any(m in os.path.normcase(c) for m in mark) or app_exe.search(c)}
    grew = True
    while grew:
        more = {p for p, (parent, _) in procs.items() if parent in keep and p not in keep}
        keep |= more; grew = bool(more)
    skip = {me}
    while True:                                         # this check and the helpers it starts
        more = {p for p, (parent, _) in procs.items() if parent in skip} - skip
        if not more: break
        skip |= more
    return {p: procs[p][1] for p in keep - skip if p in procs}


def _linux_procs():
    out = {}
    for d in os.listdir("/proc"):
        if not d.isdigit(): continue
        try:
            with open(f"/proc/{d}/stat") as f: parent = int(f.read().rsplit(")", 1)[1].split()[1])
            with open(f"/proc/{d}/cmdline", "rb") as f: c = f.read().replace(b"\0", b" ").decode("utf-8", "replace").strip()
            out[int(d)] = (parent, c)
        except (OSError, ValueError, IndexError): pass
    return out


def _hex_addr(s):
    h, port = s.split(":"); raw = bytes.fromhex(h)
    raw = b"".join(raw[i:i + 4][::-1] for i in range(0, len(raw), 4)) if sys.byteorder == "little" else raw
    return str(ipaddress.ip_address(raw)), int(port, 16)


def _linux():
    procs = _linux_procs(); mine = ours(procs, _app(), me=os.getpid()); socks = {}; hidden = 0; out = set()
    for pid in mine:
        try:
            for fd in os.listdir(f"/proc/{pid}/fd"):
                try: m = re.match(r"socket:\[(\d+)\]", os.readlink(f"/proc/{pid}/fd/{fd}"))
                except OSError: continue
                if m: socks.setdefault(m.group(1), pid)
        except FileNotFoundError: pass                  # it finished meanwhile
        except OSError: hidden += 1
    tables = 0
    for t in ("tcp", "tcp6", "udp", "udp6"):
        try:
            with open("/proc/net/" + t) as f: lines = f.read().splitlines()[1:]
        except OSError: continue
        tables += 1
        for l in lines:
            c = l.split()
            if len(c) > 9 and c[9] in socks:
                ip, port = _hex_addr(c[2])
                if port: out.add((socks[c[9]], ip, port))
    if not tables: raise CantLook("no connection table")
    return mine, out, hidden


def parse_lsof(text):
    out, pid = set(), None
    for l in text.splitlines():
        if l[:1] == "p": pid = int(l[1:])
        elif l[:1] == "n" and "->" in l:
            ip, _, port = l.split("->", 1)[1].split(" ")[0].rpartition(":")
            if port.isdigit(): out.add((pid, ip.strip("[]"), int(port)))
    return out


def _mac():
    r = _run(["ps", "-axww", "-o", "pid=,ppid=,command="])
    if r.returncode or not r.stdout.strip(): raise CantLook("ps")
    procs = {}
    for l in r.stdout.splitlines():
        a = l.split(None, 2)
        if len(a) >= 2: procs[int(a[0])] = (int(a[1]), a[2] if len(a) > 2 else "")
    mine = ours(procs, _app(), me=os.getpid())
    if not mine: return mine, set(), 0
    r = _run(["lsof", "-nP", "-i", "-a", "-p", ",".join(map(str, mine)), "-F", "pn"])
    if r.returncode not in (0, 1) or (r.returncode and r.stderr.strip()): raise CantLook("lsof")   # 1 with no message: none open
    return mine, parse_lsof(r.stdout), 0


WIN = r"""$ErrorActionPreference='Stop'
$p=@(Get-CimInstance Win32_Process | ForEach-Object { ,@([int64]$_.ProcessId,[int64]$_.ParentProcessId,"$($_.ExecutablePath) $($_.CommandLine)") })
$c=@(Get-NetTCPConnection | Where-Object { $_.RemotePort -ne 0 } | ForEach-Object { ,@([int64]$_.OwningProcess,"$($_.RemoteAddress)",[int]$_.RemotePort) })
@{p=$p;c=$c} | ConvertTo-Json -Depth 4 -Compress"""


def _windows():
    r = _run(["powershell", "-NoProfile", "-Command", WIN], 60)
    try: d = json.loads(r.stdout)
    except ValueError: raise CantLook("Get-NetTCPConnection")
    procs = {p[0]: (p[1], p[2] or "") for p in d["p"]}
    mine = ours(procs, _app(), me=os.getpid())
    return mine, {(c[0], c[1], c[2]) for c in d["c"] if c[0] in mine}, 0


def _app():
    v = os.environ.get("UNBRICK_APP_PID", ""); return int(v) if v.isdigit() else None


def look():
    return {"Linux": _linux, "Darwin": _mac, "Windows": _windows}[OS]()


def where(ip):
    try: a = ipaddress.ip_address(ip.split("%")[0])
    except ValueError: return "internet"
    a = getattr(a, "ipv4_mapped", None) or a
    if a.is_loopback: return "this computer"
    return "your network" if (a.is_private or a.is_link_local or a.is_multicast) else "internet"


def short(cmd):
    """A program's plain name: the script it runs if it's one of ours, else the program."""
    m = re.search(r"ScanAndFix[\\/](.+?\.(?:py|sh|ps1|command))\b", cmd)
    return m.group(1) if m else (re.split(r"[\\/]", cmd.split(" -")[0].strip().strip('"'))[-1][:40] or "a program")


def watch(seconds=15.0):
    print(f"Watching the network connections of Unbrick's own programs for {seconds:.0f} seconds. This check sends nothing.", flush=True)
    seen, names, hidden, looks, end = {}, {}, 0, 0, time.time() + seconds
    while True:
        try: mine, cons, hid = look()
        except (CantLook, KeyError) as e:
            print(f"This computer wouldn't show its connections, so nothing can be said either way ({e}).", flush=True); return 2
        looks += 1; names.update(mine); hidden = max(hidden, hid)
        for c in cons: seen.setdefault(c, mine.get(c[0], ""))
        if time.time() >= end: break
        time.sleep(0.5)
    if not names:
        print("None of Unbrick's programs were found to watch, so there is nothing to report."); return 2
    print(f"Looked {looks} times in {seconds:.0f} seconds at {len(names)} program(s).\n")
    groups = {"internet": [], "your network": [], "this computer": []}
    for (pid, ip, port), cmd in seen.items(): groups[where(ip)].append((short(cmd), ip, port))
    if groups["internet"]:
        print("To the internet:")
        for n, ip, port in sorted(set(groups["internet"])): print(f"  {n} -> {ip} port {port}")
    else: print("To the internet: none seen.")
    if groups["your network"]:
        print("To devices on your own network:")
        for n, ip, port in sorted(set(groups["your network"])): print(f"  {n} -> {ip} port {port}")
    if groups["this computer"]: print("Inside this computer: Unbrick's window talking to its repair helper. This never leaves the computer.")
    if hidden: print(f"\n{hidden} program(s) couldn't be looked at. Open Unbrick with admin rights to include them.")
    print("\nThis covers only the time it was watching. To test a longer job, run this in a terminal while that job works:\n"
          "  python3 ScanAndFix/privacy.py watch 300")
    return 0


def main(a):
    if a[:1] == ["guide"]: sys.stdout.write(guide()); return 0
    if a[:1] == ["watch"]:
        try: s = float(a[1]) if len(a) > 1 else 15.0
        except ValueError: s = 15.0
        return watch(min(max(s, 0), 3600) if s == s else 15.0)
    print(PROMISE + "\n\nWhat Unbrick contacts:")
    for when, what, who, gets, _ in CONTACTS: print(f"- {when}: {what}. {who}. They get: {gets}")
    for t, items in (("Passwords", PASSWORDS), ("What stays on the stick", KEEPS), ("What the checks can't show", LIMITS)):
        print(f"\n{t}:"); [print("- " + i) for i in items]
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
