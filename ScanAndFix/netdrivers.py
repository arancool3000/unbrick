#!/usr/bin/env python3
"""Unbrick network driver rescue: a freshly reinstalled Windows PC with no Wi-Fi or Ethernet driver can't get online
to fetch drivers. This finds the network chip, matches it against the driver pack on the stick (Tools/netdrivers,
made by netdrivers-fetch.py) and installs the right one. With no match it explains phone USB tethering, which works
with Windows' built-in driver.
MODE=scan (Check) only reports; MODE=auto (Fix) installs with pnputil. Windows only.
Testing: NETDRIVERS_FAKE=<devices.json> uses a fake device list and never installs anything.
(drivers.py covers every missing driver; this is the focused "get online first" rescue with its own indexed pack.)"""
import os, re, json, glob, subprocess, time
import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # Windows' small Python does not look beside the script
from doctorkit import OS, STICK, say, ok, how, problem, fixed, run, ps, wants_fix, header

PACK = os.environ.get("NETDRIVERS_PACK") or os.path.join(STICK, "Tools", "netdrivers")
FAKE = os.environ.get("NETDRIVERS_FAKE")
VENDORS = {"8086": "Intel", "10EC": "Realtek", "0BDA": "Realtek", "14E4": "Broadcom", "168C": "Qualcomm Atheros", "17CB": "Qualcomm",
           "1969": "Killer (Qualcomm)", "14C3": "MediaTek", "0E8D": "MediaTek", "11AB": "Marvell", "1D6A": "Aquantia", "8087": "Intel"}
NETWORD = r"network|ethernet|wireless|wi-?fi|802\.11|wlan|gbe|lan\b"

def base_id(h):
    m = re.match(r"(PCI\\VEN_[0-9A-F]{4}&DEV_[0-9A-F]{4}|USB\\VID_[0-9A-F]{4}&PID_[0-9A-F]{4})", (h or "").upper())
    return m.group(1) if m else None

def devices():
    """Network adapters plus driverless devices: [{id, name, cls, code, hw: [...]}]. None if Windows couldn't be asked."""
    if FAKE: return json.load(open(FAKE))
    o = ps("Get-PnpDevice -PresentOnly | Where-Object { $_.Class -eq 'Net' -or $_.ConfigManagerErrorCode -ne 0 -or -not $_.Class } | "
           "Where-Object { $_.InstanceId -match '^(PCI|USB)\\\\' } | ForEach-Object { "
           "$h = (Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName DEVPKEY_Device_HardwareIds -ErrorAction SilentlyContinue).Data; "
           "[pscustomobject]@{id=$_.InstanceId; name=$_.FriendlyName; cls=$_.Class; code=[int]$_.ConfigManagerErrorCode; hw=@($h)} } "
           "| ConvertTo-Json -Depth 3 -Compress; if (Get-Command Get-PnpDevice -ErrorAction SilentlyContinue) { 'DONE' }", 120)
    if "DONE" not in (o or ""): return None
    o = o.replace("DONE", "").strip()
    try: d = json.loads(o or "[]")
    except ValueError: return None
    d = d if isinstance(d, list) else [d]
    for x in d: x["hw"] = [h for h in x.get("hw") or [] if h]   # Windows lists nothing for some devices
    return d

def load_index():
    try: return json.load(open(os.path.join(PACK, "index.json"))).get("ids", {})
    except Exception: return {}

