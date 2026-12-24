#!/usr/bin/env python3
"""Second round for "Louder speakers", "Stretch the memory" and "Back from the dead".  python3 tests/test_round2_revive.py
Stand-in commands and temp folders only: nothing on this computer is changed."""
import contextlib, io, json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
ROOT = Path(__file__).resolve().parent.parent
TMP = tempfile.TemporaryDirectory(); os.environ["UNBRICK_STICK"] = TMP.name; os.environ["MODE"] = "scan"
sys.path.insert(0, str(ROOT / "ScanAndFix"))
import doctorkit, louder as L, morememory as M, revive as R, slowpc as S

def out(f, *a):
    b = io.StringIO()
    with contextlib.redirect_stdout(b): rc = f(*a)
    return rc, b.getvalue()
def end(text): return text.strip().splitlines()[-1]

class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(dir=TMP.name)
        for p in (mock.patch.object(S, "_PC", "aaaa1111"), mock.patch.object(doctorkit, "STICK", self.dir)): p.start(); self.addCleanup(p.stop)
    def fix(self, *mods):
        for m in mods:
            p = mock.patch.object(m, "wants_fix", lambda: True); p.start(); self.addCleanup(p.stop)

# macOS answers with numbers and four-letter codes. This stand-in is the same C interface, so the real question is asked.
FAKE = r"""
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#define K(s) ((uint32_t)(s)[0]<<24|(uint32_t)(s)[1]<<16|(uint32_t)(s)[2]<<8|(uint32_t)(s)[3])
typedef struct { uint32_t sel, scope, el; } addr;
int32_t AudioObjectGetPropertyData(uint32_t o, const addr *a, uint32_t qn, const void *q, uint32_t *n, void *v) {
    if (a->el) return 1;
    const char *e = a->sel == K("tran") ? getenv("F_TRAN") : a->sel == K("ssrc") && a->scope == K("outp") ? getenv("F_SRC") : 0;
    if (a->sel == K("dOut") && o == 1 && *n == 4) { *(uint32_t *)v = 42; return 0; }
    if (o != 42) return 1;
    if (e && *e && *n == 4) { *(uint32_t *)v = K(e); return 0; }
    const char *s = a->sel == K("lnam") ? getenv("F_NAME") : a->sel == K("uid ") ? getenv("F_UID") : 0;
    if (s && *n == 8) { *(void **)v = strdup(s); return 0; }
    return 1; }
unsigned char CFStringGetCString(void *s, char *b, long n, uint32_t enc) { if (enc != 0x08000100) return 0; strncpy(b, s, n); return 1; }
void CFRelease(void *s) { free(s); }
"""
class LouderMac(Base):
    @unittest.skipUnless(shutil.which("cc") and os.name == "posix", "needs a C compiler")
    def test_speakers_are_known_in_every_language(self):
        c, so = Path(self.dir, "f.c"), Path(self.dir, "f.so"); c.write_text(FAKE); subprocess.run(["cc", "-shared", "-fPIC", "-w", "-o", so, c], check=True)
        code = f"import sys, json; sys.path.insert(0, {str(ROOT / 'ScanAndFix')!r}); import louder as L; L.FRAMEWORK = {str(so)!r}; print(json.dumps(L.core_audio()))"
        def ask(tran, src, uid, name):
            env = {**os.environ, "F_TRAN": tran, "F_SRC": src, "F_UID": uid, "F_NAME": name, "PYTHONDONTWRITEBYTECODE": "1"}
            r = json.loads(subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=20).stdout); self.assertEqual(r[0], name); return r[1]
        self.assertTrue(ask("bltn", "ispk", "BuiltInSpeakerDevice", "MacBook Pro-Lautsprecher"))
        self.assertTrue(ask("bltn", "", "BuiltInSpeakerDevice", "MacBook Air スピーカー"))
        self.assertTrue(ask("bltn", "ispk", "AppleHDAEngineOutput:1B,0,1,1:0", "Built-in Output"))        # a Mac from 2013
        self.assertFalse(ask("bltn", "hdpn", "AppleHDAEngineOutput:1B,0,1,1:0", "Built-in Output"))       # the same one with headphones in
        self.assertFalse(ask("bltn", "hdpn", "BuiltInHeadphoneOutputDevice", "Externe Kopfhörer"))
        self.assertFalse(ask("blue", "", "AA-BB:output", "Speaker"))
        self.assertFalse(ask("usb ", "", "x", "USB Speaker"))
    def mac(self, own, vol="output volume:40, output muted:false", name="MacBook Air-Lautsprecher"):
        calls = []
        def run(c, t=0):
            calls.append(" ".join(c)); return json.dumps([name, own]) if c[-1] == "output" else vol if c[-1] == "get volume settings" else "12.7\n" if c[0] == "sw_vers" else ""
        with mock.patch.multiple(L, OS="Darwin", run=run): return out(L.main, []) + (calls,)
    def test_a_german_mac_is_not_turned_away(self):
        rc, text, calls = self.mac(True); self.assertEqual(rc, 0); self.assertIn("40%", text); self.assertIn("Press Fix", end(text)); self.assertNotIn("system_profiler", " ".join(calls))   # slow, and in German
        self.assertIn("nothing is boosted", end(self.mac(False)[1]))
    def test_an_unread_volume_is_not_full_volume(self):
        rc, text, _ = self.mac(True, "output volume:missing value, output muted:missing value"); self.assertEqual(rc, 2); self.assertNotIn("full volume", text)
    def test_an_older_macs_own_words(self):
        for src, want in (("Internal Speakers", True), ("Headphones", False)):
            sp = f"        Built-in Output:\n\n          Default Output Device: Yes\n          Transport: Built-in\n          Output Source: {src}\n"
            with mock.patch.object(L, "run", lambda c, t=0: sp): self.assertEqual(L.mac_output(), ("Built-in Output", want))

