#!/usr/bin/env python3
"""Unbrick "Louder speakers": gets every bit of volume the laptop's own speakers can safely give. Mac, Linux, Windows.

  python3 louder.py         MODE=scan looks; MODE=auto makes it louder
  python3 louder.py undo    puts the old volume and settings back

  Linux    turns the volume to 125%, by boosting the sound before it reaches the speakers
  Mac      full volume, then Unbrick Boost: our own small menu bar app, on the stick. No driver, no download, and a
           limiter that stops crackling. It needs macOS 14.2; on older Macs, Fix downloads eqMac and opens it
  Windows  the same with Equalizer APO: the first Fix downloads and opens it, the next Fix sets 125%.
           Only the laptop's own speakers are named in its settings, so headphones that Windows lists separately stay as
           they are. It also stops Windows turning sound down during calls
You install the drivers yourself: they ask for your password and Unbrick never does. Boosting is for the laptop's own
speakers: too loud in headphones damages hearing. 125% is a careful amount, not a guarantee: if it crackles, press Undo.
"""
import glob, os, re, shutil, sys, time
import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # Windows' small Python does not look beside the script
from doctorkit import *
from slowpc import this_pc

BOOST = 125   # +5.8 dB, on the same scale on every system
GAIN = 5.8
EARS = re.compile(r"head(phone|set)|earphone|airpod|\bbuds|bluetooth|bluez|hands-?free|kopfh|écouteur|casque|auricular|cuffie|hoofdtelefoon|fones|słuchawk|hörlurar|наушник", re.I)
OWN = re.compile(r"^alsa_output\.(?!usb)(?!.*(hdmi|displayport|iec958))", re.I)   # built in: not USB (often a headset), a screen or an effects app
TIPS = ["Lift the laptop's back edge, or put it on a hard table: speakers underneath are muffled by a bed or lap.",
        "Brush the speaker grilles with a dry soft toothbrush, laptop off. No liquid, no pins.",
        "Turn the app's own volume up too: YouTube, Spotify and calls each have one."]
WARN = ["Playing very loud for hours wears small speakers out, so keep the boost for quiet films and calls.",
        "If it crackles or buzzes, turn it down or press Undo. Never boost headphones: too loud damages your hearing."]
SOCKET = "Before you plug in headphones, press Undo: many laptops treat the socket as the same speakers, so they'd be boosted too."
END = []
def end(s, rc=0): END[:] = [s]; return rc   # the one line everything finishes with
class NoNotes(Exception): pass

# ---------------- Linux ----------------
def pactl(*a): return run(["env", "LC_ALL=C", "pactl", *a])   # doctorkit asks as the person at the screen: the admin account can't reach their sound
def sink(name=None):
    """(name, description, active port, volume %, muted) of the output in use (or the named one), or None."""
    name = name or pactl("get-default-sink").strip() or (re.search(r"^Default Sink: (\S+)", pactl("info"), re.M) or [0, ""])[1]   # pactl before 14 can't say it directly
    for b in re.split(r"(?m)^(?=Sink #)", pactl("list", "sinks")):
        if re.search(r"^\s*Name: " + re.escape(name) + r"\s*$", b, re.M) and name:
            g = lambda p: (re.search(p, b, re.M) or [0, ""])[1].strip()
            vols = [int(v) for v in re.findall(r"(\d+)%", g(r"^\s*Volume: (.+)"))]
            return name, g(r"^\s*Description: (.+)"), g(r"^\s*Active Port: (.+)"), vols, g(r"^\s*Mute: (.+)") == "yes"
def portable():
    """A laptop, tablet or all-in-one: a computer that has speakers of its own."""
    try:
        with open("/sys/class/dmi/id/chassis_type") as f: return int(f.read()) in (8, 9, 10, 11, 13, 14, 30, 31, 32) or bool(glob.glob("/sys/class/power_supply/BAT*"))
    except (OSError, ValueError): return bool(glob.glob("/sys/class/power_supply/BAT*"))
