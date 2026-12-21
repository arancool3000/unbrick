"""A pretend Marlin printer on a pty. Scenario picks the replies: healthy, unplugged, runaway, endstop, klipper."""
import os, pty, sys, threading, time, tty

M115 = {"marlin": "FIRMWARE_NAME:Marlin 2.1.2.1 (Jan 1 2024) SOURCE_CODE_URL:github.com/MarlinFirmware/Marlin PROTOCOL_VERSION:1.0 MACHINE_TYPE:Ender-3 V3 SE EXTRUDER_COUNT:1 UUID:cede2a2f-41a2-4748-9b12-c55c62f367ff",
        "klipper": "FIRMWARE_NAME:Klipper FIRMWARE_VERSION:v0.12.0"}
M503 = """echo:; Steps per unit:
echo:  M92 X80.00 Y80.00 Z400.00 E424.90
echo:; Max feedrates (units/s):
echo:  M203 X500.00 Y500.00 Z5.00 E40.00
echo:; Z-Probe Offset (mm):
echo:  M851 X-23.00 Y-14.00 Z-1.85
echo:; Hotend PID:
echo:  M301 P21.73 I1.54 D76.55"""

def start(scenario):
    master, slave = pty.openpty(); tty.setraw(master)
    name = os.ttyname(slave)
    sent = []
    def serve():
        buf = b""
        os.write(master, b"start\necho:Marlin 2.1.2.1\n")
        if scenario == "runaway": os.write(master, b"Error:Thermal Runaway, system stopped! Heater_ID: 0\nError:Printer halted. kill() called!\n")
        while True:
            try: d = os.read(master, 1024)
            except OSError: return
            if not d: return
            buf += d
            while b"\n" in buf:
                l, buf = buf.split(b"\n", 1); l = l.decode().strip(); sent.append(l)
                c = l.split()[0] if l else ""
                r = []
                if c == "M115": r = [M115["klipper" if scenario == "klipper" else "marlin"], "Cap:EEPROM:1"]
                elif c == "M503": r = M503.splitlines()
                elif c == "M105":
                    r = ["ok T:-14.00 /0.00 B:22.50 /0.00 @:0 B@:0"] if scenario == "unplugged" else ["ok T:23.10 /0.00 B:22.50 /0.00 @:0 B@:0"]
                    os.write(master, ("\n".join(r) + "\n").encode()); continue
                elif c == "M119":
                    r = ["Reporting endstop status", "x_min: TRIGGERED" if scenario == "endstop" else "x_min: open", "y_min: open", "z_probe: open", "filament: open"]
                os.write(master, ("\n".join(r + ["ok"]) + "\n").encode())
    threading.Thread(target=serve, daemon=True).start()
    return name, sent, slave
