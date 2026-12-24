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
def result(what, todo): say(""); say(f"Result: {what}. Next: {todo}.")
def this_pc():   # undo belongs to one computer, and the stick moves between them ("" = can't tell)
    try: sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import slowpc; return slowpc.this_pc()
    except Exception: return ""
def undo_file(): return "-".join(filter(None, (UNDO[:-len("-undo.json")], this_pc(), "undo.json"))) if UNDO.endswith("-undo.json") else UNDO
def note_undo(d):
    try:
        os.makedirs(REP, exist_ok=True)
        with open(undo_file(), "w") as f: json.dump(d, f)
        return True
    except OSError: return False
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
    """Devices with a driver problem, or None when Windows didn't answer. Devices someone switched off (code 22) are left alone."""
    _, o = ps("$ErrorActionPreference='Stop'; Get-PnpDevice -PresentOnly | Where-Object { $_.ConfigManagerErrorCode -ne 0 } | ForEach-Object { "
              "$h = (Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName DEVPKEY_Device_HardwareIds -ErrorAction SilentlyContinue).Data; "
              "[pscustomobject]@{id=$_.InstanceId; name=$_.FriendlyName; cls=$_.Class; code=[int]$_.ConfigManagerErrorCode; hw=@($h)} } | ConvertTo-Json -Depth 3; 'UNBRICK-DONE'")
    if "UNBRICK-DONE" not in o: return None
    try: d = json.loads(o.replace("UNBRICK-DONE", "").strip() or "[]")
    except ValueError: return None
    d = d if isinstance(d, list) else [d]
    global OFF; OFF = [x for x in d if x.get("code") == 22]
    return [x for x in d if x.get("code") not in (22, 45)]
OFF = []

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

def win_update_drivers(probs):
    """Windows Update's own driver search (official source). Only drivers for the devices that lack one: its list also
    holds newer drivers and firmware for parts that already work, and those are none of our business."""
    os.environ["UNB_HW"] = "|".join(h for d in probs for h in d.get("hw") or [] if h)
    _, o = ps("$want=@($env:UNB_HW -split '\\|'); $s=New-Object -ComObject Microsoft.Update.Session; $r=$s.CreateUpdateSearcher().Search(\"IsInstalled=0 and Type='Driver'\"); "
              "$c=New-Object -ComObject Microsoft.Update.UpdateColl; "
              "foreach($u in $r.Updates){ if($want -contains $u.DriverHardwareID){ $null=$c.Add($u); 'FOUND '+$u.Title } }; if($c.Count -eq 0){'NONE';return}; $d=$s.CreateUpdateDownloader(); $d.Updates=$c; $null=$d.Download(); "
              "$i=$s.CreateUpdateInstaller(); $i.Updates=$c; $x=$i.Install(); 'RESULT '+$x.ResultCode", 1800)
    good = "RESULT 2" in o or "RESULT 3" in o; got = [l[6:] for l in o.splitlines() if l.startswith("FOUND ")]
    for l in got[:10]: say(f"     Windows Update {'installed' if good else 'offered (but it did not install)'}: {l}")
    if len(got) > 10: say(f"     and {len(got) - 10} more")
    if not got: say("  Windows Update has no driver for these devices." if "NONE" in o else "  Windows Update didn't answer.")
    return good

