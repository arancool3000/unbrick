#!/usr/bin/env python3
"""Unbrick "Louder speakers": gets every bit of volume the laptop's own speakers can safely give. Mac, Linux, Windows.

  python3 louder.py         MODE=scan looks; MODE=auto makes it louder
  python3 louder.py undo    puts the old volume and settings back

  Linux    turns the volume to 125%, by boosting the sound before it reaches the speakers
  Mac      full volume, then Unbrick Boost: our own small menu bar app, on the stick. No driver, no download, and a
           limiter that stops crackling. It needs macOS 14.2; on older Macs, Fix downloads eqMac and opens it
  Windows  the same with Equalizer APO: the first Fix downloads and opens it, the next Fix sets 125%.
           It also stops Windows turning sound down during calls
You install the drivers yourself: they ask for your password and Unbrick never does. Boosting is for the laptop's own
speakers: too loud in headphones damages hearing. 125% is a careful amount, not a guarantee: if it crackles, press Undo.
"""
import os, re, shutil, sys
from doctorkit import *
from slowpc import this_pc

BOOST = 125   # +5.8 dB, on the same scale on every system
GAIN = 5.8
EARS = re.compile(r"head(phone|set)|earphone|airpod|\bbuds|bluetooth|bluez|hands-?free|kopfh|écouteur|casque|auricular|cuffie|hoofdtelefoon|fones|słuchawk|hörlurar|наушник", re.I)
OWN = re.compile(r"^alsa_output\.(?!usb)(?!.*(hdmi|displayport|iec958))", re.I)   # built in: not USB (often a headset), a screen or an effects app
TIPS = ["Lift the laptop's back edge, or put it on a hard table: speakers underneath are muffled by a bed or lap.",
        "Brush the speaker grilles with a dry soft toothbrush, laptop off. No liquid, no pins.",
        "Turn the app's own volume up too: YouTube, Spotify and calls each have one."]
WARN = ["Playing very loud for hours wears small speakers out. Use the boost for quiet films and calls, not loud music all day.",
        "If it crackles or buzzes, turn it down straight away, or press Undo.",
        "Never boost headphones: too loud damages your hearing."]
def warn():
    say("  BEFORE YOU BOOST:")
    for w in WARN: say("  - " + w)
def tips():
    say("[2/2] Free extra loudness")
    for t in TIPS: say("  - " + t)

# ---------------- Linux ----------------
def sink(name=None):
    """(name, description, active port, volume %, muted) of the output in use (or the named one), or None."""
    name = name or run(["pactl", "get-default-sink"]).strip() or (re.search(r"^Default Sink: (\S+)", run(["env", "LC_ALL=C", "pactl", "info"]), re.M) or [0, ""])[1]   # pactl before 14 can't say it directly
    for b in re.split(r"(?m)^(?=Sink #)", run(["env", "LC_ALL=C", "pactl", "list", "sinks"])):
        if re.search(r"^\s*Name: " + re.escape(name) + r"\s*$", b, re.M) and name:
            g = lambda p: (re.search(p, b, re.M) or [0, ""])[1].strip()
            vols = [int(v) for v in re.findall(r"(\d+)%", g(r"^\s*Volume: (.+)"))]
            return name, g(r"^\s*Description: (.+)"), g(r"^\s*Active Port: (.+)"), vols, g(r"^\s*Mute: (.+)") == "yes"
