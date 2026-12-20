#!/usr/bin/env python3
"""Test the BadUSB guard inside a throwaway Linux VM (never on a real computer).
  limactl shell rstest -- sudo python3 /path/to/tests-badusb-guard.py
Fakes keyboards with uinput (virtual keyboards that type F24, a key that prints nothing) and, when the
kernel's dummy USB controller is there, fakes real USB devices with configfs gadgets: a storage stick
that is also a keyboard, a programmable board keyboard, and a known-brand keyboard that types too fast.
"""
import os, sys, time, json, struct, fcntl, errno, random, subprocess, threading, queue, glob, shutil

HERE = os.path.dirname(os.path.abspath(__file__))
GUARD = os.path.join(HERE, "ScanAndFix", "badusb_guard.py")
WORK = "/tmp/ub-badusb-guard-test"
STATE = WORK + "/state"
EV_KEY, EV_SYN, KEY_F24 = 1, 0, 194
EVENT = struct.Struct("llHHi")
UI_SET_EVBIT, UI_SET_KEYBIT, UI_DEV_CREATE, UI_DEV_DESTROY, UI_GET_SYSNAME = 0x40045564, 0x40045565, 0x5501, 0x5502, 0x8040552C
EVIOCGRAB = 0x40044590
results = []

def check(name, ok, detail=""):
    results.append((name, ok)); print(("PASS " if ok else "FAIL ") + name + (" - " + detail if detail else ""), flush=True)

# ------------------------------------------------------------------ virtual keyboards
class VKbd:
    def __init__(self, name, vendor=0x1234, product=0x0001):
        self.fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_KEY)
        for k in list(range(1, 89)) + [KEY_F24]: fcntl.ioctl(self.fd, UI_SET_KEYBIT, k)
        os.write(self.fd, name.encode()[:79].ljust(80, b"\0") + struct.pack("HHHHI", 0x06, vendor, product, 1, 0) + b"\0" * 1024)
        fcntl.ioctl(self.fd, UI_DEV_CREATE)
        buf = bytearray(64); fcntl.ioctl(self.fd, UI_GET_SYSNAME, buf)
        self.sysname = buf.split(b"\0")[0].decode()
        time.sleep(0.3)
        self.event = "/dev/input/" + os.path.basename(glob.glob("/sys/class/input/%s/event*" % self.sysname)[0])

    def key(self):
        for v in (1, 0):
            os.write(self.fd, EVENT.pack(0, 0, EV_KEY, KEY_F24, v) + EVENT.pack(0, 0, EV_SYN, 0, 0))

    def type(self, gaps):
        for g in gaps: self.key(); time.sleep(g)

    def close(self):
        try: fcntl.ioctl(self.fd, UI_DEV_DESTROY); os.close(self.fd)
        except OSError: pass

def grabbed_by_other(event):
    fd = os.open(event, os.O_RDONLY)
    try:
        fcntl.ioctl(fd, EVIOCGRAB, 1); fcntl.ioctl(fd, EVIOCGRAB, 0); return False
    except OSError as e:
        return e.errno == errno.EBUSY
    finally: os.close(fd)

