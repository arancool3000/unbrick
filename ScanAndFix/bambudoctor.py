#!/usr/bin/env python3
"""Unbrick Bambu Lab printer doctor: X1 / X1C / X1E, P1P / P1S, A1 / A1 mini (and H2D / P2S where Bambu documents them).
Mac, Linux, Windows. Python 3 standard library only.

The printer is checked over the home network, the official LAN way, layer by layer:
  1 find       listen for the "I'm here" broadcasts every Bambu printer sends (UDP 1990/2021), or use the IP you typed
  2 connect    open the printer's own status channel (MQTT over TLS, port 8883, user "bblp", password = the LAN
               access code shown on the printer's screen); a wrong code or LAN mode off is explained here
  3 status     ask for a full status report ("pushall") and the firmware versions ("get_version")
  4 errors     every HMS error code in plain English, with the official fix and the code's Bambu wiki page
  5 heaters    nozzle, bed and chamber temperatures against what they were asked to reach
  6 job        what the printer is doing, fans, the memory card, Wi-Fi strength
  7 AMS        each AMS unit: humidity, what is loaded in each slot, how much is left
MODE=scan explains only and changes nothing. MODE=auto (after you confirm in the app) may also: ask for a fresh
status, check the printer's microSD card on this computer (format, free space, timelapse size) and copy an OFFICIAL
offline firmware file you downloaded from bambulab.com onto it. Nothing ever moves or heats the printer.

The access code is read from the BAMBU_ACCESS_CODE environment variable or the first line on stdin (that is how
the app passes it). It lives only in memory: it is never written to the log, the report or the screen.

  bambudoctor.py scan [--ip IP] [--serial SN]      the checks above (default)
  bambudoctor.py find                              only listen for printers on the network
  bambudoctor.py card [--card PATH]                check the printer's microSD card on this computer
  bambudoctor.py firmware --file F [--card PATH]   put an official offline firmware file on the card
  bambudoctor.py hms <code>                        explain one HMS code, e.g. 0300_0100_0001_0007
"""
import os, sys, re, ssl, json, time, socket, struct, shutil, hashlib, platform, zipfile, traceback, subprocess, glob

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
from printerdoctor import say, note, warn, found, fixed, opt, Stop, worst, result, FOUND   # same look as the other printer doctor

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
LOG = os.path.join(STICK, "Reports", "bambudoctor.log")
CONFIRMED = os.environ.get("BAMBU_CONFIRMED") == "1"     # set by the app only after the on-screen confirm
MQTT_PORT = int(os.environ.get("BAMBU_PORT") or 8883)    # tests point this at a local fake

def log(s):
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f: f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + s + "\n")
    except OSError: pass

def step(n, name, how): say(""); say(f"{n} {name}"); log(f"step {n} {name}: {how}")

# ------------------------------------------------------------------ models
# Model codes the printers put in their broadcasts (DevModel.bambu.com) and in get_version (as product names).
MODELS = {
    "BL-P001": ("X1 Carbon", "x1"), "BL-P002": ("X1", "x1"), "C13": ("X1E", "x1"),
    "C11": ("P1P", "p1"), "C12": ("P1S", "p1"), "N7": ("P2S", "p2s"),
    "N2S": ("A1", "a1"), "N1": ("A1 mini", "a1mini"),
    "O1D": ("H2D", "h2"), "O1S": ("H2S", "h2s"),
}
# Bambu's wiki keeps one page per HMS code per printer family:
#   https://wiki.bambulab.com/en/<family>/troubleshooting/hmscode/<AAAA_BBBB_CCCC_DDDD>
# (seen for x1, a1, h2, h2s; P1 printers share the X1 pages). The searchable index is https://wiki.bambulab.com/en/hms/home
WIKI_FAMILY = {"x1": "x1", "p1": "x1", "p2s": "x1", "a1": "a1", "a1mini": "a1", "h2": "h2", "h2s": "h2s"}
HMS_HOME = "https://wiki.bambulab.com/en/hms/home"

def wiki_url(code, family="x1"): return f"https://wiki.bambulab.com/en/{WIKI_FAMILY.get(family, 'x1')}/troubleshooting/hmscode/{code}"

