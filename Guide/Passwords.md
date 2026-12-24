# Forgot a password?

In the app: **More tools > Forgot a password**. **Check** shows these steps. **Fix** opens your computer's own Wi-Fi
password screen, or tells you where it is.

Only for your own computer and accounts. Type passwords, codes and recovery keys only into the maker's own page or your
computer's own sign-in screen, never into Unbrick.

## Get back into an account

| What you forgot | What to do |
| --- | --- |
| Microsoft account | [Reset your password](https://account.live.com/password/reset) with the code Microsoft sends you. [Help](https://support.microsoft.com/en-gb/accounts-billing/manage/reset-a-forgotten-microsoft-account-password) |
| Windows PIN | Choose **I forgot my PIN** on the sign-in screen (needs internet). |
| Windows, without an email address | Type any wrong password once, then choose **Reset password** and answer the security questions. [Help](https://support.microsoft.com/en-us/windows/security/change-or-reset-your-local-account-password-in-windows) |
| BitLocker recovery key | On your phone, sign in at [aka.ms/myrecoverykey](https://aka.ms/myrecoverykey). Match the first eight characters of the key ID shown on the PC, then type that key. Not there? Look for a printout or a USB stick, or ask your work or school IT team. [Help](https://support.microsoft.com/en-gb/windows/security/encryption/find-your-bitlocker-recovery-key) |
| Mac login | [Start macOS Recovery](https://support.apple.com/en-gb/102518): on Apple silicon hold the power button, then Options; on Intel hold Command-R. Choose **Forgot all passwords** if it's offered. If not: Utilities > Terminal, type `resetpassword`. [Help](https://support.apple.com/en-gb/102633). Asked for a FileVault key you don't have? Stop there. |
| Apple Account (Apple ID) | [iforgot.apple.com](https://iforgot.apple.com/), best from a device you already use. [Help](https://support.apple.com/en-gb/102656) |
| Google account | [Google account recovery](https://accounts.google.com/signin/recovery), best from a phone or computer you've used before. [Help](https://support.google.com/accounts/answer/7682439) |
| Work or school account | Ask your IT team. |
| Linux or Raspberry Pi login | Ask someone else with an administrator account on it. |

## See a saved Wi-Fi password

- **Windows 11:** Settings > Network & internet > Wi-Fi > Manage known networks. Pick your network, then **Show**.
  Windows 10: Network and Sharing Center > your Wi-Fi > Wireless Properties > Security > Show characters.
  [Help](https://support.microsoft.com/en-gb/windows/experience/connectivity-networking/connect-to-a-wi-fi-network-in-windows)
- **Mac (macOS 15 or later):** open the Passwords app, choose **Wi-Fi**, pick your network and point at the password.
  [Help](https://support.apple.com/en-gb/guide/passwords/mchl9f8f63cd/mac). Older Macs: [Help](https://support.apple.com/en-gb/102511)
- **Linux or Raspberry Pi:** open your Wi-Fi settings, pick your network, then Wi-Fi Security > show password. Close it
  without saving. No such option? Look on the router's label, or ask whoever set it up.

Your computer decides whether to show it, and may ask for its own password first. If it says no, stop there.

## Router admin password

Look on the router's label first, then in the maker's instructions. Pressing the Reset button **erases all its
settings**, including your Wi-Fi name and your internet provider's login, so have those ready. Every model is different
([TP-Link's guide](https://www.tp-link.com/uk/support/faq/426/), for example). Unbrick never resets a router.

## What Unbrick won't do

It never gets round a password: no Activation Lock, Google lock, phone screen lock, FileVault, BitLocker or LUKS without
the key, and no resetting an account from outside. It doesn't read, copy or save passwords. **Check** changes nothing;
**Fix** notes on the stick only whether the settings screen opened (`Reports/details/passwordhelp.log`).
