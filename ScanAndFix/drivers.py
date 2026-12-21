#!/usr/bin/env python3
"""Unbrick missing drivers: after a reinstall or on a new PC, get the network working first, then everything else.

Steps (network devices are always handled first, because with internet the rest is easy):
  1 find     list the devices that have no working driver, and say what each one is in plain words
  2 network  Wi-Fi and Ethernet first: install their driver from the stick (works with no internet)
  3 online   once online, ask the system's own update service for the rest (Windows Update / apt)
  4 offline  anything still missing: install from driver packs on the stick (Tools/Drivers)
  5 check    list the devices again to prove the fix
MODE=scan explains only; MODE=auto installs (Windows makes a restore point first; Linux records what it
installed). "drivers.py undo" reverses the last run. Macs: macOS brings its own drivers, nothing to install.
"""
import os, sys, re, json, glob, fnmatch, subprocess, platform, time

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
HERE = os.path.dirname(os.path.abspath(__file__))
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
DRV = os.path.join(STICK, "Tools", "Drivers")
REP = os.path.join(STICK, "Reports"); LOG = os.path.join(REP, "drivers.log"); UNDO = os.path.join(REP, "drivers-undo.json")

def say(s=""): print(s, flush=True)
def log(s):
    try:
        os.makedirs(REP, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f: f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + str(s) + "\n")
    except OSError: pass
def run(cmd, t=60):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace")
        log(f"$ {cmd if isinstance(cmd, str) else ' '.join(cmd)} -> {r.returncode}\n{r.stdout[-2000:]}{r.stderr[-1000:]}")
        return r.returncode, r.stdout
    except Exception as e: log(f"$ {cmd} failed: {e}"); return -1, ""
def ps(script, t=120): return run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script], t)
def online():
    import socket
    for h in ("1.1.1.1", "8.8.8.8"):
        try: socket.create_connection((h, 443), 3).close(); return True
        except OSError: pass
    return False

VENDORS = {"8086": "Intel", "10EC": "Realtek", "14E4": "Broadcom", "168C": "Qualcomm Atheros", "17CB": "Qualcomm",
           "14C3": "MediaTek", "10DE": "NVIDIA", "1002": "AMD", "1022": "AMD", "1B21": "ASMedia", "1969": "Qualcomm Atheros (Killer)",
           "11AB": "Marvell", "8087": "Intel", "0BDA": "Realtek", "0CF3": "Qualcomm Atheros", "0E8D": "MediaTek", "1912": "Renesas",
           "1217": "O2 Micro", "1180": "Ricoh", "144D": "Samsung", "15B7": "SanDisk/WD", "1D6A": "Aquantia", "8564": "Transcend"}
WIN_CLASS = {"Net": "network adapter", "Bluetooth": "Bluetooth", "Display": "graphics card", "MEDIA": "sound chip",
             "AudioEndpoint": "sound output", "USB": "USB controller", "HIDClass": "touchpad / keyboard / buttons",
             "Camera": "camera", "Image": "camera / scanner", "SCSIAdapter": "disk controller", "HDC": "disk controller",
             "System": "chipset part", "SMBus": "chipset part", "Biometric": "fingerprint reader", "SDHost": "card reader"}

def plain(cls, name, hwid):
    m = re.search(r"VEN_([0-9A-F]{4})", hwid or "", re.I) or re.search(r"VID_([0-9A-F]{4})", hwid or "", re.I)
    ven = VENDORS.get(m.group(1).upper(), "") if m else ""
    what = WIN_CLASS.get(cls or "", "")
    if not what and name:
        n = name.lower()
        what = ("Wi-Fi card" if re.search(r"wireless|wi-?fi|802\.11|wlan", n) else "wired network (Ethernet)" if re.search(r"ethernet|gbe|lan", n)
                else "network adapter" if "network" in n else "unknown device")
    if what == "network adapter" and name and re.search(r"wireless|wi-?fi|802\.11|wlan|ax\d|ac \d", name, re.I): what = "Wi-Fi card"
    if what == "network adapter" and name and re.search(r"ethernet|gbe|lan", name, re.I): what = "wired network (Ethernet)"
    return f"your {what or 'device'}" + (f", {ven}" if ven else "") + (f" ({name})" if name and name not in ("Unknown device",) else "")

def is_net(cls, name):
    return cls in ("Net",) or bool(re.search(r"network|ethernet|wireless|wi-?fi|802\.11|wlan|gbe", name or "", re.I))

