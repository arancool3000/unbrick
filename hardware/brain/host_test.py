#!/usr/bin/env python3
"""Tests for the host side of the Unbrick Brain (ScanAndFix/brain.py and brain_hook.py). Mac/Linux only.

A pseudo-terminal stands in for the ESP32-S3: the test opens the "device" end, brain.py opens the tty end
just as it would /dev/cu.usbmodem* or /dev/ttyACM0. No hardware needed.

    python3 hardware/brain/host_test.py
"""
import os, subprocess, sys, threading, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCAN = os.path.join(HERE, "..", "..", "ScanAndFix")
sys.path.insert(0, SCAN)
import brain, brain_hook  # noqa: E402


class FakeDevice:
    """mode: 'brain' answers PONG; 'silent' says nothing; 'garbage' answers noise; 'chatty' floods noise forever."""

    def __init__(self, mode="brain", boot_noise=b""):
        self.master, self.slave = os.openpty()
        self.path = os.ttyname(self.slave)
        import tty; tty.setraw(self.slave)    # a real USB CDC device has no tty echo; without this the pty echoes back
        self.mode, self.boot_noise = mode, boot_noise
        self.lines, self.raw = [], b""
        self.stop = threading.Event()
        self.t = threading.Thread(target=self._run, daemon=True); self.t.start()

    def _say(self, b):
        try: os.write(self.master, b)
        except OSError: pass

    def _run(self):
        import select
        buf = b""
        while not self.stop.is_set():
            if self.mode == "chatty": self._say(b"\x00\xffnoise noise noise\r\n" * 4)
            try:
                r, _, _ = select.select([self.master], [], [], 0.02)
                if not r: continue
                d = os.read(self.master, 1024)
            except OSError:
                return
            if not d: return
            self.raw += d; buf += d
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                line = line.decode("ascii", "replace").rstrip("\r")
                self.lines.append(line)
                if line == "PING":
                    if self.mode == "brain": self._say(self.boot_noise + b"PONG unbrick-brain 1.0.0\r\n")   # as the firmware does
                    elif self.mode == "garbage": self._say(b"\xfe\xfePANG\r\nPONGO\r\nERR ?\r\n\x00PING\r\n")
                elif self.mode == "brain" and line == "NOISE?":
                    self._say(b"stray chatter\r\n")                  # the real firmware never answers anything but PING

    def unplug(self):
        """Like pulling the stick out: the device end vanishes."""
        self.stop.set()
        for fd in (self.master, self.slave):
            try: os.close(fd)
            except OSError: pass
        self.t.join(1)

    def close(self):
        self.unplug()


def wait_for(cond, secs=2.0):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if cond(): return True
        time.sleep(0.02)
    return cond()


