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
        "Windows 11: Settings > Network & internet > Wi-Fi > Manage known networks.",
        "Pick your saved network, then use Show next to its Wi-Fi password if available.",
        "Windows 10 (currently connected network): Network and Sharing Center > your Wi-Fi connection > "
        "Wireless Properties > Security > Show characters.",
        "https://support.microsoft.com/en-gb/windows/experience/connectivity-networking/connect-to-a-wi-fi-network-in-windows",
    ),
    "Darwin": (
        "macOS Sequoia or newer: open Passwords, unlock it with Touch ID or your Mac login, then choose Wi-Fi.",
        "Choose your own saved network and hover over the password field.",
        "On older Macs use Apple's Wi-Fi sharing or known-network options described in the second guide.",
        "https://support.apple.com/en-gb/guide/passwords/mchl9f8f63cd/mac",
        "https://support.apple.com/en-gb/102511",
    ),
    "Linux": (
        "Linux / Raspberry Pi: open your desktop's NetworkManager connection editor or Wi-Fi settings.",
        "Select your existing Wi-Fi connection, open Wi-Fi Security and use the desktop's show-password option if offered.",
        "Use only a personal Wi-Fi network (WPA/WPA2/WPA3), not work or school sign-in credentials.",
        "Close the editor without saving changes. If it has no show-password option, ask the network owner.",
        "https://www.raspberrypi.com/documentation/computers/configuration.html",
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
        # Read-only sticks still get the same help, without a crash.
        say("  The details log could not be saved on this stick.")


def step(n, title, how, lines):
    say("[{}/8] {}".format(n, title))
    say("  (How it works: {})".format(how))
    for line in lines:
        say("  " + line)
    say()


def show_guides():
    step(1, "Saved Wi-Fi password", "your signed-in desktop controls access to Wi-Fi credentials.",
         WIFI.get(OS, ("Use the Wi-Fi settings on the original computer, or ask your network owner.",)) +
         ("Only choose a network this computer has joined and you have permission to use.",
          "Complete any permission prompt in the operating system itself. If access is denied, stop.",
          "Some desktops rely on the already signed-in session rather than a fresh prompt.",
          "If you require a fresh permission prompt and none is offered, stop.",
          "Unbrick will never read, display, copy or log the password itself."))
    step(2, "Microsoft account", "Microsoft checks that you are the account owner before a reset.", (
        "On another trusted device, open https://account.live.com/password/reset",
        "Enter your account, choose a verification method, enter the code on Microsoft's page and set a new password.",
        "If you cannot receive a code, use the sign-in helper in the official guide.",
        "https://support.microsoft.com/en-gb/accounts-billing/manage/reset-a-forgotten-microsoft-account-password",
    ))
    step(3, "BitLocker recovery key", "Windows needs the original 48-digit key to unlock an encrypted drive.", (
        "Note the first eight characters of the recovery key ID on the lock screen.",
        "Sign in at https://aka.ms/myrecoverykey on another device and find the matching key ID.",
        "Also check the printout or USB where you saved your key. Work or school device? Contact IT.",
        "Enter the matching recovery key only on Windows' own recovery screen.",
        "Without a key, stop: Unbrick cannot unlock BitLocker, FileVault or LUKS.",
        "https://support.microsoft.com/en-gb/windows/security/encryption/find-your-bitlocker-recovery-key",
    ))
    step(4, "Apple ID (Apple Account)", "Apple verifies your identity using a trusted device or recovery process.", (
        "Use Forgot Password on a trusted Apple device, or visit https://iforgot.apple.com/",
        "Follow Apple's verification steps; account recovery can take time.",
        "https://support.apple.com/en-gb/102656",
        "This is account recovery only, not Activation Lock or an iPhone screen lock.",
    ))
    step(5, "Mac login password", "macOS Recovery includes Apple's own Reset Password assistant.", (
        "Shut down. Apple silicon: hold the power button until startup options appear, then choose Options > Continue.",
        "Intel Mac: turn it on and immediately hold Command-R until Recovery starts.",
        "If asked to choose a user whose password you know, select Forgot all passwords if shown.",
        "Follow Apple's prompts. If Recovery opens without a reset option, choose Utilities > Terminal, "
        "type resetpassword and press Return to open Apple's assistant.",
        "Choose the forgotten-password option, verify ownership as Apple requires and set a new login password.",
        "If a FileVault key or other required credential is missing, stop. Do not erase the Mac to try this.",
        "https://support.apple.com/en-gb/102518",
        "https://support.apple.com/en-gb/102633",
    ))
    step(6, "Google account", "Google asks questions and uses your recovery methods to verify you.", (
        "Open https://accounts.google.com/signin/recovery on a familiar device.",
        "Enter your account and answer Google's questions. Set a new password only after verification.",
        "https://support.google.com/accounts/answer/7682439",
        "https://support.google.com/accounts/answer/7299973",
        "This does not remove Android Factory Reset Protection or a phone screen lock.",
    ))
    step(7, "Router admin password", "the physical reset button restores factory settings, not the old password.", (
        "Only for a router you own and administer. First try its official password recovery option.",
        "Find the exact model on its label and check the maker's manual or your internet provider's instructions.",
        "A factory reset is a last resort: it removes Wi-Fi, internet, port forwarding and other custom settings.",
        "Have a configuration backup and provider setup details ready; check with the provider first if unsure.",
        "If you choose to reset, follow the maker's instructions for the powered-on router's own Reset button.",
        "Wait for the restart, run the maker's setup again and choose a new admin password.",
        "Example for TP-Link routers only: https://www.tp-link.com/uk/support/faq/426/",
        "Unbrick never resets a router for you.",
    ))
    step(8, "Windows local account and Linux / Raspberry Pi", "use the computer's supported recovery or an authorised administrator.", (
        "Windows local account: at the sign-in screen choose the password option, then Reset password.",
        "Answer the security questions you set up, or select Use a password reset disk if you made one earlier.",
        "https://support.microsoft.com/en-us/windows/security/change-or-reset-your-local-account-password-in-windows",
        "If Windows uses an online Microsoft account, use step 2 instead. For work or school accounts, ask IT.",
        "Linux / Pi: ask an existing authorised administrator or your distribution's support about recovery.",
        "Unbrick does not offer offline account changes, even in rescue mode. No disk or account files are touched.",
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
            say("  For safety, open the Wi-Fi settings yourself from your normal signed-in desktop, not the repair or rescue administrator.")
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
        say("  Asked the desktop to open its Wi-Fi interface. Choose your own saved network there.")
        say("  If nothing opens or the password is not offered, use the manual steps above.")
        return True
    except Exception as e:
        log("wifi-launch-failed", e)
        say("  The native Wi-Fi interface is unavailable. Use the manual steps above; nothing was changed.")
        return False


def main():
    say("Forgot a password? Use this only for your own accounts, computer and authorised Wi-Fi networks.")
    say("Never enter a password, recovery key or verification code into Unbrick.")
    say("No password is retrieved, and no account, disk or router is changed by this tool.")
    say()
    show_guides()
    if MODE == "auto":
        say("Opening the native Wi-Fi interface where it is safe to do so...")
        launch_wifi()
    else:
        say("Check only: nothing was opened or changed. Fix opens the native Wi-Fi interface when possible.")
    return 0  # guidance is complete, even when opening a native app is unavailable


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        log("password-help-stopped", e)
        say("Password help stopped unexpectedly. See Guide/Passwords.md for the same recovery routes.")
        sys.exit(2)
