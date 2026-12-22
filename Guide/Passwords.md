# Forgot a password?

Use **More tools → Forgot a password → Check** for the recovery instructions, or **Fix**
to ask your normal signed-in desktop to open its Wi-Fi password interface.
You can also run `python3 ScanAndFix/passwordhelp.py` for Check (the default).

Only use this for your own computer, accounts and networks you are authorised
to access. Enter passwords, verification codes and recovery keys only into their
original operating system or provider's recovery page, never into Unbrick.

## Saved Wi-Fi password

- **Windows 11:** Settings → Network & internet → Wi-Fi → Manage known networks.
  Select your previously joined network and use **Show** beside its Wi-Fi password
  if offered. On Windows 10, the connected network's Wireless Properties →
  Security → Show characters is available through Network and Sharing Center.
  [Microsoft's Wi-Fi guide](https://support.microsoft.com/en-gb/windows/experience/connectivity-networking/connect-to-a-wi-fi-network-in-windows).
- **macOS Sequoia and later:** open Passwords, unlock it with Touch ID or your
  Mac login, choose **Wi-Fi**, then choose your saved network and hover over
  its password. [Apple's Wi-Fi guide](https://support.apple.com/en-gb/guide/passwords/mchl9f8f63cd/mac).
  For older versions, see [Apple's Wi-Fi sharing and known-network instructions](https://support.apple.com/en-gb/102511).
- **Linux / Raspberry Pi:** on a desktop using NetworkManager, open its
  connection editor, select your saved personal Wi-Fi connection, and look for
  the show-password option in Wi-Fi Security. Close without saving. If the
  desktop does not offer this, ask the network owner; there is no command-line
  extraction fallback. [Raspberry Pi network settings](https://www.raspberrypi.com/documentation/computers/configuration.html).

The operating system controls access and may request its own credentials.
If it denies access, stop. Some OS versions use your already-authenticated
session instead of displaying a new prompt. Unbrick cannot force a new prompt
and does not bypass one, elevate to reveal secrets, collect, copy or log passwords.
If a fresh prompt is required, stop if the OS does not offer one.

Fix requests the native UI only when running in a normal, non-elevated desktop
session. Because Unbrick's packaged repair helper commonly runs as admin/root,
you may be asked to open the same settings yourself. Rescue/headless systems,
older operating systems or missing apps also fall back to the manual steps.
No network settings are changed.

## Account recovery

| What you forgot | Official route and what to do |
| --- | --- |
| Microsoft account | [Reset password](https://account.live.com/password/reset): provide your account, verify with Microsoft's code or recovery method and set a new password. [Help](https://support.microsoft.com/en-gb/accounts-billing/manage/reset-a-forgotten-microsoft-account-password). |
| BitLocker key | [Your recovery keys](https://aka.ms/myrecoverykey): match the first eight characters of the key ID shown on the PC, then enter the corresponding key on the recovery screen. Check printed/USB backups or ask work/school IT. [Help](https://support.microsoft.com/en-gb/windows/security/encryption/find-your-bitlocker-recovery-key). |
| Apple ID (Apple Account) | [Apple recovery](https://iforgot.apple.com/): preferably use a trusted device; complete Apple's identity checks. [Help](https://support.apple.com/en-gb/102656). |
| Mac login | [Start macOS Recovery](https://support.apple.com/en-gb/102518): Apple silicon, hold power and choose Options → Continue; Intel, start with Command-R held. Choose Forgot all passwords if offered. Follow Apple's verification; if you reach Recovery without a reset option, Utilities → Terminal → `resetpassword` opens Apple's own assistant. [Help](https://support.apple.com/en-gb/102633). Stop if you lack a required FileVault key or other recovery credential. |
| Google account | [Google recovery](https://accounts.google.com/signin/recovery): use a familiar device, answer Google's verification questions, then select a new password. [Help](https://support.google.com/accounts/answer/7682439). |
| Windows local account | At the sign-in screen choose password sign-in and Reset password. Answer the security questions or use a previously made password reset disk. [Help](https://support.microsoft.com/en-us/windows/security/change-or-reset-your-local-account-password-in-windows). Microsoft-account sign-ins use the online Microsoft route above instead. |

For a work or school account, contact your organisation's IT administrator.

## Router admin password

Check your router manufacturer's recovery instructions first. A physical
factory reset **erases custom settings**, including Wi-Fi and ISP configuration,
and can interrupt service. Keep a backup and your provider's setup information.
Only on a router you own and administer, use the actual Reset button exactly
as the model's manual directs, let it restart and follow the manufacturer's
setup process to set a new admin password. For example, [TP-Link's guide](https://www.tp-link.com/uk/support/faq/426/)
applies to its own models; there is no universal reset procedure. Unbrick
will not reset a router automatically.

## Limits, logs and tests

- Linux / Pi local account recovery: ask an existing authorised administrator
  or the distribution's support. Offline account resets (including Windows)
  are deliberately not implemented, even when booted into a rescue system.
- No account database or disk is mounted or modified; no account changes need
  undo backups. This tool cannot remove Activation Lock, Factory Reset
  Protection, phone screen locks, or FileVault/BitLocker/LUKS without keys.
  It never extracts keychain/browser passwords or cracks password hashes.
- Check prints the instructions without running OS commands or writing a log
  on normal completion. Fix writes only a non-secret launch outcome to
  `Reports/details/passwordhelp.log` on the stick, if writable. Failures log
  diagnostic types/numeric codes rather than raw exception text or child output.
- Tests: `python3 tests/test_passwordhelp.py` from the repository root. They
  mock desktop access and OS launch calls and use a temporary log directory.