class TestBrain(unittest.TestCase):
    def setUp(self):
        self.devs = []

    def tearDown(self):
        for d in self.devs: d.close()

    def dev(self, *a, **k):
        d = FakeDevice(*a, **k); self.devs.append(d); return d

    def test_finds_and_sends(self):
        d = self.dev("brain")
        b = brain.Brain.find(ports=[d.path])
        self.assertIsNotNone(b)
        self.assertTrue(b.state("fixing", 40))
        self.assertTrue(b.state("done"))
        self.assertTrue(b.text("Checking\nSTATE error 1"))          # a newline can't smuggle in a second command
        self.assertTrue(b.state("fixing", 250))                      # clamped
        self.assertTrue(b.text(""))                                  # clears the message
        self.assertTrue(b.ping())
        self.assertTrue(wait_for(lambda: len(d.lines) >= 7))
        self.assertEqual(d.lines, ["PING", "STATE fixing 40", "STATE done", "TEXT Checking STATE error 1", "STATE fixing 100", "TEXT", "PING"])
        b.close()

    def test_bad_input_is_ignored_not_sent(self):
        d = self.dev("brain")
        b = brain.Brain.find(ports=[d.path])
        self.assertFalse(b.state("no spaces allowed"))
        self.assertFalse(b.state(""))
        self.assertFalse(b.state("happy"))                           # not a state the firmware knows
        self.assertTrue(b.state("Scanning", "lots"))                 # a bad percent is dropped, the state still goes
        self.assertTrue(b.text("x" * 500))
        self.assertTrue(wait_for(lambda: len(d.lines) >= 3))
        self.assertEqual(d.lines[:2], ["PING", "STATE scanning"])
        self.assertEqual(len(d.lines[2]), len("TEXT ") + brain.TEXT_MAX)

    def test_odd_values_never_raise(self):
        class Bad:
            def __str__(self): raise RuntimeError("no")
        d = self.dev("brain")
        b = brain.Brain.find(ports=[d.path])
        self.assertTrue(b.state("fixing", float("inf")))             # percent dropped, state still sent
        self.assertTrue(b.state("fixing", float("nan")))
        self.assertFalse(b.state(Bad()))
        self.assertFalse(b.text(Bad()))
        self.assertTrue(b.text(b"Hi\nSTATE error"))                  # bytes are decoded, not sent as b'...'
        self.assertTrue(wait_for(lambda: len(d.lines) >= 4))
        self.assertEqual(d.lines, ["PING", "STATE fixing", "STATE fixing", "TEXT Hi STATE error"])

    def test_boot_noise_before_pong_is_fine(self):
        d = self.dev("brain", boot_noise=b"ESP-ROM:esp32s3\r\nbooting...\r\n")
        self.assertIsNotNone(brain.Brain.find(ports=[d.path]))

    def test_missing_device(self):
        t = time.monotonic()
        self.assertIsNone(brain.Brain.find(ports=[]))
        self.assertIsNone(brain.Brain.find(ports=["/dev/does-not-exist-brain"]))
        self.assertLess(time.monotonic() - t, 0.5)

    def test_real_discovery_with_nothing_plugged_in(self):
        # on this machine there is no brain: must be quick, quiet and None
        os.environ.pop("UNBRICK_BRAIN_PORT", None)
        t = time.monotonic()
        self.assertIsNone(brain.Brain.find())
        self.assertLess(time.monotonic() - t, 8)

    def test_other_cdc_device_only_sees_ping(self):
        d = self.dev("silent")
        t = time.monotonic()
        self.assertIsNone(brain.Brain.find(ports=[d.path]))
        self.assertLess(time.monotonic() - t, brain.PING_TIMEOUT + 0.5)
        time.sleep(0.1)
        self.assertTrue(d.lines and all(l == "PING" for l in d.lines), d.lines)
        self.assertEqual(d.raw.replace(b"PING\n", b""), b"")       # not a single other byte

    def test_garbage_replies(self):
        d = self.dev("garbage")
        self.assertIsNone(brain.Brain.find(ports=[d.path]))
        time.sleep(0.1)
        self.assertEqual(d.raw.replace(b"PING\n", b""), b"")

    def test_chatty_device_is_time_limited(self):
        d = self.dev("chatty")
        t = time.monotonic()
        self.assertIsNone(brain.Brain.find(ports=[d.path]))
        self.assertLess(time.monotonic() - t, brain.PING_TIMEOUT + 0.5)
        self.assertEqual(d.raw.replace(b"PING\n", b""), b"")

    def test_skips_non_brain_then_finds_brain(self):
        other, real = self.dev("silent"), self.dev("brain")
        b = brain.Brain.find(ports=[other.path, real.path])
        self.assertIsNotNone(b)
        self.assertEqual(b.path, real.path)
        self.assertEqual(other.raw.replace(b"PING\n", b""), b"")

    def test_unplugged_mid_run(self):
        d = self.dev("brain")
        b = brain.Brain.find(ports=[d.path])
        self.assertTrue(b.state("fixing", 10))
        d.unplug()
        t = time.monotonic()
        results = [b.state("fixing", 20), b.text("hello"), b.state("done", 100), b.ping()]
        self.assertLess(time.monotonic() - t, 2 * brain.WRITE_TIMEOUT + 0.5)
        self.assertFalse(results[-1])
        self.assertFalse(b.alive)
        self.assertFalse(b.state("done"))                            # stays quiet afterwards

    def test_device_stops_reading(self):
        # a hung device whose buffer fills: writes give up after WRITE_TIMEOUT, then it's treated as gone
        d = self.dev("brain")
        b = brain.Brain.find(ports=[d.path])
        d.stop.set(); d.t.join(1)
        t = time.monotonic(); ok = True
        for _ in range(4000):
            if not b.text("y" * 60): ok = False; break
        self.assertFalse(ok)
        self.assertLess(time.monotonic() - t, 5)