PW = shutil.which("pwsh") or os.environ.get("PWSH")
G = ["{0000000%d-1111-2222-3333-444444444444}" % i for i in range(9)]
class LouderWindows(Base):
    def windows(self, rows, names="", old="mine"):
        c = Path(self.dir, "config.txt"); c.write_text(old)
        ps = lambda s, t=0: "\n".join(rows) if "MMDevices" in s else self.dir if "EqualizerAPO'" in s else names if "AudioEndpoint" in s else "3"
        with mock.patch.multiple(L, OS="Windows", ps=ps): rc, text = out(L.main, [])
        return rc, text, c.read_text()
    def test_only_the_laptops_own_speakers_are_named(self):
        self.fix(L)
        rows = [f"1|1|HDAUDIO|1|{G[0]}", f"8|3|HDAUDIO|0|{G[1]}", f"1|1|USB|0|{G[2]}", f"1|1|BTHENUM|0|{G[3]}", f"1|9|HDAUDIO|0|{G[4]}", f"4|1|HDAUDIO|0|{G[5]}"]
        rc, text, conf = self.windows(rows); self.assertEqual(rc, 0); self.assertIn("FIXED", text); self.assertIn(f"Device: {G[0]}\nPreamp: 5.8 dB\n", conf)
        for g in G[1:]: self.assertNotIn(g, conf)
        self.assertIn("separately", text); self.assertIn("press Undo", end(text))
    def test_a_shared_socket_still_gets_the_warning(self):
        self.fix(L); text = self.windows([f"1|1|INTELAUDIO|1|{G[0]}"])[1]; self.assertIn(L.SOCKET, text); self.assertNotIn("separately", text)
    def test_headphones_in_any_language_stop_it(self):
        self.fix(L)
        for kind in (3, 5): self.assertEqual(self.windows([f"1|1|HDAUDIO|1|{G[0]}", f"1|{kind}|HDAUDIO|0|{G[1]}"], "ヘッドホン")[2], "mine")
        self.assertEqual(self.windows([f"1|1|USB|1|{G[0]}"])[2], "mine")             # USB speakers or a headset only
    def test_a_driver_that_is_not_switched_on_is_said(self):
        self.fix(L); self.assertIn("isn't switched on", end(self.windows([f"1|1|HDAUDIO|0|{G[0]}"])[1]))
    def test_undo_that_windows_refused(self):
        L.save_undo(L.undo_name(), {"duck": "1"})
        with mock.patch.multiple(L, OS="Windows", ps=lambda s, t=0: "3"): rc, text = out(L.main, ["undo"])
        self.assertEqual(rc, 2); self.assertNotIn("FIXED", text); self.assertTrue(L.load_undo(L.undo_name()))
    @unittest.skipUnless(PW, "needs PowerShell")
    def test_the_question_itself(self):
        mocks = """
function Get-ChildItem { foreach ($i in 0, 1) { $o = [pscustomobject]@{ PSPath = "R$i"; PSChildName = '{0000000' + $i + '-1111-2222-3333-444444444444}' }; $o | Add-Member ScriptMethod GetValue { param($n) if ($this.PSPath -eq 'R0') { 1 } else { 268435464 } }; $o } }
function Get-ItemProperty { param($LiteralPath, $ErrorAction)
  if ($LiteralPath -eq 'R0\\Properties') { [pscustomobject]@{ '{1da5d803-d492-4edd-8c23-e0c0ffee7f0e},0' = 1; '{a45c254e-df1c-4efd-8020-67d146a850e0},24' = 'HDAUDIO' } }
  if ($LiteralPath -eq 'R1\\Properties') { [pscustomobject]@{ '{1da5d803-d492-4edd-8c23-e0c0ffee7f0e},0' = 3 } }
  if ($LiteralPath -eq 'R0\\FxProperties') { [pscustomobject]@{ '{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},5' = '{AAAAAAAA-0000-0000-0000-000000000000}'; '{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},6' = @('{BBBBBBBB-0000-0000-0000-000000000000}') } }
  if ($LiteralPath -like '*CLSID\\{BBBBBBBB*') { [pscustomobject]@{ '(default)' = 'C:\\Program Files\\EqualizerAPO\\EqualizerAPO.dll' } } }
"""
        r = subprocess.run([PW, "-NoProfile", "-Command", mocks + L.OUTPUTS], capture_output=True, text=True, timeout=60)
        with mock.patch.object(L, "ps", lambda s, t=0: r.stdout): self.assertEqual(L.outputs(), [(1, 1, "HDAUDIO", True, G[0]), (8, 3, "", False, G[1])], r.stderr)

