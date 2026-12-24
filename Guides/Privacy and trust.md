# Privacy and trust

Unbrick doesn't send your files or passwords anywhere unless you choose to, with one exception to know about: on Windows, switching Guardian on lets Microsoft Defender send Microsoft samples of suspicious files. Unbrick has no account, no adverts and no usage tracking.

In the app: **Settings > Privacy and trust**. The two buttons there let you check for yourself.

## What Unbrick contacts

| When | What for | Who | What they get |
|---|---|---|---|
| By itself | Checks for a newer Unbrick each time it opens | GitHub (api.github.com) | Nothing about your computer. Like any website, GitHub sees your internet address. |
| By itself | Downloads extras missing from the stick, in the background, when you open Unbrick with a Start Here file. On a Mac it also fetches the part that draws Unbrick's own window | The makers of those tools, GitHub, and the Python package site (pypi.org) | Which file is wanted. |
| During a repair or check | Tests that the internet works, and sets a wrong clock right | Cloudflare (1.1.1.1), Google (8.8.8.8, www.google.com), Quad9 (9.9.9.9), Apple, Microsoft or Firefox's test page, Apple's or Microsoft's time server, and any proxy set on the computer | An empty test. They see your internet address. |
| During a repair or check | Fetches fresh virus definitions, and replacement or spare copies of system software | ClamAV, Microsoft, Apple or your Linux system's own software servers | Which updates or packages are wanted. After a healthy repair on Linux, spare copies are saved to the stick. |
| During a repair or check | Asks which system updates are waiting (Slow computer doctor) | Apple, or your Linux system's own software servers | What Apple's or Linux's own update check always sends. |
| If you switch it on | Guardian on Windows turns up Microsoft Defender's cloud protection | Microsoft | Details of suspicious programs and samples of suspicious files, sent by Defender itself. Defender is set to ask first if a file may hold personal details. Switching Guardian off puts your own Defender settings back. |
| If you switch it on | Server mode fetches virus definitions every night and security updates every day | ClamAV and your Linux system's own software servers | Which updates are wanted. |
| Only if you add your own key | Fetches fingerprints of recent malware | abuse.ch (mb-api.abuse.ch) | Your abuse.ch key. |
| Only when you press it | Updates or finishes the stick | GitHub and the makers of the tools it downloads | Which file is wanted. |
| Only when you press it | Tool shop, louder speakers, missing drivers, Chromebook, console, TV, BIOS, printer and board downloads, a fresh copy of macOS, and firmware updates on Linux | That tool's or device's maker, GitHub, SourceForge, Google, Apple, Linux's firmware service (fwupd), or Microsoft's update catalogue | Which file is wanted; for drivers, the part number of the hardware. |
| Only when you press it | Fetches new outbreak fixes | Unbrick's own server (unbrick-community.arancool3000.workers.dev) | Nothing about your computer. |
| Only when you press it | Ask Claude, with your own key | Anthropic (api.anthropic.com) | The problem you typed, plus the system version, processor type, free space, time since restart and matching guides. |
| Only when you pick it | The AI helper in the terminal menu | The AI you pick: Claude or ChatGPT (api.anthropic.com, api.openai.com) | A cleaned copy of the scan report and of fixes the stick has learned: names, addresses, serial numbers, keys and personal file names are taken out first, and you can read the copy before it goes. If cleaning fails, nothing is sent. Cleaning can miss something. The output of commands you approve is sent as it is, and an AI program already installed on the computer can read files there while it works. |
| Off unless you switch it on by hand | Community sharing ("share": true in settings.json). The shared list of known malware can also be fetched by hand without it | Unbrick's own server (unbrick-community.arancool3000.workers.dev), and GitHub for the list | For the list, nothing about your computer. For sharing: fingerprints and sizes of malware found, counts, technical words from the problems found, the type of system, a random stick number and cleaned-up fix steps. No files, file names or people's names. |
| Only on a kiosk you set up | Kiosk alerts, if you add a web address for them | The address you typed | The kiosk PC's name and what went wrong. |
| On your own network | Finds and tests printers, a car adapter and your own servers | Those devices | Status questions. These stay on your network, except a test of your own site's public address. |
| On the computer itself | Checks whether a web proxy set to this same computer still answers, because a dead one stops websites loading | This computer only | Nothing leaves the computer. |
| On the computer itself | Checks whether the helper program for Android phones (adb) is already running, so it can be closed again afterwards | This computer only | Nothing leaves the computer. |

## Passwords

- Unbrick doesn't show, decrypt or send your saved passwords.
- BitLocker: before a repair that could make Windows ask for the recovery key, Unbrick may offer to show you that key in its own window so you can write it down. It never saves or sends it.
- Three kinds of tool can copy saved logins. "Copy my files off" rescues a dying disk, so it copies the browsers' password files, and on a Mac the login keychain, onto the stick. It doesn't unlock them, but anyone holding the stick would have those files: keep it safe, and delete the copy once you've moved it.
- The other is the browser repair in Everyday fixes: before it resets a browser, it backs up the whole profile, saved logins included.
- And anything that copies a whole disk or a whole system (cloning, Live Migrate) copies everything on it.
- Wi-Fi: "Forgot a password?" opens your computer's own settings and never sees the password. Other tools read only the names of saved networks; on Linux that means opening the settings files that also hold the Wi-Fi passwords.
- If you type a password or recovery key (Wi-Fi in the rescue system, a locked disk, a Bambu printer), it goes only to that network, disk or printer. Unbrick doesn't save it on the stick; in the rescue system, the system remembers the Wi-Fi network you joined.
- Your computer's admin password is typed into the computer's own prompt. Unbrick never sees it.

## What stays on the stick

- Reports: what was found and fixed. They can include the computer's name, user names and file names. The cleaned copies made for an AI are in Reports/ai-safe.
- Quarantine: suspicious files moved off the computer. If ransomware is caught in the act, also a copy of that program's memory, which can hold parts of your files.
- Vault: harmless test files that show up ransomware, and, if you switch Guardian on on Windows, a few copies of your own documents and photos, kept to help unlock files after a ransomware attack. The password on those copies is the same on every stick, so anyone holding the stick could open them.
- Backups: copies of system files taken before a repair. On a Linux disk with encryption this includes its encryption header: keep that private.
- Recovered, Protected, Prepared and Undo: files you rescued, repair data and copies of settings, so changes can be put back.
- Unbrick Boost (Mac, only if you press Fix on Louder speakers) hears the sound your Mac is playing, to make it louder. It never records, saves or sends it, and Undo removes it.
- Learned: fixes that worked before. settings.json: your choices.
- To remove any of it, delete the folder from the stick. Empty Undo and Quarantine only once the computer is working well.

## Check it yourself

- **Show connections** lists every network connection Unbrick's own programs have over 15 seconds.
- **Check the files** compares the stick's files with the list it was built with.
- In a terminal: `python3 ScanAndFix/privacy.py watch` and `python3 ScanAndFix/selfcheck.py verify`.

What these checks can't show:

- The connection check sees Unbrick's own programs, only while it is looking. Jobs handed to the system, such as Windows Update or Defender, belong to the system and aren't listed.
- If Unbrick has to open its window in Chrome, Edge or Brave, that browser may contact its own maker.
- The file check compares the stick with the list it was built with. It catches damage and careless tampering, but someone who changed both the files and the list could fool it. Update checks the new list's signature.
- Don't take our word for it: unplug the internet and most repairs still work, or watch Unbrick with your own firewall. The code is public at github.com/arancool3000/unbrick.