def windows(fix):
    say("[1/5] Find devices without a working driver")
    probs = win_problems()
    if probs is None: say("  Windows didn't answer, so the devices could NOT be checked."); result("Windows didn't answer, so nothing was checked", "restart the PC and try again (Windows 10 or newer)"); return 1
    for d in OFF[:10]: say(f"  - {plain(d.get('cls'), d.get('name'), (d.get('hw') or [''])[0])}: switched off by someone in Device Manager; left alone")
    if not probs: result("every " + ("other " if OFF else "") + "device has a working driver", "nothing to do"); return 0
    probs.sort(key=lambda d: not is_net(d.get("cls"), d.get("name")))
    for d in probs[:30]:
        why = "no driver installed" if d["code"] == 28 else f"driver problem (code {d['code']})"
        say(f"  - {plain(d.get('cls'), d.get('name'), (d.get('hw') or [''])[0])}: {why}")
    if len(probs) > 30: say(f"  and {len(probs) - 30} more")
    idx = inf_index(); net = [d for d in probs if is_net(d.get("cls"), d.get("name"))]
    if fix:
        say("  Making a restore point first, so this can be undone. This can take a few minutes ...")
        # Windows makes at most one a day and says nothing when it skips, so look for it afterwards
        _, o = ps("Checkpoint-Computer -Description 'Unbrick drivers' -RestorePointType DEVICE_DRIVER_INSTALL; "
                  "if (Get-ComputerRestorePoint | Where-Object { $_.Description -eq 'Unbrick drivers' -and $_.ConvertToDateTime($_.CreationTime) -gt (Get-Date).AddMinutes(-15) }) { 'POINT-OK' }", 300)
        if "POINT-OK" not in o: say("  Windows made no restore point (it allows one a day, or System Restore is off). A driver can still be put back by hand: Device Manager > the device > Driver > Roll Back or Uninstall.")
        note_undo({"os": "Windows", "when": time.time(), "point": "POINT-OK" in o})
    say("[2/5] Network first (Wi-Fi and Ethernet), from the stick")
    for d in net or []:
        inf = match_inf(d.get("hw"), idx)
        if not inf: say(f"  No driver for {d.get('name') or 'this network adapter'} is unpacked on the stick."); continue
        say(f"  Driver found on the stick: {os.path.relpath(inf, STICK)}")
        if fix: rc, _ = run(["pnputil", "/add-driver", inf, "/install"], 300); say("  Installed." if rc in (0, 3010) else "  Windows refused that driver (details in Reports/drivers.log).")
    if not net: say("  The network adapters already work.")
    say("[3/5] Online: Windows Update's own driver search")
    on = online()
    if not on: say("  Not online yet; skipping. (Use the Internet doctor once the network driver is in.)")
    elif fix: say("  Asking Windows Update. This can take up to 30 minutes; leave it running ..."); win_update_drivers(probs)
    else: say("  Online. Fix asks Windows Update for drivers for these devices.")
    say("[4/5] Offline driver packs on the stick")
    left = (win_problems() or []) if fix else probs
    for d in left:
        inf = match_inf(d.get("hw"), idx)
        if inf:
            say(f"  {d.get('name') or 'device'}: match in {os.path.relpath(inf, STICK)}")
            if fix: run(["pnputil", "/add-driver", inf, "/install"], 300)
    if left and sdio_exe():
        say("  Snappy Driver Installer (on the stick) can search its driver packs for the rest.")
        # not run by itself: its automatic mode also swaps drivers that already work for "newer" and "better" ones
        say(f"  Open {sdio_exe()} yourself and tick only the devices listed as missing above.")
    elif left and not idx: say("  No driver packs are on the stick yet. See Tools/Drivers/SDIO to download network + chipset packs.")
    say("[5/5] Check again")
    more = lambda n: f" and {n - 1} more device{'s' if n > 2 else ''}" if n > 1 else ""
    if not fix:
        say("  Only looked: nothing was changed.")
        first = plain(probs[0].get("cls"), probs[0].get("name"), (probs[0].get("hw") or [""])[0])
        result(f"{first}{more(len(probs))} has no working driver" if len(probs) == 1 else f"{first}{more(len(probs))} have no working driver", "press Fix to install what is missing (it makes a restore point first)" if on or any(match_inf(d.get("hw"), idx) for d in probs) else
               "get online first: plug in a network cable, or connect your phone by USB and switch on its USB tethering. Then press Fix"); return 1
    after = win_problems()
    if after is None: result("Windows didn't answer at the end, so it isn't known if that worked", "restart the PC, then press Check"); return 1
    for d in after[:20]: say(f"  Still missing: {plain(d.get('cls'), d.get('name'), (d.get('hw') or [''])[0])}")
    if not after: result("every device now has a driver", "restart the PC to finish"); return 0
    result(f"{len(after)} device{' is' if len(after) == 1 else 's are'} still without a driver", "restart the PC and press Fix once more; if it stays, get the driver from the PC maker's support page for this model"); return 1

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