# ------------------------------------------------------------------ HMS codes
# Source: Bambu Lab's public HMS wiki (https://wiki.bambulab.com/en/hms/home and the per-code pages, e.g.
# https://wiki.bambulab.com/en/x1/troubleshooting/hmscode/0300_0100_0001_0007,
# https://wiki.bambulab.com/en/x1/troubleshooting/hmscode/0700_2000_0002_0001,
# https://wiki.bambulab.com/en/x1/troubleshooting/hmscode/0700_6000_0002_0001,
# https://wiki.bambulab.com/en/h2s/troubleshooting/hmscode/0700_2000_0002_0009), checked line by line in December 2026
# against the list Bambu's own apps use (https://e.bambulab.com/query.php?lang=en). Wording is ours, shortened; the
# link printed with every code is the authority. AMS codes repeat per unit and slot: 0700_<unit>..._<slot> below are
# written for the first unit/slot and matched for any unit / slot by hms_lookup().
HMS = {
    "0300_0100_0001_0001": ("The heatbed temperature is abnormal; the heater may have a short circuit.",
        "Don't use the printer. Check the heatbed cable for damage; if it comes back the heatbed or AC board needs replacing (Bambu support)."),
    "0300_0100_0001_0002": ("The heatbed temperature is abnormal; the heater may have an open circuit, or its thermal switch may be open.",
        "Let it cool, then check the heatbed cable plugs and look for a broken wire. If it stays, contact Bambu support."),
    "0300_0100_0001_0003": ("The heatbed is over temperature.",
        "Turn the printer off and let it cool. Don't leave it running until the cause is found; if it comes back, contact Bambu support."),
    "0300_0100_0001_0005": ("A heatbed temperature control fault: the heating module may be damaged.",
        "Power off at once and leave it off. Bambu says to replace the AC board, following its wiki page."),
    "0300_0100_0001_0006": ("The heatbed temperature is abnormal; the sensor may have a short circuit.",
        "Power off, reseat the heatbed cable at both ends, look for damage. If it persists Bambu advises replacing the AC board first, then the heatbed."),
    "0300_0100_0001_0007": ("The heatbed temperature is abnormal; the sensor may have an open circuit (bed shows 0 C).",
        "The bed's sensor is not connected: reseat the heatbed cable at the bed and the board, check for a broken wire. Then the heatbed or its cable needs replacing."),
    "0300_0100_0001_000C": ("The heatbed has worked at full power for a long time; its temperature control may be faulty.",
        "Turn it off and let it cool. If it happens again, stop using the printer and contact Bambu support."),
    "0300_0100_0001_0008": ("Something went wrong while heating the bed; its heating parts may be broken.",
        "Switch it off and don't use it; contact Bambu support."),
    "0300_0100_0001_000A": ("The heatbed's temperature control is abnormal; the AC board may be broken.",
        "Switch it off and don't use it; contact Bambu support about the AC board."),
    "0300_0100_0001_000D": ("The heatbed's heating went wrong earlier and has to be checked before you print again.",
        "Follow Bambu's page for this code before printing."),
    "0300_0100_0001_000E": ("The mains voltage doesn't match the printer, so the heatbed is switched off.",
        "Don't use it until the voltage is checked; contact Bambu support."),
    "0300_0200_0001_0001": ("The nozzle temperature is abnormal: the heater may be short-circuited.",
        "Power off. Reseat the hotend heater cable at the toolhead board; replace the hotend heater (or whole hotend) if it repeats."),
    "0300_0200_0001_0002": ("The nozzle temperature is abnormal: the heater may be open-circuit.",
        "The heater is not connected or broken: reseat the hotend plug on the toolhead board; replace the heater/hotend if it stays."),
    "0300_0200_0001_0003": ("The nozzle temperature is abnormal: the heater is over temperature.",
        "Turn off and cool. Check the thermistor is fully pushed into the heater block; replace hotend if it keeps happening."),
    "0300_0200_0001_0005": ("A nozzle temperature control fault: the heating module may be damaged.",
        "Pull the plug at once, stop using the printer and contact Bambu support."),
    "0300_0200_0001_0006": ("The nozzle temperature is abnormal: the sensor may be short-circuited.",
        "Check the thermistor wires at the hotend for melted insulation; replace the thermistor / hotend."),
    "0300_0200_0001_0007": ("The nozzle temperature is abnormal: the sensor may be open-circuit.",
        "Reseat the hotend cable on the toolhead board; replace the thermistor / hotend if it persists."),
    "0300_0200_0001_0008": ("The nozzle can't reach its temperature; its silicone sock may be fitted badly.",
        "Let it cool, then check the silicone sock sits properly round the hotend."),
    "0300_0200_0001_0009": ("The nozzle temperature control is abnormal; the hotend may not be fitted.",
        "Power off, let it cool and check the hotend is fitted and its plug is in."),
    "0300_0300_0001_0001": ("The hotend cooling fan speed is too slow or stopped.",
        "Power off, look for filament strands or dust in the fan on the toolhead and clean it; check its plug; replace the fan if it still stops."),
    "0300_0300_0002_0002": ("The hotend cooling fan speed is slow.",
        "Clean the hotend fan; replace it if it is noisy or slow."),
    "0300_0400_0002_0001": ("The part cooling fan speed is too slow or stopped.",
        "Clean the part cooling fan (string often wraps round it); check the plug; replace the fan."),
    "0300_0600_0001_0001": ("Motor A has an open circuit (loose connector or broken wire).",
        "Power off, reseat the motor cable at the motor and the main board."),
    "0300_0900_0002_0001": ("The extruder motor is overloaded: the extruder may be clogged or filament stuck in the toolhead.",
        "Unload the filament and clear the clog (see 'Clogged nozzle')."),
    "0300_0900_0002_0002": ("Pushing filament takes too much force: the extruder may be clogged or filament stuck in the toolhead.",
        "Unload the filament and clear the clog (see 'Clogged nozzle')."),
    "0300_0900_0002_0003": ("The extruder isn't pushing filament properly: it may be clogged, or the filament is too thin and slips.",
        "Clear the clog (see 'Clogged nozzle') and check the filament."),
    "0300_0D00_0001_0003": ("The build plate is not placed properly.",
        "Put the plate on so it sits flat against the rear pins; clean dust/filament from under it."),
    "0300_0D00_0001_000B": ("The Z axis motor seems to be stuck when moving.",
        "Power off and look for anything caught on the Z sliders or Z belt wheels."),
    "0300_1000_0002_0001": ("The resonance frequency of the X axis is low; the timing belt may be loose.",
        "Check the X belt tension following Bambu's wiki page, then run calibration."),
    "0300_4000_0002_0001": ("Data transmission over the serial bus is abnormal.",
        "Usually a loose cable inside the printer: power off and reseat the toolhead cable; update firmware."),
    "0300_9000_0001_0007": ("The chamber is too hot.",
        "If the hotend is overheating or you see or smell smoke, pull the plug at once. Then follow Bambu's page for this code."),
    "0300_9100_0001_0005": ("A chamber heater fault: the heating module may be damaged.",
        "Pull the plug at once and leave it off. Bambu says to replace the AC board, following its wiki page."),
    "0500_0100_0003_0004": ("The microSD card is full: videos and timelapses can't be recorded.",
        "Copy off the timelapses you want, then delete old ones."),
    "0500_0100_0003_0005": ("The microSD card is read-only: videos and timelapses can't be recorded.",
        "Take the card out and check it on a computer. Cards often go read-only when they are wearing out: copy your files off, then replace it."),
    "0500_0100_0003_0006": ("The microSD card isn't formatted in a way the printer can read.",
        "Formatting erases the card. Copy off anything you want first, then format it in the printer (Settings > Storage > Format)."),
    "0500_0100_0003_0007": ("No microSD card detected.",
        "Insert a microSD card (FAT32 or exFAT)."),
    "0500_0200_0002_0001": ("Failed to connect to the internet / Bambu cloud.",
        "Check Wi-Fi (2.4 GHz only on most models), router, and that the printer is not in LAN-only mode if you expect cloud access."),
    "0500_0200_0002_0002": ("Failed to log in to the device (cloud).",
        "Re-bind the printer in Bambu Handy; check the printer's clock/time-zone and firmware."),
    "0500_0400_0001_0001": ("Failed to download the print job (network).",
        "Check Wi-Fi; send the job again, or copy it to the microSD card and print from there."),
    "0500_0400_0001_0002": ("Failed to report print state (network).", "Check Wi-Fi signal; the print continues."),
    "0500_0400_0001_0003": ("The print file is not available / damaged.", "Slice and send it again; check the microSD card."),
    "0700_2000_0002_0001": ("Filament has run out.",
        "Load a new spool in that slot and press Retry on the screen / app."),
    "0700_2000_0002_0002": ("The slot is empty.",
        "Insert the filament the job needs (the slot light is red) and press Retry."),
    "0700_2000_0002_0003": ("Filament may be broken inside the AMS.",
        "Open the AMS, unload the slot, remove the broken piece from the feeder/PTFE tube, trim the end square and reload."),
    "0700_2000_0002_0004": ("Filament may be broken in the toolhead.",
        "A broken piece is pressing the toolhead filament sensor: unload, open the toolhead cover/extruder and pull the piece out."),
    "0700_2000_0002_0005": ("Filament has run out and the old filament didn't purge properly.",
        "Check whether filament is stuck in the toolhead."),
    "0700_2000_0002_0007": ("The feed-out sensor is disconnected (poor connector contact).",
        "Power off, reseat the AMS cable and the feeder connectors."),
    "0700_2000_0002_0008": ("Feed-in sensor not responding (poor connector contact).",
        "Power off, reseat the AMS cable and the feeder connectors; update firmware."),
    "0700_2000_0002_0009": ("Failed to extrude; the extruder may be clogged or the filament too thin so the extruder slips.",
        "Do a cold pull / clean the extruder gears; check the filament diameter; see 'Clogged nozzle'."),
    "0700_2000_0002_0012": ("Feeder motor overloaded, cannot turn the spool.",
        "The spool is tangled or stuck: unload, unwind/re-wind a few turns, check cardboard spools aren't rubbing (use spool adapter rings)."),
    "0700_6000_0002_0001": ("The slot is overloaded: filament tangled or spool stuck.",
        "Untangle the spool, check it rotates freely in the AMS, then Retry."),
    "0700_0100_0001_0001": ("The assist motor has slipped: its wheel may be worn, or the filament is too thin.",
        "Check for stuck or thin filament, then switch the printer off and on."),
    "0700_0100_0002_0002": ("The assist motor is overloaded: filament tangled or stuck.",
        "Untangle; check filament path; Retry."),
    "0700_0200_0001_0001": ("The part that measures how much filament has moved may be faulty.",
        "Power off and push the AMS cable back in at both ends. If it comes back, contact Bambu support."),
    "0700_0200_0002_0002": ("The part that measures how much filament has moved gives no signal; its plug may be loose.",
        "Power off and push the AMS cable back in at both ends. If it comes back, contact Bambu support."),
    "0700_4000_0002_0001": ("The filament buffer's position signal is lost: its cable or sensor may be faulty.",
        "Power off and check the cable at the filament buffer."),
    "0700_8000_0001_0003": ("The drying heater has a short circuit (damaged wire or heater).",
        "Unplug the AMS and its power adapter, don't use drying, and contact Bambu support."),
    "0700_8100_0001_0003": ("The second drying heater has a short circuit (damaged wire or heater).",
        "Unplug the AMS and its power adapter, don't use drying, and contact Bambu support."),
    "0700_4500_0002_0001": ("The filament cutter sensor isn't working properly.",
        "Power off and check the cutter sensor's plug in the toolhead."),
    "0C00_0100_0001_0001": ("The Micro Lidar camera is offline.",
        "Power off, reseat the lidar cable in the toolhead; clean the lidar window. Replace the lidar if it stays."),
    "0C00_0100_0001_0003": ("Micro Lidar: synchronisation problem / not working.", "Update firmware; power-cycle; reseat the cable."),
    "0C00_0100_0001_0004": ("Micro Lidar lens seems dirty.",
        "Wipe the lidar window gently with a lint-free cloth and a little isopropyl alcohol."),
    "0C00_0100_0001_0005": ("Micro Lidar parameter is abnormal.",
        "Contact Bambu support."),
    "0C00_0100_0001_000A": ("Micro Lidar LED may be broken.", "Contact Bambu support; print without first-layer inspection meanwhile."),
    "0C00_0300_0002_0001": ("The first-layer check could not read this filament well (too little laser reflection).",
        "The first-layer inspection may be wrong for this material; look at the first layer yourself."),
    "0C00_0300_0002_000C": ("The build plate marker (QR) was not detected.",
        "Make sure the plate is in place, the marker isn't covered or dirty, and the lidar window is clean."),
    "0C00_0300_0003_0008": ("Possible spaghetti (print came loose) detected.",
        "Check the print; clean the plate with dish soap and water for better grip; use glue on smooth PEI for PETG/TPU."),
    "1200_1000_0002_0002": ("The slot's motor is overloaded: filament tangled or stuck.", "Untangle the spool, check it turns freely, then press Retry."),
    "1200_2000_0002_0001": ("Filament has run out.", "Load filament in that slot and press Retry."),
    "1200_2000_0002_0002": ("The slot is empty.", "Load filament in that slot and press Retry."),
    "1200_2000_0002_0003": ("Filament may be broken in the tube.", "Pull the tube off, remove the broken piece, trim the end and load it again."),
    "1200_2000_0002_0004": ("Filament may be broken in the toolhead.", "Unload and remove the broken piece from the toolhead."),
    "1200_2000_0002_0005": ("Filament has run out and the old filament didn't clear properly.", "Check whether filament is stuck in the toolhead."),
    "1200_2000_0002_0006": ("Failed to push filament out; the extruder may be clogged or the filament too thin.", "See 'Clogged nozzle'; check the filament."),
    "1200_7000_0002_0001": ("Failed to pull the filament back out: a clog or a broken piece in the extruder.", "Check for a blob or bent end in the toolhead and the tube."),
    "1200_8000_0002_0001": ("Filament may be tangled or stuck.", "Untangle the spool, check it turns freely, then press Retry."),
}
MODULES = {"0300": "the printer's motion/heater system", "0500": "the main board (storage, network, files)",
           "0700": "the AMS", "1200": "the AMS lite", "0C00": "the Micro Lidar / camera", "0800": "the toolhead",
           "1800": "the AMS HT", "07FF": "the outside spool", "07FE": "the outside spool", "18FF": "the outside spool", "12FF": "the outside spool"}
