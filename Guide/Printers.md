# 3D printer: the Unbrick self-test

Print this page and keep it next to the printer.

## 1. Run the self-test print

1. In Unbrick, plug the printer in by USB, open **More tools > 3D printer doctor** and press **Fix**: that puts the
   test prints on the stick. (No USB? Run `python3 ScanAndFix/printerdoctor.py selftest-files`.) Then open `Printer/` on the stick and pick the folder for your printer:
   `ender3-v3-se`, `ender3-v2`, `ender3-s1` (Marlin), `ender3-v3`, `ender3-v3-plus`, `ender3-v3-ke`, `k1` (Creality OS / Klipper),
   or `generic-marlin` / `generic-klipper` for any other printer (these stay in a small 180 x 180 mm area and skip levelling).
2. Copy `UNBRICK-SELFTEST.gcode` to the printer's memory card (K1 / KE / V3: upload it in Creality Print or put it on a USB stick).
3. Load PLA and print it. Watch the screen: each stage says `Unbrick: ...`.

| Screen says | What it checks | If it stops here |
|---|---|---|
| homing | every axis finds its end-stop | an axis grinds or never stops: end-stop switch unplugged or broken (run the printer doctor: it reads the switches) |
| checking X / Y / Z | each axis travels near its full length | knocking or skipping: a loose belt, a binding wheel, or an obstacle |
| heating bed / nozzle, holding temps | heats to 55 C bed / 200 C nozzle and holds 60 s | "MINTEMP", "THERMAL RUNAWAY" or "Heating failed": run the printer doctor, it explains which part |
| levelling bed | the printer's own probe (CR Touch / strain gauge) measures the bed | probe doesn't deploy or crashes: probe plug or Z-offset |
| printing test layer | one 0.2 mm layer: a purge line, a 50 mm square outline, 5 lines each way, a filled 20 mm square | see below |
| cooling down / finished | heaters off, head parked at the back left | |

## 2. Read the test layer

| What you see | Means | Fix |
|---|---|---|
| Lines slightly flattened, touching their neighbours in the filled square, smooth top | **Good.** | Nothing. |
| Round lines that peel off, gaps between lines in the filled square | Nozzle **too high** | Lower the Z-offset 0.05 mm at a time (more negative), print again |
| Very thin, see-through lines, ridges, nozzle scraping, nothing comes out in places | Nozzle **too low** | Raise the Z-offset 0.05 mm at a time |
| Good height but gaps between lines everywhere, thin purge line | **Under-extrusion** | Check the nozzle isn't clogged (below); then calibrate e-steps: mark the filament 120 mm above the extruder, extrude 100 mm (`M83`, `G1 E100 F100` at 200 C), measure what is left, new steps = old steps x 100 / (120 - left); `M92 E<new>` then `M500` |
| Filled square bulges, blobs, ridges on top | **Over-extrusion** | Same e-steps check, the other way |
| One side of the outline thinner than the other, or thin on the left, thick on the right | Bed **not level** | Run levelling again; on printers without a probe, re-level with paper at all four corners |
| Square outline isn't square, corners overshoot or wobble, lines along one axis wavy | **Belt** loose or slipping | Tighten that axis' belt until it twangs like a low guitar string; check the pulley grub screw is tight |
| Lines start then stop, clicking from the extruder, thin and stringy | **Clogged nozzle** | Heat to 230 C, push filament by hand; do a "cold pull" (heat to 230, cool to 90, pull firmly); replace the nozzle if it stays blocked |
| Nothing sticks at all | Dirty bed or too high | Wash the bed with warm water and dish soap (PEI) or wipe with isopropyl alcohol, then the Z-offset row above |

## 3. When the printer itself is broken

Plug it into a computer with its USB cable and run **More tools > 3D printer doctor** in Unbrick. It saves the printer's settings
to the stick first (`Printer/Backups/`), then explains temperatures, switches and errors:

- **-14 C** (or a very low number): the temperature sensor is unplugged.
- **MINTEMP**: same, sensor unplugged or broken wire. **MAXTEMP**: sensor wires shorted.
- **THERMAL RUNAWAY**: the sensor has slipped out of the heater block, or a heater is loose.
- **End-stop pressed when nothing touches it**: stuck or broken switch.

Firmware broken? `printerdoctor.py prepare-firmware <model>` only takes Creality's own download (creality.com or
Creality's official GitHub), checks it and lays it out the way that printer's updater wants, with steps in
`Printer/Firmware/<model>/HOW-TO-INSTALL.txt`.
