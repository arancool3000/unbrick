#!/usr/bin/env python3
"""Bambu doctor tests: a fake printer (TLS MQTT broker stand-in with a self-signed cert made by openssl now),
a fake SSDP broadcast, HMS lookups, card checks and the firmware layout. Run: python3 tests-bambu/test_bambudoctor.py"""
import os, sys, ssl, json, socket, struct, threading, tempfile, subprocess, zipfile, shutil, time
HERE = os.path.dirname(os.path.abspath(__file__)); SF = os.path.join(HERE, "..", "ScanAndFix")
STICK = tempfile.mkdtemp(); os.environ["UNBRICK_STICK"] = STICK
sys.path.insert(0, SF)
import bambudoctor as B
fails = 0
def check(ok, what):
    global fails; print(("PASS " if ok else "FAIL ") + what); fails += (not ok)

CODE, SERIAL = "12345678", "01S00C123456789"
PUSHALL = {"print": {"command": "push_status", "msg": 0, "sequence_id": "0",
    "nozzle_temper": 24.8, "nozzle_target_temper": 220, "bed_temper": 0.0, "bed_target_temper": 55, "chamber_temper": 31,
    "gcode_state": "PAUSE", "mc_percent": 12, "mc_remaining_time": 83, "layer_num": 4, "total_layer_num": 120,
    "subtask_name": "benchy", "cooling_fan_speed": "15", "big_fan1_speed": "0", "big_fan2_speed": "0", "heatbreak_fan_speed": "0",
    "wifi_signal": "-78dBm", "sdcard": False, "print_error": 0x07008003,
    "hms": [{"attr": 0x03000100, "code": 0x00010007}, {"attr": 0x07002100, "code": 0x00020004}, {"attr": 0x0D000100, "code": 0x00010001}],
    "upgrade_state": {"new_version_state": 1},
    "ams": {"tray_now": "1", "ams": [
        {"id": "0", "humidity": "5", "temp": "26.1", "tray": [
            {"id": "0", "tray_type": "PLA", "tray_sub_brands": "PLA Basic", "tray_color": "FF0000FF", "remain": 80},
            {"id": "1", "tray_type": "PETG", "tray_sub_brands": "PETG HF", "tray_color": "000000FF", "remain": 5},
            {"id": "2"}, {"id": "3", "tray_type": "TPU", "remain": -1}]},
        {"id": "1", "humidity": "2", "tray": [{"id": "0", "tray_type": "ABS", "remain": 50}]}]}}}
VERSION = {"info": {"command": "get_version", "sequence_id": "1", "module": [
    {"name": "ota", "sw_ver": "01.08.02.00", "product_name": "X1 Carbon"}, {"name": "ams/0", "sw_ver": "00.00.06.49"}]}}

def rl(n):
    o = b""
    while True:
        b = n % 128; n //= 128; o += bytes([b | (0x80 if n else 0)])
        if not n: return o

class Fake:
    """Answers CONNECT (checks bblp + code), SUBSCRIBE, and PUBLISH pushall/get_version like a printer would."""
    def __init__(self, cert, key):
        self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); self.ctx.load_cert_chain(cert, key)
        self.ls = socket.socket(); self.ls.bind(("127.0.0.1", 0)); self.ls.listen(5); self.port = self.ls.getsockname()[1]
        self.seen = []; threading.Thread(target=self.loop, daemon=True).start()
    def loop(self):
        while True:
            c, _ = self.ls.accept()
            threading.Thread(target=self.client, args=(c,), daemon=True).start()
    def client(self, raw):
        try: s = self.ctx.wrap_socket(raw, server_side=True)
        except (ssl.SSLError, OSError): return
        buf = b""
        def read():
            nonlocal buf
            while True:
                if len(buf) >= 2:
                    n, m, i = 0, 1, 1
                    while i < len(buf):
                        b = buf[i]; n += (b & 0x7F) * m; m *= 128; i += 1
                        if not b & 0x80: break
                    if len(buf) >= i + n and not buf[i - 1] & 0x80:
                        h, body = buf[0], buf[i:i + n]; buf = buf[i + n:]; return h, body
                d = s.recv(65536)
                if not d: raise EOFError
                buf += d
        def pub(topic, obj):
            t = topic.encode(); body = struct.pack(">H", len(t)) + t + json.dumps(obj).encode()
            s.sendall(b"\x30" + rl(len(body)) + body)
        try:
            while True:
                h, b = read(); t = h & 0xF0
                if t == 0x10:
                    i = 10; f = lambda: None
                    def rd():
                        nonlocal i; n = struct.unpack(">H", b[i:i + 2])[0]; v = b[i + 2:i + 2 + n]; i += 2 + n; return v.decode()
                    cid, user, pw = rd(), rd(), rd(); self.seen.append(("connect", user, pw == CODE))
                    s.sendall(bytes([0x20, 2, 0, 0 if (user == "bblp" and pw == CODE) else 5]))
                    if pw != CODE: s.close(); return
                elif t == 0x80:
                    pid = b[:2]; n = struct.unpack(">H", b[2:4])[0]; topic = b[4:4 + n].decode(); self.seen.append(("sub", topic))
                    s.sendall(bytes([0x90, 3]) + pid + (b"\x00" if topic == f"device/{SERIAL}/report" else b"\x80"))
                elif t == 0x30:
                    n = struct.unpack(">H", b[:2])[0]; topic = b[2:2 + n].decode(); msg = json.loads(b[2 + n:]); self.seen.append(("pub", topic, msg))
                    if topic != f"device/{SERIAL}/request": continue
                    if msg.get("pushing", {}).get("command") == "pushall": pub(f"device/{SERIAL}/report", PUSHALL)
                    if msg.get("info", {}).get("command") == "get_version": pub(f"device/{SERIAL}/report", VERSION)
                elif t == 0xE0: s.close(); return
        except (EOFError, OSError, ssl.SSLError): pass

