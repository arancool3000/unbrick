#!/usr/bin/env python3
"""Printer kit tests: self-test G-code checked by an independent validator; serial dialogue against a pty fake Marlin."""
import os, sys, re, io, json, tempfile, contextlib, subprocess, zipfile, struct
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
STICK = tempfile.mkdtemp(); os.environ["UNBRICK_STICK"] = STICK
sys.path.insert(0, os.path.join(HERE, "..", "ScanAndFix"))
import printerdoctor as P, fake_marlin
fails = 0
def check(ok, what):
    global fails; print(("PASS " if ok else "FAIL ") + what); fails += (not ok)

# --- independent G-code validator (does not reuse printerdoctor's)
OK_CMDS = {"G1", "G4", "G21", "G28", "G29", "G90", "M83", "M84", "M104", "M105", "M107", "M109", "M117", "M140", "M190", "M400", "M420", "BED_MESH_CALIBRATE"}
def validate(text, bed):
    errs, pos, homed, lastT, lastB, msgs = [], {}, False, None, None, []
    for n, l in enumerate(text.splitlines(), 1):
        l = l.split(";")[0].strip()
        if not l: continue
        w = l.split(); c = w[0]
        if c not in OK_CMDS: errs.append(f"{n}:{c}")
        if c == "M117": msgs.append(l[5:]); continue
        a = {x[0]: float(x[1:]) for x in w[1:]}
        if c == "G28": homed = True
        if c == "G1":
            for i, k in enumerate("XYZ"):
                if k in a:
                    if not homed: errs.append(f"{n}: unhomed move")
                    if a[k] < 0 or a[k] > bed[i]: errs.append(f"{n}: {k}={a[k]} out of {bed[i]}")
            if "E" in a and a["E"] > 5: errs.append(f"{n}: big extrude")
        if c in ("M104", "M109"): lastT = a.get("S")
        if c in ("M140", "M190"): lastB = a.get("S")
        if c in ("M104", "M109") and a.get("S", 0) > 220: errs.append(f"{n}: hot nozzle")
        if c in ("M140", "M190") and a.get("S", 0) > 70: errs.append(f"{n}: hot bed")
    if lastT != 0 or lastB != 0: errs.append("heaters left on")
    for m in ("homing", "heating OK", "printing test layer", "cooling down"):
        if not any(m in x for x in msgs): errs.append("no message " + m)
    return errs

for k, f in P.FAMILIES.items():
    g = P.selftest_gcode(k)
    check(not validate(g, f["bed"]), f"selftest {k} valid {validate(g, f['bed'])[:2]}")
    check(not P.validate_gcode(g, k), f"selftest {k} passes built-in check")
    check(("BED_MESH_CALIBRATE" in g) == (f["fw"] == "klipper" and f["probe"]) and ("G29" in g) == (f["fw"] == "marlin" and f["probe"]), f"{k} levelling command right")
check(validate("G1 X5\nG28\nM104 S300\nM140 S0\nM104 S0\n", (220, 220, 250)) != [], "validator catches bad G-code")
check(P.validate_gcode("G28\nG1 X500\nM302\nM104 S0\nM140 S0\n", "ender3-v2") != [], "built-in check catches bad G-code")
with contextlib.redirect_stdout(io.StringIO()): P.write_selftests()
check(os.path.isfile(os.path.join(STICK, "Printer", "k1", "UNBRICK-SELFTEST.gcode")), "files written to stick")

# --- serial against fake printers (through the real script, as the GUI runs it)
def run(scen, *args, env=None):
    name, sent, keep = fake_marlin.start(scen)
    e = dict(os.environ, UNBRICK_STICK=STICK, PRINTER_PORT=name, **(env or {}))
    p = subprocess.run([sys.executable, os.path.join(HERE, "..", "ScanAndFix", "printerdoctor.py"), *args],
                       capture_output=True, text=True, env=e, timeout=60, input="")
    return p, sent
