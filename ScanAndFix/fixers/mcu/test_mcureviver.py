#!/usr/bin/env python3
"""Tests for mcureviver.py with no hardware: pty fakes of the ESP ROM bootloader and an Arduino STK500 bootloader,
and a folder pretending to be a Pico's RPI-RP2 drive.  python3 fixers/mcu/test_mcureviver.py"""
import os, sys, pty, struct, threading, tempfile, shutil, time, tty
HERE = os.path.dirname(os.path.abspath(__file__)); SF = os.path.dirname(os.path.dirname(HERE))
TMP = tempfile.mkdtemp(); os.environ["UNBRICK_STICK"] = TMP
sys.path.insert(0, SF); import mcureviver as m

def fake(handler):
    mfd, sfd = pty.openpty(); tty.setraw(sfd); name = os.ttyname(sfd)
    def loop():
        buf = b""
        while True:
            try: d = os.read(mfd, 4096)
            except OSError: return
            buf = handler(mfd, buf + d)
    threading.Thread(target=loop, daemon=True).start(); return name, sfd

REGS = {0x40001000: 0x00f01d83, 0x3FF5A004: 0x5566aabb, 0x3FF5A008: 0x0000c4dd}
def esp_rom(fd, buf):
    while buf.count(b"\xc0") >= 2:
        s = buf.index(b"\xc0"); e = buf.index(b"\xc0", s + 1)
        pkt = m.unslip(buf[s + 1:e]); buf = buf[e:] if e == s + 1 else buf[e + 1:]
        if len(pkt) < 8: continue
        op = pkt[1]; data = pkt[8:]
        if op == 0x08: os.write(fd, m.slip(struct.pack("<BBHI", 1, 8, 4, 0) + b"\0\0\0\0"))
        elif op == 0x0A:
            v = REGS.get(struct.unpack("<I", data[:4])[0], 0)
            os.write(fd, m.slip(struct.pack("<BBHI", 1, 0x0A, 4, v) + b"\0\0\0\0"))
        elif op == 0x14: os.write(fd, m.slip(struct.pack("<BBHI", 1, 0x14, 4, 0) + b"\x01\0\0\0"))   # old ROM: refuses
    return buf

def stk(fd, buf):
    out = b""
    while len(buf) >= 2:
        if buf[:2] == b"\x30\x20": out += b"\x14\x10"; buf = buf[2:]
        elif buf[:2] == b"\x75\x20": out += b"\x14\x1e\x95\x0f\x10"; buf = buf[2:]
        elif buf[:2] == b"\x51\x20": out += b"\x14\x10"; buf = buf[2:]
        else: buf = buf[1:]
    if out: os.write(fd, out)
    return buf

fails = 0
def check(name, ok):
    global fails; print(("ok   " if ok else "FAIL ") + name); fails += not ok

p, _ = fake(esp_rom)
r = m.esp_probe(p); check("ESP ROM sync + chip + MAC", r == {"chip": "ESP32", "mac": "c4:dd:55:66:aa:bb"})
check("ESP: nothing answers on an Arduino port", m.esp_probe(fake(stk)[0]) is None)
r = m.stk500v1(fake(stk)[0]); check("STK500v1 sync + signature", r and r["chip"] == "ATmega328P" and r["baud"] == 115200)
check("STK500v1: ESP port doesn't answer", m.stk500v1(fake(esp_rom)[0]) is None)
check("classify CH340 / Pico boot / Leonardo", m.classify("1A86", "7523")[0] == "serial" and m.classify("2e8a", "0003")[0] == "rp2" and m.classify("2341", "8036")[0] == "leo")

drv = os.path.join(TMP, "RPI-RP2"); os.makedirs(drv)
open(os.path.join(drv, "INFO_UF2.TXT"), "w").write("UF2 Bootloader v3.0\nModel: Raspberry Pi RP2\nBoard-ID: RPI-RP2\n")
blk = struct.pack("<IIIIIIII", *m.UF2_MAGIC, 0, 0x10000000, 256, 0, 1, 0xe48bff56) + b"\0" * 476 + b"\x30\x6f\xb1\x0a"
open(os.path.join(drv, "CURRENT.UF2"), "wb").write(blk)
os.environ["MCU_RP2_DIR"] = drv; os.environ["MCU_FAKE_USB"] = '[["2e8a","0003","RP2 Boot"]]'; os.environ["MCU_FAKE_PORTS"] = ""
check("Pico drive found", m.rp2_drives() == [drv] and not m.rp2_info(drv)["rp2350"])
check("flash without typed word is refused", m.main(["erase", drv]) == 1 and not os.path.exists(os.path.join(drv, "flash_nuke.uf2")))
os.makedirs(m.DL, exist_ok=True); open(os.path.join(m.DL, "flash_nuke.uf2"), "wb").write(blk)   # no download in tests
check("erase with --confirm ERASE copies flash_nuke + backs up", m.main(["erase", drv, "--confirm", "ERASE"]) == 0
      and os.path.exists(os.path.join(drv, "flash_nuke.uf2")) and len(os.listdir(m.BACKUPS)) == 1)
os.remove(os.path.join(drv, "CURRENT.UF2"))
check("undo puts the saved program back", m.main(["undo", drv, "--confirm", "RESTORE"]) == 0 and any(f.startswith("pico-") for f in os.listdir(drv)))
check("not-a-uf2 is refused", not m.uf2_ok(os.path.join(drv, "INFO_UF2.TXT")))
m.MODE = "scan"; check("doctor on fake Pico", m.doctor() == 0)
os.environ["MCU_FAKE_USB"] = "[]"; os.environ["MCU_RP2_DIR"] = "/nonexistent"
check("doctor with nothing plugged in", m.doctor() == 1)
os.environ["MCU_FAKE_USB"] = '[["10c4","ea60","CP2102"]]'; os.environ["MCU_FAKE_PORTS"] = fake(esp_rom)[0]
check("doctor finds ESP32 behind a CP210x", m.doctor(closer=True) == 0)
shutil.rmtree(TMP); print("all passed" if not fails else f"{fails} failed"); sys.exit(1 if fails else 0)
