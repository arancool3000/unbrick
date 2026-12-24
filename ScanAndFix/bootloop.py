#!/usr/bin/env python3
"""Unbrick phone boot-loop rescue: an Android phone stuck restarting or stuck on the logo.

    bootloop.py [doctor] [--brand samsung|google|oneplus|xiaomi|motorola]   find the phone, explain the steps
    bootloop.py backup                                                     copy photos/files off first (adb)

It works with phonereviver.py (same adb/fastboot finder, same backup), and gives the steps strictly in order of
least data lost: restart -> safe mode -> wipe cache -> back up -> official reinstall -> factory reset (last).
Never unlocks a bootloader, never gets around Factory Reset Protection or a Google account lock.
Guide: Guides/fix/phone-bootloop.md
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phonereviver as pr  # noqa: E402

say = pr.say
BRANDS = ("samsung", "google", "oneplus", "xiaomi", "motorola")
FORCE = {
    "samsung": "Hold Volume Down + Power together for about 10 seconds until it restarts.",
    "google": "Hold Power for about 30 seconds (Google's instruction), then let go.",
    "oneplus": "Hold Power + Volume Up for about 10 seconds.",
    "xiaomi": "Hold Power for about 15 seconds.",
    "motorola": "Hold Power (or Power + Volume Down) for about 10-20 seconds.",
}
SAFE = {
    "samsung": "When the Samsung logo appears, hold Volume Down until the lock screen. 'Safe mode' shows bottom-left.",
    "google": "When the animation starts, hold Volume Down until it finishes. 'Safe mode' shows at the bottom.",
    "_": "If the phone reaches the lock screen even briefly: hold Power, then touch and hold 'Power off' > 'Safe mode'. "
         "While it starts, holding Volume Down also works on most phones.",
}
RECOVERY = {
    "samsung": "Turn off. Plug into a computer with a USB cable, then hold Volume Up + Power (Home-button models: "
               "Volume Up + Home + Power; Bixby-key models: Volume Up + Bixby + Power). Let go at the logo.",
    "google": "Turn off. Hold Volume Down + Power to reach the bootloader, pick 'Recovery mode' with the volume keys, "
              "press Power. At 'No command': hold Power and tap Volume Up once.",
    "oneplus": "Turn off. Hold Volume Down + Power until the recovery menu (choose your language).",
    "xiaomi": "Turn off. Hold Volume Up + Power until the Mi logo, then let go.",
    "motorola": "Turn off. Hold Volume Down + Power to reach the bootloader, pick 'Recovery mode', press Power. "
                "At 'No command': hold Power and tap Volume Up.",
}
DOWNLOAD = {
    "samsung": "turn off, hold Volume Up + Volume Down and plug in the USB cable (older models: Volume Down + Home + Power). Press Volume Up to continue.",
}

def brand_name(b): return {"google": "Pixel", "oneplus": "OnePlus"}.get(b, b.title())

def steps(brands, phone=None):
    def each(d):   # makers with the same buttons share a line
        same = {}
        for b in brands: same.setdefault(d.get(b, d.get("_", "")), []).append(brand_name(b))
        for t, names in same.items():
            if t: say(f"     {', '.join(names)}: {t}")
    reach = bool(phone and phone["mode"] == "device")
    say("\nThe steps, gentlest first. Stop at the first one that works. Steps 1 to 4 never erase anything.")
    say("  1) Force a restart. It clears a stuck start-up.")
    each(FORCE)
    say("     Also take out any SD card, unplug anything attached, and let a hot phone cool for 10 minutes. If it may be flat, charge it for an hour first.")
    say("  2) Safe mode: starts without your apps. If the phone stays on, an app is the cause. Copy your photos off, then")
    say("     remove the newest apps in Settings > Apps and restart.")
    each(SAFE)
    say("  3) Clear the cache (temporary files only; photos, apps and accounts stay). Open recovery mode, then choose")
    say("     Wipe cache partition > Yes > Reboot system now. Pixels and many phones from 2020 on don't have it: skip to 4.")
    each(RECOVERY)
    say("  4) Copy your files off. If the phone stays on even briefly, plug it in and press Back up here. It needs USB debugging,")
    say("     which must have been allowed earlier. It copies photos, videos, downloads, documents and recordings.")
    say("  5) Reinstall Android with the maker's own software:")
    if "samsung" in brands:
        say("     Samsung: Smart Switch on a PC or Mac > More > Emergency software recovery, with the phone in Download mode:")
        say(f"       {DOWNLOAD['samsung']}")
    if "google" in brands:
        say("     Pixel, keeps your files: in recovery choose Apply update from ADB, then send Google's full OTA file for your exact model")
        say("       (developers.google.com/android/ota). On this stick: phonereviver.py sideload <ota.zip> --confirm SIDELOAD")
        say("     Pixel, ERASES the phone: flash.android.com in Chrome. It asks you to unlock the phone's bootloader; Unbrick never does that.")
    if "motorola" in brands: say("     Motorola: the Software Fix in Motorola's Rescue and Smart Assistant (RSA) app on Windows.")
    if "oneplus" in brands or "xiaomi" in brands:
        say(f"     {' or '.join(brand_name(b) for b in brands if b in ('oneplus', 'xiaomi'))}: the full update file from the maker's support site, installed from recovery where offered, or a service centre.")
    say("  6) Last resort: Wipe data/factory reset in recovery mode. It ERASES everything on the phone. Afterwards the phone asks for")
    say("     the Google (or Samsung) account that was on it, and nobody can skip that. Forgot the password? Recover it first:")
    say("     accounts.google.com/signin/recovery")
    say("\n  Did it start right after an update? Open Outbreak fixes: some bad updates have a known cure.")
    say("Next step: " + ("the phone answers right now, so press Back up first. Then do step 1." if reach else "do step 1 now. If the phone starts, copy your photos off before anything else."))

def doctor(brand=None):
    say("Phone boot-loop rescue")
    say("[1] Which mode is the phone in?")
    if not pr.ADB and not pr.FASTBOOT:
        say("  Google's phone tools (adb and fastboot) aren't on this stick or computer, so the phone can't be read from here.")
        say("  The button steps below work without them.")
    phones = pr.find_phones() if (pr.ADB or pr.FASTBOOT) else []
    factory = [pr.FACTORY[k] for k in pr.usb_ids() if k in pr.FACTORY]
    for f in factory: say(f"  !! A phone is in {f}, a factory flashing mode Unbrick doesn't use. Hold Power 30 s to leave it.")
    if not phones and (pr.ADB or pr.FASTBOOT):
        say("  No phone answered over USB. That's normal while it's looping: use the buttons below.")
    ph = phones[0] if phones else None
    for p in phones:
        say(f"  Found {p['serial']}: {pr.MODES.get(p['mode'], p['mode'])}.")
        if p["mode"] == "device" and not brand:
            props = pr.props(p["serial"]); brand = pr.brand_of(props, p) or None
            say(f"  It's a {props.get('ro.product.manufacturer', '?')} {props.get('ro.product.model', '?')} "
                f"({props.get('ro.build.fingerprint', '?')}).")
        if p["mode"] in ("fastboot", "fastbootd"):
            say("  It's at the bootloader. Use the volume keys to pick 'Recovery mode' (step 3) or 'Start'.")
        if p["mode"] == "unauthorized": say("  It's asking 'Allow USB debugging?': unlock and tap Allow if the screen works.")
    brands = [brand] if brand in BRANDS else list(BRANDS)
    steps(brands, ph)
    return 0

def main():
    a = sys.argv[1:]; brand = None
    if "--brand" in a: i = a.index("--brand"); brand = (a[i + 1] if i + 1 < len(a) else "").lower(); del a[i:i + 2]
    if brand in ("pixel",): brand = "google"
    cmd = a[0] if a else "doctor"
    try:
        if cmd == "doctor": return doctor(brand)
        if cmd == "backup":
            ph = [p for p in pr.find_phones() if p["mode"] == "device"] if pr.ADB else []
            if not pr.ADB: say("  Google's phone tools (adb) aren't on this stick or computer, so nothing could be copied."); return 2
            if not ph:
                say("  No phone answered, so nothing was copied. It must be on, plugged in, and have USB debugging allowed.")
                say("Next step: force a restart or use safe mode (press Check for the buttons), then press Back up while it's on."); return 2
            return 0 if pr.backup(ph[0]["serial"]) else 1
        say(__doc__); return 2
    except KeyboardInterrupt: say("  Stopped."); return 130

if __name__ == "__main__": sys.exit(main())