def linux():
    if not shutil.which("pactl"): say("  Couldn't reach the sound system: pactl isn't installed (package pulseaudio-utils)."); return 2
    s = sink()
    if not s: say("  Couldn't reach the sound system. Run this as yourself, not as root, while signed in to the desktop."); return 2
    name, desc, port, vols, muted = s
    say(f"  Sound goes to: {desc or name}; volume {max(vols or [0])}%{', muted' if muted else ''}")
    if EARS.search(" ".join((name, desc, port))): say("  Those are headphones or Bluetooth, so nothing is boosted: too loud damages hearing. Unplug them to boost the speakers."); return 0
    if not OWN.search(name) or "lineout" in port: say("  That isn't the laptop's own speakers, so nothing is boosted."); return 0
    if vols and min(vols) >= BOOST and not muted: ok(f"already boosted to {min(vols)}%"); return 0
    problem(f"the speakers can go louder than {max(vols or [0])}%", f"Fix boosts them to {BOOST}%. Loud passages may crackle a little; Undo puts it back.")
    if wants_fix():
        old = load_undo(undo_name())
        if not (isinstance(old, dict) and old.get("sink") == name): save_undo(undo_name(), {"sink": name, "vols": vols, "muted": muted})
        run(["pactl", "set-sink-mute", name, "0"]); run(["pactl", "set-sink-volume", name, f"{BOOST}%"])
        now = sink()
        if not now or min(now[3] or [0]) < BOOST - 1: say("  The sound system refused the boost."); return 2
        fixed(f"speakers boosted to {BOOST}%")
        say("  The volume keys may pull it back to 100%. On GNOME, Settings > Sound > Over-Amplification keeps it available.")
        if "speaker" not in port: say("  Before you plug in headphones, press Undo: this computer may treat the socket as the same speakers, so they'd be boosted too.")
    return 0
def linux_undo(o):
    if not sink(o["sink"]): raise RuntimeError("Those speakers can't be reached right now, so nothing was changed. Sign in to the desktop as yourself and press Undo again.")
    run(["pactl", "set-sink-volume", o["sink"], *[f"{v}%" for v in o["vols"]]]); run(["pactl", "set-sink-mute", o["sink"], "1" if o["muted"] else "0"])
    now = sink(o["sink"])
    if not now or [abs(a - b) > 1 for a, b in zip(now[3], o["vols"])].count(True): raise RuntimeError("The sound system didn't take the old volume back. Turn it down with the volume keys, then press Undo again.")
    return f"volume back to {max(o['vols'] or [0])}%"

# ---------------- Mac ----------------
def mac():
    from audiodoctor import default_dev
    sp = run(["system_profiler", "SPAudioDataType"], 40); out = default_dev(sp, "Output") or ""
    if not out: say("  Couldn't tell where the sound goes, so nothing is changed."); return 2
    via = [m.group(1) for b in re.split(r"(?m)^(?= {8}\S)", sp) if b.startswith(f"        {out}:") and "Default Output Device: Yes" in b for m in [re.search(r"Transport: (.+)", b)] if m]
    v = run(["osascript", "-e", "get volume settings"]); m = re.search(r"output volume:(\d+)", v); muted = "output muted:true" in v
    say(f"  Sound goes to: {out or 'unknown'}; volume {m.group(1) if m else '?'} / 100{', muted' if muted else ''}")
    if re.search("eqmac", out, re.I): ok("eqMac is in charge of the sound: set its boost to about 125%, and turn it off before using headphones"); return 0
    if not re.search(r"speaker", out, re.I) or EARS.search(out) or via and via[0].strip().lower() != "built-in": say("  That isn't the Mac's own speakers, so nothing is changed. Pick them in System Settings > Sound > Output."); return 0
    if m and int(m.group(1)) < 100 or muted:
        problem("the speakers aren't at full volume", "Fix turns them right up.")
        if wants_fix() and m:
            note({"volume": int(m.group(1)), "muted": muted}); run(["osascript", "-e", "set volume output volume 100 without output muted"])
            now = run(["osascript", "-e", "get volume settings"])
            if not re.search(r"output volume:(99|100)\b", now) or "output muted:true" in now: say("  macOS didn't change the volume. Use the volume keys instead."); return 2
            fixed("speakers at full volume")
    else: ok("the speakers are at full volume")
    if can_boost(): return boost()
    if os.path.isdir("/Applications/eqMac.app"): say("  To go past 100%: open eqMac and set its boost to about 125%. Turn it off before using headphones.")
    else:
        say("  Past 100% takes a sound driver. eqMac's boost is free (its other features cost money); it can send crash reports to its maker.")
        if wants_fix(): return driver("eqmac")
        say("  Fix downloads it and opens it; you choose whether to install.")
    say("  Check the balance is centred: System Settings > Sound > Output > Balance.")
    return 0
