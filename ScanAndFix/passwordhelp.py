#!/usr/bin/env python3
"""Forgot a password? Official, owner-only recovery help (Mac, Linux/Pi, Windows).

MODE=scan explains only; MODE=auto also offers the desktop's own Wi-Fi
settings. Unbrick never receives a password, recovery key or verification
code. It never opens an offline account database or resets a local account.
"""
import ctypes
import os
import platform
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
OS = platform.system()
MODE = (os.environ.get("MODE") or "scan").lower()

WIFI = {
    "Windows": (
        "Windows 11: Settings > Network & internet > Wi-Fi > Manage known networks. Pick your network, then Show.",
        "Windows 10: Network and Sharing Center > your Wi-Fi > Wireless Properties > Security > Show characters.",
        "https://support.microsoft.com/en-gb/windows/experience/connectivity-networking/connect-to-a-wi-fi-network-in-windows",
    ),
    "Darwin": (
        "macOS Sequoia or newer: open Passwords, choose Wi-Fi, pick your network and point at the password.",
        "Older Macs: https://support.apple.com/en-gb/102511",
    ),
    "Linux": (
        "Open your Wi-Fi settings, pick your saved network, then Wi-Fi Security > show password.",
        "Close it without saving. No such option? Ask whoever set up the Wi-Fi, or look on the router's label.",
    ),
}


def say(s=""):
    print(s, flush=True)


def log(event, error=None):
    """Log fixed event codes and diagnostic types only, never child output or exception messages."""
    # Even an OS error might contain private data. Type and numeric codes are enough
    # to distinguish a missing app, permission denial or timeout.
    detail = event
    if error is not None:
        detail += " (" + type(error).__name__
        for attr in ("errno", "winerror", "returncode"):
            value = getattr(error, attr, None)
            if isinstance(value, int):
                detail += " " + attr + "=" + str(value)
        detail += ")"
    try:
        directory = os.path.join(STICK, "Reports", "details")
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, "passwordhelp.log")
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(os.open(path, flags, 0o600), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + detail + "\n")
    except (OSError, ValueError):
        pass    # a read-only stick still gets the same help


def step(n, title, how, lines):
    say("[{}/8] {}".format(n, title))
    say("  (How it works: {})".format(how))
    for line in lines:
        say("  " + line)
    say()


def show_guides():
    step(1, "Saved Wi-Fi password", "this computer already knows it, and its own settings can show it to you.",
         WIFI.get(OS, ("Use the Wi-Fi settings on the original computer, or ask your network owner.",)))
    step(2, "Microsoft account", "Microsoft checks it's you, then lets you choose a new password.", (
        "On a phone or another computer: https://account.live.com/password/reset",
    ))
    step(3, "BitLocker recovery key", "a locked Windows drive opens only with its own 48-digit key.", (
        "On a phone: https://aka.ms/myrecoverykey  Match the first 8 characters of the key ID on the locked screen.",
        "Also look for a printout or USB stick from when it was set up. Work or school PC: ask IT.",
        "Nobody can open the drive without the key, Unbrick included. Keep the drive: the key may still turn up.",
    ))
    step(4, "Apple Account (Apple ID)", "Apple checks it's you with a device you already use.", (
        "On your iPhone, iPad or another Mac, or at https://iforgot.apple.com/  This can take a few days.",
    ))
    step(5, "Mac login password", "every Mac has Apple's own password reset built in.", (
        "Shut down. Mac with an M chip: hold the power button, then Options. Intel Mac: turn it on holding Command-R.",
        "Choose Forgot all passwords if you see it. If not: Utilities > Terminal, type resetpassword, press Return.",
        "Asked for a FileVault key you don't have? Stop there, and don't erase the Mac. https://support.apple.com/en-gb/102633",
    ))
    step(6, "Google account", "Google asks a few questions to check it's you.", (
        "On a phone or computer you've used before: https://accounts.google.com/signin/recovery",
    ))
    step(7, "Router admin password", "the router's label often has it; a reset is the last resort.", (
        "Look on the label, then ask your internet provider. The Reset button wipes the router's settings, Wi-Fi name included.",
        "Have your provider's details ready first. Example for TP-Link: https://www.tp-link.com/uk/support/faq/426/",
    ))
    step(8, "Windows local account, Linux or Raspberry Pi", "Windows asks what you set up earlier; Linux needs another administrator.", (
        "Windows: enter any wrong password, then Reset password. Answer your security questions, or use a password reset disk.",
        "Linux or Pi: ask someone else with an administrator account on it.",
        "Unbrick does not offer offline account changes, even in rescue mode.",
    ))


def safe_desktop():
    """Do not start a password interface using the repair helper's elevated rights."""
    if os.environ.get("UNBRICK_RESCUE") or os.environ.get("SSH_CONNECTION"):
        return False
    if OS == "Windows":
        # WinPE has no ordinary signed-in Windows desktop. Fail closed on unexpected errors.
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\MiniNT"):
                return False
        except FileNotFoundError:
            pass
        session = ctypes.c_ulong()
        kernel = ctypes.windll.kernel32
        return (bool(kernel.ProcessIdToSessionId(kernel.GetCurrentProcessId(), ctypes.byref(session)))
                and session.value != 0 and not ctypes.windll.shell32.IsUserAnAdmin())
    if OS not in ("Darwin", "Linux") or os.geteuid() == 0 or os.getuid() != os.geteuid():
        return False
    if OS == "Darwin":
        # The normal desktop user, not a different account running over SSH.
        return os.stat("/dev/console").st_uid == os.getuid()
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def launch_wifi():
    """Only navigate to a trusted OS interface; never request or retrieve a secret."""
    try:
        if not safe_desktop():
            say("  Not opened: Unbrick is running as administrator, or without a normal desktop. Open the Wi-Fi settings yourself, as in step 1.")
            log("wifi-launch-skipped: no ordinary desktop")
            return False
        if OS == "Windows":
            os.startfile("ms-settings:network-wifi")
        elif OS == "Darwin":
            # open waits only for Launch Services, not for the Passwords app to close.
            subprocess.run(["/usr/bin/open", "-b", "com.apple.Passwords"], check=True, timeout=15,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif OS == "Linux":
            # No shell, no profile name, no secret flags, no inherited GUI output pipe.
            subprocess.Popen(["/usr/bin/nm-connection-editor"], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        else:
            return False
        log("wifi-native-interface-requested")
        say("  Opening now. Choose your own saved network there. If nothing opens, follow step 1 above.")
        return True
    except Exception as e:
        log("wifi-launch-failed", e)
        say("  The native Wi-Fi interface is unavailable here. Follow step 1 above; nothing was changed.")
        return False


def main():
    say("Forgot a password? Find yours below. These are the official ways back in, for your own accounts and devices only.")
    say("You never need to type a password, code or recovery key here. Enter them only on the pages below or on the computer itself.")
    say()
    show_guides()
    if MODE == "auto":
        say("Opening this computer's own Wi-Fi settings, if it is safe to do so...")
        launch_wifi()
    else:
        say("Nothing was opened or changed. Next: open the link for the one you forgot, on a phone or another computer.")
    return 0  # guidance is complete, even when opening a native app is unavailable


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        log("password-help-stopped", e)
        say("Password help stopped unexpectedly. See Guide/Passwords.md for the same recovery routes.")
        sys.exit(2)