# ---------------------------------------------------------------- Windows
def win_problems():
    _, o = ps("Get-PnpDevice -PresentOnly | Where-Object { $_.ConfigManagerErrorCode -ne 0 } | ForEach-Object { "
              "$h = (Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName DEVPKEY_Device_HardwareIds -ErrorAction SilentlyContinue).Data; "
              "[pscustomobject]@{id=$_.InstanceId; name=$_.FriendlyName; cls=$_.Class; code=[int]$_.ConfigManagerErrorCode; hw=@($h)} } | ConvertTo-Json -Depth 3")
    try: d = json.loads(o or "[]")
    except ValueError: return []
    return d if isinstance(d, list) else [d]

def inf_index():
    """Hardware IDs named by .inf files that are already unpacked on the stick (any folder under Tools/Drivers)."""
    idx = []
    for inf in glob.glob(os.path.join(DRV, "**", "*.inf"), recursive=True):
        try: txt = open(inf, encoding="utf-16" if open(inf, "rb").read(2) == b"\xff\xfe" else "latin-1", errors="replace").read()
        except OSError: continue
        idx.append((inf, set(x.upper() for x in re.findall(r"((?:PCI|USB|HDAUDIO|ACPI|HID)\\[A-Z0-9_&\\]+)", txt, re.I))))
    return idx

def match_inf(hw, idx):
    hw = [h.upper() for h in hw or []]
    for h in hw:            # most specific hardware ID first (Windows lists them that way)
        for inf, ids in idx:
            if h in ids: return inf
    return None

def sdio_exe():
    c = sorted(glob.glob(os.path.join(DRV, "SDIO", "SDIO_x64*.exe" if platform.machine().endswith("64") else "SDIO_R*.exe")))
    return c[-1] if c else None

def win_update_drivers():
    """Windows Update's own driver search (official source), installs what it offers for this PC."""
    _, o = ps("$s=New-Object -ComObject Microsoft.Update.Session; $r=$s.CreateUpdateSearcher().Search(\"IsInstalled=0 and Type='Driver'\"); "
              "if($r.Updates.Count -eq 0){'NONE';return}; $c=New-Object -ComObject Microsoft.Update.UpdateColl; "
              "foreach($u in $r.Updates){ $null=$c.Add($u); 'FOUND '+$u.Title }; $d=$s.CreateUpdateDownloader(); $d.Updates=$c; $null=$d.Download(); "
              "$i=$s.CreateUpdateInstaller(); $i.Updates=$c; $x=$i.Install(); 'RESULT '+$x.ResultCode", 1800)
    for l in o.splitlines():
        if l.startswith("FOUND "): say(f"     Windows Update installed: {l[6:]}")
    return "RESULT 2" in o or "RESULT 3" in o

def windows(fix):
    say("[1/5] Find devices without a working driver")
    probs = win_problems()
    if not probs: say("  Every device has a working driver. Nothing to do."); return 0
    probs.sort(key=lambda d: not is_net(d.get("cls"), d.get("name")))
    for d in probs:
        why = "no driver installed" if d["code"] == 28 else f"driver problem (code {d['code']})"
        say(f"  - {plain(d.get('cls'), d.get('name'), (d.get('hw') or [''])[0])}: {why}")
    if not fix: say("  How it works: Windows marks each device it has no driver for; we read that list and its hardware ID (maker and model number).")
    idx = inf_index(); net = [d for d in probs if is_net(d.get("cls"), d.get("name"))]
    if fix:
        say("  Making a restore point first, so this can be undone."); ps("Enable-ComputerRestore -Drive $env:SystemDrive; Checkpoint-Computer -Description 'Unbrick drivers' -RestorePointType DEVICE_DRIVER_INSTALL", 300)
        json.dump({"os": "Windows", "when": time.time()}, open(UNDO, "w"))
    say("[2/5] Network first (Wi-Fi and Ethernet), from the stick")
    say("  How it works: a network driver needs no internet when it comes from the stick; with internet, everything else follows.")
    for d in net or []:
        inf = match_inf(d.get("hw"), idx)
        if not inf: say(f"  No driver for {d.get('name') or 'this network adapter'} is unpacked on the stick."); continue
        say(f"  Driver found on the stick: {os.path.relpath(inf, STICK)}")
        if fix: rc, _ = run(["pnputil", "/add-driver", inf, "/install"], 300); say("  Installed." if rc in (0, 3010) else "  Windows refused that driver (details in Reports/drivers.log).")
    if not net: say("  The network adapters already work.")
    say("[3/5] Online: Windows Update's own driver search")
    say("  How it works: Microsoft keeps drivers matched to each hardware ID; that is the safest source.")
    if not online(): say("  Not online yet; skipping. (Use the Internet doctor once the network driver is in.)")
    elif fix: win_update_drivers()
    else: say("  Online. Fix would ask Windows Update for drivers for these devices.")
    say("[4/5] Offline driver packs on the stick")
    say("  How it works: each driver file lists the hardware IDs it fits; we install only exact matches.")
    left = win_problems() if fix else probs
    for d in left:
        inf = match_inf(d.get("hw"), idx)
        if inf:
            say(f"  {d.get('name') or 'device'}: match in {os.path.relpath(inf, STICK)}")
            if fix: run(["pnputil", "/add-driver", inf, "/install"], 300)
    if left and sdio_exe():
        say("  Snappy Driver Installer (on the stick) can search its driver packs for the rest.")
        if fix: run([sdio_exe(), "-autoinstall", "-autoclose", "-nologfile"], 3600)
    elif left and not idx: say("  No driver packs are on the stick yet. See Tools/Drivers/SDIO to download network + chipset packs.")
    say("[5/5] Check again")
    if not fix: say("  Scan only: nothing was changed. Press Fix to install."); return 1
    after = win_problems()
    for d in after: say(f"  Still missing: {plain(d.get('cls'), d.get('name'), (d.get('hw') or [''])[0])}. Get it from the PC maker's support page for this model.")
    if not after: say("  All devices now have drivers. A restart may be needed.")
    return 0 if not after else 1