BOOST_ZIP, BOOST_APP = os.path.join(STICK, "Tools", "Mac", "Unbrick-Boost.zip"), os.path.join(HOME, "Applications", "Unbrick Boost.app")
def can_boost():
    v = [int(x) for x in re.findall(r"\d+", run(["sw_vers", "-productVersion"]))[:2]]
    return v >= [14, 2] and (os.path.isfile(BOOST_ZIP) or os.path.isdir(BOOST_APP))
def boost():
    if run(["pgrep", "-x", "UnbrickBoost"]).strip(): ok("Unbrick Boost is running: its speaker icon in the menu bar sets how loud"); return 0
    problem("the speakers can go louder than 100%", f"Fix opens Unbrick Boost, which goes to {BOOST}% without crackling.")
    if not wants_fix(): return 0
    note({"boost": True})
    if os.path.isfile(BOOST_ZIP):
        os.makedirs(os.path.dirname(BOOST_APP), exist_ok=True); shutil.rmtree(BOOST_APP, ignore_errors=True)
        run(["ditto", "-x", "-k", BOOST_ZIP, os.path.dirname(BOOST_APP)])
    if not os.path.isdir(BOOST_APP) or subprocess.run(["open", BOOST_APP], capture_output=True).returncode:
        say("  macOS didn't open Unbrick Boost. Look in System Settings > Privacy & Security for 'Open Anyway', then press Fix again."); return 2
    fixed("opened Unbrick Boost: look for its speaker icon in the menu bar")
    say("  macOS asks once whether it may hear this Mac's sound: choose Allow. It never records, saves or sends it.")
    say("  It pauses by itself for headphones, Bluetooth and TVs. Quit it, or press Undo, to go back to normal.")
    return 0
def mac_undo(o):
    done = []
    if o.get("boost"):
        run(["pkill", "-x", "UnbrickBoost"]); shutil.rmtree(BOOST_APP, ignore_errors=True); done.append("Unbrick Boost is closed" + (", but couldn't be removed: drag it from Applications in your home folder to the Bin" if os.path.exists(BOOST_APP) else " and removed"))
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
            ps(f"New-Item '{DUCK}' -ErrorAction SilentlyContinue | Out-Null; Set-ItemProperty '{DUCK}' UserDuckingPreference 3 -Type DWord")
            if ps(f"(Get-ItemProperty '{DUCK}').UserDuckingPreference").strip() == "3": note({"duck": cur}); fixed("Windows leaves the volume alone during calls")
            else: say("  Windows refused the change."); return 2
    return apo()

# Laptop speakers can't play deep bass, and boosting it only makes them flap: so it's cut before the boost.
LOUD = f"""# Written by Unbrick "Louder speakers". Undo puts your old settings back.
Preamp: {GAIN} dB
Filter: ON HPQ Fc 100 Hz Q 0.707
"""
def apo_config():
    d = ps("(Get-ItemProperty 'HKLM:\\SOFTWARE\\EqualizerAPO' -ErrorAction SilentlyContinue).ConfigPath").strip()
    return os.path.join(d, "config.txt") if d and os.path.isdir(d) else None