SLOTTED = {"0700": ("20", "60"), "1200": ("10", "20", "70", "80")}      # in these groups the second digit is the slot, 0 to 3
STOP_NOW = ("0300_0100_0001_0005", "0300_0200_0001_0005", "0300_9100_0001_0005", "0300_9000_0001_0007", "0300_806E", "0300_806F")    # Bambu: power off at once

def hms_code(attr, code):
    return f"{attr >> 16 & 0xFFFF:04X}_{attr & 0xFFFF:04X}_{code >> 16 & 0xFFFF:04X}_{code & 0xFFFF:04X}"

def hms_lookup(c):
    """(meaning, fix, where) for a code string like 0701_2100_0002_0003 (AMS B, slot 2), or None. Only codes Bambu
    documents as the same fault on another AMS or slot are matched; a near miss would give the wrong advice."""
    c = c.upper().replace("-", "_"); p = c.split("_")
    if len(p) != 4: return None
    u = re.fullmatch(r"(07|18)0([0-7])", p[0]); where = ""; base = c
    if p[0] in ("07FF", "07FE", "18FF") and p[1:] in (["2000", "0002", "0001"], ["2000", "0002", "0002"], ["6000", "0002", "0001"]): base, where = "0700_" + c[5:], "the outside spool"
    elif u or p[0] == "1200":
        fam = "0700" if u else "1200"; g, slot = p[1][0] + "0", p[1][1]
        where = "AMS lite" if not u else ("AMS HT " if u.group(1) == "18" else "AMS ") + "ABCDEFGH"[int(u.group(2))]
        if g in SLOTTED[fam] and slot in "0123" and p[1][2:] == "00":
            base = f"{fam}_{g}00_{p[2]}_{p[3]}"; where += "" if u and u.group(1) == "18" else f", slot {int(slot) + 1}"
        else: base = f"{fam}_{c[5:]}"
        if base[5:9] == "4500": where = ""                       # the cutter sits in the toolhead, not in the AMS
    return HMS[base] + (where,) if base in HMS else None

def is_heat(c): return bool(re.match(r"0300_(01|02|9[0-3])\w\w_0001|(07|18)0\d_(80|81|94|95)00_0001", c))

HEATER_SAFETY = ("SAFETY: switch off, pull the plug out of the wall and let it cool before you touch anything; on many models the bed runs on mains voltage. "
                 "Don't leave the printer running alone until this is fixed.")

def first_sentence(t): return re.split(r"(?<=[a-z)'])[.:;] ", t)[0].rstrip(".")
def explain_hms(c, family="x1"):
    """One error code in plain words. Returns True for a fault, False for a notice (Bambu's third group: 1 fatal, 2 serious, 3 and 4 notices)."""
    r = hms_lookup(c); sev = c[10:14]; fault = sev not in ("0003", "0004"); tell = found if fault else warn
    if r:
        meaning, fix, where = r
        tell(f"HMS {c}: {where + ': ' if where else ''}{meaning}")
        what = f"{where + ': ' if where else ''}{first_sentence(meaning)}"; todo = first_sentence(fix)
    else:
        part = MODULES.get(c[:4]) or ("the AMS" if re.match(r"070[0-7]", c) else "the AMS HT" if re.match(r"180[0-7]", c) else "an unknown part")
        tell(f"HMS {c}: not in Unbrick's table; it concerns {part}.")
        what, todo = f"the printer reports code {c}", "open Bambu's page for that code (the link above)"
    if c in STOP_NOW: worst(0, what, "pull the plug out of the wall now and leave it off until the fault is fixed")
    elif is_heat(c): worst(1, what, "switch off, pull the plug and let it cool before you touch anything, then follow the steps above")
    else: worst({"0001": 3, "0002": 4}.get(sev, 7), what, todo[0].lower() + todo[1:] if todo[1:2].islower() else todo)
    if is_heat(c): note(HEATER_SAFETY)          # first, before any advice to touch it
    if r: note(f"What to do: {fix}")
    note(f"Bambu's page for this code: {wiki_url(c, family)}")
    return fault