def linux():
    if not shutil.which("pactl"): return end("couldn't reach the sound system, so nothing was changed. Install the package pulseaudio-utils, then try again.", 2)
    s = sink()
    if not s: return end("couldn't reach the sound system, so nothing was changed. Sign in to the desktop, play something, then try again.", 2)
    name, desc, port, vols, muted = s; v = max(vols or [0]); all3 = " ".join((name, desc, port))
    say(f"  Sound goes to: {desc or name}; volume {v}%{', muted' if muted else ''}")
    if EARS.search(all3): return end("sound goes to headphones or Bluetooth, so nothing is boosted: too loud damages hearing. Unplug them to boost the speakers.")
    if not OWN.search(name) or re.search(r"hdmi|displayport|spdif|line-?out", all3, re.I): return end("sound doesn't go to this computer's own speakers, so nothing is boosted.")
    if "speaker" not in all3.lower() and not portable(): return end("this could be a headphone socket, so nothing is boosted. Only a laptop's own speakers are.")   # a Raspberry Pi's only socket, for one
    if vols and min(vols) >= BOOST and not muted: ok(f"already boosted to {min(vols)}%"); return end(f"the speakers are already boosted to {min(vols)}%. If they crackle, press Undo.")
    problem(f"the speakers can go louder than {v}%" if not muted else "the speakers are muted", f"Fix boosts them to {BOOST}%. Loud passages may crackle a little; Undo puts it back.")
    if wants_fix():
        old = load_undo(undo_name())
        if not (isinstance(old, dict) and old.get("sink") == name): keep({"sink": name, "vols": vols, "muted": muted})
        run(["pactl", "set-sink-mute", name, "0"]); run(["pactl", "set-sink-volume", name, f"{BOOST}%"])
        now = sink()
        if not now or min(now[3] or [0]) < BOOST - 1: return end("the sound system refused the boost. Turn the volume up with the keys instead.", 2)
        fixed(f"speakers boosted to {BOOST}%")
        say("  The volume keys may pull it back to 100%. On GNOME, Settings > Sound > Over-Amplification keeps it available.")
        if "speaker" not in port.lower(): say("  " + SOCKET)
        return end(f"the speakers went from {v}% to {BOOST}%. If they crackle, turn them down or press Undo.")
    return end(f"the speakers can go from {v}% to {BOOST}%. Press Fix to boost them.")
def linux_undo(o):
    if not sink(o["sink"]): raise RuntimeError("Those speakers can't be reached right now, so nothing was changed. Sign in to the desktop and press Undo again.")
    run(["pactl", "set-sink-volume", o["sink"], *[f"{v}%" for v in o["vols"]]]); run(["pactl", "set-sink-mute", o["sink"], "1" if o["muted"] else "0"])
    now = sink(o["sink"])
    if not now or [abs(a - b) > 1 for a, b in zip(now[3], o["vols"])].count(True): raise RuntimeError("The sound system didn't take the old volume back. Turn it down with the volume keys, then press Undo again.")
    return f"volume back to {max(o['vols'] or [0])}%"

# ---------------- Mac ----------------
FRAMEWORK = "/System/Library/Frameworks/{0}.framework/{0}"
def core_audio():
    """[name, is it the Mac's own speakers] of the sound output, or None. Asks macOS for its codes, which are the same in every
    language: its words aren't ("Lautsprecher"), and older Macs call speakers and headphones alike "Built-in Output"."""
    try:
        import ctypes as C
        ca, cf = C.CDLL(FRAMEWORK.format("CoreAudio")), C.CDLL(FRAMEWORK.format("CoreFoundation"))
        ca.AudioObjectGetPropertyData.argtypes = [C.c_uint32, C.c_void_p, C.c_uint32, C.c_void_p, C.c_void_p, C.c_void_p]; ca.AudioObjectGetPropertyData.restype = C.c_int32
        cf.CFStringGetCString.argtypes = [C.c_void_p, C.c_char_p, C.c_long, C.c_uint32]; cf.CFStringGetCString.restype = C.c_ubyte; cf.CFRelease.argtypes = [C.c_void_p]; cf.CFRelease.restype = None
        code = lambda s: int.from_bytes(s.encode(), "big")
        def get(dev, what, scope="glob", kind=C.c_uint32):
            v = kind(0); n = C.c_uint32(C.sizeof(v)); where = (C.c_uint32 * 3)(code(what), code(scope), 0)
            return v.value if ca.AudioObjectGetPropertyData(dev, where, 0, None, C.byref(n), C.byref(v)) == 0 else None
        def text(dev, what):
            r = get(dev, what, kind=C.c_void_p); b = C.create_string_buffer(512)
            if not r: return ""
            good = cf.CFStringGetCString(r, b, 512, 0x08000100); cf.CFRelease(r); return b.value.decode("utf-8", "replace") if good else ""
        dev = get(1, "dOut")
        if not dev: return None
        name, source = text(dev, "lnam"), get(dev, "ssrc", "outp")   # source: which part of a shared device plays now, speakers or the headphone socket
        return [name, get(dev, "tran") == code("bltn") and (source == code("ispk") if source else text(dev, "uid ") == "BuiltInSpeakerDevice" or "speaker" in name.lower())]
    except Exception: return None
