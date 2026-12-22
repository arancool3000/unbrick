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
    "samsung": "Download mode (for Samsung's Smart Switch emergency recovery): turn off, hold Volume Up + Volume Down "
               "and plug in the USB cable (older models: Volume Down + Home + Power). Press Volume Up to continue.",
    "google": "Fastboot/bootloader: turn off, hold Volume Down + Power.",
    "oneplus": "Fastboot: turn off, hold Volume Up + Power (on newer models choose it from the recovery menu).",
    "xiaomi": "Fastboot: turn off, hold Volume Down + Power until the Fastboot bunny.",
    "motorola": "Fastboot/bootloader: turn off, hold Volume Down + Power.",
}

def brand_name(b): return {"google": "Pixel"}.get(b, b.title())

def steps(brands, phone=None):
    one = lambda d: [say(f"     {brand_name(b)}: {d.get(b, d.get('_', ''))}") for b in brands if d.get(b, d.get("_"))]
    say("\nThe rescue, in order: stop at the first step that works. Steps 1-4 never erase anything.")
    say("  1) Restart it properly (a forced restart clears a stuck start-up).")
    one(FORCE)
    say("     Also: unplug any SD card, case-battery or charger accessory, and let a hot phone cool for 10 minutes.")
    say("  2) Safe mode: starts without downloaded apps. If it stays on, an app is the cause:")
    one(SAFE)
    say("     In safe mode: Settings > Apps, remove the newest app(s), restart. Copy your photos off while it's up.")
    say("  3) Wipe cache partition (only temporary files; your photos, apps and accounts stay). In recovery mode:")
    one(RECOVERY)
    say("     Pick 'Wipe cache partition' > Yes > 'Reboot system now'. Pixels, and many phones from 2020 on, no longer")
    say("     have it; skip to step 4.")
    say("  4) Back up what can still be reached. If the phone appears to adb (normal Android or safe mode, even briefly,")
    say("     with USB debugging allowed): bootloop.py backup  copies DCIM, Pictures, Download, Documents, Movies, Recordings.")
    say("     (Old 'adb backup' of app data no longer works on modern Android; Google/Samsung cloud backup holds the rest.)")
    if phone and phone["mode"] == "device":
        say("     >> This phone is reachable right now: run the backup FIRST.")
    say("  5) Reinstall Android with the maker's official software:")
    if "google" in brands:
        say("     Pixel, keeps data: in recovery choose 'Apply update from ADB', then send Google's FULL OTA for your exact")
        say("       model (developers.google.com/android/ota):  phonereviver.py sideload <ota.zip> --confirm SIDELOAD")
        say("       (= 'adb sideload'; the phone checks Google's signature and keeps your data).")
        say("     Pixel, full reinstall: Android Flash Tool in Chrome (flash.android.com), or the factory image from")
        say("       developers.google.com/android/images with flash-all. WARNING: flash-all ERASES the phone (it has -w);")
        say("       removing -w from flash-all keeps data but may not start if the problem is in your data.")
        say("       Factory images need an unlocked bootloader (unlocking erases the phone; the Flash Tool asks you")
        say("       first). The full-OTA sideload above needs no unlock. Unbrick itself never unlocks a bootloader.")
    if "samsung" in brands:
        say("     Samsung: Smart Switch on a PC/Mac > More > 'Emergency software recovery' (put the phone in Download")
        say("       mode as above). Or a Samsung service centre. Repair shops use a tool called Odin; it isn't Samsung's")
        say("       consumer tool and Unbrick doesn't use it.")
    if "motorola" in brands: say("     Motorola: the Software Fix in Motorola's Rescue and Smart Assistant (RSA) app on Windows.")
    if "oneplus" in brands or "xiaomi" in brands:
        say("     OnePlus / Xiaomi: the full official update package from the maker's support site, installed from recovery")
        say("       where offered, or the maker's service centre.")
    say("  6) LAST resort: factory reset ERASES everything on the phone. In recovery: 'Wipe data/factory reset'.")
    say("     Afterwards the phone asks for the Google account that was on it (Factory Reset Protection; Samsung may also")
    say("     ask for the Samsung account). Have the password ready: Unbrick cannot and will not skip it. Forgot it?")
    say("     Recover it first at accounts.google.com/signin/recovery.")
    say("\n  Known mass boot loops (one bad update hit many phones): run outbreak.py scan, or see the 'Outbreak fixes' card.")

def doctor(brand=None):
    say("Phone boot-loop rescue")
    say("[1] Which mode is the phone in?")
    if not pr.ADB and not pr.FASTBOOT:
        say("  adb and fastboot (Google's platform-tools) aren't on this stick or computer, so the phone can't be read.")
        say("  The button steps below still work. Run finish-stick to add platform-tools.")
    phones = pr.find_phones() if (pr.ADB or pr.FASTBOOT) else []
    factory = [pr.FACTORY[k] for k in pr.usb_ids() if k in pr.FACTORY]
    for f in factory: say(f"  !! A phone is in {f}, a factory flashing mode Unbrick doesn't use. Hold Power 30 s to leave it.")
    if not phones:
        say("  No phone answered over USB. That's normal while it's looping: use the buttons below.")
        say("  (If you need it found: a cable that carries data, another port, and try recovery or fastboot mode.)")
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
            if not ph: say("  No phone reachable over adb (it must be running Android with USB debugging allowed)."); return 2
            return 0 if pr.backup(ph[0]["serial"]) else 1
        say(__doc__); return 2
    except KeyboardInterrupt: say("  Stopped."); return 130

if __name__ == "__main__": sys.exit(main())