def apo():
    c = apo_config()
    if not c:
        if ps("$env:PROCESSOR_ARCHITECTURE").strip().upper() == "ARM64": say("  Past 100% isn't possible here: the free driver isn't made for ARM Windows laptops."); return 0
        say("  Past 100% takes a sound driver: Equalizer APO, free and open source.")
        if wants_fix(): return driver("equalizerapo")
        say("  Fix downloads it and opens it; you choose whether to install."); return 0
    try: old = open(c, encoding="utf-8", errors="surrogateescape", newline="").read()
    except FileNotFoundError: old = None
    except OSError: say("  Couldn't read Equalizer APO's settings, so they were left alone."); return 2
    if old == LOUD: ok(f"already boosted to {BOOST}%"); return 0
    problem("the speakers can go louder", f"Fix sets the driver to {BOOST}%, in place of its current settings. Undo puts them back.")
    if not wants_fix(): return 0
    if EARS.search(ps("Get-PnpDevice -Class AudioEndpoint -PresentOnly -Status OK -ErrorAction SilentlyContinue | ForEach-Object { $_.FriendlyName }")):
        say("  Headphones or a Bluetooth device are connected, so nothing is boosted: too loud damages hearing. Disconnect them and press Fix again."); return 0
    note({"apo": c, "apo_old": old})   # saved before the file is touched
    try:
        with open(c, "w", encoding="utf-8", newline="") as f: f.write(LOUD)
    except OSError: say("  Windows wouldn't let Unbrick change the driver's settings. Open Unbrick as administrator and press Fix again."); return 2
    fixed(f"speakers boosted to {BOOST}%")
    say("  Before you plug in headphones, press Undo: many laptops treat the socket as the same speakers, so they'd be boosted too.")
    return 0

def undo_name(): return "-".join(filter(None, ("louder", this_pc())))   # one record per computer: the stick moves between them
def note(d):
    """Add to the undo record; the first value saved for a setting is the original, so it's never overwritten."""
    o = load_undo(undo_name()); save_undo(undo_name(), {**d, **(o if isinstance(o, dict) else {})})

def driver(tid):
    """Download the driver from its maker, check its fingerprint, and open it. Installing is the person's choice."""
    import thirdparty as T
    t = next(x for x in T.load() if x["id"] == tid); to = os.path.join(STICK, "Tools", "3rdparty")
    try: os.makedirs(to, exist_ok=True)
    except OSError: say("  Couldn't write to the stick, so nothing was downloaded."); return 2
    if T.fetch_one(t, to) != "ok": say("  Couldn't download it. Check the internet and press Fix again."); return 2
    T.cmd_run(t, to); say("  Next:")
    for n, h in enumerate(t["how"], 1): say(f"    {n}. {h}")
    return 0
def windows_undo(o):
    done = []
    if "duck" in o:
        ps(f"Set-ItemProperty '{DUCK}' UserDuckingPreference {int(o['duck'])} -Type DWord" if str(o["duck"]).isdigit() else f"Remove-ItemProperty '{DUCK}' UserDuckingPreference")
        done.append("Windows' call setting is as it was")
    if "apo" in o and os.path.isdir(os.path.dirname(o["apo"])):
        if o["apo_old"] is None:
            if os.path.exists(o["apo"]): os.remove(o["apo"])
        else:
            with open(o["apo"], "w", encoding="utf-8", errors="surrogateescape", newline="") as f: f.write(o["apo_old"])
        done.append("Equalizer APO has its old settings back (remove it in Settings > Apps)")
    return "; ".join(done) or "nothing was left to change"

def main(a):
    if a[:1] == ["undo"]:
        say("Louder speakers: putting it back"); un = undo_name(); un = un if load_undo(un) else "louder"; o = load_undo(un)   # "louder": saved by older versions
        if not o: say("  Nothing to undo: Unbrick hasn't changed the speakers here."); return 0
        try: done = {"Linux": linux_undo, "Darwin": mac_undo, "Windows": windows_undo}[OS](o)
        except KeyError: say("  That change was made on another computer, so nothing was touched."); return 2
        except RuntimeError as e: say(f"  {e}"); return 2
        except OSError: say("  Windows wouldn't let Unbrick put the settings back. Open Unbrick as administrator and press Undo again."); return 2
        save_undo(un, []); fixed(done); return 0
    header("louder speakers"); say("[1/2] Volume"); warn(); rc = {"Linux": linux, "Darwin": mac, "Windows": windows}[OS](); tips(); return rc

if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")   # a device name Windows can't print must not stop the tool
    sys.exit(main(sys.argv[1:]))