# print_error is a short form of the same codes: 0x0300400C -> 0300_400C
PRINT_ERRORS = {
    "0300_400C": "The print was cancelled.", "0500_4003": "The print stopped because the printer couldn't read the file. Slice and send it again.",
    "0700_8010": "AMS assist motor overloaded.", "0700_8003": "AMS failed to pull back the filament.",
    "0700_8005": "AMS failed to feed the filament.", "0500_C010": "The microSD card failed to write / read.",
    "0300_8009": "Heatbed temperature malfunction.", "0500_4002": "Unsupported print file path or name.",
    "0300_806E": "The nozzle's heating went wrong and may be damaged. Pull the plug now and stop using the printer.",
    "0300_806F": "The heatbed heated up in a way it shouldn't and may be damaged. Pull the plug now and stop using the printer.",
}

# ------------------------------------------------------------------ 1 find
def parse_ssdp(data, addr):
    """Bambu NOTIFY/HTTP-style broadcast -> dict(ip, serial, model, name, ...) or None."""
    try: text = data.decode("utf-8", "replace")
    except Exception: return None
    if "bambu" not in text.lower() or text.startswith("M-SEARCH"): return None      # our own question comes back to us too
    h = {}
    for line in text.splitlines()[1:]:
        if ":" in line: k, v = line.split(":", 1); h[k.strip().lower()] = v.strip()
    code = h.get("devmodel.bambu.com", "")
    if not code and not h.get("usn"): return None                                   # not a printer saying who it is
    return dict(ip=h.get("location") or addr[0], serial=h.get("usn", ""), model_code=code,
                model=MODELS.get(code, (code or "unknown", "x1"))[0], family=MODELS.get(code, ("", "x1"))[1],
                name=h.get("devname.bambu.com", ""), firmware=h.get("devversion.bambu.com", ""),
                connect=h.get("devconnect.bambu.com", ""), bind=h.get("devbind.bambu.com", ""))

def discover(seconds=6, want=None):
    """Listen for the broadcasts Bambu printers send every few seconds, and ask for them (M-SEARCH). Stops early once the
    wanted address has answered, or 2 seconds after the first printer (others answer at about the same time)."""
    seen = {}; socks = []
    for port in (2021, 1990):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                try: s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
                except OSError: pass
            s.bind(("", port)); s.setblocking(False)
            try:
                mreq = struct.pack("4s4s", socket.inet_aton("239.255.255.250"), socket.inet_aton("0.0.0.0"))
                s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
            except OSError: pass
            socks.append(s)
        except OSError: pass
    try:
        q = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); q.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        msg = b"M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1990\r\nMAN: \"ssdp:discover\"\r\nMX: 3\r\nST: urn:bambulab-com:device:3dprinter:1\r\n\r\n"
        for dst in (("239.255.255.250", 1990), ("255.255.255.255", 2021)):
            try: q.sendto(msg, dst)
            except OSError: pass
        socks.append(q); q.setblocking(False)
    except OSError: pass
    end = time.time() + seconds
    import select
    while time.time() < end and socks:
        r, _, _ = select.select(socks, [], [], 0.5)
        for s in r:
            try: data, addr = s.recvfrom(4096)
            except OSError: continue
            d = parse_ssdp(data, addr)
            if d and d["ip"] not in seen:
                seen[d["ip"]] = d
                if want is None: end = min(end, time.time() + 2)
                elif d["ip"] == want: end = 0
    for s in socks: s.close()
    return list(seen.values())

# ------------------------------------------------------------------ 2 MQTT 3.1.1 (just what's needed)
def _rlen(n):
    out = b""
    while True:
        b = n % 128; n //= 128
        out += bytes([b | (0x80 if n else 0)])
        if not n: return out
def _str(s): s = s.encode() if isinstance(s, str) else s; return struct.pack(">H", len(s)) + s

class MQTTError(Exception): pass

def cert_cn(der):
    """Subject common name from a DER certificate (Bambu printers put their serial number there). Last CN = subject."""
    i, cn = 0, ""
    while True:
        i = der.find(b"\x06\x03\x55\x04\x03", i)
        if i < 0: return cn
        j = i + 5
        if j + 2 <= len(der) and der[j] in (0x0C, 0x13, 0x16) and der[j + 1] < 0x80:
            cn = der[j + 2:j + 2 + der[j + 1]].decode("utf-8", "replace")
        i = j