class TestCLI(unittest.TestCase):
    def cli(self, *args, port=None):
        env = dict(os.environ)
        env.pop("UNBRICK_BRAIN_PORT", None)
        if port: env["UNBRICK_BRAIN_PORT"] = port
        p = subprocess.run([sys.executable, os.path.join(SCAN, "brain.py"), *args], capture_output=True, text=True, env=env, timeout=30)
        return p.returncode, p.stdout + p.stderr

    def test_missing(self):
        rc, out = self.cli("ping", port="/dev/does-not-exist-brain")
        self.assertEqual(rc, 1)
        self.assertIn("No Unbrick Brain", out)
        self.assertNotIn("Traceback", out)

    def test_usage(self):
        rc, out = self.cli()
        self.assertEqual(rc, 2); self.assertNotIn("Traceback", out)
        rc, out = self.cli("state")
        self.assertEqual(rc, 2); self.assertNotIn("Traceback", out)
        rc, out = self.cli("state", "sparkly", port="/dev/does-not-exist-brain")   # wrong command: 2, even with no brain
        self.assertEqual(rc, 2); self.assertIn("one of", out)

    def test_closed_pipe_is_quiet(self):
        env = dict(os.environ, UNBRICK_BRAIN_PORT="/dev/does-not-exist-brain")
        p = subprocess.Popen([sys.executable, os.path.join(SCAN, "brain.py"), "ping"], stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, env=env)
        p.stdout.close()                                             # the reader went away before we printed
        err = p.stderr.read().decode(); p.wait(30)
        self.assertEqual(err, "")
        self.assertEqual(p.returncode, 1)

    def test_ping_state_text(self):
        d = FakeDevice("brain")
        try:
            self.assertEqual(self.cli("ping", port=d.path)[0], 0)
            self.assertEqual(self.cli("state", "scanning", "30", port=d.path)[0], 0)
            rc, out = self.cli("state", "sparkly", port=d.path)
            self.assertEqual(rc, 2); self.assertIn("one of", out)
            rc, out = self.cli("text", "All", "good", port=d.path)
            self.assertEqual(rc, 0); self.assertNotIn("Traceback", out)
            self.assertTrue(wait_for(lambda: "TEXT All good" in d.lines))
            self.assertIn("STATE scanning 30", d.lines)
            self.assertNotIn("STATE sparkly", d.lines)
        finally:
            d.close()


AUTO_RUN = ["[[pass 1]]", "Checking disk...", "FOUND: /Users/someone/Downloads/bad.exe", "changed file /etc/hosts",
            "[[pass-result 1 2]]", "[[verify]]", "all quiet", "[[verify-result 0]]", "[[prepare]]", "[[finished]]", None]