def unpack_cabs():
    """Packages the fetcher couldn't unpack on its computer: unpack them here with Windows' own expand.exe."""
    for cab in glob.glob(os.path.join(PACK, "**", "*.cab"), recursive=True):
        d = os.path.dirname(cab)
        if not glob.glob(os.path.join(d, "*.inf")) and OS == "Windows":
            say(f"  Unpacking {os.path.basename(d)[:60]} on the stick (once; it can take a few minutes)...")
            run(["expand", "-F:*", cab, d], 300)
    if FAKE: return
    # re-index anything unpacked or copied in by hand
    try:
        import importlib.util
        s = importlib.util.spec_from_file_location("ndf", os.path.join(os.path.dirname(os.path.abspath(__file__)), "netdrivers-fetch.py"))
        m = importlib.util.module_from_spec(s); s.loader.exec_module(m)
        try: known = json.load(open(os.path.join(PACK, "index.json"))).get("infs")
        except (OSError, ValueError, AttributeError): known = None
        if os.path.isdir(PACK) and known != m.infs_in(PACK): say("  Reading the driver pack on the stick (only after it changes)..."); m.build_index(PACK)
    except Exception: pass

def match(dev, idx):
    """Best driver for a device: exact full hardware ID first (most specific, Windows' order), then chip ID."""
    hws = [h.upper() for h in dev.get("hw") or []]
    for h in hws:
        for e in idx.get(base_id(h) or "", []):
            if h in e.get("full", []): return e
    for h in hws:
        lst = idx.get(base_id(h) or "")
        if lst: return sorted(lst, key=lambda e: [int(x) for x in re.findall(r"\d+", e.get("ver") or "0")[:4]], reverse=True)[0]
    return None

def describe(dev, e=None):
    hw = (dev.get("hw") or [dev.get("id") or ""])[0]
    m = re.search(r"(?:VEN|VID)_([0-9A-F]{4})", hw, re.I); ven = VENDORS.get(m.group(1).upper(), "") if m else ""
    name = (e or {}).get("name") or dev.get("name") or ""
    kind = "Wi-Fi chip" if re.search(r"wireless|wi-?fi|802\.11|wlan|ax\d{3}|ac \d|be\d{3}|killer.*1\d{3}", name, re.I) else \
           "wired network (Ethernet) chip" if re.search(r"ethernet|gbe|gigabit|lan|family controller|2\.5g", name, re.I) else "network chip"
    name = re.sub(r"\(R\)|\(TM\)", "", name).strip()
    return kind, (f"{ven} " if ven and not name.lower().startswith(ven.lower().split()[0]) else "") + (name or base_id(hw) or "unknown")

def is_net(d, idx):
    return d.get("cls") == "Net" or bool(re.search(NETWORD, d.get("name") or "", re.I)) or any(base_id(h) in idx for h in d.get("hw") or [])

def online():
    import socket
    if FAKE: return False
    for h in ("1.1.1.1", "8.8.8.8"):
        try: socket.create_connection((h, 443), 3).close(); return True
        except OSError: pass
    return False

def tethering():
    say("  Plan B, works on almost any PC: share your phone's internet over its USB cable.")
    say("     Android: plug in, then Settings > Network & internet > Hotspot & tethering > USB tethering.")
    say("     iPhone: Settings > Personal Hotspot > Allow Others to Join, then plug in and tap Trust.")
    say("     (Android uses Windows' built-in RNDIS driver, no download. iPhone needs Apple's driver, which Windows")
    say("      installs with iTunes; if it doesn't appear, use an Android phone or a USB Ethernet adapter instead.)")
    say("  Once online, run 'Missing drivers' (it asks Windows Update for the rest).")

PLANB = "Next: share your phone's internet over its USB cable (steps above)."
def end(s, rc=0): say(""); say("Result: " + s); return rc