# ---------------------------------------------------------------- Linux
FW = [  # firmware path prefix -> (Debian package, plain name). Ubuntu ships all of them in "linux-firmware".
    (r"iwlwifi|intel/ibt|intel/iwl", "firmware-iwlwifi", "Intel Wi-Fi/Bluetooth"),
    (r"rtl_nic", "firmware-realtek", "Realtek wired network"), (r"rtw8|rtlwifi|rtl_bt|rtw89", "firmware-realtek", "Realtek Wi-Fi/Bluetooth"),
    (r"ath\d+k|ath9k|qca/|ath3k", "firmware-atheros", "Qualcomm Atheros Wi-Fi/Bluetooth"),
    (r"brcm/|b43", "firmware-brcm80211", "Broadcom Wi-Fi"), (r"mediatek/|mt76|mt79", "firmware-misc-nonfree", "MediaTek Wi-Fi"),
    (r"amdgpu/", "firmware-amd-graphics", "AMD graphics"), (r"radeon/", "firmware-amd-graphics", "older AMD/ATI graphics"),
    (r"i915/", "firmware-misc-nonfree", "Intel graphics"), (r"nvidia/", "firmware-misc-nonfree", "NVIDIA graphics"),
    (r"bnx2|tigon", "firmware-bnx2", "Broadcom server network"), (r"liquidio|qed", "firmware-qlogic", "QLogic network"),
    (r"intel/sof|sof-", "firmware-sof-signed", "Intel sound"),
]

def distro():
    try: t = open("/etc/os-release").read().lower()
    except OSError: return ""
    return "ubuntu" if "ubuntu" in t else "debian" if "debian" in t else ""

def lin_missing_firmware():
    _, o = run(["dmesg"], 20)
    if not o:
        _, o = run(["journalctl", "-k", "-b", "--no-pager"], 30)
    out = {}
    for m in re.finditer(r"(?:firmware: failed to load|Direct firmware load for) (\S+?)(?: \(|:| failed)", o):
        f = m.group(1)
        for pat, pkg, what in FW:
            if re.search(pat, f): out.setdefault(pkg, (what, set()))[1].add(f); break
        else: out.setdefault("?", ("other device", set()))[1].add(f)
    return out

def lin_no_driver():
    """PCI devices with no 'Kernel driver in use' line, and whether this kernel has a module that fits."""
    _, o = run(["lspci", "-nnk"], 20)
    aliases = []
    try:
        for l in open(f"/lib/modules/{os.uname().release}/modules.alias", errors="replace"):
            if l.startswith("alias pci:"): p = l.split(); aliases.append((p[1][4:].lower(), p[2]))
    except OSError: pass
    res = []
    for blk in re.split(r"\n(?=\S)", o.strip()):
        if not blk or "Kernel driver in use" in blk: continue
        head = blk.splitlines()[0]
        m = re.search(r"\[([0-9a-f]{4}):([0-9a-f]{4})\]", head)
        cls = re.search(r"\[([0-9a-f]{4})\]:", head)
        if not m or (cls and cls.group(1).startswith(("06", "0b", "08"))): continue   # bridges/host/system parts need none
        key = f"v0000{m.group(1)}d0000{m.group(2)}".lower()
        mod = next((mo for pat, mo in aliases if fnmatch.fnmatch(key + "sv*sd*bc*sc*i*", pat) or fnmatch.fnmatch(key, pat.split("sv")[0])), None)
        res.append((re.sub(r"^\S+\s+", "", head), mod, cls.group(1) if cls else ""))
    return res

