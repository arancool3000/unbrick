#!/usr/bin/env python3
"""Unbrick battery & power doctor: battery health, cycle count, charger, what is draining it, sleep blockers.
Mac (ioreg, pmset), Windows (powercfg /batteryreport, /requests) and Linux (the kernel's battery files).
Read-only: says what to change.
"""
import re, glob
import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # Windows' small Python does not look beside the script
from doctorkit import *

POWER = "/sys/class/power_supply"
def no_battery(): say("  No battery here: this computer runs on mains power."); return "none"
def health(now, new, unit):
    """Say how much of its first charge the battery still holds. Both as numbers, 0 or None if unknown."""
    if not now or not new: unchecked("this battery doesn't say how much it holds"); return
    h = round(now * 100 / new); say(f"  Health: {h}% of when new ({now} of {new} {unit})")
    if h < 80: problem(f"the battery holds only {h}% of its original charge", "it is worn. A new battery brings the battery life back.")
def awake(names):
    for n in dict.fromkeys(names): say(f"  {n} is keeping the computer awake")
    if not names: ok("nothing is keeping it awake")

def mac():
    say("[1/3] Battery health")
    how("the battery's own chip counts its charges and how much it still holds.")
    io = run(["ioreg", "-rn", "AppleSmartBattery"])
    if not io.strip() or "DesignCapacity" not in io: return no_battery()
    g = lambda k: int((re.search(rf'"{k}" = (\d+)', io) or [0, 0])[1])
    if g("CycleCount"): say(f"  Charged {g('CycleCount')} times (most Mac batteries are made for 1000)")
    old = g("MaxCapacity")   # in mAh on older Intel Macs, a plain 100 (percent) on newer ones
    health(g("AppleRawMaxCapacity") or g("NominalChargeCapacity") or (old if old > 100 else 0), g("DesignCapacity"), "mAh")
    says = next((str(v) for d in mac_page("SPPowerDataType") or [] if isinstance(d, dict) for k, v in (d.get("sppower_battery_health_info") or {}).items() if k == "sppower_battery_health"), "")
    if says: say(f"  macOS says: {says}")
    if says and says.lower() not in ("normal", "good") and not PROBLEMS: problem(f"macOS says the battery needs looking at ('{says}')", "have the battery replaced.")
    w = re.search(r'"AdapterDetails" = \{[^}]*"Watts"=(\d+)', io); w = int(w.group(1)) if w else 0
    if w: say(f"  Charger: {w} W connected")
    if 0 < w < 20: problem(f"the charger is only {w} W", "use the charger that came with the Mac. A weak one charges slowly, or not at all while you work.")
    say("[2/3] What is draining it")
    top = run(["top", "-l", "2", "-o", "cpu", "-n", "5", "-stats", "command,cpu"], 20).strip().splitlines()
    for m in filter(None, (re.match(r"\s*(.+?)\s+([\d.,]+)\s*$", l) for l in top[-5:])):
        c = float(m.group(2).replace(",", "."))
        if c >= 1: say(f"  {m.group(1)}: {c:.0f}% of a processor core")
    say("  (the busiest programs right now; one that stays over 50% drains the battery)")
    say("[3/3] What stops it sleeping")
    asr = run(["pmset", "-g", "assertions"])
    if asr.strip(): awake([m.group(1) for m in re.finditer(r"pid \d+\(([^)]+)\).*Prevent(?:UserIdle)?SystemSleep", asr) if m.group(1) != "powerd"])   # powerd: only "awake because the screen is on"
    if re.search(r"lowpowermode\s+1", run(["pmset", "-g"])): ok("Low Power Mode is on")

def win():
    say("[1/3] Battery health")
    how("Windows writes its own battery report and we read it.")
    out = os.path.join(reports_dir(), "battery-report.html")
    try: os.remove(out)   # an old report may be from another computer this stick was in
    except OSError: pass
    run(["powercfg", "/batteryreport", "/output", out], 60)
    try:
        with open(out, encoding="utf-8", errors="replace") as f: html = re.sub(r"<[^>]+>", " ", f.read())
    except OSError: return no_battery() if ps("@(Get-CimInstance Win32_Battery).Count").strip() == "0" else unchecked("Windows didn't make its battery report")
    def nums(k):   # a laptop with two batteries has two numbers side by side
        m = re.search(k + r"((?:\s+\d[\d,.\s'’]*mWh)+)", html); return [int(re.sub(r"\D", "", x)) for x in m.group(1).split("mWh")[:-1]] if m else []
    new, full = nums("DESIGN CAPACITY"), nums("FULL CHARGE CAPACITY"); cyc = re.search(r"CYCLE COUNT\s+(\d+)", html)
    if cyc and int(cyc.group(1)): say(f"  Charged {cyc.group(1)} times")
    if len(new) != len(full) or not new: unchecked("Windows' report doesn't say how much the battery holds")
    else:
        for d, f in zip(new, full): health(f, d, "mWh")
    say(f"  Full report saved: {out}")
    say("[2/3] What is draining it")
    for p in ps_json("Get-Process | Sort-Object CPU -Descending | Select-Object -First 5 Name,CPU"):
        say(f"  {p.get('Name')}: {float(p.get('CPU') or 0) / 60:.0f} minutes of processor time since it started")
    say("  Settings > System > Power & battery > Battery usage shows each app's share over 24 hours.")
    say("[3/3] What stops it sleeping")
    req = ps("powercfg /requests")
    if not re.search(r"^[A-Z]+:", req, re.M): say("  (open Unbrick as administrator to see this)")
    else: awake([re.sub(r"\s*\(.*", "", m.group(2)) if m.group(1) == "DRIVER" else m.group(2).strip().split("\\")[-1] for m in re.finditer(r"^\[([^\]]+)\]\s*(.+)", req, re.M)])   # [PROCESS] \Device\...\chrome.exe

def lin():
    say("[1/1] Battery health")
    def rd(d, n):
        try:
            with open(os.path.join(d, n)) as f: return f.read().strip()
        except OSError: return ""
    if not os.path.isdir(POWER): return unchecked("this system doesn't say whether it has a battery")
    bats = [d for d in sorted(glob.glob(os.path.join(POWER, "*"))) if rd(d, "type") == "Battery" and rd(d, "scope") != "Device"]   # Device: a mouse or phone
    if not bats: return no_battery()
    for b in bats:
        n = lambda *k: next((int(rd(b, x)) for x in k if rd(b, x).isdigit()), 0)
        if n("capacity"): say(f"  Charge now: {n('capacity')}% ({rd(b, 'status').lower() or 'unknown'})")
        if n("cycle_count"): say(f"  Charged {n('cycle_count')} times")
        wh = bool(n("energy_full_design")); health(n("energy_full", "charge_full") // 1000, n("energy_full_design", "charge_full_design") // 1000, "mWh" if wh else "mAh")

if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")   # a device name Windows can't print must not stop the tool
    say("Unbrick battery and power doctor (check only, nothing is changed)")
    if {"Darwin": mac, "Windows": win}.get(OS, lin)() == "none": say(""); say("Summary: this computer has no battery, so there is nothing to check.")
    else: finish()