class TestTracker(unittest.TestCase):
    def run_lines(self, lines):
        got = []
        t = brain_hook.Tracker(send=lambda s, p=None, m=None: got.append((s, p, m)))
        for l in lines: t.feed(l)
        return got

    def test_auto_run_clean_at_the_end(self):
        got = self.run_lines(AUTO_RUN)
        self.assertEqual([g[0] for g in got], ["fixing"] * 4 + ["scanning"] * 3 + ["done"])
        self.assertEqual(got[0], ("fixing", 5, "Checking and repairing"))
        self.assertEqual(got[2][2], "Found 2 to fix")
        self.assertEqual(got[-2], ("scanning", 92, "Saving rescue info"))
        self.assertEqual(got[-1], ("done", 100, "All good"))
        self.assertTrue(all(g[0] in brain.STATES for g in got))
        self.assertFalse(any("/Users" in (g[2] or "") or "hosts" in (g[2] or "") for g in got))   # no output text leaks

    def test_auto_run_problem_left(self):
        got = self.run_lines(["[[pass 1]]", "FOUND: x", "[[pass-result 1 1]]", "[[verify]]", "FOUND: x",
                              "[[verify-result 1]]", "[[pass 2]]", "FOUND: x", "[[pass-result 2 1]]", "[[verify]]",
                              "FOUND: x", "[[verify-result 1]]", "[[finished]]", None])
        self.assertIn(("fixing", 35, "Repairing again (round 2 of 3)"), got)
        self.assertIn(("scanning", None, "Still 1 to fix"), got)
        self.assertEqual(got[-1], ("attention", 100, "1 problem needs you"))

    def test_plain_job(self):
        self.assertEqual(self.run_lines(["/dev/disk0 ...", "/dev/disk1 ...", None]), [("scanning", None, "Working"), ("done", 100, "Done")])
        got = self.run_lines(["scanning", "missing file /usr/bin/x", "missing file /usr/bin/y", None])
        self.assertEqual(got[-1], ("attention", 100, "2 problems found"))

    def test_could_not_start(self):
        got = self.run_lines(["could not start: [Errno 2] No such file", None])
        self.assertEqual(got[1], ("error", None, "Couldn't start that tool"))
        self.assertEqual(got[-1], ("error", None, "Couldn't start that tool"))

    def test_auto_run_that_could_not_start_is_not_all_good(self):
        # gui.run(): the tool fails to start, run_once counts 0 problems, so pass-result says 0 and the job finishes
        got = self.run_lines(["[[pass 1]]", "could not start: [Errno 2] No such file", "[[pass-result 1 0]]", "[[finished]]", None])
        self.assertEqual(got[-1], ("error", None, "Couldn't start that tool"))
        self.assertNotIn("All good", [g[2] for g in got])

    def test_spoofed_markers_stay_sane(self):
        got = self.run_lines(["[[pass -7]]", "[[pass 99]]", "[[pass-result 1 -3]]", "[[pass " + "9" * 5000 + "]]"])
        for s, p, m in got:
            self.assertTrue(p is None or 0 <= p <= 100, (s, p, m))
            self.assertNotIn("-", m)
        self.assertIn(("fixing", 65, "Repairing again (round 3 of 3)"), got)


class FakeBrain:
    def __init__(self): self.calls = []; self.alive = True; self.fail_after = None
    def _ok(self):
        if self.fail_after is not None and len(self.calls) >= self.fail_after: self.alive = False
        return self.alive
    def state(self, n, p=None):
        if not self._ok(): return False
        self.calls.append(("state", n, p)); return True
    def text(self, m):
        if not self._ok(): return False
        self.calls.append(("text", m)); return True