class LouderLinux(Base):
    def linux(self, name, desc, port, laptop=True, fail=False):
        run = lambda c, t=0: name if "get-default-sink" in c else f"Sink #1\n\tName: {name}\n\tDescription: {desc}\n\tMute: no\n\tVolume: mono: 1 / 40% / 0 dB\n\tActive Port: {port}\n" if "list" in c else sets.append(c) or ""
        sets = []; self.fix(L)
        with mock.patch.multiple(L, OS="Linux", run=run, portable=lambda: laptop), mock.patch.object(L.shutil, "which", lambda n: "/x"), mock.patch.object(L, "save_undo", side_effect=OSError) if fail else contextlib.nullcontext(): rc, text = out(L.main, [])
        return rc, text, sets
    def test_a_screen_or_a_bare_socket_is_not_a_speaker(self):
        sof = "alsa_output.pci-0000_00_1f.3-platform-skl_hda_dsp_generic.HiFi__hw_sofhdadsp_3__sink"
        self.assertEqual(self.linux(sof, "Raptor Lake HDMI / DisplayPort 1 Output", "[Out] HDMI1")[2], [])
        self.assertEqual(self.linux("alsa_output.platform-fe00b840.mailbox.stereo-fallback", "Built-in Audio Stereo", "analog-output", laptop=False)[2], [])   # a Raspberry Pi's headphone socket
        self.assertTrue(self.linux("alsa_output.pci-0000_00_1f.3.HiFi__Speaker__sink", "Raptor Lake Speaker", "[Out] Speaker", laptop=False)[2])
    def test_no_undo_notes_no_change(self):
        rc, text, sets = self.linux("alsa_output.pci-0000_00_1f.3.analog-stereo", "Built-in", "analog-output-speaker", fail=True); self.assertEqual((rc, sets), (2, [])); self.assertIn("nothing was changed", end(text))
    def test_the_warning_comes_first(self):
        text = self.linux("alsa_output.pci-0000_00_1f.3.analog-stereo", "Built-in", "analog-output-speaker")[1]; self.assertLess(text.index("wears small speakers out"), text.index("PROBLEM"))

