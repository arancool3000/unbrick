#!/usr/bin/env python3
"""Offline tests for undo.py with made-up logs in a fake system folder (runs anywhere, no root needed).
    python3 tests/test_undo.py"""
import gzip
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import undo  # noqa: E402


def read(p):
    with open(p) as f:
        return f.read()


def stamp(t, fmt="%Y-%m-%d %H:%M:%S"):
    return time.strftime(fmt, time.localtime(t))


class Fake(object):
    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="undo-test-")
        self.root = os.path.join(self.dir, "root")
        self.stick = os.path.join(self.dir, "stick")
        for d in ("var/log/apt", "etc", "boot/grub", "var/crash", "etc/default"):
            os.makedirs(os.path.join(self.root, d), exist_ok=True)
        os.makedirs(self.stick)
        with open(os.path.join(self.root, "etc/machine-id"), "w") as f:
            f.write("0123456789abcdef0123456789abcdef\n")

    def write(self, rel, text, mode="w"):
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if rel.endswith(".gz"):
            with gzip.open(p, "wt") as f:
                f.write(text)
        else:
            with open(p, mode) as f:
                f.write(text)
        return p

    def ctx(self, days=7):
        return undo.Ctx(self.root, self.stick, days)

    def close(self):
        shutil.rmtree(self.dir, ignore_errors=True)