def main():
    header("network driver rescue")
    if OS != "Windows" and not FAKE:
        say("  This rescue is for Windows PCs. Macs bring their own network drivers; on Linux use 'Missing drivers'."); return 0
    how("Windows names every chip by a hardware ID (maker + model number). The driver pack on the stick lists which "
        "IDs each driver fits, so we install only an exact match, with no internet.")
    unpack_cabs(); idx = load_index()
    if not idx: say(f"  The driver pack isn't on this stick yet ({PACK}). Prepare it on any computer with: python3 netdrivers-fetch.py")
    found = devices()
    if found is None:
        say("  Couldn't ask Windows which network chips this PC has (it needs Windows 10 or 11), so nothing was checked."); tethering(); return end("nothing could be checked. " + PLANB, 1)
    devs = [d for d in found if is_net(d, idx)]
    if not devs and online(): return end("this PC is online, so its network driver works. Nothing to do here.")
    if not devs:
        problem("Windows can't see any network chip at all", "If the PC has Wi-Fi, check it isn't switched off in the BIOS or with a key (F-key with an aerial). Otherwise use phone USB tethering below.")
        tethering(); return end("Windows can't see any network chip. " + PLANB, 1)
    off = [d for d in devs if d.get("code") == 22]; broken = [d for d in devs if d.get("code") and d not in off]
    for d in off: say(f"  Your {' ('.join(describe(d))}) is switched off in Device Manager. If you want it, right-click it there and choose Enable device.")
    for d in devs:
        if d.get("code"): continue
        kind, nm = describe(d); ok(f"Your {kind} is {nm}, and it has a working driver.")
    if not broken:
        return end("the network drivers are fine." + ("" if online() else " If websites still don't load, run 'Internet doctor' next."))
    nothing = []; left = 0; done = 0
    for d in broken:
        e = match(d, idx); kind, nm = describe(d, e)
        why = "has no driver" if d.get("code") == 28 else f"has a driver problem (code {d.get('code')})"
        if not e:
            problem(f"Your {kind} ({nm}) {why}, and no driver for it is on the stick", "see below.")
            nothing.append(d); continue
        inf = os.path.join(PACK, e["inf"].replace("/", os.sep))
        problem(f"Your {kind} is {nm}; it {why}", f"{'installing' if wants_fix() else 'press Fix to install'} {e['name']} (version {e.get('ver') or '?'}) from the stick.")
        if not wants_fix(): continue
        if FAKE: say(f"  (test) would run: pnputil /add-driver \"{inf}\" /install"); continue
        try: r = subprocess.run(["pnputil", "/add-driver", inf, "/install"], capture_output=True, text=True, timeout=300, errors="replace"); rc, out = r.returncode, r.stdout
        except Exception as x: rc, out = -1, str(x)
        if rc in (0, 3010):
            for _ in range(4):   # Windows needs a few seconds to start it
                time.sleep(2); now = next((x for x in devices() or [] if x.get("id") == d.get("id")), {})
                if now and not now.get("code"): break
            if now and not now.get("code"):
                done += 1; fixed(f"Installed driver {e['name']} {e.get('ver','')}. Your {kind} now works." + (" You're online." if online() else " Connect to your network now."))
            else: left += 1; say(f"  Installed {e['name']}, but Windows hasn't started it yet. Restart the PC and check again.")
        elif rc == 259:   # nothing on this PC took it
            say(f"  This driver doesn't fit your exact chip, or Windows already has a newer one, so nothing changed."); nothing.append(d)
        else:
            say(f"  Windows refused this driver: {(out or '').strip()[-300:]}"); nothing.append(d)
    if not wants_fix() and len(nothing) < len(broken): return end("the right driver is on this stick. Press Fix to install it.", 1)
    if nothing:
        if online(): return end("this PC is online another way, so run 'Missing drivers' next: it asks Windows Update for the rest.", 1)
        tethering()
        say("  Or on another computer, download the driver from the PC maker's support page (search the model and 'drivers'), copy the folder to the stick's Tools\\netdrivers, and press Fix again.")
        return end("no driver on this stick works for " + ", ".join(describe(d)[1] for d in nothing)[:120] + ". " + PLANB, 1)
    if left: return end("the driver is installed, but not running yet. Restart the PC, then check again.", 1)
    return end("the network driver is installed and working. Join your Wi-Fi or plug in the cable now." if done else "(test) nothing was installed.")

if __name__ == "__main__":
    raise SystemExit(main())