class Memory(Base):
    def linux(self, free, swaps="Filename\n", helper=(0, "on")):
        files = {"/proc/meminfo": f"MemTotal: 16000000 kB\nMemAvailable: {int(16e6 * free)} kB", "/proc/swaps": swaps}
        with mock.patch.multiple(M, OS="Linux", read=lambda p: files.get(p, ""), helper=lambda *a: helper, systemd=lambda: False, biggest=lambda: [("Chrome", 2 * 2**30)]), mock.patch.object(M.os.path, "isdir", lambda p: True), mock.patch.object(M.os, "geteuid", lambda: 0, create=True): return out(M.main, [])
    def test_it_ends_with_the_one_thing_to_do(self):
        rc, text = self.linux(0.8); self.assertIn("press Fix", end(text)); self.assertIn("isn't short", end(text)); self.assertIn("get shut down", text)   # no swap: nothing "spills onto the disk"
        self.assertNotIn("isn't short", end(self.linux(0.1)[1])); self.assertIn("much slower disk", self.linux(0.1, "Filename\n/dev/sda2 partition 1 0 -2\n")[1])
        self.assertIn("close Chrome (about 2.0 GB)", end(self.linux(0.1, "Filename\n/dev/zram0 partition 1 0 100\n")[1])); self.assertIn("nothing to do", end(self.linux(0.8, "Filename\n/dev/zram0 partition 1 0 100\n")[1]))
        self.fix(M); self.assertIn("compression is on", end(self.linux(0.1)[1])); rc, text = self.linux(0.1, helper=(5, "no")); self.assertEqual(rc, 2); self.assertNotIn("nothing to do", end(text))
    def test_memory_is_counted_the_way_it_is_sold(self): self.assertEqual((M.gb(16 * 2**30), M.gb(300 * 2**20)), ("16.0 GB", "300 MB"))
    def test_shared_memory_is_not_counted_again_for_every_part(self):
        with mock.patch.object(M, "OS", "Linux"), mock.patch.object(M.glob, "glob", lambda p: ["1", "2", "3"]), mock.patch.object(M, "read", lambda p: f"Name:\t{'gnome-shell' if p == '3' else 'chrome'}\nVmRSS:\t 900000 kB\nRssAnon:\t  200000 kB\n"): self.assertEqual(M.biggest(), [("Chrome", 400000 * 1024)])
        rows = [{"ProcessName": "msedge", "WorkingSet64": 900 * 2**20, "PrivateMemorySize64": 200 * 2**20}, {"ProcessName": "Memory Compression", "WorkingSet64": 2**31, "PrivateMemorySize64": 2**31}, {"ProcessName": "svchost", "WorkingSet64": 2**31, "PrivateMemorySize64": 2**31}]
        with mock.patch.multiple(M, OS="Windows", ps_json=lambda s, t=0: rows): self.assertEqual(M.biggest(), [("Edge", 200 * 2**20)])
    def windows(self, **state):
        with mock.patch.multiple(M, OS="Windows", ps_json=lambda s, t=0: [{"total": 8000000, "free": 1000000, "pagefile": 1, **state}] if "MMAgent" in s else [], ps=lambda s, t=0: calls.append(s) or "True"):
            calls = []; return out(M.main, []) + (calls,)
    def test_a_switched_off_windows_service_is_found(self):
        self.fix(M); rc, text, calls = self.windows(on="", sysmain="Disabled"); self.assertEqual((rc, calls), (0, [])); self.assertIn("PROBLEM", text); self.assertIn("SysMain", end(text))
        rc, text, calls = self.windows(on="", sysmain="Automatic"); self.assertEqual((rc, calls), (2, [])); self.assertNotIn("PROBLEM", text)
        self.assertIn("restart Windows", end(self.windows(on="False", sysmain="Automatic")[1])); self.assertIn("page file", end(self.windows(on="True", sysmain="Automatic", pagefile=0)[1]))
    def test_windows_change_needs_its_undo_notes(self):
        self.fix(M); self.windows(on="False"); self.assertEqual(M.load_undo(M.undo_name()), ["windows-compression"])
        with mock.patch.object(M, "save_undo", side_effect=OSError): rc, _, calls = self.windows(on="False"); self.assertEqual((rc, calls), (2, []))
    @unittest.skipUnless(PW, "needs PowerShell")
    def test_the_windows_question_itself(self):
        for agent, want in (("[pscustomobject]@{ MemoryCompression = $false }", "False"), ("throw 'The service cannot be started'", "")):
            mocks = "function Get-CimInstance { param($c) if ($c -eq 'Win32_OperatingSystem') { [pscustomobject]@{ TotalVisibleMemorySize = 8000000; FreePhysicalMemory = 5 } } }; function Get-Service { param($n, $ErrorAction) [pscustomobject]@{ StartType = 'Disabled' } }; function Get-MMAgent { param($ErrorAction) " + agent + " }; "
            r = subprocess.run([PW, "-NoProfile", "-Command", mocks + M.STATE + " | ConvertTo-Json -Compress"], capture_output=True, text=True, timeout=60)
            self.assertEqual(json.loads(r.stdout), {"total": 8000000, "free": 5, "on": want, "sysmain": "Disabled", "pagefile": 0}, r.stderr)