class MQTT:
    CONNACK = {1: "the printer refused the protocol version", 2: "the printer refused the client name",
               3: "the printer's MQTT service is unavailable (LAN mode may be off)",
               4: "the access code is wrong", 5: "the access code is wrong (not authorised)"}
    def __init__(self, ip, code, port=MQTT_PORT, timeout=8):
        # Bambu printers use a certificate they sign themselves, so it can't be checked against a public authority.
        # We accept it for THIS connection only, to the address you gave or that the printer broadcast, and show its
        # fingerprint. Nothing is stored.
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE
        raw = socket.create_connection((ip, port), timeout)
        self.s = ctx.wrap_socket(raw, server_hostname=None); self.s.settimeout(timeout); self.buf = b""
        der = self.s.getpeercert(binary_form=True) or b""
        self.fingerprint = hashlib.sha256(der).hexdigest(); self.cn = cert_cn(der)
        cid = "unbrick-" + os.urandom(4).hex()
        vh = _str("MQTT") + bytes([4, 0xC2]) + struct.pack(">H", 60)
        pl = _str(cid) + _str("bblp") + _str(code)
        self._send(0x10, vh + pl); del code, pl
        t, body = self._read()
        if t != 0x20 or len(body) < 2: raise MQTTError("the printer didn't answer the login")
        if body[1]: raise MQTTError(self.CONNACK.get(body[1], f"the printer refused the login (code {body[1]})"))
        self.pid = 1
    def _send(self, h, body): self.s.sendall(bytes([h]) + _rlen(len(body)) + body)
    def _need(self, n):
        while len(self.buf) < n:
            d = self.s.recv(65536)
            if not d: raise MQTTError("the printer closed the connection")
            self.buf += d
    def _read(self):
        self._need(2); mult, n, i = 1, 0, 1
        while True:
            self._need(i + 1); b = self.buf[i]; n += (b & 0x7F) * mult; mult *= 128; i += 1
            if not b & 0x80: break
        self._need(i + n); h, body = self.buf[0], self.buf[i:i + n]; self.buf = self.buf[i + n:]
        return h & 0xF0, ((h, body) if h & 0xF0 == 0x30 else body)
    def subscribe(self, topic):
        self.pid += 1; self._send(0x82, struct.pack(">H", self.pid) + _str(topic) + b"\x00")
        while True:
            t, b = self._read()
            if t == 0x90:
                if len(b) >= 3 and b[2] == 0x80: raise MQTTError("the printer refused the status subscription (wrong serial number?)")
                return
    def publish(self, topic, obj): self._send(0x30, _str(topic) + json.dumps(obj).encode())
    def messages(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            self.s.settimeout(max(0.1, end - time.time()))
            try: t, b = self._read()
            except (socket.timeout, ssl.SSLError): return
            if t == 0x30:
                h, body = b; tl = struct.unpack(">H", body[:2])[0]; off = 2 + tl + (2 if h & 0x06 else 0)
                try: yield body[2:2 + tl].decode(), json.loads(body[off:].decode("utf-8", "replace"))
                except ValueError: continue
    def close(self):
        try: self._send(0xE0, b""); self.s.close()
        except OSError: pass

def merge(a, b):
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(a.get(k), dict): merge(a[k], v)
        else: a[k] = v
    return a

def get_status(ip, serial, code, seconds=10):
    m = MQTT(ip, code)
    if not serial:
        if not re.fullmatch(r"[0-9A-Z]{10,20}", m.cn or ""): m.close(); raise MQTTError("the printer's serial number is unknown: type it (Settings > Device on the printer)")
        serial = m.cn; note(f"Read the printer's serial number from its certificate: {serial}")
    note(f"Connected securely. The printer's own certificate (fingerprint {m.fingerprint[:16]}...) was accepted for this connection only.")
    m.subscribe(f"device/{serial}/report")
    m.publish(f"device/{serial}/request", {"pushing": {"sequence_id": "0", "command": "pushall"}})
    m.publish(f"device/{serial}/request", {"info": {"sequence_id": "1", "command": "get_version"}})
    st, info = {}, None
    end = time.time() + seconds
    for topic, msg in m.messages(seconds):
        if "print" in msg: merge(st, msg["print"])
        if "info" in msg and msg["info"].get("module"): info = msg["info"]
        if "gcode_state" in st and "hms" in st and info: break
        if time.time() > end: break
    m.close()
    return st, info

# ------------------------------------------------------------------ explaining the status
STATES = {"IDLE": "idle, ready to print", "RUNNING": "printing", "PAUSE": "paused (often by an error: see below)",
          "FINISH": "finished the last print", "FAILED": "the last print failed or was stopped", "PREPARE": "preparing a print",
          "SLICING": "slicing", "INIT": "starting up"}
def num(v):
    try: return float(v)
    except (TypeError, ValueError): return None
def fan_pct(v):
    v = num(v); return None if v is None else round(v / 15 * 100)   # Bambu reports fans as 0..15

def check_heaters(st, family="x1"):
    bad = 0; seen = 0
    for name, cur, tgt, hi in (("Nozzle", "nozzle_temper", "nozzle_target_temper", 355 if family in ("h2", "h2s") else 325), ("Bed", "bed_temper", "bed_target_temper", 125)):
        c, t = num(st.get(cur)), num(st.get(tgt))
        if c is None: continue
        seen += 1; note(f"{name}: {c:.0f} C (asked for {t or 0:.0f} C)")
        if c <= 1 and (t or 0) > 0: found(f"{name} reads {c:.0f} C while heating: the sensor is unplugged or broken (see the HMS codes)."); bad += 1; worst(1, f"the {name.lower()} temperature sensor is unplugged or broken", "switch off, pull the plug and let it cool, then check the sensor's cable")
        elif c <= 1:
            worst(5, f"the {name.lower()} temperature sensor may be unplugged", "don't start a print until its cable is checked")
            warn(f"{name} reads {c:.0f} C with heating off. Unless the room is freezing, its sensor is probably unplugged or broken; don't start a print before checking.")
        elif c > hi: found(f"{name} at {c:.0f} C is over its normal limit: switch the printer off at the wall and let it cool."); bad += 1; worst(0, f"the {name.lower()} is far too hot ({c:.0f} C)", "pull the plug out of the wall now and leave it off")
        elif t and c - t > 15:
            worst(2, f"the {name.lower()} is hotter than asked", "watch it: if the temperature keeps rising, switch off at the wall")
            warn(f"{name} is {c - t:.0f} C hotter than asked: it may be cooling down, or the heater is stuck on. If it keeps rising, switch off at the wall.")
        elif t and t > 0 and abs(c - t) > 15: warn(f"{name} is {abs(c - t):.0f} C away from its target: still heating, or a heater/cable problem if it stays there.")
        elif not t and c > 60:
            worst(2, f"the {name.lower()} is {c:.0f} C with heating off", "check again in 5 minutes; if it isn't cooling down, switch off at the wall")
            warn(f"{name} is {c:.0f} C with heating off: still cooling, or a stuck heater: if it keeps rising, switch off at the wall.")
    if not seen: warn("the printer didn't report its temperatures, so the heaters were not checked")
    ch = num(st.get("chamber_temper"))
    if ch is not None and ch > 0: note(f"Chamber: {ch:.0f} C" + (" (X1/P1S: over 45 C, open the door/lid for PLA)" if ch > 45 else ""))
    return bad

def check_job(st):
    g = st.get("gcode_state", "?")
    note(f"State: {STATES.get(g, g)}" + (f", {st.get('mc_percent', 0)}% done, {st.get('mc_remaining_time', 0)} min left, layer {st.get('layer_num', '?')}/{st.get('total_layer_num', '?')}" if g in ("RUNNING", "PAUSE") else ""))
    if st.get("subtask_name"): note(f"Job: {st['subtask_name']}")
    fans = [(n, fan_pct(st.get(k))) for n, k in (("part cooling", "cooling_fan_speed"), ("aux", "big_fan1_speed"), ("chamber", "big_fan2_speed"), ("hotend", "heatbreak_fan_speed"))]
    note("Fans: " + (", ".join(f"{n} {p}%" for n, p in fans if p is not None) or "not reported"))
    hb, nt = fan_pct(st.get("heatbreak_fan_speed")), num(st.get("nozzle_temper"))
    bad = 0
    if hb == 0 and nt and nt > 60: found("The hotend fan is stopped while the nozzle is hot: clean or replace it (heat creep causes clogs)."); bad += 1; worst(3, "the hotend fan has stopped while the nozzle is hot", "stop the print, let it cool, then clean the fan or replace it")
    if "sdcard" in st and not st["sdcard"]: warn("No microSD card seen. Timelapses, LAN printing and offline firmware need one.")
    w = st.get("wifi_signal")
    if w:
        dbm = num(str(w).replace("dBm", ""))
        note(f"Wi-Fi signal: {w}" + (" (weak: move the router closer or use 2.4 GHz)" if dbm is not None and dbm < -70 else ""))
    pe = st.get("print_error") or 0
    if pe:
        c = f"{pe >> 16 & 0xFFFF:04X}_{pe & 0xFFFF:04X}"
        if c == "0300_400C": note("The last print was cancelled (not a fault)."); return bad
        found(f"Print error {c}: {PRINT_ERRORS.get(c, 'see Bambu wiki')}  ({HMS_HOME}, search {c})"); bad += 1
        if c in STOP_NOW: worst(0, first_sentence(PRINT_ERRORS[c]), "pull the plug out of the wall now and leave it off until the fault is fixed")
        elif c == "0300_8009": worst(1, "the heatbed's heating went wrong", "switch off, pull the plug and let it cool before you touch anything")
        else: worst(4, f"the last print stopped with error {c}" + (f": {first_sentence(PRINT_ERRORS[c])}" if c in PRINT_ERRORS else ""), "press Retry on the printer; if it repeats, look that code up on Bambu's page above")
    return bad

# Bambu Studio's own code (AMSItem.cpp) shows under 20% humidity as level 5 and over 80% as level 1.
HUMID = {5: "dry (good)", 4: "fairly dry", 3: "getting damp", 2: "damp: change the desiccant", 1: "wet: dry the desiccant and filament"}
def check_ams(st):
    a = st.get("ams") or {}; units = a.get("ams") or []
    if not units: note("No AMS connected (or the printer didn't report one)."); return 0
    bad = 0; now = a.get("tray_now")
    for u in units:
        uid = int(num(u.get("id")) or 0); letter = "ABCD"[uid] if uid < 4 else str(uid)
        h = int(num(u.get("humidity")) or 0)   # Bambu's 5 (dry) .. 1 (wet) level
        raw = u.get("humidity_raw")
        note(f"AMS {letter}: " + (f"humidity level {h} = {HUMID[h]}" if h in HUMID else "humidity not reported") + (f" ({raw}% RH)" if raw else "") + (f", {u['temp']} C" if u.get("temp") else ""))
        if h in (1, 2): warn(f"AMS {letter} is damp: swap/dry the desiccant packs (or rechargeable desiccant) and dry wet filament (PLA 50 C, PETG 65 C, 6-8 h).")
        for t in u.get("tray") or []:
            tid = int(num(t.get("id")) or 0); gid = uid * 4 + tid
            if not t.get("tray_type"): note(f"   slot {tid + 1}: empty"); continue
            rem = num(t.get("remain")); col = (t.get("tray_color") or "")[:6]
            note(f"   slot {tid + 1}: {t.get('tray_sub_brands') or t['tray_type']}" + (f" #{col}" if col else "") + (f", {rem:.0f}% left" if rem is not None and rem >= 0 else "") + ("  <- loaded now" if str(gid) == str(now) else ""))
            if rem is not None and 0 <= rem < 10: warn(f"   AMS {letter} slot {tid + 1} is nearly empty.")
    return bad

def check_hms(st, family):
    if "hms" not in st: warn("The printer didn't send its error list, so its errors were NOT checked. Run Check again."); return 0
    lst = st.get("hms") or []
    if not lst: note("No errors reported by the printer."); return 0
    codes = list(dict.fromkeys(hms_code(int(e.get("attr", 0)), int(e.get("code", 0))) for e in lst))
    codes.sort(key=lambda c: (c not in STOP_NOW, not is_heat(c), c[10:14]))           # what could be dangerous comes first
    return sum([explain_hms(c, family) for c in codes])

# ------------------------------------------------------------------ common fixes (explained, never done)
FIXES = {
    "clog": ("Clogged nozzle", [
        "Signs: thin or no lines, clicking extruder, HMS 'failed to extrude'.",
        "Unload filament, heat the nozzle to 250 C (Bambu Studio > Device > nozzle temperature). It burns: keep your fingers away and stay with it.",
        "Cold pull: push PLA in by hand, cool to 90 C, pull it out firmly; repeat until the tip comes out clean. Set the heater back to 0 when done.",
        "Or poke the nozzle with Bambu's unclogging pin tool from the accessory box.",
        "Still blocked: swap the hotend (X1/P1: two clips; A1: quick-swap lever), see wiki.bambulab.com 'nozzle clog'."]),
    "heat": ("Heatbed / nozzle temperature anomalies", [
        HEATER_SAFETY,
        "Reads 0 C or -1 C: sensor unplugged/broken. Reads very high at room temperature: sensor shorted.",
        "Then reseat the cable (bed: under the plate cover; nozzle: toolhead board), look for pinched wires.",
        "Bed problems: Bambu advises checking/replacing the AC board first. Nozzle: replace the hotend.",
        "The wiki page printed next to each HMS code has the exact steps and part numbers."]),
    "ams": ("AMS feed / retraction failures", [
        "Cut the filament end at an angle, straight (no bends), and reload.",
        "Check spools turn freely: cardboard spools need adapter rings; tangled spools must be re-wound.",
        "Follow the PTFE tube from AMS to the toolhead: no kinks, both ends fully pushed in.",
        "Failed to pull back: a blob or swollen tip is stuck in the toolhead; remove it, check the cutter.",
        "Damp filament swells and snaps: check the humidity level above and dry it."]),
    "lidar": ("First layer / lidar", [
        "Clean the plate (dish soap and warm water; textured PEI: no glue).",
        "Choose the correct plate type in the slicer; place the plate against the rear pins.",
        "Wipe the lidar window (X1) with a lint-free cloth; run Calibration > Lidar / bed levelling.",
        "A1 / P1 have no lidar: run auto bed levelling and Z-offset calibration instead."]),
    "sd": ("microSD card not found / abnormal", [
        "Use a good microSD card; 32 GB or bigger is fine. FAT32 (up to 32 GB) or exFAT (bigger).",
        "Formatting erases the card: copy your files off first. Then format it in the printer: Settings > Storage > Format (best), or on a computer:",
        "   Mac: Disk Utility > card > Erase > 'MS-DOS (FAT)' (<=32 GB) or 'ExFAT'.   Windows: right-click > Format > exFAT/FAT32.",
        "Timelapses fill the card: delete the timelapse folder contents (Unbrick's Fix measures it).",
        "If the card fails again after formatting, replace it (cards wear out from timelapses)."]),
    "wifi": ("Wi-Fi / LAN-only mode", [
        "Most Bambu printers use 2.4 GHz Wi-Fi only; WPA3-only routers and hidden SSIDs cause trouble.",
        "LAN-only mode (Settings > Network / WLAN > 'LAN Only') stops cloud and Handy, but Bambu Studio on the same network still works.",
        "This doctor needs 'LAN mode' / 'LAN Only liveview' style access: on newer firmware also turn on 'Developer mode' if the LAN code is refused.",
        "The access code changes if you toggle LAN mode; read it again from the screen."]),
}
def explain_fix(k):
    t, lines = FIXES[k]; say(f"  {t}:")
    for l in lines: say(f"     {l}")

# ------------------------------------------------------------------ card and firmware (computer side)
def fs_type(path):
    try:
        if OS == "Darwin":
            o = subprocess.run(["diskutil", "info", path], capture_output=True, text=True, timeout=20).stdout
            m = re.search(r"File System Personality:\s*(.+)", o); return m.group(1).strip() if m else ""
        if OS == "Linux":
            return subprocess.run(["findmnt", "-n", "-o", "FSTYPE", "--target", path], capture_output=True, text=True, timeout=20).stdout.strip()
        o = subprocess.run(["powershell", "-NoProfile", "-Command", f"(Get-Volume -FilePath '{path}').FileSystem"], capture_output=True, text=True, timeout=30).stdout
        return o.strip()
    except Exception: return ""

def looks_like_bambu_card(p):
    try: names = set(os.listdir(p))
    except OSError: return False
    return bool(names & {"timelapse", "verify_job"}) or {"model", "cache"} <= names or any(n.endswith(".gcode.3mf") for n in names)

def find_cards():
    roots = {"Darwin": ["/Volumes/*"], "Linux": ["/media/*/*", "/run/media/*/*", "/media/*"]}.get(OS, [f"{c}:\\" for c in "DEFGHIJKLMNOPQRSTUVWXYZ"])
    out = []
    for r in roots:
        for p in glob.glob(r):
            if os.path.isdir(p) and os.path.abspath(p) != os.path.abspath(STICK) and looks_like_bambu_card(p): out.append(p)
    return out

def dir_size(p):
    t = 0
    for root, _, files in os.walk(p):
        for f in files:
            try: t += os.path.getsize(os.path.join(root, f))
            except OSError: pass
    return t

def gb(n): return f"{n / 1e9:.1f} GB"

def check_card(card):
    fs = fs_type(card); du = shutil.disk_usage(card)
    note(f"Card {card}: {fs or 'format unknown'}, {gb(du.free)} free of {gb(du.total)}")
    bad = 0
    if fs and not re.search(r"fat|msdos|vfat|exfat", fs, re.I):
        found(f"The card is {fs}: Bambu printers read FAT32 or exFAT only. Copy your files off it, then format it in the printer: Settings > Storage > Format."); bad += 1
    if fs and re.search(r"fat32|vfat|msdos", fs, re.I) and du.total > 34e9:
        warn("FAT32 on a card bigger than 32 GB: works on some firmware; exFAT is safer.")
    tl = os.path.join(card, "timelapse")
    if os.path.isdir(tl):
        s = dir_size(tl); note(f"Timelapse folder: {gb(s)}")
        if s > du.total * 0.5 or du.free < 1e9: warn("Timelapses take most of the card: copy the ones you want to keep, then delete the rest.")
    if du.free < 500e6: found("Less than 500 MB free: prints sent over LAN and firmware updates will fail."); bad += 1
    return bad

# Bambu's offline firmware downloads (bambulab.com/en/support/firmware-download) are zip files named after the model
# and version, e.g. "X1C_offline_firmware_01.08.02.00.zip" or "offline-ota-p1_v01.07.00.00-....zip"; inside is the
# image the printer looks for. We only accept files whose name names a Bambu model and a 01.xx.xx.xx version.
FW_NAME = re.compile(r"(?i)^(?=(?:.*[^a-z0-9])?(x1e|x1c|x1|p1p|p1s|p1|a1[-_ ]?mini|a1|h2d|h2s|p2s|n1|n2s|c11|c12|c13|o1d)(?![a-z0-9]))(?=.*\d{2}\.\d{2}\.\d{2}\.\d{2}).*\.(zip|bin|img)$")

def fw_family(name):
    """Which printer family a firmware file is for, from its name ('' if unclear)."""
    m = FW_NAME.match(name); t = re.sub(r"[-_ ]", "", m.group(1).lower()) if m else ""
    return {"x1e": "x1e", "x1c": "x1", "x1": "x1", "c13": "x1e", "p1p": "p1", "p1s": "p1", "p1": "p1", "c11": "p1", "c12": "p1", "a1mini": "a1mini", "n1": "a1mini",
            "a1": "a1", "n2s": "a1", "h2d": "h2", "o1d": "h2", "h2s": "h2s", "p2s": "p2s"}.get(t, "")

def find_firmware():
    dl = os.path.join(os.environ.get("UNBRICK_HOME") or os.path.expanduser("~"), "Downloads")
    return sorted((p for p in glob.glob(os.path.join(dl, "*")) if FW_NAME.match(os.path.basename(p))), key=os.path.getmtime, reverse=True)

def lay_out_firmware(f, card):
    base = os.path.basename(f)
    if not FW_NAME.match(base): raise Stop(f"{base} doesn't look like Bambu's offline firmware (model name and a 01.xx.xx.xx version). Download it from https://bambulab.com/en/support/firmware-download")
    if not os.path.isdir(card): raise Stop(f"Card {card} not found.")
    need = os.path.getsize(f) * 3
    if shutil.disk_usage(card).free < need: raise Stop("Not enough free space on the card for the firmware: delete old timelapses first.")
    with open(f, "rb") as fh: h = hashlib.sha256(fh.read()).hexdigest()
    note(f"{base}: SHA-256 {h}  (compare with the checksum on Bambu's download page if it shows one)")
    if base.lower().endswith(".zip"):
        if not zipfile.is_zipfile(f): raise Stop("The zip is damaged or incomplete: download it again from Bambu's site.")
        with zipfile.ZipFile(f) as z:
            bad = z.testzip()
            if bad: raise Stop(f"The zip is damaged ({bad}): download it again from Bambu's site.")
            for n in z.namelist():
                if n.startswith("/") or ".." in n.split("/") or n.endswith("/"): continue
                if n.startswith("__MACOSX"): continue
                dst = os.path.join(card, os.path.basename(n))
                if os.path.exists(dst): os.replace(dst, dst + time.strftime(".before-%Y%m%d-%H%M%S"))     # never overwrite something on the card
                with z.open(n) as a, open(dst, "wb") as b: shutil.copyfileobj(a, b); b.flush(); os.fsync(b.fileno())
                with z.open(n) as a, open(dst, "rb") as b:
                    if hashlib.sha256(a.read()).digest() != hashlib.sha256(b.read()).digest(): raise Stop("The copy on the card doesn't match: the card may be failing. Don't use it for the update.")
                fixed(f"put {os.path.basename(n)} on the card's top folder")
    else:
        dst = os.path.join(card, base)
        if os.path.exists(dst): os.replace(dst, dst + time.strftime(".before-%Y%m%d-%H%M%S"))
        shutil.copy2(f, dst)
        with open(dst, "rb") as fh:
            if hashlib.sha256(fh.read()).hexdigest() != h: raise Stop("The copy on the card doesn't match: the card may be failing. Don't use it for the update.")
        fixed(f"put {base} on the card's top folder")
    log(f"firmware {base} sha256 {h} -> {card}")
    note("Eject the card safely, put it in the printer, then on the printer: Settings > Firmware > update from SD / offline update.")
    note("Follow any readme inside Bambu's download: some models want the file renamed or in a folder; that note wins over this one.")

# ------------------------------------------------------------------ access code
def read_code():
    c = os.environ.pop("BAMBU_ACCESS_CODE", "") or ""
    if not c and not sys.stdin.isatty():
        try: c = sys.stdin.readline().strip()
        except Exception: c = ""
    elif not c:
        import getpass
        try: c = getpass.getpass("  Type the access code shown on the printer (Settings > WLAN / Network > Access code): ").strip()
        except Exception: c = ""
    return c

# ------------------------------------------------------------------ the doctor
def scan(ip=None, serial=None):
    problems = 0; FOUND.clear()
    step(1, "find", "every Bambu printer announces itself on the home network every few seconds (UDP ports 1990 and 2021); we listen for that.")
    say("  Listening for up to 6 seconds ...")
    printers = discover(int(os.environ.get("BAMBU_LISTEN") or 6), ip)
    for p in printers: note(f"Found {p['model']}" + (f" '{p['name']}'" if p["name"] else "") + f" at {p['ip']}" + (f", firmware {p['firmware']}" if p["firmware"] else ""))
    pr = next((p for p in printers if p["ip"] == ip), None) if ip else (printers[0] if printers else None)
    if not printers and not ip:
        found("No Bambu printer answered. Is it on, on the same Wi-Fi as this computer (not a guest network)?")
        note("If it is, type the printer's IP address in the box. It's on the printer's screen: Settings > WLAN / Network.")
        if OS == "Darwin": note("On a newer Mac, also allow Unbrick in System Settings > Privacy & Security > Local Network.")
        worst(0, "no Bambu printer was found, so nothing was checked", "switch it on, check it's on the same Wi-Fi as this computer, then type its IP address and try again"); return 1
    if len(printers) > 1 and not ip: warn(f"{len(printers)} printers found; checking {pr['ip']}. Type an IP to pick another.")
    known = bool(pr and pr["model_code"] in MODELS); x1e = bool(pr and pr["model_code"] == "C13"); ip = ip or pr["ip"]; serial = serial or (pr or {}).get("serial", ""); family = (pr or {}).get("family", "x1")
    if not pr: note(f"Using the IP you typed: {ip} (the printer's broadcast wasn't heard; that's fine).")

    step(2, "connect", "the printer has a built-in status channel (MQTT, encrypted, port 8883); it lets in user 'bblp' with the access code from its screen.")
    try: socket.create_connection((ip, MQTT_PORT), 4).close()
    except OSError:
        found(f"Nothing answers at {ip}. Wrong address, the printer is off, or the router keeps devices apart ('client isolation').")
        if OS == "Darwin": note("On a newer Mac, also allow Unbrick in System Settings > Privacy & Security > Local Network.")
        explain_fix("wifi"); worst(0, f"nothing answers at {ip}, so the printer was not checked", "check the address on the printer's screen (Settings > WLAN / Network) and try again"); return 1
    code = read_code()
    if not code:
        worst(0, "the printer was found, but its status can't be read without the access code", "type the code from the printer's screen (Settings > WLAN / Network > Access code) and try again"); return 1
    step(3, "status", "we ask the printer for a full report (pushall) and its firmware versions; it answers in JSON.")
    try: st, info = get_status(ip, serial, code)
    except MQTTError as e:
        found(f"Login failed: {e}.")
        note("Check the code on the screen again (it changes when LAN mode is switched); newer firmware also needs LAN mode or Developer mode on for local access.")
        explain_fix("wifi"); worst(0, f"the printer didn't let Unbrick in: {e}", "read the access code on the printer's screen again, type it and try again"); return 1
    except (OSError, ssl.SSLError) as e:
        found(f"The secure connection failed ({type(e).__name__})."); worst(0, "the printer broke off the connection, so nothing was checked", "it may be updating: try again in a minute"); return 1
    finally: code = None
    serial = serial or ""
    if not st: found("The printer accepted the login but sent no status (serial number wrong?)."); worst(0, "the printer sent no status, so nothing was checked", "switch the printer off and on, then try again"); return 1
    if info:
        for m in info.get("module", []):
            if m.get("name") in ("ota", "mc", "ams/0", "ahb", "xm", "th", "rv1126", "mainboard") or m.get("name", "").startswith("ams"):
                note(f"{m.get('name')}: firmware {m.get('sw_ver', '?')}" + (f" ({m.get('product_name')})" if m.get("product_name") else ""))
        prod = next((m.get("product_name") for m in info.get("module", []) if m.get("product_name")), "")
        for k, (n, fam) in MODELS.items():
            if prod and n.lower() in prod.lower(): family = fam; known = True; x1e = n == "X1E"
    if st.get("upgrade_state", {}).get("new_version_state") == 1: note("A firmware update is available: Bambu Studio > Device > Update. Don't switch the printer off while it updates.")
    log(f"status from {ip} serial {serial[-4:]}: state {st.get('gcode_state')} hms {len(st.get('hms') or [])}")

    step(4, "errors", "HMS codes are the printer's own fault codes (4 groups of 4 hex digits); each has a page on Bambu's wiki.")
    problems += check_hms(st, family)
    step(5, "heaters", "the printer reports each heater's temperature and the temperature it was asked to reach; far apart or 0 C means a fault.")
    problems += check_heaters(st, family)
    step(6, "job", "state, progress, fans (reported 0-15, shown as %), memory card and Wi-Fi from the same report.")
    problems += check_job(st)
    step(7, "AMS", "each AMS reports a humidity level (5 dry to 1 wet) and what each slot holds, read from the spool's RFID tag.")
    problems += check_ams(st)
    explain_all(st)
    if MODE == "auto": auto_actions(ip, serial, st, "x1e" if x1e else family if known else "")
    return 1 if problems else 0

def explain_all(st):
    """The fixes that fit what the printer reported, and no others."""
    codes = [hms_code(int(e.get("attr", 0)), int(e.get("code", 0))) for e in st.get("hms") or []]
    hit = lambda rx: any(re.match(rx, c) for c in codes); dbm = num(str(st.get("wifi_signal") or "").replace("dBm", ""))
    keys = [k for k, on in (("heat", any(is_heat(c) for c in codes)), ("ams", hit(r"0[17]|1[28]0")), ("clog", hit(r"0300_09|(07|18|12)\w\w_2\d00_0002_000[4569]")),
                            ("lidar", hit("0C00")), ("sd", hit("0500_01")), ("wifi", hit("0500_0[24]") or dbm is not None and dbm < -70)) if on]
    if not keys: return
    say(""); say("Fixes that fit (Unbrick only explains these; nothing on the printer is changed)")
    if keys[0] == "heat":       # clearing a clog means heating the nozzle to 250 C: never next to a heater fault
        explain_fix("heat"); later = [FIXES[k][0] for k in keys[1:]]
        if later: say(f"  Fix the heating first. Then press Check again for the steps for: {', '.join(later)}.")
        return
    for k in keys: explain_fix(k)

def auto_actions(ip, serial, st, family=""):
    say(""); say("Safe actions (Fix)")
    if not CONFIRMED:
        warn("Fix actions need the on-screen confirm in Unbrick (or BAMBU_CONFIRMED=1). Nothing was done."); return
    note("None of these move or heat the printer.")
    cards = find_cards()
    if not cards: note("No printer microSD card plugged into this computer (a card with a timelapse or model folder). Plug it in to check it.")
    for c in cards: check_card(c)
    fws = find_firmware()
    other = [f for f in fws if fw_family(os.path.basename(f)) != family]; fws = [f for f in fws if f not in other]
    if other: note(f"Left alone: {os.path.basename(other[0])}" + (f" and {len(other) - 1} more" if len(other) > 1 else "") + (" (firmware for a different model)." if family else " (this printer's exact model isn't known, so it can't be matched)."))
    if fws and len(cards) > 1: note("More than one card looks like a printer card. Unplug the others and press Fix again to copy the firmware.")
    elif fws and cards:
        note(f"Official-looking firmware in Downloads: {os.path.basename(fws[0])}. Copying it to {cards[0]}.")
        try: lay_out_firmware(fws[0], cards[0])
        except Stop as e: warn(str(e))
    elif fws: note(f"Firmware {os.path.basename(fws[0])} is in Downloads; plug the printer's card in and press Fix again to copy it.")

def main(argv):
    argv = list(argv); cmd = argv.pop(0) if argv and not argv[0].startswith("-") else "scan"
    ip = opt(argv, "--ip") or os.environ.get("BAMBU_IP") or None
    if ip and not re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}|[A-Za-z0-9.-]{1,253}", ip): raise Stop("That doesn't look like an IP address (like 192.168.1.50).")
    serial = opt(argv, "--serial") or os.environ.get("BAMBU_SERIAL") or None
    card = opt(argv, "--card")
    if cmd == "scan":
        say("Bambu Lab printer doctor" + (" (Fix: safe actions after your confirm)" if MODE == "auto" else " (Check: explains only, changes nothing)"))
        rc = scan(ip, serial); say("")
        result("no problem found in what the printer reported. Next: nothing to do."); return rc
    if cmd == "find":
        for p in discover(int(os.environ.get("BAMBU_LISTEN") or 8)): note(f"{p['model']} '{p['name']}' {p['ip']} serial {p['serial']} firmware {p['firmware']}")
        return 0
    if cmd == "card":
        cards = [card] if card else find_cards()
        if not cards: raise Stop("No printer card found. Plug it in, or give --card /path/to/card.")
        return 1 if sum(check_card(c) for c in cards) else 0
    if cmd == "firmware":
        f = opt(argv, "--file")
        if not f: raise Stop("Give --file with the firmware you downloaded from https://bambulab.com/en/support/firmware-download")
        cards = [card] if card else find_cards()
        if not cards: raise Stop("No printer card found. Plug it in, or give --card /path/to/card.")
        lay_out_firmware(f, cards[0]); return 0
    if cmd == "hms" and argv:
        c = argv[0].upper().replace("-", "_")
        if not re.fullmatch(r"[0-9A-F]{4}(_[0-9A-F]{4}){3}", c): raise Stop("HMS codes look like 0300_0100_0001_0007.")
        explain_hms(c); return 0
    say(__doc__); return 2

if __name__ == "__main__":
    try: sys.exit(main(sys.argv[1:]))
    except Stop as e: say(f"  {e}"); sys.exit(1)
    except KeyboardInterrupt: say("  Stopped."); sys.exit(130)
    except Exception:
        log(traceback.format_exc()); say(f"  Something unexpected went wrong. Details are in {LOG}"); sys.exit(1)