tmp = tempfile.mkdtemp(); cert, key = os.path.join(tmp, "c.pem"), os.path.join(tmp, "k.pem")
subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", cert, "-days", "1",
                "-subj", f"/CN={SERIAL}"], check=True, capture_output=True)
fake = Fake(cert, key)

def doctor(*args, code=CODE, stdin=None, mode="scan", extra=None):
    env = dict(os.environ, BAMBU_PORT=str(fake.port), BAMBU_LISTEN="1", MODE=mode); env.update(extra or {})
    if code is not None and stdin is None: env["BAMBU_ACCESS_CODE"] = code
    r = subprocess.run([sys.executable, os.path.join(SF, "bambudoctor.py"), *args], capture_output=True, text=True, env=env, input=stdin, timeout=60)
    return r.returncode, r.stdout + r.stderr

# --- full scan against the fake printer
rc, out = doctor("scan", "--ip", "127.0.0.1", "--serial", SERIAL)
print(out[-200:] if rc not in (0, 1) else "")
check(rc == 1, "scan reports problems (exit 1)")
check(("connect", "bblp", True) in fake.seen, "logs in as bblp with the access code")
check(("sub", f"device/{SERIAL}/report") in fake.seen, "subscribes to device/<serial>/report")
check(any(x[0] == "pub" and x[1] == f"device/{SERIAL}/request" and x[2] == {"pushing": {"sequence_id": "0", "command": "pushall"}} for x in fake.seen), "publishes pushall")
check("fingerprint" in out and "this connection only" in out, "says the self-signed cert is accepted for this connection only")
check("ota: firmware 01.08.02.00" in out, "shows firmware from get_version")
check("Bed reads 0 C while heating" in out, "bed at 0 C while heating = sensor fault")
check("hotend fan is stopped" not in out, "no hotend-fan alarm while nozzle is cold")
check("paused" in out and "benchy" in out and "12% done" in out, "explains print state")
check("part cooling 100%" in out, "fan 15 -> 100%")
check("AMS A: humidity level 5" in out and "wet" in out and "AMS B: humidity level 2" in out, "AMS humidity per unit")
check("PETG HF" in out and "nearly empty" in out and "<- loaded now" in out and "slot 3: empty" in out, "AMS slots, remaining, loaded")
check("HMS 0300_0100_0001_0007" in out and "open circuit" in out, "HMS bed code explained")
check("HMS 0700_2100_0002_0004" in out and "broken in the toolhead" in out, "AMS code for another unit/slot matched")
check("hmscode/0D00_0100_0001_0001" in out and "not in Unbrick's table" in out, "unknown code gets the wiki link")
check("0700_8003" in out and "pull back" in out, "print_error explained")
check("Wi-Fi signal: -78dBm (weak" in out, "weak Wi-Fi flagged")
check("firmware update is available" in out, "update available flagged")
check(out.index("AMS feed / retraction") < out.index("Clogged nozzle"), "relevant fixes listed first")
check(CODE not in out, "access code never printed")
logtxt = open(os.path.join(STICK, "Reports", "bambudoctor.log")).read() if os.path.exists(os.path.join(STICK, "Reports", "bambudoctor.log")) else ""
check(CODE not in logtxt and logtxt, "access code never logged (log exists)")

