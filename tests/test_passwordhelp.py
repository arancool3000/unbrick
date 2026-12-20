#!/usr/bin/env python3
"""Password-help tests; no native apps, devices, accounts or network touched."""
import io
import os
import subprocess
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ScanAndFix"))
import passwordhelp as H
import gui


class PasswordHelpTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.stick = Path(self.temp.name)
        self.output = io.StringIO()
        self.enter(patch.object(H, "STICK", str(self.stick)))
        self.enter(redirect_stdout(self.output))
        self.enter(patch.dict(os.environ, {}, clear=True))
        self.run_cmd = self.enter(patch.object(H.subprocess, "run"))
        self.popen = self.enter(patch.object(H.subprocess, "Popen"))
        self.startfile = self.enter(patch.object(H.os, "startfile", create=True))
        self.enter(patch.object(H.os, "getuid", return_value=1000, create=True))
        self.euid = self.enter(patch.object(H.os, "geteuid", return_value=1000, create=True))

    def enter(self, context):
        result = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        return result

    def log_text(self):
        path = self.stick / "Reports" / "details" / "passwordhelp.log"
        return path.read_text() if path.exists() else ""

    def no_commands(self):
        self.run_cmd.assert_not_called()
        self.popen.assert_not_called()
        self.startfile.assert_not_called()

    def main_for(self, system, mode):
        with patch.object(H, "OS", system), patch.object(H, "MODE", mode):
            return H.main()

    def test_check_is_explain_only_for_every_platform(self):
        for system in ("Windows", "Darwin", "Linux", "Unknown"):
            with self.subTest(system=system), patch.object(H, "safe_desktop") as desktop:
                self.assertEqual(self.main_for(system, "scan"), 0)
                desktop.assert_not_called()
        self.no_commands()
        self.assertEqual(self.log_text(), "")
        text = self.output.getvalue()
        for link in ("https://account.live.com/password/reset", "https://aka.ms/myrecoverykey",
                     "https://iforgot.apple.com/", "https://accounts.google.com/signin/recovery",
                     "https://www.tp-link.com/uk/support/faq/426/", "https://support.apple.com/en-gb/102633"):
            self.assertIn(link, text)
        self.assertIn("resetpassword", text)
        self.assertIn("security questions", text)
        self.assertIn("password reset disk", text)

    def test_unknown_mode_defaults_to_no_action(self):
        self.assertEqual(self.main_for("Windows", "something else"), 0)
        self.no_commands()

    def test_windows_fix_opens_settings_only(self):
        with patch.object(H, "safe_desktop", return_value=True):
            self.assertEqual(self.main_for("Windows", "auto"), 0)
        self.startfile.assert_called_once_with("ms-settings:network-wifi")
        self.run_cmd.assert_not_called()
        self.popen.assert_not_called()
        self.assertIn("wifi-native-interface-requested", self.log_text())

    def test_mac_fix_opens_native_passwords_app_only(self):
        with patch.object(H, "safe_desktop", return_value=True):
            self.assertEqual(self.main_for("Darwin", "auto"), 0)
        self.run_cmd.assert_called_once_with(["/usr/bin/open", "-b", "com.apple.Passwords"], check=True,
                                        timeout=15, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.startfile.assert_not_called()
        self.popen.assert_not_called()

    def test_linux_fix_opens_network_editor_only(self):
        with patch.dict(os.environ, {"DISPLAY": ":0"}):
            self.assertEqual(self.main_for("Linux", "auto"), 0)
        self.popen.assert_called_once_with(["/usr/bin/nm-connection-editor"], stdin=subprocess.DEVNULL,
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                          start_new_session=True)
        self.run_cmd.assert_not_called()
        self.startfile.assert_not_called()

    def test_root_and_headless_do_not_launch(self):
        with patch.dict(os.environ, {"DISPLAY": ":0"}):
            self.euid.return_value = 0
            self.assertEqual(self.main_for("Linux", "auto"), 0)
            self.assertEqual(self.main_for("Darwin", "auto"), 0)
        self.euid.return_value = 1000
        self.assertEqual(self.main_for("Linux", "auto"), 0)
        self.no_commands()
        self.assertIn("wifi-launch-skipped", self.log_text())

    def test_mac_different_console_user_refused(self):
        with patch.object(H.os, "stat", return_value=types.SimpleNamespace(st_uid=501)):
            with patch.object(H, "OS", "Darwin"):
                self.assertFalse(H.safe_desktop())
        self.no_commands()

    def test_rescue_does_not_launch_or_change_accounts(self):
        with patch.dict(os.environ, {"UNBRICK_RESCUE": "1", "DISPLAY": ":0"}):
            for system in ("Windows", "Darwin", "Linux"):
                self.assertEqual(self.main_for(system, "auto"), 0)
        self.no_commands()
        self.assertIn("does not offer offline account changes", self.output.getvalue())

    def test_windows_privilege_and_rescue_guard(self):
        winreg = types.SimpleNamespace(HKEY_LOCAL_MACHINE=1, OpenKey=Mock(side_effect=FileNotFoundError))
        kernel = Mock()
        def session_id(pid, pointer):
            pointer._obj.value = 1
            return 1
        kernel.ProcessIdToSessionId.side_effect = session_id
        shell = Mock()
        windll = types.SimpleNamespace(kernel32=kernel, shell32=shell)
        with patch.dict(sys.modules, {"winreg": winreg}), patch.object(H.ctypes, "windll", windll, create=True):
            with patch.object(H, "OS", "Windows"):
                shell.IsUserAnAdmin.return_value = True
                self.assertFalse(H.safe_desktop())
                shell.IsUserAnAdmin.return_value = False
                self.assertTrue(H.safe_desktop())
                winreg.OpenKey.side_effect = None
                winreg.OpenKey.return_value = unittest.mock.MagicMock()
                self.assertFalse(H.safe_desktop())
        self.no_commands()

    def test_missing_native_app_never_retries_or_logs_raw_error(self):
        secret = "pretend-private-wifi-key"
        self.run_cmd.side_effect = subprocess.CalledProcessError(1, ["open", secret], output=secret, stderr=secret)
        with patch.object(H, "safe_desktop", return_value=True):
            self.assertEqual(self.main_for("Darwin", "auto"), 0)
        self.assertEqual(self.run_cmd.call_count, 1)
        self.startfile.assert_not_called()
        self.popen.assert_not_called()
        self.assertIn("native Wi-Fi interface is unavailable", self.output.getvalue())
        self.assertIn("CalledProcessError returncode=1", self.log_text())
        self.assertNotIn(secret, self.output.getvalue() + self.log_text())

    def test_permission_denial_has_no_fallback(self):
        self.startfile.side_effect = PermissionError(13, "sensitive error contents")
        with patch.object(H, "safe_desktop", return_value=True):
            self.assertEqual(self.main_for("Windows", "auto"), 0)
        self.assertEqual(self.startfile.call_count, 1)
        self.run_cmd.assert_not_called()
        self.popen.assert_not_called()
        self.assertNotIn("sensitive error contents", self.log_text() + self.output.getvalue())

    def test_gui_dispatch_and_card(self):
        for what, mode in (("check", "scan"), ("fix", "auto"), ("undo", "scan")):
            command, env, stdin = gui.build("tool", {"id": "passwords", "what": what,
                                                     "target": "ignored", "name": "never passed"})
            self.assertEqual(command, [gui.PY, str(ROOT / "ScanAndFix" / "passwordhelp.py")])
            self.assertEqual(env["MODE"], mode)
            self.assertIsNone(stdin)
        self.assertNotIn("passwordhelp.py", gui.ADMIN_PY)
        card = next(line for line in (ROOT / "ScanAndFix/gui.html").read_text().splitlines()
                    if "['passwords'," in line)
        self.assertIn("'Forgot a password'", card)
        self.assertIn("['Check','Fix']", card)
        self.no_commands()


if __name__ == "__main__":
    unittest.main()
