# Privacy and trust

Your files and passwords stay on this computer and this stick unless you choose to send something. Unbrick has no account, no adverts and no usage tracking.

In the app: **Settings > Privacy and trust**. The two buttons there let you check for yourself.

## What Unbrick contacts

| When | What for | Who | What they get |
|---|---|---|---|
| By itself | Checks for a newer Unbrick each time it opens | GitHub (api.github.com) | Nothing about your computer. Like any website, GitHub sees your internet address. |
| During a repair or check | Tests that the internet works | Cloudflare (1.1.1.1), Google (8.8.8.8), Quad9 (9.9.9.9), Apple, Microsoft or Firefox's test page, and any proxy set on the computer | An empty test. They see your internet address. |
| During a repair or check | Fetches fresh virus definitions, and replacement or spare copies of system software | ClamAV, Microsoft, Apple or your Linux system's own software servers | Which updates or packages are wanted. After a healthy repair on Linux, spare copies are saved to the stick. |
| Only if you add your own key | Fetches fingerprints of recent malware | abuse.ch (mb-api.abuse.ch) | Your abuse.ch key. |
| Only when you press it | Updates or finishes the stick | GitHub and the makers of the tools it downloads | Which file is wanted. |
| Only when you press it | Tool shop, louder speakers, missing drivers, Chromebook, console, TV, BIOS, printer and board downloads | That tool's or device's maker, GitHub, SourceForge, Google, or Microsoft's update catalogue | Which file is wanted; for drivers, the part number of the hardware. |
| Only when you press it | Fetches new outbreak fixes | Unbrick's own server (unbrick-community.arancool3000.workers.dev) | Nothing about your computer. |
| Only when you press it | Ask Claude, with your own key | Anthropic (api.anthropic.com) | The problem you typed, plus the system version, processor type, free space, time since restart and matching guides. |
| Only when you say yes | The AI helper in the terminal menu | The AI you pick: Claude or ChatGPT (api.anthropic.com, api.openai.com) | The whole scan report, which can include the computer's name, user names and file names, and the output of commands you approve. |
| Off unless you switch it on by hand | Community sharing ("share": true in settings.json) | Unbrick's own server (unbrick-community.arancool3000.workers.dev) | Fingerprints of malware found, counts, a random stick number and cleaned-up fix steps. No files, file names or people's names. |
| Only on a kiosk you set up | Kiosk alerts, if you add a web address for them | The address you typed | The kiosk PC's name and what went wrong. |
| On your own network | Finds and tests printers, a car adapter and your own servers | Those devices | Status questions. These stay on your network, except a test of your own site's public address. |

## Passwords

- Unbrick doesn't show, decrypt or send your saved passwords.
- Two tools can copy saved logins. "Copy my files off" rescues a dying disk, so it copies the browsers' password files, and on a Mac the login keychain, onto the stick. It doesn't unlock them, but anyone holding the stick would have those files: keep it safe, and delete the copy once you've moved it.
- The other is the browser repair in Everyday fixes: before it resets a browser, it backs up the whole profile, saved logins included.
- Wi-Fi: "Forgot a password?" opens your computer's own settings and never sees the password. Other tools read only the names of saved networks; on Linux that means opening the settings files that also hold the Wi-Fi passwords.
- If you type a password or recovery key (Wi-Fi in the rescue system, a locked disk, a Bambu printer), it goes only to that network, disk or printer. Unbrick doesn't save it on the stick; in the rescue system, the system remembers the Wi-Fi network you joined.
- Your computer's admin password is typed into the computer's own prompt. Unbrick never sees it.

## What stays on the stick

- Reports: what was found and fixed. They can include the computer's name, user names and file names.
- Quarantine: suspicious files moved off the computer.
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
