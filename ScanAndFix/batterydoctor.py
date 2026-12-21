#!/usr/bin/env python3
"""Unbrick battery & power doctor: battery health, cycle count, charger, what is draining it, sleep blockers.
Mac (ioreg, pmset) and Windows (powercfg /batteryreport, /requests). Read-only: says what to change.
"""
import re
from doctorkit import *

def mac():
    say("[1/3] Battery health")
    how("we read the battery's own chip (ioreg AppleSmartBattery) and power settings (pmset).")
    io = run(["ioreg", "-rn", "AppleSmartBattery"])
    if not io.strip() or "DesignCapacity" not in io: say("  No battery: this Mac runs on mains power only."); return
    g = lambda k: (re.search(rf'"{k}" = (\d+)', io) or [None, None])[1]
    cyc, des, mx = g("CycleCount"), g("DesignCapacity"), g("AppleRawMaxCapacity") or g("NominalChargeCapacity")
    if cyc: say(f"  Charge cycles: {cyc} (Apple rates most recent Macs for 1000)")
    if des and mx:
        h = round(int(mx) * 100 / int(des)); say(f"  Health: {h}% of when new ({mx} of {des} mAh)")
        if h < 80: problem(f"the battery holds only {h}% of its original charge", "it is worn; a battery replacement will bring back the battery life.")
    cond = run(["system_profiler", "SPPowerDataType"], 40)
    c = re.search(r"Condition:\s*(.*)", cond); say(f"  macOS says: {c.group(1).strip() if c else '?'}")
    if c and c.group(1).strip().lower() not in ("normal", "good"): problem(f"macOS reports battery condition '{c.group(1).strip()}'", "get the battery replaced.")
    w = re.search(r"Wattage \(W\):\s*(\d+)", cond)
    if w: say(f"  Charger: {w.group(1)} W connected")
    if w and int(w.group(1)) < 30: problem(f"the charger is only {w.group(1)} W", "use the charger that came with the Mac; a weak one charges slowly or not at all under load.")
    say("[2/3] What is draining it")
    top = run(["top", "-l", "2", "-o", "cpu", "-n", "5", "-stats", "command,cpu"], 20).strip().splitlines()
    for line in top[-5:]: say(f"  {line.strip()}")
    say("  (the busiest programs right now; anything over 50% all the time drains the battery)")
    say("[3/3] What stops it sleeping")
    for line in run(["pmset", "-g", "assertions"]).splitlines():
        if re.search(r"pid \d+\(", line) and re.search(r"PreventUserIdleSystemSleep|PreventSystemSleep", line):
            say(f"  {line.strip()[:110]}")
    if "lowpowermode         1" in run(["pmset", "-g"]): ok("Low Power Mode is on")

def win():
    say("[1/3] Battery health")
    how("we make Windows' own battery report (powercfg /batteryreport) and read it; nothing is changed.")
    out = os.path.join(reports_dir(), "battery-report.html")
    run(["powercfg", "/batteryreport", "/output", out], 60)
    try: html = re.sub(r"<[^>]+>", " ", open(out, errors="replace").read())
    except OSError: say("  No battery report (desktop PC without a battery?)"); return
    num = lambda k: (re.search(k + r"\s+([\d,.]+)\s*mWh", html) or [None, None])[1]
    des, full = num("DESIGN CAPACITY"), num("FULL CHARGE CAPACITY")
    cyc = re.search(r"CYCLE COUNT\s+(\d+)", html)
    if cyc: say(f"  Charge cycles: {cyc.group(1)}")
    if des and full:
        d, f = (int(re.sub(r"\D", "", x)) for x in (des, full)); h = round(f * 100 / d) if d else 0
        say(f"  Health: {h}% of when new ({f} of {d} mWh)")
        if h < 80: problem(f"the battery holds only {h}% of its original charge", "it is worn; replace the battery.")
    say(f"  Full report saved: {out}")
    say("[2/3] What is draining it")
    for p in ps_json("Get-Process | Sort-Object CPU -Descending | Select-Object -First 5 Name,CPU"):
        say(f"  {p.get('Name')}: {round(float(p.get('CPU') or 0))} s of processor time")
    say("  Settings > System > Power & battery > Battery usage shows the per-app drain over 24 hours.")
    say("[3/3] What stops it sleeping")
    req = ps("powercfg /requests")
    for line in req.splitlines():
        if line.strip() and not line.strip().endswith(":") and line.strip() != "None.": say(f"  {line.strip()[:110]}")
    if not is_admin_hint(req): say("  (run Unbrick as administrator to see sleep blockers)")

def is_admin_hint(s): return "administrator" not in s.lower()

if __name__ == "__main__":
    header("battery & power doctor (read-only)")
    if OS == "Darwin": mac()
    elif OS == "Windows": win()
    else: say(run(["upower", "-i", "/org/freedesktop/UPower/devices/battery_BAT0"]) or "upower not found")
    summary()