def ask_core_audio():   # in a program of its own, so whatever goes wrong in there can't stop this one
    try: return json.loads(run([sys.executable, os.path.abspath(__file__), "output"], 15))
    except ValueError: return None
def mac_output():
    """The same from the words of system_profiler, for a Mac that won't answer the question above."""
    b = next((b for b in re.split(r"(?m)^(?= {8}\S)", run(["system_profiler", "SPAudioDataType"], 40)) if "Default Output Device: Yes" in b), ""); out = b.partition(":\n")[0].strip()
    via, src = ((re.search(p, b) or [0, ""])[1].strip() for p in (r"Transport: (.+)", r"Output Source: (.+)"))
    return (out, bool(re.search(r"speaker", src if out == "Built-in Output" else out, re.I)) and not EARS.search(out + " " + src) and via.lower() in ("", "built-in")) if out else None
def mac_volume():
    v = run(["osascript", "-e", "get volume settings"]); m = re.search(r"output volume:(\d+)", v)
    return int(m[1]) if m else None, "output muted:true" in v
def mac():
    dev = ask_core_audio() or mac_output()
    if not dev: return end("couldn't tell where the sound goes, so nothing was changed.", 2)
    out, own = dev; vol, muted = mac_volume()
    say(f"  Sound goes to: {out or 'unknown'}; volume {'unknown' if vol is None else vol} / 100{', muted' if muted else ''}")
    if re.search("eqmac", out, re.I): ok("eqMac is in charge of the sound"); return end("eqMac is in charge of the sound: set its boost to about 125%, and turn it off before using headphones.")
    if not own or EARS.search(out): return end("sound doesn't go to the Mac's own speakers, so nothing is boosted. Unplug headphones, or pick the speakers in System Settings > Sound > Output.")
    if vol is None: return end("macOS didn't say how loud it is, so nothing was changed. Try again.", 2)
    if vol < 100 or muted:
        problem("the speakers are muted" if muted else f"the speakers are at {vol}%, not at full volume", "Fix turns them right up.")
        if wants_fix():
            note({"volume": vol, "muted": muted}); run(["osascript", "-e", "set volume output volume 100 without output muted"])
            if mac_volume() not in ((99, False), (100, False)): return end("macOS didn't change the volume. Use the volume keys instead.", 2)
            fixed("speakers at full volume")
    else: ok("the speakers are at full volume")
    if can_boost(): return boost()
    if os.path.isdir("/Applications/eqMac.app"): return end("eqMac is on this Mac: open it and set its boost to about 125%. Turn it off before using headphones.")
    say("  Past 100% takes a sound driver on this macOS. eqMac's boost is free (its other features cost money); it can send crash reports to its maker.")
    if wants_fix(): return driver("eqmac")
    return end("the speakers can go louder. Press Fix: it turns them right up, then downloads eqMac, and you choose whether to install it.")
BOOST_ZIP, BOOST_APP = os.path.join(STICK, "Tools", "Mac", "Unbrick-Boost.zip"), os.path.join(HOME, "Applications", "Unbrick Boost.app")
def can_boost():
    v = [int(x) for x in re.findall(r"\d+", run(["sw_vers", "-productVersion"]))[:2]]
    return v >= [14, 2] and (os.path.isfile(BOOST_ZIP) or os.path.isdir(BOOST_APP))