p, sent = run("healthy")
check(p.returncode == 0 and "sensor working" in p.stdout and "settings saved" in p.stdout, "healthy printer")
check("Traceback" not in p.stdout + p.stderr, "no traceback")
bk = [x for x in os.listdir(os.path.join(STICK, "Printer", "Backups"))]
check(bk and "M851 X-23.00 Y-14.00 Z-1.85" in open(os.path.join(STICK, "Printer", "Backups", bk[0])).read(), "backup holds Z-offset")
check(all(c in ("M115", "M503", "M105", "M119") for c in sent), f"scan only asks, never writes: {sent}")
p, _ = run("unplugged"); check("UNPLUGGED" in p.stdout and p.returncode == 1, "-14C explained as unplugged thermistor")
p, _ = run("runaway"); check("THERMAL RUNAWAY" in p.stdout and "stopped itself" in p.stdout, "thermal runaway explained")
p, _ = run("endstop"); check("x_min is pressed" in p.stdout, "stuck end-stop explained")
p, _ = run("klipper"); check("printer.cfg" in p.stdout, "klipper pointed at printer.cfg")
p, sent = run("healthy", "restore")
check("M500" not in sent and "M851 X-23.00 Y-14.00 Z-1.85" in sent and "NOT saved" in p.stdout, "restore without SAVE never sends M500")
p, sent = run("healthy", "restore", "--yes")
check("M500" in sent, "restore --yes stores with M500")
p = subprocess.run([sys.executable, os.path.join(HERE, "..", "ScanAndFix", "printerdoctor.py"), "--port", "/dev/nonexistent-x"], capture_output=True, text=True, env=dict(os.environ, UNBRICK_STICK=STICK))
check("Traceback" not in p.stdout + p.stderr and p.returncode == 1, "missing port: plain words")

# --- firmware layout (offline: a fake Creality zip given as --file), and official-only links
d = tempfile.mkdtemp(); fw = struct.pack("<II", 0x20010000, 0x08007001) + b"\0" * 100000
z = os.path.join(d, "Ender-3 V3 SE.zip")
with zipfile.ZipFile(z, "w") as zz: zz.writestr("Ender-3 V3 SE/firmware.bin", fw); zz.writestr("Ender-3 V3 SE/readme.txt", "x")
with contextlib.redirect_stdout(io.StringIO()): P.prepare_firmware("ender3-v3-se", file=z)
card = os.path.join(STICK, "Printer", "Firmware", "ender3-v3-se", "CARD")
check(len(os.listdir(card)) == 1 and os.listdir(card)[0].startswith("FW") and os.listdir(card)[0].endswith(".bin"), "V3 SE: one renamed .bin at card root")
with zipfile.ZipFile(z, "w") as zz: zz.writestr("S1/STM32F4_UPDATE/firmware.bin", fw)
with contextlib.redirect_stdout(io.StringIO()): P.prepare_firmware("ender3-s1", file=z)
check(os.path.isfile(os.path.join(STICK, "Printer", "Firmware", "ender3-s1", "CARD", "STM32F4_UPDATE", "firmware.bin")), "S1: STM32F4_UPDATE folder")
for u, ok in (("https://www.creality.com/x.zip", True), ("https://file2-cdn.creality.com/f.zip", True), ("http://www.creality.com/x", False),
              ("https://creality.com.evil.io/x", False), ("https://github.com/someone/Marlin/x", False), ("https://github.com/CrealityOfficial/Ender-3_V3_SE/x", True)):
    check(P.is_official(u) == ok, f"official link check {u}")
try: P.prepare_firmware("ender3-v2", url="https://evil.example/fw.bin"); check(False, "unofficial refused")
except P.Stop: check(True, "unofficial URL refused")
try: P.prepare_firmware("ender3-v3-se", file=z, want="00" * 32); check(False, "pin mismatch")
except P.Stop: check(True, "checksum mismatch refused")
print("FAILURES:", fails); sys.exit(1 if fails else 0)