# ------------------------------------------------------------------ the guard under test
class Guard:
    def __init__(self, *extra):
        env = dict(os.environ, UNBRICK_BADUSB_STATE=STATE)
        self.p = subprocess.Popen([sys.executable, GUARD, "watch", "--json", "--no-popup", "--log", WORK + "/alerts.log"] + list(extra),
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
        self.q = queue.Queue(); self.lines = []
        threading.Thread(target=self.pump, daemon=True).start()
        self.wait("started", 10)

    def pump(self):
        for line in self.p.stdout:
            self.lines.append(line.rstrip()); self.q.put(line)

    def wait(self, event, timeout, device=None):
        end = time.time() + timeout
        while time.time() < end:
            try: line = self.q.get(timeout=max(0.05, end - time.time()))
            except queue.Empty: break
            try: rec = json.loads(line)
            except ValueError: print("  non-JSON output: " + line.strip()); continue
            print("  guard: " + rec["message"])
            if rec["event"] == event and (device is None or rec.get("device") == device): return rec
        return None

    def stop(self):
        self.p.terminate()
        try: self.p.wait(10)
        except subprocess.TimeoutExpired: self.p.kill()
        time.sleep(0.3)
        while not self.q.empty():
            line = self.q.get().strip()
            try: line = json.loads(line)["message"]
            except ValueError: pass
            print("  guard: " + line)

def allow(n):
    env = dict(os.environ, UNBRICK_BADUSB_STATE=STATE)
    return subprocess.run([sys.executable, GUARD, "allow", str(n)], capture_output=True, text=True, env=env).stdout.strip()

# ------------------------------------------------------------------ USB gadgets on the dummy controller
CFG = "/sys/kernel/config/usb_gadget/ub_badusb_test"
KBD_DESC = bytes.fromhex("05010906a101050719e029e71500250175019508810295017508810395057501050819012905910295017503910395067508"
                         "150025730507190029738100c0")

def udc():
    u = glob.glob("/sys/class/udc/dummy_udc.*")
    return os.path.basename(u[0]) if u else None

def udc_free(name):
    for g in glob.glob("/sys/kernel/config/usb_gadget/*/UDC"):
        if open(g).read().strip() == name: return False
    return True

def w(p, v):
    with open(p, "w") as f: f.write(v)

def gadget(vid, pid, product, storage):
    gadget_down()
    os.makedirs(CFG); w(CFG + "/idVendor", hex(vid)); w(CFG + "/idProduct", hex(pid))
    os.makedirs(CFG + "/strings/0x409"); w(CFG + "/strings/0x409/product", product); w(CFG + "/strings/0x409/manufacturer", "Test")
    os.makedirs(CFG + "/configs/c.1")
    f = CFG + "/functions/hid.usb0"; os.makedirs(f)
    w(f + "/protocol", "1"); w(f + "/subclass", "1"); w(f + "/report_length", "8")
    with open(f + "/report_desc", "wb") as h: h.write(KBD_DESC)
    os.symlink(f, CFG + "/configs/c.1/hid.usb0")
    if storage:
        img = WORK + "/stick.img"
        if not os.path.exists(img):
            with open(img, "wb") as h: h.truncate(8 << 20)
        m = CFG + "/functions/mass_storage.usb0"; os.makedirs(m)
        w(m + "/lun.0/removable", "1"); w(m + "/lun.0/file", img)
        os.symlink(m, CFG + "/configs/c.1/mass_storage.usb0")
    w(CFG + "/UDC", udc())
    for _ in range(50):     # find the device on the host side
        for d in glob.glob("/sys/bus/usb/devices/*/idVendor"):
            if open(d).read().strip() == "%04x" % vid and open(os.path.dirname(d) + "/idProduct").read().strip() == "%04x" % pid:
                return os.path.basename(os.path.dirname(d))
        time.sleep(0.1)
    return None

def gadget_down():
    if not os.path.isdir(CFG): return
    try: w(CFG + "/UDC", "\n")
    except OSError: pass
    for l in glob.glob(CFG + "/configs/c.1/*.usb0"): os.remove(l)
    for d in glob.glob(CFG + "/configs/c.1/strings/*") + [CFG + "/configs/c.1"] + glob.glob(CFG + "/functions/*") + glob.glob(CFG + "/strings/*") + [CFG]:
        try: os.rmdir(d)
        except OSError: pass
    time.sleep(0.5)

def hidg():
    major_minor = open(CFG + "/functions/hid.usb0/dev").read().strip()
    for d in glob.glob("/dev/hidg*"):
        st = os.stat(d)
        if "%d:%d" % (os.major(st.st_rdev), os.minor(st.st_rdev)) == major_minor: return d

def usb_type_fast(n, seconds=4):
    """Press F24 n times as fast as the USB link allows. Writes block once the host stops listening, so use a thread."""
    sent = [0]
    def run():
        try:
            fd = os.open(hidg(), os.O_WRONLY)
            for _ in range(n):
                os.write(fd, bytes([0, 0, 0x73, 0, 0, 0, 0, 0])); os.write(fd, bytes(8)); sent[0] += 1
            os.close(fd)
        except OSError: pass
    th = threading.Thread(target=run, daemon=True); th.start(); th.join(seconds)
    return sent[0]

def attr(intf, name):
    try: return open("/sys/bus/usb/devices/%s/%s" % (intf, name)).read().strip()
    except OSError: return ""

def driver(intf):
    p = "/sys/bus/usb/devices/%s/driver" % intf
    return os.path.basename(os.path.realpath(p)) if os.path.exists(p) else ""

# ------------------------------------------------------------------ tests
def main():
    if os.geteuid() != 0: sys.exit("Run as root inside the test VM.")
    shutil.rmtree(WORK, ignore_errors=True); os.makedirs(WORK)
    subprocess.run(["modprobe", "uinput"], capture_output=True)
    first = subprocess.run([sys.executable, GUARD, "list", "--json"], capture_output=True, text=True, env=dict(os.environ, UNBRICK_BADUSB_STATE=STATE))
    check("list runs and prints JSON", first.returncode == 0 and all(json.loads(l) for l in first.stdout.splitlines()))

    old = VKbd("UB Test Old Keyboard")          # plugged in before the guard: must never be touched
    g = Guard()
    old.type([0.005] * 60)
    check("keyboard present before start is never blocked", g.wait("typing-blocked", 2) is None and not grabbed_by_other(old.event))

    fast = VKbd("UB Test Fast Typer")
    check("new keyboard is watched", g.wait("watching", 3, "UB Test Fast Typer") is not None)
    fast.type([0.005] * 60)
    rec = g.wait("typing-blocked", 3, "UB Test Fast Typer")
    check("100 keys/s keyboard is blocked", rec is not None, rec and rec["reason"] or "")
    check("its keys are grabbed (reach nothing else)", grabbed_by_other(fast.event))
    if rec:
        out = allow(rec["id"])
        check("allow command answers in one plain line", out.count("\n") == 0 and "Allowed" in out, out)
        g.wait("allowed", 3)
        check("after allow the keyboard works again", not grabbed_by_other(fast.event))

    human = VKbd("UB Test Human Typist")
    g.wait("watching", 3, "UB Test Human Typist")
    human.type([random.uniform(0.06, 0.3) for _ in range(30)])
    check("human-speed typing is left alone", g.wait("typing-blocked", 1.5) is None and not grabbed_by_other(human.event))

    metro = VKbd("UB Test Metronome")
    g.wait("watching", 3, "UB Test Metronome")
    metro.type([0.05] * 25)                     # 20 keys/s: under the speed limit, but perfectly even
    rec = g.wait("typing-blocked", 2, "UB Test Metronome")
    check("perfectly regular typing is blocked", rec is not None, rec and rec["reason"] or "")

    jit = VKbd("UB Test Jittery Typer")
    g.wait("watching", 3, "UB Test Jittery Typer")
    jit.type([random.uniform(0.005, 0.03) for _ in range(45)])   # uneven, but ~60 keys/s
    rec = g.wait("typing-blocked", 2, "UB Test Jittery Typer")
    check("uneven but superhuman typing is blocked by speed", rec is not None and "under a second" in rec["reason"], rec and rec["reason"] or "")

    u = udc()
    if not u or not udc_free(u):
        print("SKIP USB gadget tests: no free dummy USB controller in this VM")
    else:
        try:
            port = gadget(0xabcd, 0x1234, "Totally Normal Stick", storage=True)
            rec = g.wait("blocked", 6, "Totally Normal Stick")
            hid_if = port + ":1.0"; st_if = port + ":1.1"
            check("storage stick that is also a keyboard is blocked", rec is not None, rec and rec["reason"] or "")
            check("its keyboard part is switched off", attr(hid_if, "authorized") == "0" and driver(hid_if) == "", driver(hid_if))
            time.sleep(1)
            check("its storage part still works", driver(st_if) == "usb-storage", driver(st_if))
            if rec:
                allow(rec["id"]); time.sleep(1)
                check("allow switches the keyboard part back on", attr(hid_if, "authorized") == "1" and driver(hid_if) == "usbhid")

            port = gadget(0x2341, 0x8036, "Board Keyboard", storage=False)
            rec = g.wait("blocked", 6, "Board Keyboard")
            check("programmable-board keyboard is blocked", rec is not None and attr(port + ":1.0", "authorized") == "0")

            port = gadget(0xabcd, 0x1236, "Mystery Keyboard", storage=False)
            rec = g.wait("blocked", 6, "Mystery Keyboard")
            check("keyboard from an unknown maker is blocked", rec is not None and "unknown maker" in rec["reason"])

            port = gadget(0x046d, 0xc31c, "Brand Keyboard", storage=False)
            check("known-brand keyboard is allowed but watched", g.wait("watching", 5) is not None and attr(port + ":1.0", "authorized") == "1")
            sent = usb_type_fast(200)
            rec = g.wait("typing-blocked", 4)
            check("known-brand keyboard typing too fast is blocked", rec is not None, "%d keys sent" % sent)
            time.sleep(0.5)
            check("...and its USB keyboard part is switched off", attr(port + ":1.0", "authorized") == "0")
            gadget_down()
            g.stop()

            g = Guard("--strict")
            port = gadget(0xabcd, 0x1235, "Strict Test Stick", storage=True)
            ever_bound = False; end = time.time() + 3
            while time.time() < end:
                if driver(port + ":1.0"): ever_bound = True
                time.sleep(0.01)
            rec = g.wait("blocked", 3, "Strict Test Stick")
            check("strict: keyboard part never even starts", rec is not None and not ever_bound)
            check("strict: storage part is let through", driver(port + ":1.1") == "usb-storage", driver(port + ":1.1"))
            gadget_down()
            g.stop()
            defaults = lambda: {open(p).read().strip() for p in glob.glob("/sys/bus/usb/devices/usb*/interface_authorized_default")}
            check("strict mode is undone when the guard stops", defaults() == {"1"}, str(defaults()))

            g = Guard("--strict"); g.p.kill(); g.p.wait(); time.sleep(0.3)    # a guard killed outright can't clean up
            stuck = defaults() == {"0"}
            out = subprocess.run([sys.executable, GUARD, "restore"], capture_output=True, text=True, env=dict(os.environ, UNBRICK_BADUSB_STATE=STATE)).stdout
            check("restore undoes strict mode after a crash", stuck and defaults() == {"1"}, out.strip())
            lst = subprocess.run([sys.executable, GUARD, "list"], capture_output=True, text=True, env=dict(os.environ, UNBRICK_BADUSB_STATE=STATE)).stdout
            check("list shows blocks with their allow command", "Blocked #" in lst and " allow " in lst)
            g = None
        finally:
            gadget_down()
    if g: g.stop()
    for k in (old, fast, human, metro, jit): k.close()
    log = open(WORK + "/alerts.log").read() if os.path.exists(WORK + "/alerts.log") else ""
    check("no raw errors in output or log", "Traceback" not in log and not any("Traceback" in l for l in (g.lines if g else [])))
    bad = [n for n, ok in results if not ok]
    print("\n%d passed, %d failed" % (len(results) - len(bad), len(bad)))
    sys.exit(1 if bad else 0)

if __name__ == "__main__":
    main()