# --- no serial typed and no broadcast: read it from the printer's certificate
rc, out = doctor("scan", "--ip", "127.0.0.1")
check("HMS 0300_0100_0001_0007" in out and "serial number from its certificate" in out, "serial taken from the printer certificate")
# --- code on stdin (how the app passes it)
rc, out = doctor("scan", "--ip", "127.0.0.1", "--serial", SERIAL, code=None, stdin=CODE + "\n")
check("HMS 0300_0100_0001_0007" in out, "access code accepted on stdin")
# --- wrong code
rc, out = doctor("scan", "--ip", "127.0.0.1", "--serial", SERIAL, code="00000000")
check(rc == 1 and "access code is wrong" in out, "wrong code explained")
# --- wrong serial
rc, out = doctor("scan", "--ip", "127.0.0.1", "--serial", "WRONG", code=CODE)
check(rc == 1 and "serial" in out, "wrong serial explained")
# --- nothing listening
rc, out = doctor("scan", "--ip", "127.0.0.1", extra={"BAMBU_PORT": "1"})
check(rc == 1 and "Nothing answers" in out, "closed port explained")
# --- auto without confirm does nothing
rc, out = doctor("scan", "--ip", "127.0.0.1", "--serial", SERIAL, mode="auto")
check("need the on-screen confirm" in out, "MODE=auto without confirm does nothing")
# --- read-only: only pushall/get_version were ever sent
cmds = [x[2] for x in fake.seen if x[0] == "pub"]
check(all(set(c) <= {"pushing", "info"} and (c.get("pushing") or c.get("info"))["command"] in ("pushall", "get_version") for c in cmds), "only read-only requests ever sent")

# --- SSDP parsing and a real broadcast on 2021
pkt = (b"NOTIFY * HTTP/1.1\r\nHOST: 239.255.255.250:1990\r\nServer: UPnP/1.0\r\nLocation: 192.168.1.77\r\nNT: urn:bambulab-com:device:3dprinter:1\r\n"
       b"USN: 01P00A123456789\r\nCache-Control: max-age=1800\r\nDevModel.bambu.com: C12\r\nDevName.bambu.com: Workshop\r\nDevConnect.bambu.com: lan\r\n"
       b"DevBind.bambu.com: free\r\nDevVersion.bambu.com: 01.07.00.00\r\n\r\n")
d = B.parse_ssdp(pkt, ("192.168.1.77", 2021))
check(d and d["model"] == "P1S" and d["serial"] == "01P00A123456789" and d["firmware"] == "01.07.00.00" and d["family"] == "p1", "SSDP NOTIFY parsed")
check(B.parse_ssdp(b"NOTIFY * HTTP/1.1\r\nServer: Roku\r\n\r\n", ("1.2.3.4", 1900)) is None, "non-Bambu SSDP ignored")
def blast():
    time.sleep(0.5); s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    for _ in range(5):
        try: s.sendto(pkt, ("127.0.0.1", 2021))
        except OSError: pass
        time.sleep(0.2)
threading.Thread(target=blast, daemon=True).start()
got = B.discover(3)
check(any(p["serial"] == "01P00A123456789" for p in got), "discover() hears a broadcast on UDP 2021")

# --- HMS helpers
check(B.hms_code(0x0C000100, 0x00010004) == "0C00_0100_0001_0004", "hms_code formatting")
check(B.wiki_url("0300_0100_0001_0007", "a1mini").startswith("https://wiki.bambulab.com/en/a1/troubleshooting/hmscode/"), "wiki URL per family")

# --- card + firmware (computer side)
card = tempfile.mkdtemp(); os.makedirs(os.path.join(card, "timelapse")); open(os.path.join(card, "timelapse", "v.mp4"), "wb").write(b"x" * 10000)
check(B.looks_like_bambu_card(card), "printer card recognised by its timelapse folder")
real_fs, B.fs_type = B.fs_type, lambda p: "exfat"       # this computer's temp folder isn't a memory card
check(B.check_card(card) == 0, "a good exFAT card passes")
B.fs_type = lambda p: "ntfs"; check(B.check_card(card) == 1, "a card the printer can't read is reported"); B.fs_type = real_fs
dl = tempfile.mkdtemp(); fw = os.path.join(dl, "X1C_offline_firmware_01.08.02.00.zip")
with zipfile.ZipFile(fw, "w") as z: z.writestr("x1c-v01.08.02.00.bin", b"FIRMWARE"); z.writestr("../evil.bin", b"no")
B.lay_out_firmware(fw, card)
check(open(os.path.join(card, "x1c-v01.08.02.00.bin"), "rb").read() == b"FIRMWARE", "official firmware laid out on the card")
check(not os.path.exists(os.path.join(os.path.dirname(card), "evil.bin")) and not os.path.exists(os.path.join(card, "evil.bin")), "zip path tricks skipped")
bad = os.path.join(dl, "cool_custom_fw.zip"); open(bad, "wb").write(b"x")
try: B.lay_out_firmware(bad, card); check(False, "unofficial file name refused")
except B.Stop: check(True, "unofficial file name refused")

shutil.rmtree(tmp, ignore_errors=True)
print("\nall passed" if not fails else f"\n{fails} FAILED"); sys.exit(1 if fails else 0)