class Revive(Base):
    def go(self, fix=False, rescue=False, undo=False, **tools):
        """Runs the real revive.py on stand-in tools: each prints its lines and ends with its code."""
        d = Path(self.dir, "tools"); shutil.rmtree(d, ignore_errors=True); d.mkdir()
        base = dict(diskguard=(0, "[1/2] Asking\n[2/2] Result\n  The drives are healthy."), lifesupport=(0, "Life support: finding\n[1/3] Looking\n  ok: temperatures are fine\n\nResult: nothing. Next: press Fix here."), morememory=(0, "Unbrick memory stretcher (check only, nothing is changed)\n[1/2] Memory\n  ok: on\n\nSummary: nothing"), batterydoctor=(0, "[1/3] Battery\nSummary: no problems found."), bootdoctor=(0, "RESULT: fine"))
        for n, (rc, text) in {**base, **tools}.items():
            Path(d, n + ".py").write_text(f"import os, sys\nopen({str(Path(self.dir, 'ran'))!r}, 'a').write('{n} ' + os.environ['MODE'] + ' ' + os.environ['UNBRICK_DISK_RECENT'] + ' ' + ' '.join(sys.argv[1:]) + '\\n')\nprint({text!r})\nsys.exit({rc})\n", encoding="utf-8")
        ran = Path(self.dir, "ran"); ran.write_text(""); mode = "auto" if fix else "scan"
        with mock.patch.multiple(R, HERE=str(d), RESCUE=rescue, MODE=mode, wants_fix=lambda: fix): rc, text = out(R.main, ["undo"] if undo else [])
        return rc, text, [l.split() for l in ran.read_text().splitlines()]
    def test_one_story_with_one_ending(self):
        rc, text, ran = self.go(lifesupport=(0, "[1/3] Looking\n  PROBLEM: it's overheating\n     What to do: x\nResult: Next: press Fix here."), batterydoctor=(0, "  PROBLEM: Zo\u00eb's battery holds only 50%\nSummary: 1 thing"))
        self.assertEqual(rc, 0); self.assertEqual([l[:5] for l in text.splitlines() if l.startswith("[")], [f"[{i}/4]" for i in (1, 2, 3, 4)])   # the app's progress bar follows these
        self.assertEqual(text.count("Summary:") + text.count("Result:"), 1); self.assertIn("worst first: it's overheating; Zo\u00eb's battery", end(text)); self.assertIn("press Fix", end(text)); self.assertNotIn("(check only, nothing is changed)\n[1/2]", text)
        self.assertEqual([r[:3] for r in ran], [["diskguard", "scan", "0"], ["lifesupport", "scan", "1"], ["morememory", "scan", "1"], ["batterydoctor", "scan", "1"]])   # a tired disk is only examined once
    def test_what_software_cannot_cure_is_the_next_step(self):
        bat = (0, "  PROBLEM: the battery holds only 50% of its original charge\n"); self.assertIn("replace the battery", end(self.go(batterydoctor=bat)[1]))
        rc, text, _ = self.go(True, batterydoctor=bat, morememory=(0, "  PROBLEM: memory compression is off\n  10:00:00 FIXED compressed memory is on")); self.assertIn("1 thing changed", end(text)); self.assertIn("replace the battery", end(text))
        rc, text, _ = self.go(True, morememory=(2, "  Windows refused.")); self.assertEqual(rc, 2); self.assertIn("couldn't finish", end(text)); self.assertIn("nothing was changed", end(text))
        self.assertIn("nothing wrong found", end(self.go()[1])); self.assertIn("not everything could be checked", end(self.go(diskguard=(4, "x"))[1]))
    def test_a_disk_that_says_nothing_is_not_a_dead_end(self):
        rc, text, ran = self.go(True, diskguard=(4, "x")); self.assertEqual([r[0] for r in ran], ["diskguard", "lifesupport", "morememory", "batterydoctor"])
        rc, text, ran = self.go(True, True, diskguard=(4, "x")); self.assertEqual((rc, len(ran)), (2, 1)); self.assertIn("Boot doctor", end(text))         # repairing the start-up writes to it
    def test_a_loose_cable_is_not_a_dead_disk(self):
        rc, text, ran = self.go(True, diskguard=(3, "10:00:00 WARNING A drive's cable or connection keeps dropping out.")); self.assertEqual((rc, len(ran)), (0, 1)); self.assertIn("cable", end(text)); self.assertNotIn("SSD", text)
        rc, text, ran = self.go(True, diskguard=(3, "10:00:00 ALERT The main drive is failing.")); self.assertEqual((rc, len(ran)), (0, 1)); self.assertIn("Copy my files off", end(text))
    def test_undo_reaches_the_tools_that_changed_something(self): self.assertEqual([[r[0], r[1], r[3]] for r in self.go(undo=True)[2]], [["morememory", "auto", "undo"], ["lifesupport", "auto", "undo"]])
    def test_makers_with_other_punctuation(self): self.assertEqual([R.maker([w]) for w in ("HP-Pavilion", "Dell,", "XPS13")], ["hp", "dell", "dell"])
    def test_the_app_still_warns_before_it_boosts(self):
        html = (ROOT / "ScanAndFix" / "gui.html").read_text(encoding="utf-8"); i = html.index("Boost the speakers?"); self.assertIn("Playing very loud for hours wears small speakers out", html[i:i + 200]); self.assertIn("Never use it with headphones", html[i:i + 400])

if __name__ == "__main__": unittest.main()
