#!/usr/bin/env python3
"""Unbrick "Back from the dead": one button for a laptop everyone has given up on.

  python3 revive.py                    MODE=scan looks; MODE=auto also fixes, in the order that can't lose files
  python3 revive.py undo               puts back what it changed
  python3 revive.py nopower [maker]    the laptop won't turn on at all: what to try, with the maker's own reset buttons

The order matters: 1 is the disk dying? (then stop: files first)  2 does it start? (from the rescue stick: Boot doctor)
3 heat, bad memory, hogging programs (Life support)  4 fit more in memory  5 battery.
A dead part stays dead: this finds which part, and says so.
"""
import os, sys
from doctorkit import *

RESCUE = OS == "Linux" and os.environ.get("UNBRICK_RESCUE") == "1"

# Hold times are the makers' own: support.apple.com/102605, support.hp.com ish_1997208, dell.com 000124389,
# support.lenovo.com ht510410, support.microsoft.com "Surface won't turn on or start".
MAKERS = {
 "apple": ["Plug the charger in. Apple silicon (M1 and later): hold the power button 10 seconds, let go, then press it once.",
           "Intel, 2018 to 2020 (T2 chip): hold the power button 10 seconds, let go, wait a few seconds, press it. Still dead: hold left Control + left Option + right Shift for 7 seconds, keep holding and add the power button for 7 more. Let go, wait, press power.",
           "Older Intel, built-in battery: hold left Shift + left Control + left Option and the power button together for 10 seconds. Let go, press power.",
           "Apple silicon or T2 and still dead: another Mac can revive its firmware over USB-C, keeping your files (support.apple.com/108900). An Apple shop does it too."],
 "hp": ["Unplug the charger, hold the power button 15 seconds, plug the charger back in, press power."],
 "dell": ["Unplug the charger, hold the power button 20 seconds, plug the charger back in, press power.",
          "Dell's built-in test: laptop off, charger in, hold M and the power button together. If the battery light shows amber and white, the main board is faulty."],
 "lenovo": ["Unplug the charger. Look underneath for a tiny reset hole (not every model has one): press inside with a straightened paper clip, plug the charger in, press power.",
            "No hole: with the charger unplugged, hold the power button at least 10 seconds, plug it in, press power."],
 "surface": ["Charge at least 15 minutes with its own charger, then hold the power button 20 seconds. If a logo appears, keep holding until it appears again.",
             "Screen black but it seems on: press Windows + Ctrl + Shift + B."],
}
ALIAS = {"mac": "apple", "macbook": "apple", "microsoft": "surface", "thinkpad": "lenovo", "ideapad": "lenovo", "yoga": "lenovo", "alienware": "dell", "xps": "dell",
         "inspiron": "dell", "latitude": "dell", "omen": "hp", "pavilion": "hp", "envy": "hp", "elitebook": "hp", "compaq": "hp"}
ANY = ["Unplug the charger, hold the power button 30 seconds, plug the charger back in, press power. (General advice: check your maker's page.)"]

def maker(words):
    for w in " ".join(words).lower().split():
        w = ALIAS.get(w, w)
        if w in MAKERS: return w

