#!/usr/bin/env python3
"""A fake ELM327 OBD-II adapter on a pseudo-terminal, for testing cardoctor.py without a car.

Emulates: echo/spaces/linefeeds/headers settings, the '>' prompt, 'SEARCHING...' on the first request after ATSP0,
ISO-TP multi-frame CAN replies ('008' / '0:' / '1:'), two ECUs answering 0100, 'NO DATA', 'UNABLE TO CONNECT',
mode 04 clearing, and mode 06 misfire counters.
Scenarios: healthy, codes, noignition, silent, wrongdevice.
Usage: fake_elm327.py SCENARIO  -> prints the port path, then serves until killed.
"""
import os, sys, pty, tty, select, time

def enc(code):
    fam = "PCBU".index(code[0]); return [(fam << 6) | (int(code[1]) << 4) | int(code[2], 16), int(code[3:], 16)]

class Car:
    def __init__(s, scen):
        s.scen = scen
        s.stored = s.pending = s.permanent = []
        s.mil = False; s.volts = "14.2V"; s.rpm = 780; s.coolant = 88; s.runtime = 1500
        s.trims = [131, 129, 127, 130]; s.status = [0x00, 0x07, 0xE5, 0x00]; s.misfire = {}
        s.o2 = [0.12, 0.75, 0.3, 0.84, 0.2, 0.66]
        if scen == "codes":
            s.stored = ["P0301", "P0171", "P0420"]; s.pending = ["P0302"]; s.permanent = ["P0420"]
            s.mil = True; s.volts = "11.6V"; s.rpm = 0; s.coolant = 60; s.runtime = 0
            s.trims = [150, 152, 128, 128]
            s.status = [0x83, 0x07, 0xE5, 0x05]                # MIL on, 3 codes; catalyst + EVAP incomplete
            s.misfire = {1: 12, 2: 3}
        if scen == "coldrunning":
            s.rpm = 820; s.coolant = 62; s.runtime = 1300; s.trims = [150, 150, 128, 128]; s.misfire = {3: 7}

    def obd(s, cmd):
        """-> list of payload byte lists, one per ECU, or a string error."""
        m, rest = cmd[:2], cmd[2:]
        if s.scen == "noignition": return "UNABLE TO CONNECT"
        if m == "01":
            pid = int(rest[:2], 16)
            if pid in (0x00, 0x20, 0x40):
                have = {0x01, 0x04, 0x05, 0x06, 0x07, 0x0B, 0x0C, 0x0D, 0x0F, 0x10, 0x11, 0x14, 0x15, 0x1F, 0x20, 0x21, 0x40, 0x42}
                mask = sum(1 << (31 - (p - pid - 1)) for p in have if pid < p <= pid + 32)
                r = [[0x41, pid] + list(mask.to_bytes(4, "big"))]
                if pid == 0: r.append([0x41, 0, 0x98, 0x18, 0x00, 0x01])     # the gearbox computer answers too
                return r
            v = {0x01: s.status if s.mil or s.scen != "codes" else s.status,
                 0x04: [80], 0x05: [s.coolant + 40], 0x06: [s.trims[0]], 0x07: [s.trims[1]], 0x08: [s.trims[2]], 0x09: [s.trims[3]],
                 0x0B: [35], 0x0C: [(s.rpm * 4) >> 8, (s.rpm * 4) & 0xFF], 0x0D: [0], 0x0F: [60],
                 0x10: [0x01, 0x90] if s.rpm else [0, 0], 0x11: [38], 0x15: [90],
                 0x14: [int(s.o2[int(time.time() * 2) % len(s.o2)] * 200), 0xFF],
                 0x1F: [s.runtime >> 8, s.runtime & 0xFF], 0x21: [0, 120] if s.mil else [0, 0], 0x42: [0x37, 0x6E]}.get(pid)
            if pid == 0x01 and not s.mil: v = [0x00] + s.status[1:]
            return [[0x41, pid] + v] if v else "NO DATA"
        if m in ("03", "07", "0A"):
            codes = {"03": s.stored, "07": s.pending, "0A": s.permanent}[m]
            if m == "0A" and s.scen == "healthy": return "NO DATA"
            body = [int(m, 16) + 0x40, len(codes)]
            for c in codes: body += enc(c)
            return [body]
        if m == "04":
            s.stored, s.pending, s.mil = [], [], False
            s.status = [0x00, 0x07 | 0x70, 0xE5, 0xE5]              # everything incomplete after a clear
            return [[0x44]]
        if m == "09" and rest == "02":
            vin = b"WVWZZZ1KZAM765432"; return [[0x49, 0x02, 0x01] + list(vin)]
        if m == "02":
            pid = int(rest[:2], 16)
            if pid == 0x02 and s.stored: return [[0x42, 0x02, 0x00] + enc(s.stored[0])]
            if pid == 0x05: return [[0x42, 0x05, 0x00, 125]]
            return "NO DATA"
        if m == "06":
            mid = int(rest[:2], 16)
            if mid == 0xA0: return [[0x46, 0xA0, 0x7F, 0x80, 0x00, 0x00]]   # A1..A8 (4 cylinders + spare bits)
            if 0xA2 <= mid <= 0xA5:
                n = s.misfire.get(mid - 0xA1, 0)
                return [[0x46, mid, 0x0B, 0x24, 0, n // 2, 0, 0, 0xFF, 0xFF, mid, 0x0C, 0x24, 0, n, 0, 0, 0xFF, 0xFF]]
            return "NO DATA"
        return "NO DATA"

class ELM:
    def __init__(s, scen):
        s.car = Car(scen); s.echo = True; s.spaces = True; s.lf = True; s.headers = False; s.searching = True
        s.scen = scen
    def fmt(s, b): return (" " if s.spaces else "").join(f"{x:02X}" for x in b)
    def frames(s, payload):
        if len(payload) <= 7: return [s.fmt(payload)]
        out = [f"{len(payload):03X}"]; i, n = 0, 0
        chunk = payload[:6]; out.append(f"{n}:" + (" " if s.spaces else "") + s.fmt(chunk)); i = 6
        while i < len(payload):
            n += 1; chunk = payload[i:i + 7]; chunk += [0] * (7 - len(chunk)) if False else []
            out.append(f"{n % 16:X}:" + (" " if s.spaces else "") + s.fmt(chunk)); i += 7
        return out
    def handle(s, line):
        c = line.strip().upper().replace(" ", "")
        if not c: return []
        if c.startswith("AT"):
            a = c[2:]
            if a == "Z": s.__init__(s.scen); return ["", "ELM327 v1.5"]
            if a == "I": return ["ELM327 v1.5"]
            if a.startswith("E"): s.echo = a == "E1"; return ["OK"]
            if a.startswith("L"): s.lf = a == "L1"; return ["OK"]
            if a.startswith("S") and a[1:] in ("0", "1"): s.spaces = a == "S1"; return ["OK"]
            if a.startswith("H"): s.headers = a == "H1"; return ["OK"]
            if a.startswith("SP"): s.searching = True; return ["OK"]
            if a == "RV": return [s.car.volts]
            if a == "DPN": return ["A6"]
            if a == "DP": return ["AUTO, ISO 15765-4 (CAN 11/500)"]
            if a.startswith("AT"): return ["OK"]
            return ["?"]
        if not all(ch in "0123456789ABCDEF" for ch in c) or len(c) % 2: return ["?"]
        pre = []
        if s.searching: pre = ["SEARCHING..."]; s.searching = s.car.scen == "noignition"
        r = s.car.obd(c)
        if isinstance(r, str): return pre + [r]
        out = []
        for p in r: out += s.frames(p)
        return pre + out

def serve(scen, ready=None):
    master, slave = pty.openpty()
    tty.setraw(slave)
    path = os.ttyname(slave)
    if ready: ready(path)
    else: print(path, flush=True)
    elm = ELM(scen); buf = b""
    while True:
        r, _, _ = select.select([master], [], [], 1)
        if not r: continue
        try: data = os.read(master, 1024)
        except OSError: time.sleep(0.05); continue
        if scen == "silent": continue
        buf += data
        while b"\r" in buf:
            line, buf = buf.split(b"\r", 1)
            txt = line.decode(errors="replace")
            if scen == "wrongdevice": os.write(master, b"ok T:21.3 /0.0\n"); continue
            out = (txt + "\r" if elm.echo else "")
            nl = "\r\n" if elm.lf else "\r"
            for l in elm.handle(txt):
                out += l + nl
                if "SEARCHING" in l: os.write(master, out.encode()); out = ""; time.sleep(0.3)
            out += nl + ">"
            time.sleep(0.01)
            os.write(master, out.encode())

if __name__ == "__main__":
    serve(sys.argv[1] if len(sys.argv) > 1 else "healthy")