class TestHook(unittest.TestCase):
    def test_queue_is_a_normal_queue_and_drives_the_brain(self):
        fake = FakeBrain()
        link = brain_hook._Link(finder=lambda: fake)
        old = brain_hook._LINK; brain_hook._LINK = link
        try:
            q = brain_hook.Queue()
            for l in AUTO_RUN: q.put(l)
            got = []
            while True:
                x = q.get_nowait(); got.append(x)
                if x is None: break
            self.assertEqual(got, AUTO_RUN)                          # the page sees exactly what it did before
            self.assertTrue(wait_for(lambda: ("text", "All good") in fake.calls))
            self.assertEqual(fake.calls[-2:], [("state", "done", 100), ("text", "All good")])
        finally:
            brain_hook._LINK = old

    def test_missing_brain_never_blocks(self):
        tries = []
        link = brain_hook._Link(finder=lambda: tries.append(1) or time.sleep(0.5))   # slow finder, finds nothing
        old = brain_hook._LINK; brain_hook._LINK = link
        try:
            q = brain_hook.Queue()
            t = time.monotonic()
            for i in range(2000): q.put("line %d FOUND: x" % i)
            q.put(None)
            self.assertLess(time.monotonic() - t, 0.5)
            time.sleep(0.7)
            self.assertEqual(len(tries), 1)                          # backs off instead of hammering discovery
        finally:
            brain_hook._LINK = old

    def test_brain_vanishes_then_returns(self):
        first, second = FakeBrain(), FakeBrain()
        first.fail_after = 2
        pool = [first, None, second]
        link = brain_hook._Link(finder=lambda: pool.pop(0) if pool else None)
        old = brain_hook._LINK; brain_hook._LINK = link
        try:
            t = brain_hook.Tracker()
            t.feed("[[pass 1]]")
            self.assertTrue(wait_for(lambda: len(first.calls) == 2))
            t.feed("[[pass-result 1 0]]")                           # first brain dies here, silently
            time.sleep(0.2)
            link.next_find = 0                                       # skip the 15 s back-off for the test
            t.feed("[[finished]]")
            with link.cv: link.cv.notify()
            self.assertTrue(wait_for(lambda: ("text", "All good") in second.calls, 3))
        finally:
            brain_hook._LINK = old

    def test_real_device_through_hook(self):
        d = FakeDevice("brain")
        link = brain_hook._Link(finder=lambda: brain.Brain.find(ports=[d.path]))
        old = brain_hook._LINK; brain_hook._LINK = link
        try:
            q = brain_hook.Queue()
            for l in AUTO_RUN: q.put(l)
            self.assertTrue(wait_for(lambda: "TEXT All good" in d.lines, 3))
            self.assertEqual(d.lines[0], "PING")
            self.assertIn("STATE done 100", d.lines)
            self.assertFalse(any("/Users" in l for l in d.lines))
            d.unplug()
            q2 = brain_hook.Queue(); t = time.monotonic()
            for l in AUTO_RUN: q2.put(l)                             # device gone: still instant and quiet
            self.assertLess(time.monotonic() - t, 0.2)
        finally:
            brain_hook._LINK = old; d.close()

    def test_keepalive_while_busy_only(self):
        fake = FakeBrain()
        link = brain_hook._Link(finder=lambda: fake)
        old_k = brain_hook.KEEPALIVE; brain_hook.KEEPALIVE = 0.2
        try:
            link.update("fixing", 30, "Repairing")
            time.sleep(0.75)
            n = sum(1 for c in fake.calls if c == ("state", "fixing", 30))
            self.assertGreaterEqual(n, 3)                            # repeated, so the light doesn't drop to "waiting"
            self.assertEqual(sum(1 for c in fake.calls if c[0] == "text"), 1)
            link.update("done", 100, "All good")
            time.sleep(0.2); before = len(fake.calls); time.sleep(0.6)
            self.assertEqual(len(fake.calls), before)                # finished states are not repeated
        finally:
            brain_hook.KEEPALIVE = old_k

    def test_switch_off(self):
        os.environ["UNBRICK_NO_BRAIN"] = "1"
        try:
            link = brain_hook._Link(finder=lambda: self.fail("should not look for a brain"))
            link.update("fixing", 5, "x"); time.sleep(0.1)
            self.assertIsNone(link.thread)
        finally:
            del os.environ["UNBRICK_NO_BRAIN"]
        os.environ["UNBRICK_NO_BRAIN"] = "0"                         # "0" means on, not off
        try: self.assertFalse(brain_hook._Link(finder=lambda: None).off)
        finally: del os.environ["UNBRICK_NO_BRAIN"]