NOLOG = False

def distro():
    try: t = open("/etc/os-release").read().lower()
    except OSError: return ""
    return "ubuntu" if "ubuntu" in t else "debian" if "debian" in t else ""

def lin_missing_firmware():
    _, o = run(["dmesg"], 20)
    if not o:
        _, o = run(["journalctl", "-k", "-b", "--no-pager"], 30)
    global NOLOG; NOLOG = not o.strip()
    out = {}
    for m in re.finditer(r"(?:firmware: failed to load|Direct firmware load for) (\S+?)(?: \(|:| failed)", o):
        f = m.group(1)
        # Wi-Fi drivers ask for the newest file first and settle for an older one: only a card that loaded nothing is missing firmware
        if "iwl-debug" in f or re.search(r"iwlwifi", f) and re.search(r"iwlwifi .*loaded firmware version", o): continue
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
    if not o.strip(): return None
    res = []
    for blk in re.split(r"\n(?=\S)", o.strip()):
        if not blk or "Kernel driver in use" in blk: continue
        head = blk.splitlines()[0]
        m = re.search(r"\[([0-9a-f]{4}):([0-9a-f]{4})\]", head)
        cls = re.search(r"\[([0-9a-f]{4})\]:", head)
        if not m or (cls and cls.group(1).startswith(("06", "0b", "08"))): continue   # bridges/host/system parts need none
        # the kernel's own matching: the whole name, class included. (Vendor and device alone would fit every catch-all driver.)
        c = cls.group(1) if cls else "0000"
        key = f"v0000{m.group(1)}d0000{m.group(2)}sv00000000sd00000000bc{c[:2]}sc{c[2:]}i00".lower()
        mod = next((mo for pat, mo in aliases if fnmatch.fnmatchcase(key, pat)), None)
        res.append((re.sub(r"^\S+\s+", "", head), mod, cls.group(1) if cls else ""))
    return res

