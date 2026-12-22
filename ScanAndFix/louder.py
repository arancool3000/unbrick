#!/usr/bin/env python3
"""Unbrick "Louder speakers": gets every bit of volume the laptop's own speakers can safely give. Mac, Linux, Windows.

  python3 louder.py         MODE=scan looks; MODE=auto makes it louder
  python3 louder.py undo    puts the old volume and settings back

  Linux    turns the volume past 100% (to 130%), by boosting the sound before it reaches the speakers
  Mac      full volume; macOS has no setting beyond 100%
  Windows  stops Windows turning sound down during calls, and shows where Loudness Equalisation is
It never boosts headphones or Bluetooth: too loud there damages hearing. Boosted speakers can crackle; if so, press Undo.
"""
import re, shutil, sys
from doctorkit import *

BOOST = 130   # about 7 dB more, which most people hear as roughly half as loud again; much more than this mostly adds crackle
EARS = re.compile(r"head(phone|set)|earphone|airpod|\bbuds|bluetooth|bluez|hands-?free", re.I)
TIPS = ["Lift the laptop's back edge, or put it on a hard table: speakers underneath are muffled by a bed or lap.",
        "Brush the speaker grilles with a dry soft toothbrush, laptop off. No liquid, no pins.",
        "Turn the app's own volume up too: YouTube, Spotify and calls each have one."]
def tips():
    say("[2/2] Free extra loudness")
    for t in TIPS: say("  - " + t)

# ---------------- Linux ----------------
def sink():
    """(name, description, active port, volume %, muted) of the output in use, or None."""
    name = run(["pactl", "get-default-sink"]).strip()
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
    if vols and min(vols) >= BOOST and not muted: ok(f"already boosted to {min(vols)}%"); return 0
    problem(f"the speakers can go louder than {max(vols or [0])}%", f"Fix boosts them to {BOOST}%. Loud passages may crackle a little; Undo puts it back.")
    if wants_fix():
        old = load_undo("louder")
        if not (isinstance(old, dict) and old.get("sink") == name): save_undo("louder", {"sink": name, "vols": vols, "muted": muted})
        run(["pactl", "set-sink-mute", name, "0"]); run(["pactl", "set-sink-volume", name, f"{BOOST}%"])
        now = sink()
        if not now or min(now[3] or [0]) < BOOST - 1: say("  The sound system refused the boost."); return 2
        fixed(f"speakers boosted to {BOOST}%")
        say("  The volume keys may pull it back to 100%. On GNOME, Settings > Sound > Over-Amplification keeps it available.")
    return 0
def linux_undo(o):
    run(["pactl", "set-sink-volume", o["sink"], *[f"{v}%" for v in o["vols"]]]); run(["pactl", "set-sink-mute", o["sink"], "1" if o["muted"] else "0"])
    return f"volume back to {max(o['vols'] or [0])}%"

# ---------------- Mac ----------------
def mac():
    from audiodoctor import default_dev
    out = default_dev(run(["system_profiler", "SPAudioDataType"], 40), "Output") or ""
    v = run(["osascript", "-e", "get volume settings"]); m = re.search(r"output volume:(\d+)", v); muted = "output muted:true" in v
    say(f"  Sound goes to: {out or 'unknown'}; volume {m.group(1) if m else '?'} / 100{', muted' if muted else ''}")
    if not re.search(r"speaker", out, re.I) or EARS.search(out): say("  That isn't the Mac's own speakers, so nothing is changed. Pick them in System Settings > Sound > Output."); return 0
    if m and int(m.group(1)) < 100 or muted:
        problem("the speakers aren't at full volume", "Fix turns them right up.")
        if wants_fix() and m:
            save_undo("louder", {"volume": int(m.group(1)), "muted": muted}); run(["osascript", "-e", "set volume output volume 100 without output muted"])
            fixed("speakers at full volume")
    else: ok("the speakers are at full volume")
    say("  macOS has no setting beyond 100%. In the Music app, Window > Equalizer > Loudness lifts quiet songs.")
    say("  Check the balance is centred: System Settings > Sound > Output > Balance.")
    return 0
def mac_undo(o):
    run(["osascript", "-e", f"set volume output volume {int(o['volume'])} {'with' if o['muted'] else 'without'} output muted"]); return f"volume back to {o['volume']}"

# ---------------- Windows ----------------
DUCK = r"HKCU:\Software\Microsoft\Multimedia\Audio"
def windows():
    cur = ps(f"(Get-ItemProperty '{DUCK}' -ErrorAction SilentlyContinue).UserDuckingPreference").strip()
    if cur == "3": ok("Windows doesn't turn sound down during calls")
    else:
        problem("Windows turns other sound down whenever it thinks you're on a call", "Fix stops that.")
        if wants_fix():
            ps(f"New-Item '{DUCK}' -ErrorAction SilentlyContinue | Out-Null; Set-ItemProperty '{DUCK}' UserDuckingPreference 3 -Type DWord")
            if ps(f"(Get-ItemProperty '{DUCK}').UserDuckingPreference").strip() == "3": save_undo("louder", {"duck": cur}); fixed("Windows leaves the volume alone during calls")
            else: say("  Windows refused the change."); return 2
    say("  The big one is Loudness Equalisation, which lifts quiet sound. It's in the sound driver, so you switch it on yourself:")
    say("    1. Press Windows+R, type mmsys.cpl and press Enter.")
    say("    2. Double-click Speakers, open the Enhancements tab, tick Loudness Equalization, press OK.")
    say("    No Enhancements tab? Settings > System > Sound > Speakers > Audio enhancements, or the maker's own sound app.")
    return 0
def windows_undo(o):
    ps(f"Set-ItemProperty '{DUCK}' UserDuckingPreference {int(o['duck'])} -Type DWord" if str(o["duck"]).isdigit() else f"Remove-ItemProperty '{DUCK}' UserDuckingPreference")
    return "Windows' call setting is as it was"

def main(a):
    if a[:1] == ["undo"]:
        say("Louder speakers: putting it back"); o = load_undo("louder")
        if not o: say("  Nothing to undo: Unbrick hasn't changed the speakers here."); return 0
        try: done = {"Linux": linux_undo, "Darwin": mac_undo, "Windows": windows_undo}[OS](o)
        except KeyError: say("  That change was made on another computer, so nothing was touched."); return 2
        save_undo("louder", []); fixed(done); return 0
    header("louder speakers"); say("[1/2] Volume"); rc = {"Linux": linux, "Darwin": mac, "Windows": windows}[OS](); tips(); return rc

if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