def boosting(): return bool(run(["pgrep", "-x", "UnbrickBoost"]).strip())
def remove(p): run(as_user(["rm", "-rf", p])) if person() else shutil.rmtree(p, ignore_errors=True)   # in the person's own folder nothing is done as admin
def boost():
    if boosting(): ok("Unbrick Boost is running"); return end("Unbrick Boost is already running. Its speaker icon in the menu bar sets how loud.")
    problem("the speakers can go louder than 100%", f"Fix opens Unbrick Boost, which goes to {BOOST}% without crackling.")
    if not wants_fix(): return end(f"the speakers can go to {BOOST}%. Press Fix to boost them.")
    note({"boost": True, "folder": not os.path.isdir(os.path.dirname(BOOST_APP))})
    if os.path.isfile(BOOST_ZIP):
        run(as_user(["mkdir", "-p", os.path.dirname(BOOST_APP)])); remove(BOOST_APP)
        run(as_user(["ditto", "-x", "-k", BOOST_ZIP, os.path.dirname(BOOST_APP)]))
    blocked = "look in System Settings > Privacy & Security for 'Open Anyway', then press Fix again."
    if not os.path.isdir(BOOST_APP) or subprocess.run(as_user(["open", BOOST_APP]), capture_output=True).returncode: return end("macOS didn't open Unbrick Boost: " + blocked, 2)
    say("  macOS asks once whether it may hear this Mac's sound: choose Allow. It never records, saves or sends it.")
    say("  It pauses by itself for headphones, Bluetooth and TVs. After a restart, press Fix again to open it.")
    for _ in range(5):
        if boosting(): fixed("opened Unbrick Boost"); return end("Unbrick Boost is open: choose Allow if macOS asks. Its speaker icon in the menu bar sets how loud, and Undo removes it.")
        time.sleep(0.5)
    return end("Unbrick Boost is opening: look for its speaker icon in the menu bar. If none appears, " + blocked)
def mac_undo(o):
    done = []
    if o.get("boost"):
        run(["pkill", "-x", "UnbrickBoost"]); remove(BOOST_APP); done.append("Unbrick Boost is closed" + (", but couldn't be removed: drag it from Applications in your home folder to the Bin" if os.path.exists(BOOST_APP) else " and removed"))
        if o.get("folder"): run(as_user(["rmdir", os.path.dirname(BOOST_APP)]))      # made for it, and only goes if it is empty
    if "volume" in o: run(["osascript", "-e", f"set volume output volume {int(o['volume'])} {'with' if o['muted'] else 'without'} output muted"]); done.append(f"volume back to {o['volume']}")
    if not done: raise KeyError("mac")
    return "; ".join(done) + (" (eqMac's boost is separate: turn it off in eqMac)" if os.path.isdir("/Applications/eqMac.app") else "")

# ---------------- Windows ----------------
DUCK = r"HKCU:\Software\Microsoft\Multimedia\Audio"
def windows():
    cur = ps(f"(Get-ItemProperty '{DUCK}' -ErrorAction SilentlyContinue).UserDuckingPreference").strip()
    if cur == "3": ok("Windows doesn't turn sound down during calls")
    else:
        problem("Windows turns other sound down whenever it thinks you're on a call", "Fix stops that.")
        if wants_fix():
            note({"duck": cur}); ps(f"New-Item '{DUCK}' -ErrorAction SilentlyContinue | Out-Null; Set-ItemProperty '{DUCK}' UserDuckingPreference 3 -Type DWord")
            if ps(f"(Get-ItemProperty '{DUCK}').UserDuckingPreference").strip() == "3": fixed("Windows leaves the volume alone during calls")
            else: say("  Windows refused that change.")
    return apo()

# Laptop speakers can't play deep bass, and boosting it only makes them flap: so it's cut before the boost.
LOUD = f"""# Written by Unbrick "Louder speakers". Undo puts your old settings back.
Preamp: {GAIN} dB
Filter: ON HPQ Fc 100 Hz Q 0.707
"""
# One line per sound output: state (1 = in use, 8 = nothing plugged in) | kind (1 speakers, 3 headphones, 5 headset) | how it's connected | is
# Equalizer APO switched on for it | its id. Windows' own numbers, the same in every language.
OUTPUTS = r"""Get-ChildItem 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render' -ErrorAction SilentlyContinue | ForEach-Object {
  $p = Get-ItemProperty -LiteralPath ($_.PSPath + '\Properties') -ErrorAction SilentlyContinue
  $f = Get-ItemProperty -LiteralPath ($_.PSPath + '\FxProperties') -ErrorAction SilentlyContinue
  $v = if ($f) { ($f.PSObject.Properties | Where-Object { $_.Name -like '{*' } | ForEach-Object { $_.Value }) -join ' ' } else { '' }
  $on = 0; foreach ($g in [regex]::Matches($v, '\{[0-9A-Fa-f-]{36}\}')) { $k = Get-ItemProperty -LiteralPath ('HKLM:\SOFTWARE\Classes\CLSID\' + $g.Value + '\InprocServer32') -ErrorAction SilentlyContinue; if ($k -and $k.'(default)' -like '*EqualizerAPO*') { $on = 1 } }
  '{0}|{1}|{2}|{3}|{4}' -f $_.GetValue('DeviceState'), $p.'{1da5d803-d492-4edd-8c23-e0c0ffee7f0e},0', $p.'{a45c254e-df1c-4efd-8020-67d146a850e0},24', $on, $_.PSChildName }"""