class TestDiscoveryParsers(unittest.TestCase):
    IOREG = """+-o USB2.0 Hub@02400000  <class IOUSBHostDevice, id 0x1>
  | {
  |   "USB Product Name" = "USB2.0 Hub"
  | }
  +-o AppleUSB20Hub@02400000  <class AppleUSB20Hub, id 0x2>
  | +-o AppleUSB20HubPort@02410000  <class AppleUSB20HubPort, id 0x3>
  | | +-o Unbrick Brain@02410000  <class IOUSBHostDevice, id 0x4>
  | |   | {
  | |   |   "USB Product Name" = "Unbrick Brain"
  | |   | }
  | |   +-o IOUSBHostInterface@0  <class IOUSBHostInterface, id 0x5>
  | |   | +-o AppleUSBACMData  <class AppleUSBACMData, id 0x6>
  | |   |   +-o IOSerialBSDClient  <class IOSerialBSDClient, id 0x7>
  | |   |       {
  | |   |         "IOCalloutDevice" = "/dev/cu.usbmodem2401"
  | |   |       }
  | +-o AppleUSB20HubPort@02420000  <class AppleUSB20HubPort, id 0x8>
  | | +-o Some Arduino@02420000  <class IOUSBHostDevice, id 0x9>
  | |   | {
  | |   |   "USB Product Name" = "Arduino Uno"
  | |   | }
  | |   +-o IOSerialBSDClient  <class IOSerialBSDClient, id 0xa>
  | |       {
  | |         "IOCalloutDevice" = "/dev/cu.usbmodem2402"
  | |       }
"""

    def test_mac_ioreg(self):
        self.assertEqual(brain._mac_ports_from_ioreg(self.IOREG), ["/dev/cu.usbmodem2401"])
        self.assertEqual(brain._mac_ports_from_ioreg(""), [])
        self.assertEqual(brain._mac_ports_from_ioreg('"IOCalloutDevice" = "/dev/cu.x"'), [])     # no device around it

    def test_mac_ioreg_named_interface(self):
        # the CDC interface node carries its own string ("TinyUSB CDC"): the device's name further up still counts
        named = self.IOREG.replace('+-o IOUSBHostInterface@0  <class IOUSBHostInterface, id 0x5>',
                                   '+-o IOUSBHostInterface@0  <class IOUSBHostInterface, id 0x5>\n'
                                   '  | |   | | {\n  | |   | |   "USB Product Name" = "TinyUSB CDC"\n  | |   | | }')
        self.assertIn('"TinyUSB CDC"', named)
        self.assertEqual(brain._mac_ports_from_ioreg(named), ["/dev/cu.usbmodem2401"])

    def test_linux_sysfs(self):
        import tempfile
        root = tempfile.mkdtemp()
        def dev(tty, product):
            usb = os.path.join(root, "sys/devices/usb1/1-1." + tty); intf = os.path.join(usb, "1-1:1.0")
            os.makedirs(os.path.join(intf, "tty", tty))
            if product is not None:
                with open(os.path.join(usb, "product"), "w") as f: f.write(product + "\n")
            os.makedirs(os.path.join(root, "sys/class/tty", tty))
            os.symlink(intf, os.path.join(root, "sys/class/tty", tty, "device"))
        dev("ttyACM0", "Arduino Uno"); dev("ttyACM1", "Unbrick Brain"); dev("ttyACM2", None)
        os.makedirs(os.path.join(root, "sys/class/tty/ttyS0"))
        self.assertEqual(brain._linux_candidates(root), ["/dev/ttyACM1"])

    def test_forced_port(self):
        os.environ["UNBRICK_BRAIN_PORT"] = "/dev/x"
        try: self.assertEqual(brain.candidates(), ["/dev/x"])
        finally: del os.environ["UNBRICK_BRAIN_PORT"]


if __name__ == "__main__":
    if os.name == "nt":
        print("These tests need a Mac or Linux computer (they use a pseudo-terminal)."); sys.exit(0)
    unittest.main(verbosity=2)