def linux(fix):
    d = distro(); done = []
    say("[1/5] Find devices without a working driver")
    fw = lin_missing_firmware(); nd = lin_no_driver(); blind = [w for w, x in (("the system log (needs administrator rights)", NOLOG), ("the list of parts (the 'lspci' program is missing)", nd is None)) if x]
    nd = nd or []
    if blind: say(f"  Couldn't read {' or '.join(blind)}, so this check is NOT complete.")
    for pkg, (what, files) in fw.items(): say(f"  - your {what}: missing firmware {', '.join(sorted(files)[:3])}")
    for name, mod, c in nd: say(f"  - {name}: no driver attached" + (f" (this system has one: {mod})" if mod else ""))
    if not fw and not nd:
        if blind: result("nothing missing in what could be read, but this check is not complete", "press it again from the Unbrick app as administrator" if NOLOG else "install the package called pciutils, then press Check again")
        else: result("every device has its driver", "nothing to do")
        return 1 if blind else 0
    say("[2/5] Network first")
    for name, mod, c in sorted(nd, key=lambda x: not x[2].startswith("02")):
        if mod:
            say(f"  Load driver '{mod}' for {name}")
            if fix and run(["modprobe", "-b", mod])[0] == 0: done.append(["modprobe", mod]); say("  Asked the system to load it (a driver someone has blocked stays blocked).")
    say("[3/5] Online: install firmware packages from the distribution")
    pkgs = [p for p in fw if p != "?"]
    if d != "debian": pkgs = ["linux-firmware"] if pkgs else []
    if any(not m for _, m, _ in nd) and d == "ubuntu": pkgs.append(f"linux-modules-extra-{os.uname().release}")
    if not pkgs: say("  No firmware packages needed.")
    else:
        say(f"  Needed: {' '.join(pkgs)}" + ("  (Debian: needs 'non-free-firmware' in /etc/apt/sources.list)" if d == "debian" else ""))
        if not d: say("  This isn't Ubuntu or Debian, so Unbrick can't install it. Install the package 'linux-firmware' with your system's own software app.")
        elif fix and online():
            os.environ["DEBIAN_FRONTEND"] = "noninteractive"       # never stop at a question nobody sees
            run(["apt-get", "update"], 600)
            new = [p for p in pkgs if run(["dpkg", "-s", p])[0] != 0]
            if run(["apt-get", "install", "-y", *pkgs], 1800)[0] == 0: done.append(["apt", *new]); say("  Installed.")
            else: say("  The package install failed (details in Reports/drivers.log).")
        elif fix: say("  Not online. Plug in a cable or phone (USB tethering), then run Fix again.")
    say("[4/5] Offline driver packs on the stick")
    debs = glob.glob(os.path.join(DRV, "Linux", "*.deb"))
    if debs and pkgs and fix and not online():
        new = [n for n in (os.path.basename(x).split("_")[0] for x in debs) if run(["dpkg", "-s", n])[0] != 0]   # Undo must not remove what was there before
        if run(["dpkg", "-i", *debs], 600)[0] == 0: done.append(["debs", *new]); say("  Installed firmware from the stick.")
    else: say("  " + (f"{len(debs)} firmware packages on the stick." if debs else "None on the stick (put .deb firmware files in Tools/Drivers/Linux)."))
    if done:
        try:      # an earlier run that was not undone still counts
            with open(undo_file()) as f: old = json.load(f)
            if old.get("os") == "Linux": done = old.get("done", []) + done
        except (OSError, ValueError): pass
        if not note_undo({"os": "Linux", "done": done}): say("  The undo notes couldn't be saved (is the stick full or write-protected?).")
    say("[5/5] Check again")
    n = len(fw) + len(nd)
    if not fix: say("  Only looked: nothing was changed."); result(f"{n} device{' has' if n == 1 else 's have'} no driver or firmware", "press Fix to install what is missing" if d or not pkgs else "install the package 'linux-firmware', then restart"); return 1
    if done: result("the missing parts were installed", "restart this computer, then press Check"); return 0
    result("nothing could be installed", "connect to the internet by cable or phone and press Fix again" if pkgs and d and not online() else "note the device names above and look for them on your computer maker's support page"); return 1

def undo():
    own = undo_file() if os.path.isfile(undo_file()) else UNDO   # UNDO: saved by older versions
    try:
        with open(own) as f: u = json.load(f)
    except (OSError, ValueError): say("Nothing to undo."); return 0
    if u.get("os") and u["os"] != {"Darwin": "Mac"}.get(OS, OS): say("That change was made on another computer, so nothing was touched. Run Undo there."); return 1
    if u.get("os") == "Windows":
        if u.get("point") is False: say("Windows made no restore point that time. Put a driver back by hand: Device Manager > the device > Properties > Driver > Roll Back or Uninstall."); return 1
        say("Open System Restore (rstrui.exe) and pick the 'Unbrick drivers' restore point."); run(["rstrui.exe"]); return 0
    bad = 0
    for step in reversed(u.get("done", [])):
        if step[0] == "modprobe": run(["modprobe", "-r", step[1]])
        elif len(step) > 1 and run(["apt-get", "remove", "-y", *step[1:]], 900)[0] != 0: bad += 1; say(f"  Couldn't remove: {' '.join(step[1:])}")
    if bad: say("Undo is not finished. Run it again as administrator."); return 1
    os.remove(own); say("Undone: the drivers and packages this tool added were removed."); return 0

def main():
    if sys.argv[1:2] == ["undo"]: return undo()
    say("Missing drivers: finding devices with no driver, network first.")
    if OS == "Darwin":
        result("macOS brings every driver itself, so there is nothing to install", "if something doesn't work, update macOS in System Settings > General > Software Update"); return 0
    return windows(MODE == "auto") if OS == "Windows" else linux(MODE == "auto")

if __name__ == "__main__":
    try: sys.exit(main())
    except Exception as e:
        log(f"crash: {e!r}"); say("The driver tool hit something unexpected and stopped (details in Reports/drivers.log)."); sys.exit(2)