class Tests(unittest.TestCase):
    def setUp(self):
        self.f = Fake()
        self.now = time.time()

    def tearDown(self):
        self.f.close()

    def apt_run(self, t, cmd, upgrades):
        hist = "\nStart-Date: %s\nCommandline: %s\nRequested-By: someone (1000)\nUpgrade: %s\nEnd-Date: %s\n" % (
            stamp(t, "%Y-%m-%d  %H:%M:%S"), cmd, ", ".join("%s:arm64 (%s, %s)" % u for u in upgrades), stamp(t + 30, "%Y-%m-%d  %H:%M:%S"))
        dp = "".join("%s upgrade %s:arm64 %s %s\n" % (stamp(t + 5 + i), u[0], u[1], u[2]) for i, u in enumerate(upgrades))
        return hist, dp

    def test_change_sets_grouping_rotated_logs_and_our_own_runs(self):
        t1 = self.now - 3 * 86400
        t2 = self.now - 26 * 3600
        h1, d1 = self.apt_run(t1, "apt upgrade", [("libfoo1", "1.0-1", "1.0-2")])
        h2, d2 = self.apt_run(t2, "/usr/bin/unattended-upgrade", [("libbar", "2.0", "2.1"), ("barcli", "2.0", "2.1"),
                                                                    ("linux-image-6.1.0-9-arm64", "6.1.0-9", "6.1.0-9b")])
        h3, d3 = self.apt_run(self.now - 3600, "apt-get install -o Unbrick::Undo=1 ./x.deb", [("libbar", "2.1", "2.0")])
        self.f.write("var/log/apt/history.log.1.gz", h1)
        self.f.write("var/log/apt/history.log", h2 + h3)
        self.f.write("var/log/dpkg.log.2.gz", d1)
        self.f.write("var/log/dpkg.log", d2 + d3 + "%s install newtool:arm64 <none> 1.0\n" % stamp(self.now - 600))
        sets = undo.change_sets(self.f.ctx())
        self.assertEqual(len(sets), 3, [s["text"] for s in sets])                # our own run is left out
        self.assertIn("libfoo1", sets[0]["text"])
        self.assertTrue(sets[1]["text"].startswith("automatically updated"))
        self.assertIn("new kernel", sets[1]["text"])
        self.assertIn("installed newtool", sets[2]["text"])

    def test_correlation_and_summary(self):
        change = {"id": "pkg-1", "when": self.now - 26 * 3600, "kind": "packages", "text": "updated nginx"}
        old = {"id": "pkg-0", "when": self.now - 5 * 86400, "kind": "packages", "text": "updated vim"}
        probs = {}
        undo.add_problem(probs, "svc:nginx", "the service nginx started failing", change["when"] + 600)
        undo.add_problem(probs, "svc:nginx", "the service nginx started failing", self.now - 300)
        undo.add_problem(probs, "core:old", "the program old started crashing", self.now - 30 * 86400)   # was there before
        undo.add_problem(probs, "core:old", "the program old started crashing", self.now - 100)
        blamed = undo.correlate([old, change], probs, self.now - 7 * 86400, self.now)
        self.assertEqual(len(blamed), 1)
        self.assertEqual(blamed[0]["change"]["id"], "pkg-1")
        line = undo.summary_lines("Linux", blamed, [old, change], probs, self.now)[0]
        self.assertIn("Linux updated nginx, and the service nginx started failing 10 minutes later", line)
        self.assertIn("Still happening", line)
        self.assertTrue(line.startswith(("Yesterday at", "On ")), line)

    def test_linked_change_wins_over_a_newer_unrelated_one(self):
        upd = {"id": "pkg", "when": self.now - 3600, "kind": "packages", "text": "updated nano", "events": [{"pkg": "nano"}]}
        other = {"id": "file", "when": self.now - 1800, "kind": "startup", "text": "a start-up entry was added"}
        probs = {}
        undo.add_problem(probs, "core:nano", "the program nano started crashing", self.now - 600)
        undo.add_problem(probs, "core:nano", "the program nano started crashing", self.now - 60)
        ctx = self.f.ctx()
        b = undo.correlate([upd, other], probs, self.now - 7 * 86400, self.now, None, lambda c, p: undo.strong_link(ctx, c, p))
        self.assertEqual(b[0]["change"]["id"], "pkg")
        self.assertEqual(undo.correlate([upd, other], probs, self.now - 7 * 86400, self.now)[0]["change"]["id"], "file")

    def test_problem_before_any_change_is_not_blamed(self):
        change = {"id": "c", "when": self.now - 3600, "kind": "packages", "text": "x"}
        probs = {}
        undo.add_problem(probs, "kernel", "kernel", self.now - 5 * 86400)
        self.assertEqual(undo.correlate([change], probs, self.now - 7 * 86400, self.now), [])
        self.assertIn("nothing changed in the 2 days before", undo.summary_lines("Linux", [], [change], probs, self.now)[0])

    def test_syslog_patterns(self):
        t = self.now - 3600
        self.f.write("var/log/syslog", "\n".join([
            "%s host systemd[1]: nginx.service: Failed with result 'exit-code'." % stamp(t, "%Y-%m-%dT%H:%M:%S.000000+00:00"),
            "%s host kernel: [ 12.3] myapp[1234]: segfault at 0 ip 0 sp 0 error 4" % stamp(t + 60, "%b %d %H:%M:%S"),
            "%s host kernel: Out of memory: Killed process 99 (chrome) total-vm:1kB" % stamp(t + 120, "%b %d %H:%M:%S"),
            "%s host systemd[1]: Failed to start Wait for Network to be Configured." % stamp(t + 180, "%b %d %H:%M:%S"),
            "%s host CRON[5]: (root) CMD (true)" % stamp(t + 200, "%b %d %H:%M:%S"),
        ]) + "\n")
        old_have = undo.have
        undo.have = lambda tool: False if tool == "journalctl" else old_have(tool)
        try:
            probs = undo.problems(self.f.ctx(), self.now - 86400)
        finally:
            undo.have = old_have
        self.assertEqual(sorted(probs), ["core:myapp", "oom:chrome", "start:Wait for Network to be Configured", "svc:nginx"])

    def test_grub_entries_and_kernels(self):
        uuid = "1234-abcd"
        cfg = "submenu 'Advanced options for Ubuntu' $menuentry_id_option 'gnulinux-advanced-%s' {\n" % uuid
        for v in ("6.8.0-150-generic", "6.8.0-147-generic"):
            cfg += "\tmenuentry 'Ubuntu, with Linux %s' --class ubuntu $menuentry_id_option 'gnulinux-%s-advanced-%s' {\n\t}\n" % (v, v, uuid)
            cfg += "\tmenuentry 'Ubuntu, with Linux %s (recovery mode)' $menuentry_id_option 'gnulinux-%s-recovery-%s' {\n\t}\n" % (v, v, uuid)
            for n in ("boot/vmlinuz-" + v, "boot/initrd.img-" + v, "lib/modules/%s/modules.dep" % v):
                self.f.write(n, "x")
        cfg += "}\n"
        self.f.write("boot/grub/grub.cfg", cfg)
        ctx = self.f.ctx()
        self.assertEqual(undo.kernels(ctx), ["6.8.0-147-generic", "6.8.0-150-generic"])
        ids = [i for i, v in undo.grub_entries(ctx) if v == "6.8.0-147-generic"]
        self.assertEqual(ids[0], "gnulinux-advanced-%s>gnulinux-6.8.0-147-generic-advanced-%s" % (uuid, uuid))

    def test_pi_keep_and_switch_back_offline(self):
        boot = "boot/firmware/"
        self.f.write(boot + "config.txt", "arm_64bit=1\n")
        for n, data in (("kernel8.img", "NEW"), ("bcm2711-rpi-4-b.dtb", "dtb"), ("start4.elf", "fw-new"), ("fixup4.dat", "fx"),
                        ("overlays/vc4-kms-v3d.dtbo", "ov")):
            self.f.write(boot + n, data)
        # bookworm style: an earlier versioned kernel is still installed
        old, new = "6.6.31+rpt-rpi-v8", "6.6.51+rpt-rpi-v8"
        for v, k in ((old, "OLD"), (new, "NEW")):
            self.f.write("boot/vmlinuz-" + v, k)
            self.f.write("boot/initrd.img-" + v, "i")
            self.f.write("lib/modules/%s/modules.dep" % v, "")
            self.f.write("usr/lib/linux-image-%s/broadcom/bcm2711-rpi-4-b.dtb" % v, "dtb-" + v)
            self.f.write("usr/lib/linux-image-%s/overlays/vc4-kms-v3d.dtbo" % v, "ov")
        ctx = self.f.ctx()
        undo.running_kernel = lambda c: new
        self.assertTrue(undo.pi_keep(ctx))
        kept = os.path.join(self.f.root, boot, "unbrick-kernel-" + new)
        self.assertTrue(os.path.isfile(os.path.join(kept, "firmware", "start4.elf")))
        self.assertTrue(undo.pi_previous(ctx))
        cfg = read(os.path.join(self.f.root, boot, "config.txt"))
        self.assertIn("os_prefix=unbrick-kernel-%s/" % old, cfg)
        self.assertEqual(read(os.path.join(self.f.root, boot, "unbrick-kernel-%s/kernel8.img" % old)), "OLD")
        self.assertTrue(os.path.isfile(os.path.join(self.f.root, boot, "unbrick-kernel-%s/bcm2711-rpi-4-b.dtb" % old)))
        # firmware switch back
        self.f.write(boot + "start4.elf", "fw-broken")
        self.assertTrue(undo.pi_firmware(ctx))
        self.assertEqual(read(os.path.join(self.f.root, boot, "start4.elf")), "fw-new")
        # one command undoes, newest first
        self.assertEqual(undo.cmd_undo(ctx), 0)
        self.assertEqual(read(os.path.join(self.f.root, boot, "start4.elf")), "fw-broken")
        self.assertEqual(undo.cmd_undo(ctx), 0)
        self.assertEqual(read(os.path.join(self.f.root, boot, "config.txt")), "arm_64bit=1\n")
        self.assertFalse(os.path.exists(os.path.join(self.f.root, boot, "unbrick-kernel-" + old)))   # moved to Quarantine
        q = os.path.join(self.f.stick, "Quarantine")
        found = [r for r, _, fs in os.walk(q) if "RESTORE.txt" in fs]
        self.assertTrue(found)

    def test_etc_restore_from_stick_snapshot(self):
        import tarfile
        self.f.write("etc/app.conf", "good=1\n")
        self.f.write("etc/shadow", "root:secret\n")
        snapdir = os.path.join(self.f.stick, "Undo", "20261201-000000")
        os.makedirs(snapdir)
        with tarfile.open(os.path.join(snapdir, "etc.tar.gz"), "w:gz") as t:
            t.add(os.path.join(self.f.root, "etc/app.conf"), arcname="etc/app.conf")
        os.utime(os.path.join(snapdir, "etc.tar.gz"), (self.now - 5 * 86400, self.now - 5 * 86400))
        time.sleep(0.01)
        self.f.write("etc/app.conf", "good=0\n")
        self.f.write("etc/added.conf", "x\n")
        self.f.write("etc/shadow", "root:changed\n")
        ctx = self.f.ctx()
        items = undo.etc_changes(ctx, self.now - 86400)
        paths = sorted(i["path"] for i in items)
        self.assertEqual(paths, ["/etc/added.conf", "/etc/app.conf"])          # secrets never touched
        undo.etc_restore(ctx, items)
        self.assertEqual(read(os.path.join(self.f.root, "etc/app.conf")), "good=1\n")
        self.assertFalse(os.path.exists(os.path.join(self.f.root, "etc/added.conf")))
        self.assertEqual(undo.cmd_undo(ctx), 0)
        self.assertEqual(read(os.path.join(self.f.root, "etc/app.conf")), "good=0\n")
        self.assertTrue(os.path.exists(os.path.join(self.f.root, "etc/added.conf")))

    def test_log_has_no_personal_data_and_cli_is_plain(self):
        ctx = self.f.ctx()
        self.assertTrue(ctx.id.startswith("linux-") and len(ctx.id) == 18)
        e = undo.new_entry(ctx, "x", "test")
        e["state"] = "done"
        undo.log_write(ctx, e)
        text = read(os.path.join(ctx.logdir, "log.jsonl"))
        self.assertNotIn(os.uname()[1], text)
        self.assertNotIn("0123456789abcdef", text)
        p = subprocess.run([sys.executable, os.path.join(os.path.dirname(HERE), "undo.py"), "nonsense", "--days", "x"],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        out = p.stdout.decode()
        self.assertNotIn("Traceback", out)
        self.assertEqual(p.returncode, 2)


if __name__ == "__main__":
    unittest.main(verbosity=1)
