#!/usr/bin/env python3
"""Automated checks for cardoctor.py against the pty fake ELM327 (and a TCP one, like a Wi-Fi adapter)."""
import os, sys, subprocess, threading, socket, tempfile, time
HERE = os.path.dirname(os.path.abspath(__file__)); SF = os.path.join(HERE, "..", "ScanAndFix")
sys.path[:0] = [SF, HERE]
import cardoctor, cardtc, fake_elm327
fails = 0
def check(name, cond):
    global fails; print(("ok   " if cond else "FAIL ") + name); fails += not cond

def run(scen, *args, stdin=""):
    port = []; t = threading.Thread(target=fake_elm327.serve, args=(scen, port.append), daemon=True); t.start()
    while not port: time.sleep(0.05)
    out = tempfile.mkdtemp()
    p = subprocess.run([sys.executable, os.path.join(SF, "cardoctor.py"), "--port", port[0], "--samples", "3", "--out", out, *args],
                       input=stdin, capture_output=True, text=True, timeout=120)
    return p.returncode, p.stdout + p.stderr, out

# decoding units
check("DTC decode P0420", cardtc.decode_bytes(0x04, 0x20) == "P0420")
check("DTC decode C0035/B/U", [cardtc.decode_bytes(0x40, 0x35), cardtc.decode_bytes(0x81, 0x00), cardtc.decode_bytes(0xC1, 0x00)] == ["C0035", "B0100", "U0100"])
check("padding is not a code", cardtc.decode_bytes(0, 0) is None)
check("table has 300+ generic codes", len(cardtc.T) >= 300)
check("manufacturer code is labelled", "Manufacturer" in cardtc.explain("P1234")["meaning"])
f = cardoctor.ELM._frames(["008", "0:430303010171", "1:04200000000000"])
check("multi-frame join", f == [bytes.fromhex("4303030101710420")])
class Fake: can = False
e = cardoctor.ELM.__new__(cardoctor.ELM); e.can = False
e.query = lambda m, t=0: ("ok", [bytes.fromhex("43013303000000"), bytes.fromhex("43042000000000")])
check("legacy (non-CAN) 03 parse", cardoctor.read_dtcs(e, "03")[1] == ["P0133", "P0300", "P0420"])
s = cardoctor.decode_status(bytes([0x83, 0x07, 0xE5, 0x05]))
check("status: MIL, 3 codes, catalyst+EVAP incomplete", s["mil"] and s["count"] == 3 and
      [n for n, c in s["monitors"] if not c] == ["Catalyst", "Fuel vapour (EVAP)"])

rc, o, d = run("healthy")
check("healthy: all pass", rc == 0 and "all checks passed" in o and "WVWZZZ1KZAM765432" in o)
check("healthy: report + CSV saved", any(x.endswith(".txt") for x in os.listdir(d)) and any(x.endswith("-live.csv") for x in os.listdir(d)))
check("no traceback shown", "Traceback" not in o)
rc, o, d = run("codes", "--clear", stdin="no\n")
check("codes found and explained", all(c in o for c in ("P0301", "P0171", "P0420", "P0302")) and "Check first" in o)
check("battery low flagged", "11.6 V" in o and "flat" in o)
check("refusing the typed confirm clears nothing", "Nothing was cleared" in o)
rc, o, d = run("codes", "--clear", stdin="CLEAR\n")
check("typed CLEAR clears and verifies", "Cleared." in o and "Saved first" in o)
rc, o, d = run("noignition")
check("ignition off explained", rc == 1 and "UNABLE TO CONNECT" in o and "Turn the key" in o)
rc, o, d = run("silent")
check("silent port: no adapter", rc == 1 and "no OBD adapter answered" in o)
rc, o, d = run("wrongdevice")
check("a 3D printer on the port is not mistaken for an adapter", rc == 1 and "no OBD adapter answered" in o)
rc, o, d = run("coldrunning")
check("thermostat, lean trims, misfire detected", "thermostat" in o and "running lean" in o and "cylinder 3: 7" in o)

# Wi-Fi adapter: same fake behind TCP
srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(1); port = srv.getsockname()[1]
def tcp():
    c, _ = srv.accept(); elm = fake_elm327.ELM("healthy"); buf = b""
    while True:
        d = c.recv(1024)
        if not d: return
        buf += d
        while b"\r" in buf:
            line, buf = buf.split(b"\r", 1); out = ""
            for l in elm.handle(line.decode()): out += l + "\r"
            c.sendall((out + "\r>").encode())
threading.Thread(target=tcp, daemon=True).start()
p = subprocess.run([sys.executable, os.path.join(SF, "cardoctor.py"), "--port", f"127.0.0.1:{port}", "--samples", "2", "--out", tempfile.mkdtemp()],
                   capture_output=True, text=True, timeout=60)
check("Wi-Fi (TCP) adapter works", p.returncode == 0 and "all checks passed" in p.stdout)
print("FAILED" if fails else "ALL PASSED"); sys.exit(1 if fails else 0)