def outputs():
    """[(state, kind, connected by, Equalizer APO is on, id)], or [] if Windows won't say."""
    return [(int(m[1]) & 15, int(m[2]), m[3].upper(), m[4] == "1", m[5]) for m in re.finditer(r"(?m)^(-?\d+)\|(\d+)\|([^|\n]*)\|([01])\|(\{[0-9A-Fa-f-]{36}\})\s*$", ps(OUTPUTS))]
def apo_config():
    d = ps("(Get-ItemProperty 'HKLM:\\SOFTWARE\\EqualizerAPO' -ErrorAction SilentlyContinue).ConfigPath").strip()
    return os.path.join(d, "config.txt") if d and os.path.isdir(d) else None
def apo():
    c = apo_config()
    if not c:
        if ps("$env:PROCESSOR_ARCHITECTURE").strip().upper() == "ARM64": return end("the speakers can't go past 100% here: the free driver isn't made for ARM Windows laptops.")
        say("  Past 100% takes a sound driver: Equalizer APO, free and open source.")
        if wants_fix(): return driver("equalizerapo")
        return end("the speakers can go louder. Press Fix: it downloads a free sound driver and opens it, and you choose whether to install it.")
    outs = outputs(); mine = [o for o in outs if o[:2] == (1, 1) and not o[2].startswith(("USB", "BTH", "ROOT"))]
    if outs and not mine: return end("Windows lists no speakers of the laptop's own, so nothing is boosted.")
    # naming the speakers keeps the boost off headphones plugged in later, wherever Windows lists the two separately
    loud = LOUD.replace("Preamp", "Device: " + "; ".join(o[4] for o in mine) + "\nPreamp", 1) if mine else LOUD
    try: old = open(c, encoding="utf-8", errors="surrogateescape", newline="").read()
    except FileNotFoundError: old = None
    except OSError: return end("couldn't read Equalizer APO's settings, so they were left alone.", 2)
    asleep = bool(mine) and not any(o[3] for o in mine); wake = "Equalizer APO isn't switched on for the speakers: open Device Selector (older versions: Configurator) from the Start menu, tick Speakers and restart."
    if old == loud: ok(f"already set to {BOOST}%"); return end(wake if asleep else f"the speakers are already boosted to {BOOST}%. If they crackle, press Undo.")
    problem("the speakers can go louder", f"Fix sets the driver to {BOOST}%, in place of its current settings. Undo puts them back.")
    if not wants_fix(): return end(f"the speakers can go to {BOOST}%. Press Fix to boost them.")
    if any(o[0] == 1 and o[1] in (3, 5) for o in outs) or EARS.search(ps("Get-PnpDevice -Class AudioEndpoint -PresentOnly -Status OK -ErrorAction SilentlyContinue | ForEach-Object { $_.FriendlyName }")):
        return end("headphones or a Bluetooth device are connected, so nothing is boosted: too loud damages hearing. Disconnect them and press Fix again.")
    note({"apo": c, "apo_old": old})   # saved before the file is touched
    try:
        with open(c, "w", encoding="utf-8", newline="") as f: f.write(loud)
    except OSError: return end("Windows wouldn't let Unbrick change the driver's settings. Open Unbrick as administrator and press Fix again.", 2)
    fixed(f"Equalizer APO set to {BOOST}%")
    apart = mine and any(o[0] == 8 and o[1] in (3, 5) and not o[2].startswith(("USB", "BTH")) for o in outs)
    say("  Windows lists this laptop's headphone socket separately, so headphones shouldn't be boosted. Start quietly the first time, to be sure." if apart else "  " + SOCKET)
    return end(wake if asleep else f"the speakers are boosted to {BOOST}%. If they crackle, turn them down or press Undo.")