def linux(fix):
    d = distro(); done = []
    say("[1/5] Find devices without a working driver")
    say("  How it works: the kernel logs every firmware file it could not load, and lspci shows devices with no driver attached.")
    fw = lin_missing_firmware(); nd = lin_no_driver()
    for pkg, (what, files) in fw.items(): say(f"  - your {what}: missing firmware {', '.join(sorted(files)[:3])}")
    for name, mod, c in nd: say(f"  - {name}: no driver attached" + (f" (this system has one: {mod})" if mod else ""))
    if not fw and not nd: say("  Every device has its driver and firmware. Nothing to do."); return 0
    say("[2/5] Network first")
    say("  How it works: a Wi-Fi or Ethernet module that exists but isn't loaded can be loaded now, with no internet.")
    for name, mod, c in sorted(nd, key=lambda x: not x[2].startswith("02")):
        if mod:
            say(f"  Load driver '{mod}' for {name}")
            if fix and run(["modprobe", mod])[0] == 0: done.append(["modprobe", mod]); say("  Loaded.")
    say("[3/5] Online: install firmware packages from the distribution")
    pkgs = [p for p in fw if p != "?"]
    if d == "ubuntu": pkgs = ["linux-firmware"] if pkgs else []
    if any(not m for _, m, _ in nd) and d == "ubuntu": pkgs.append(f"linux-modules-extra-{os.uname().release}")
    if not pkgs: say("  No firmware packages needed.")
    else:
        say(f"  Needed: {' '.join(pkgs)}" + ("  (Debian: needs 'non-free-firmware' in /etc/apt/sources.list)" if d == "debian" else ""))
        if fix and online():
            run(["apt-get", "update"], 600)
            new = [p for p in pkgs if run(["dpkg", "-s", p])[0] != 0]
            if run(["apt-get", "install", "-y", *pkgs], 1800)[0] == 0: done.append(["apt", *new]); say("  Installed.")
            else: say("  The package install failed (details in Reports/drivers.log).")
        elif fix: say("  Not online. Plug in a cable or phone (USB tethering), then run Fix again.")
    say("[4/5] Offline driver packs on the stick")
    debs = glob.glob(os.path.join(DRV, "Linux", "*.deb"))
    if debs and pkgs and fix and not online():
        if run(["dpkg", "-i", *debs], 600)[0] == 0: done.append(["debs", *[os.path.basename(x).split("_")[0] for x in debs]]); say("  Installed firmware from the stick.")
    else: say("  " + (f"{len(debs)} firmware packages on the stick." if debs else "None on the stick (put .deb firmware files in Tools/Drivers/Linux)."))
    if done:
        try: json.dump({"os": "Linux", "done": done}, open(UNDO, "w"))
        except OSError: pass
    say("[5/5] Check again")
    if not fix: say("  Scan only: nothing was changed. Press Fix to install."); return 1
    if done: say("  Firmware only loads at start-up: restart this computer, then run Check again.")
    return 0 if done else 1

def undo():
    try: u = json.load(open(UNDO))
    except (OSError, ValueError): say("Nothing to undo."); return 0
    if u.get("os") == "Windows":
        say("Open System Restore (rstrui.exe) and pick the 'Unbrick drivers' restore point."); run(["rstrui.exe"]); return 0
    for step in reversed(u.get("done", [])):
        if step[0] == "modprobe": run(["modprobe", "-r", step[1]])
        elif len(step) > 1: run(["apt-get", "remove", "-y", *step[1:]], 900)
    os.remove(UNDO); say("Undone: the drivers and packages this tool added were removed."); return 0

def main():
    if sys.argv[1:2] == ["undo"]: return undo()
    say("Missing drivers: finding devices with no driver, network first.")
    if OS == "Darwin":
        say("On a Mac, macOS brings every driver itself; there is nothing to install. If something doesn't work,")
        say("update macOS (Software Update) or use the Hardware detective to check the part itself."); return 0
    return windows(MODE == "auto") if OS == "Windows" else linux(MODE == "auto")

if __name__ == "__main__":
    try: sys.exit(main())
    except Exception as e:
        log(f"crash: {e!r}"); say("The driver tool hit something unexpected and stopped (details in Reports/drivers.log)."); sys.exit(2)