def nopower(words):
    m = maker(words); n = iter(range(1, 99)); step = lambda s: say(f"  {next(n)}. {s}")
    say("The laptop won't turn on: try these in order, and stop at the one that works.")
    say(""); say("STOP first if:")
    say("  - the case bulges, the trackpad is lifting or it smells sweet: the battery is swollen. Don't charge it or press on it; take it to a repair shop.")
    say("  - it got wet: unplug it, keep it off, and have it opened and dried. Charging it wet is what kills it.")
    say(""); say("Is it really dead?")
    step("Press power and look and listen: any light, fan, warmth, beep, or a Caps Lock light that changes? Then it IS on, and the screen is the problem.")
    step("If so: turn the brightness up, shine a torch at the screen to look for a faint picture, and try a TV or monitor.")
    say(""); say("Bring back the power")
    step("Check the charger: another wall socket, fully pushed in, and the right one (a phone charger is too weak). Leave it charging 30 minutes.")
    step("Unplug everything else: USB, memory cards, docks, screens.")
    if m:
        for s in MAKERS[m]: step(s)
    else:
        for s in ANY: step(s)
        say("     Type the maker (apple, dell, hp, lenovo, surface) for its own reset buttons.")
    step("If the battery lifts out without tools: take it out and start on the charger alone. If that works, the battery is dead: replace it.")
    step("Try another charger of the same type and power. A dead charger is the cheapest fault there is.")
    step("Comfortable opening it? Charger out, battery unplugged first, then push the memory sticks back in firmly.")
    say(""); say("It lights up but doesn't start")
    step("Start it from the Unbrick stick, then press Fix on 'Back from the dead': it checks the disk first, then repairs the start-up.")
    say(""); say("Still nothing")
    say("  The battery, charging socket or main board has failed, and software can't fix that. Your files are probably fine:")
    say("  if the disk comes out, a USB adapter lets you copy them on another computer. If it's soldered in (most newer Macs and thin laptops), ask a repair shop.")
    return 0

def tool(name, *args, mode=None):
    env = {**os.environ, "MODE": mode or MODE, "UNBRICK_STICK": STICK, "PYTHONUNBUFFERED": "1"}
    return subprocess.run([sys.executable, os.path.join(HERE, name), *args], env=env, stdin=subprocess.DEVNULL).returncode

def undo():
    say("Back from the dead: putting it back")
    rcs = [tool(n, "undo", mode="auto") for n in (["bootdoctor.py"] if RESCUE else ["morememory.py", "lifesupport.py"])]
    return 2 if any(rcs) else 0

def main(a):
    if a[:1] == ["nopower"]: return nopower(a[1:])
    if a[:1] == ["undo"]: return undo()
    n = 2 if RESCUE else 4
    say(f"Back from the dead{'' if wants_fix() else ' (check only, nothing is changed)'}")
    say(f"[1/{n}] Is the disk dying? This comes first, because repairs can finish off a failing disk.")
    disk = tool("diskguard.py", "check", mode="scan")
    if disk == 3:
        say(""); say("Stopped here on purpose: the disk is failing, and repairs could cost you your files.")
        say("  1. Press 'Copy my files off' now.")
        say("  2. Fit a new SSD: on an old laptop it's also the biggest speed-up there is.")
        say("  3. Then come back here. Can't replace it yet? 'Life support' slows the damage.")
        return 0   # stopped on purpose; the app would call anything else "didn't finish"
    if disk not in (0, 1):
        say("  Couldn't check the disk's health." + (" Nothing was repaired; run Disk health to see why." if wants_fix() else ""))
        if wants_fix(): return 2
    rcs = []
    if RESCUE:
        say(""); say(f"[2/{n}] Does it start?"); boot = tool("bootdoctor.py", "doctor")
        if boot not in (0, 1): rcs.append(2)
        if boot: say(""); say("The start-up isn't fixed yet: the lines above say what's wrong. " + ("Windows? Press Repair on the home screen." if wants_fix() else "Press Fix to repair what can be repaired."))
        else: say(""); say("Next: take the stick out and restart. If it starts, run 'Back from the dead' again there to tune it up. Windows still stuck? Press Repair on the home screen.")
    else:
        say(""); say(f"[2/{n}] What's wearing it out?"); rcs.append(tool("lifesupport.py"))
        say(""); say(f"[3/{n}] Fit more into its memory"); rcs.append(tool("morememory.py"))
        say(""); say(f"[4/{n}] Battery"); tool("batterydoctor.py", mode="scan")
        say(""); say("Too quiet? 'Louder speakers' is next. Biggest upgrades for an old laptop, in order: an SSD if it still has a spinning disk, then more memory, then a battery.")
    return 2 if any(rcs) else 0   # a crash counts too

if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