def undo_name(): return "-".join(filter(None, ("louder", this_pc())))   # one record per computer: the stick moves between them
def keep(o):
    """Save the undo record. If it can't be saved, nothing may be changed."""
    try: save_undo(undo_name(), o)
    except OSError: raise NoNotes()
    own(undo_file(undo_name()))
def note(d):
    """Add to the undo record; the first value saved for a setting is the original, so it's never overwritten."""
    o = load_undo(undo_name()); keep({**d, **(o if isinstance(o, dict) else {})})

def driver(tid):
    """Download the driver from its maker, check its fingerprint, and open it. Installing is the person's choice."""
    import thirdparty as T
    t = next(x for x in T.load() if x["id"] == tid); to = os.path.join(STICK, "Tools", "3rdparty")
    try: os.makedirs(to, exist_ok=True)
    except OSError: return end("couldn't write to the stick, so nothing was downloaded.", 2)
    say(f"  Getting {t['name']} from its maker. This can take a minute.")
    if T.fetch_one(t, to) != "ok": return end(f"couldn't download {t['name']}. Check the internet and press Fix again.", 2)
    if T.cmd_run(t, to): return end(f"{t['name']} is on the stick but couldn't be opened from here.", 2)
    say("  Next:")
    for n, h in enumerate(t["how"], 1): say(f"    {n}. {h}")
    return end(f"{t['name']} is open. Follow the steps above; nothing is boosted until you do.")
def windows_undo(o):
    done = []
    if "apo" in o and os.path.isdir(os.path.dirname(o["apo"])):
        if o["apo_old"] is None:
            if os.path.exists(o["apo"]): os.remove(o["apo"])
        else:
            with open(o["apo"], "w", encoding="utf-8", errors="surrogateescape", newline="") as f: f.write(o["apo_old"])
        done.append("Equalizer APO has its old settings back (remove it in Settings > Apps)")
    if "duck" in o:
        was = str(o["duck"])
        ps(f"Set-ItemProperty '{DUCK}' UserDuckingPreference {was} -Type DWord" if was.isdigit() else f"Remove-ItemProperty '{DUCK}' UserDuckingPreference -ErrorAction SilentlyContinue")
        if ps(f"(Get-ItemProperty '{DUCK}' -ErrorAction SilentlyContinue).UserDuckingPreference").strip() != (was if was.isdigit() else ""): raise RuntimeError("Windows didn't take its old call setting back. Press Undo again.")
        done.append("Windows' call setting is as it was")
    return "; ".join(done) or "nothing was left to change"

def main(a):
    if a[:1] == ["output"]: print(json.dumps(core_audio() if OS == "Darwin" else None)); return 0
    if a[:1] == ["undo"]:
        say("Louder speakers: putting it back"); un = undo_name(); un = un if load_undo(un) else "louder"; o = load_undo(un)   # "louder": saved by older versions
        if not o: say("  Nothing to undo: Unbrick hasn't changed the speakers here."); return 0
        try: done = {"Linux": linux_undo, "Darwin": mac_undo, "Windows": windows_undo}[OS](o)
        except KeyError: say("  That change was made on another computer, so nothing was touched."); return 2
        except RuntimeError as e: say(f"  {e}"); return 2
        except OSError: say("  Windows wouldn't let Unbrick put the settings back. Open Unbrick as administrator and press Undo again."); return 2
        save_undo(un, []); fixed(done); return 0
    header("louder speakers"); say("[1/2] The speakers"); END.clear(); warn = lambda: [say("  " + w) for w in WARN]
    if wants_fix(): warn()   # before anything is boosted
    try: rc = {"Linux": linux, "Darwin": mac, "Windows": windows}[OS]()
    except NoNotes: rc = end("the notes Undo needs couldn't be saved on the stick (is it full or write-protected?), so nothing was changed.", 2)
    if not wants_fix(): warn()
    say("[2/2] Louder for free")
    for t in TIPS: say("  - " + t)
    say(""); say("Summary: " + (END or ["nothing was changed."])[0]); return rc

if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")   # a device name Windows can't print must not stop the tool
    sys.exit(main(sys.argv[1:]))
