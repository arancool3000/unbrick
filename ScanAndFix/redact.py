#!/usr/bin/env python3
"""Unbrick privacy cleaner: strips personal details from a scan report before it is
shared or sent to an online AI.

  python3 redact.py <report> [-o out]        cleaned copy to stdout, or to the -o file
  python3 redact.py - < report               read from stdin
  options: --term WORD (repeat), --terms-file FILE, --summary, --force,
           --stick DIR, --no-stick, --no-system

Library:  from redact import redact;  clean = redact(text, extra_terms=["Acme Ltd"])

What is removed (each kind gets a placeholder; the same value always gets the same
placeholder, so the report still makes sense: [USER], [USER-2], [COMPUTER], [local-IP] ...):
  - user names (this computer's accounts and home folders, plus any home folder in the report)
  - real names (account full names, "Registered Owner", the owner part of "Jane's MacBook")
  - computer names (this computer, report headers, uname/syslog/prompt lines, the stick's
    Vault/Prepared/Protected folders and earlier report names)
  - Wi-Fi network names (networksetup, airport, system_profiler, nmcli, iw, wpa, netsh output, "Wi-Fi: Name")
  - MAC, IPv4 and IPv6 addresses (loopback, netmasks and public DNS servers are kept)
  - serial numbers, hardware UUIDs, IMEIs, machine IDs, a car's VIN, phone numbers
  - e-mail addresses
  - API keys, tokens, passwords, Wi-Fi keys, private keys, long random strings
  - paths under home folders: the user is replaced, folder names that are not standard
    system folders become "...", and a file name is kept only if it looks technical
    (logs, plists, programs); a document or photo becomes [file].pdf / [file].jpg, on any disk
  - anything inside the stick's Vault/, Prepared/, Protected/ and Recovered/ folders
Nothing is ever changed in the original report.
"""
import functools
import ipaddress
import math
import os
import platform
import re
import socket
import subprocess
import sys

__all__ = ["redact", "Redactor"]

# ----------------------------------------------------------------------------- words

# account and host names that identify nobody (defaults of an OS or of a rescue system)
GENERIC_USERS = {
    "root", "admin", "administrator", "guest", "user", "users", "pi", "ubuntu", "debian",
    "kali", "fedora", "test", "shared", "public", "default", "default user", "all users",
    "defaultuser0", "defaultuser100000", "wdagutilityaccount", "nobody", "daemon", "home",
    "live", "liveuser", "sysrescue", "systemrescue", "rescue", "media", "lost+found",
    "desktop.ini", ".localized", "localadmin", "system", "service", "services", "owner",
    "unknown", "none", "null", "local", "mnt", "volumes", "tmp", "temp", "lima", "vagrant",
}
GENERIC_HOSTS = {
    "localhost", "localhost.localdomain", "localdomain", "raspberrypi", "ubuntu", "debian",
    "kali", "fedora", "archlinux", "arch", "sysrescue", "systemrescue", "rescue", "live",
    "unknown", "none", "(none)", "mac", "macbook", "macbook-pro", "macbook-air", "imac",
    "mac-mini", "mac-studio", "mac-pro", "workgroup", "local", "minwinpc", "n/a",
    "host", "hostname", "server", "remote", "machine", "computer", "pc", "nas", "backup",
    "example", "example.com", "your-computer", "yourcomputer", "myhost", "box",
}
NAME_STOPWORDS = {
    "the", "and", "for", "system", "administrator", "admin", "user", "account", "guest",
    "unprivileged", "service", "daemon", "owner", "default", "local", "macbook", "imac",
    "iphone", "ipad", "pro", "air", "mini", "laptop", "desktop", "computer", "mac", "studio",
    "max", "plus", "home", "office", "work", "family", "phone", "watch", "tablet", "server",
}
EMPTY_VALUES = {
    "", "-", "--", "n/a", "na", "none", "(none)", "null", "unknown", "not available",
    "not specified", "not present", "default string", "to be filled by o.e.m.", "to",
    "0", "00000000", "0000000000", "system serial number", "chassis serial number",
    "present", "absent", "off/any", "<hidden>", "not set", "unset", "********", "yes", "no",
    "true", "false", "required", "optional", "empty", "localhost",
    "infected",   # the public password of every antivirus quarantine archive
}

# folders that are part of every system: kept in paths, everything else becomes "..."
KEEP_DIRS = {
    "library", "application support", "caches", "preferences", "launchagents",
    "launchdaemons", "logs", "diagnosticreports", "containers", "group containers",
    "saved application state", "cookies", "keychains", "mail", "messages", "safari",
    "mobile documents", "cloudstorage", "webkit", "httpstorages", "fonts", "services",
    "scripts", "autosave information", "application scripts", "daemon containers",
    "metadata", "spotlight", "desktop", "documents", "downloads", "pictures", "movies",
    "music", "public", "applications", "sites", ".trash", "trash", ".config", ".local",
    "share", ".cache", ".ssh", ".gnupg", ".mozilla", ".var", "app", "autostart", "systemd",
    "user", "bin", "lib", "snap", "flatpak", ".npm", ".vscode", ".docker", ".kube", ".aws",
    ".azure", ".pki", "keyrings", "gnome-shell", "extensions", ".java", ".m2", ".gradle",
    ".cargo", ".rustup", ".pyenv", ".nvm", "node_modules", "site-packages", "appdata",
    "roaming", "local", "locallow", "temp", "tmp", "microsoft", "windows", "start menu",
    "programs", "startup", "recent", "onedrive", "dropbox", "google drive", "icloud drive",
    "videos", "contacts", "favorites", "links", "saved games", "searches", "3d objects",
    "packages", "crashpad", "crashdumps", "crashes", "inetcache", "inetcookies", "history",
    "default", "profiles", "code", "google", "chrome", "chromium", "mozilla", "firefox",
    "bravesoftware", "brave-browser", "edge", "microsoft edge", "opera software", "steam",
    "discord", "slack", "zoom", "teams", "spotify", "user data", "cache", "code cache",
    "gpucache", "service worker", "indexeddb", "local storage", "session storage",
    "network", "wer", "reportarchive", "reportqueue", "windowsapps", "powershell",
    "psreadline", "apple", "mobilesync", "backup", "itunes", "unbrick", "ventoy", "reports",
    "quarantine", "scanandfix", "tools", "learned", "guide", "macos", "contents",
    "resources", "frameworks", "plugins", "login items",
}
# file extensions that say nothing about a person (logs, settings, programs)
TECH_EXT = set("""
log plist ips crash spin hang diag panic core dylib so dll exe sys drv ocx cpl scr msc app
framework kext bundle plugin appex xpc json xml yaml yml toml conf cfg ini inf db sqlite
sqlite3 sqlitedb wal shm journal ldb sst lock pid sock tmp temp cache old sh bash zsh fish
command tool py pyc pyw js mjs cjs ts rb pl php lua ps1 psm1 psd1 bat cmd vbs vbe wsf jse
hta lnk url desktop service timer socket mount target path slice savedstate jar class deb
rpm dmg pkg mpkg msi msix appx appimage snap flatpak flatpakref iso img vhd vhdx vmdk qcow2
manifest etl evtx evt dmp mdmp hdmp crx xpi vsix node ttf otf ttc woff woff2 reg dat bin
list dirs pub pem crt cer der keychain keychain-db mobileconfig rules policy sig part
crdownload download partial ips2 dSYM nib strings car icns mo pak asar
""".lower().split())
TLD_LIKE = {"com", "org", "net", "io", "de", "uk", "fr", "jp", "cn", "co", "app", "dev",
            "me", "us", "eu", "ch", "nl", "se", "au", "ca", "info", "edu", "gov", "tv",
            "ai", "cc", "ly", "sh", "it", "es", "ru", "kr", "at", "be", "dk", "no", "fi"}
PRIVATE_DIRS = ("Vault", "Prepared", "Protected", "Recovered")
KEEP_IPV4 = {"0.0.0.0", "1.1.1.1", "1.0.0.1", "8.8.8.8", "8.8.4.4", "9.9.9.9",
             "149.112.112.112", "208.67.222.222", "208.67.220.220"}

TAGS = ("USER", "NAME", "COMPUTER", "WIFI", "PRIVATE", "SERIAL", "PHONE", "EMAIL", "MAC",
        "IP", "local-IP", "IPv6", "ID", "SECRET")
PLACEHOLDER = r"\[(?:%s)(?:-\d+)?\]|\[file\]" % "|".join(re.escape(t) for t in TAGS)
PLACEHOLDER_RE = re.compile(PLACEHOLDER)
UNNUMBERED = {"SECRET"}
PLURAL = [("USER", "user name", "user names"), ("NAME", "personal name", "personal names"),
          ("COMPUTER", "computer name", "computer names"), ("WIFI", "Wi-Fi name", "Wi-Fi names"),
          ("MAC", "MAC address", "MAC addresses"), ("IP", "IP address", "IP addresses"),
          ("SERIAL", "serial number or hardware ID", "serial numbers or hardware IDs"),
          ("PHONE", "phone number", "phone numbers"), ("EMAIL", "e-mail address", "e-mail addresses"),
          ("SECRET", "key, token or password", "keys, tokens or passwords"), ("ID", "long ID", "long IDs"),
          ("PATH", "personal file path", "personal file paths"), ("PRIVATE", "private item", "private items")]

# ----------------------------------------------------------------------------- patterns

PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----.*?-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----",
    re.S)
KNOWN_TOKEN_RE = re.compile(r"""(?x)
    \bsk-(?:ant-)?[A-Za-z0-9_-]{20,}            # Anthropic / OpenAI
  | \b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}  # GitHub
  | \bgithub_pat_[A-Za-z0-9_]{40,}
  | \b(?:AKIA|ASIA|AGPA|AIDA|AROA|ANPA|ANVA|AIPA)[0-9A-Z]{16}\b   # AWS key IDs
  | \bAIza[0-9A-Za-z_-]{35}                     # Google API
  | \bya29\.[0-9A-Za-z_-]{20,}                  # Google OAuth
  | \bx(?:ox[abeprs]|app)-[A-Za-z0-9-]{10,}      # Slack
  | (?<=hooks\.slack\.com/services/)[\w/-]+    # web addresses that let anyone post
  | (?<=/api/webhooks/)\d+/[\w-]+
  | (?<![\dA-Za-z-])\d{6}(?:[ -]\d{6}){7}(?![\dA-Za-z])                          # BitLocker recovery key
  | (?<![\w-])(?=[A-Z0-9-]*\d)[A-Z0-9]{4}(?:-[A-Z0-9]{4}){5}(?![\w-])            # FileVault recovery key
  | (?<![\w-])(?=[A-Z0-9-]*\d)[A-Z0-9]{5}(?:-[A-Z0-9]{5}){4}(?![\w-])            # Windows product key
  | \bglpat-[A-Za-z0-9_-]{20,}                  # GitLab
  | \bhf_[A-Za-z0-9]{30,}                       # Hugging Face
  | \b(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{16,}   # Stripe
  | \bnpm_[A-Za-z0-9]{36}\b
  | \beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}   # JWT
""")
SECRET_LABEL_RE = re.compile(r"""(?ix)
    (?P<label>(?:                            # no "anything before it" here: that made one long line take seconds
        api[_-]?key | apikey | access[_-]?key(?:[_-]?id)? | secret(?:[_-]?(?:access[_-]?)?key)?
      | client[_-]?secret | (?:auth|access|refresh|id|bearer|session|csrf|api)[_-]?token
      | token | session[_-]?(?:id|key) | passw(?:or)?d | passwd | passphrase | pwd | psk
      | key[ ]content | wpa[_-]?psk | private[_-]?key | credentials? | passwort | kennwort | mot[ ]de[ ]passe
      | contrase[n\u00f1]a )\b["']?)
    (?P<sep>[ \t]*(?:=>|=|:)[ \t]*|(?<=pass|word)[ \t]+is[ \t]+)
    (?P<val>"[^"\n]*"|'[^'\n]*'|[^\s,;]+)""")
# whole-line passwords that may contain spaces (netsh "Key Content : two words")
LINE_PASSWORD_RE = re.compile(
    r"(?im)^(?P<label>[ \t]*(?:key content|password|passphrase|wi-?fi password|wpa password|psk)[ \t]*[:=][ \t]*)"
    r"(?P<val>\S(?:[^\n]*\S)?)[ \t]*$")
HEADER_SECRET_RE = re.compile(
    r"(?im)\b(?P<label>authorization|proxy-authorization|x-api-key|api-key|x-auth-token|cookie|set-cookie)"
    r"(?P<sep>[ \t]*:[ \t]*)(?P<val>[^\r\n\"']+)")
BEARER_RE = re.compile(r"(?i)\b(bearer|basic|token)([ \t]+)([A-Za-z0-9._~+/-]{16,}=*)")
PASS_OPTION_RE = re.compile(r"(?i)(?<!\S)(--?(?:password|passwd|passphrase|token|api-key)[ \t]+)(?!-)(\S+)")   # tool --password x
# a scheduled job may hold a login: curl -u name:password, mysqldump -pPassword, sshpass -p Password
COMMAND_LOGIN_RE = re.compile(r"\b(curl\b[^\n|;&]{0,300}?[ \t](?:-u|-U|--user|--proxy-user)[ =]?[\"']?)([^\s:\"']+:[^\s\"']+)"
                              r"|\b((?:mysql|mariadb)[\w-]*[ \t](?:[^\n|;&]{0,300}?[ \t])?-p|sshpass[ \t]+-p[ \t]*)([^\s\"']+|\"[^\"\n]*\"|'[^'\n]*')")
PIN_RE = re.compile(r"(?<![\w-])((?:PIN(?:[ -]?code)?|[Pp]ass[ -]?code)(?:[ \t]*[:=][ \t]*|[ \t]+is[ \t]+|[ \t]+))(?!0000\b|1234\b)(\d{4,8})(?![\w.-])")
URL_CRED_RE = re.compile(r"(?i)\b([a-z][a-z0-9+.-]{0,30}://)([^/\s:@]+):([^/\s@]+)@")
URL_QUERY_SECRET_RE = re.compile(
    r"(?i)([?&](?:token|key|api_key|apikey|access_token|auth|sig|signature|password|secret|code)=)([^&\s\"'#]+)")
EMAIL_RE = re.compile(r"(?<![\w.+-])([\w.%+-]+)@([\w-]+(?:\.[\w-]+)*\.([^\W\d_]{2,24}))(?![\w-])")
# "Jane Doe <jane@...>": the name in front of an address
MAIL_NAME_RE = re.compile(r"\b([^\W\d_]{2,20}(?: [^\W\d_]{2,20}){1,2})\"? <[^<>\s@]+@[^<>\s]+>")
FILE_TLDS = {"png", "jpg", "jpeg", "gif", "svg", "pdf", "json", "txt", "js", "css", "html",
             "log", "plist", "app", "zip", "tiff", "heic", "webp", "ico", "icns", "car"}

SERIAL_LABEL_RE = re.compile(r"""(?imx)
    (?P<label>\b(?:
        (?:system|hardware|chassis|board|baseboard|disk|drive|device|product|cpu)?[ ]?serial
            (?:[ _-]?(?:number|no\.?|num))?(?:[ \t]*\([^)\n]{1,20}\))?
      | serialnumber | ioplatformserialnumber | ioplatformuuid | hardware[ ]uuid
      | platform[ ]uuid | provisioning[ ]udid | udid | uniquedeviceid | imei | meid | iccid
      | imsi | internationalmobileequipmentidentity | integratedcircuitcardidentity
      | machine[ -]?id | product[ ]id | asset[ ]tag | serial[_]number | system[ ]uuid
      | identifyingnumber | mlbserialnumber | ethernet[ ]id | s/n | sn | id_serial_short | service[ ]tag
      | seriennummer | lu[ ]wwn[ ]device[ ]id
    )(?!\w)"?)
    (?P<sep>[ \t]*(?:=>|=|:)[ \t]*"?)
    (?P<val>[^\s",;]+)""")
# without a colon ("SerialNumber   S3Z9...", "SN S3Z9..."): only a value with capitals and at least two digits
SERIAL_SPACE_RE = re.compile(r"(?P<label>\b(?:[Ss]erial(?: ?[Nn]umber| [Nn]o\.?)?|SERIAL|SN|S/N)[ \t]+)(?P<val>(?=[A-Z0-9-]*\d[A-Z-]*\d)(?=[0-9-]*[A-Z])[A-Z0-9-]{8,30})(?![\w-])")
# a car's VIN: 17 characters without I, O or Q. With its label any value; without one only capitals that end in four digits
VIN_LABEL_RE = re.compile(r"(?i)(?P<label>\b(?:VIN|vehicle id(?:entification)?(?: number)?|chassis (?:number|no\.?)|Fahrgestellnummer)\)?(?:[ \t]*\(VIN\))?(?:[ \t]*[:=#][ \t]*|[ \t]+(?:is[ \t]+)?))"
                          r"(?P<val>(?=[A-Z0-9]{0,16}\d)[A-HJ-NPR-Z0-9]{11,17})(?![\w-])")
VIN_RE = re.compile(r"(?<![\w/\\.=+-])[A-HJ-NPR-Z0-9]{13}\d{4}(?![\w-])")
WWN_RE = re.compile(r"(?i)(?P<label>\bLU WWN Device Id:[ \t]*)(?P<val>[0-9a-f](?: [0-9a-f]{6,9}){2})\b")
# /dev/disk/by-id/ata-Samsung_SSD_860_<serial>, ID_SERIAL=Samsung_SSD_860_<serial>: keep the model
DISK_ID_RE = re.compile(r"(?P<label>(?:by-id/|\bID_SERIAL=)(?:[\w.+:-]*_)?)(?P<val>[A-Za-z0-9-]{6,})(?P<end>(?:-\d+:\d+)?(?:-part\d+)?)(?![\w-])")
# USB\VID_0781&PID_5581\<serial>  (Windows makes up an ID with "&" in it when the device has no serial)
USB_ID_RE = re.compile(r"(?i)(?P<label>\bVID_[0-9a-f]{4}&PID_[0-9a-f]{4}\\)(?P<val>[A-Z0-9]{6,})(?![\w&])")
SID_RE = re.compile(r"\bS-1-5-21(?:-\d{3,10}){3}(?=-|\b)")          # Windows: the computer's own ID inside an account number
WMIC_SERIAL_RE = re.compile(r"(?im)^(?P<label>[ \t]*(?:SerialNumber|IdentifyingNumber|UUID)[ \t]*\n[ \t]*)(?P<val>\S+)[ \t]*$")
DMI_UUID_RE = re.compile(r"(?im)^(?P<label>[ \t]*UUID[ \t]*:[ \t]*)(?P<val>[0-9A-Fa-f-]{32,36})[ \t]*$")
NAME_LABEL_RE = re.compile(r"""(?imx)
    ^(?P<label>[ \t]*(?P<key>computer[ ]?name|local[ ]?host[ ]?name|host[ ]?name|static[ ]hostname
      |pretty[ ]hostname|transient[ ]hostname|device[ ]?name|bluetooth[ ]name|registered[ ]?owner
      |benutzername|nom[ ]d['\u2019]utilisateur|nombre[ ]de[ ]usuario|nome[ ]utente
      |registered[ ]?organi[sz]ation|full[ ]?name|real[ ]?name|owner|user[ ]?name|account[ ]name
      |logged[ -]?in[ ]user|current[ ]user|logon[ ]server|apple[ ]?id
      |(?:phone|mobile|cell|tel|telephone)(?:[ ]?(?:number|no\.?))?)
    (?:[ \t]*\.)*[ \t]*(?:=|:)[ \t]*)(?P<val>(?:\S(?:[^\n]*\S)?)?)[ \t]*$""")
# a phone number in free text, written the international way (+44 7700 900123)
PHONE_RE = re.compile(r"(?<![\w+])\+[1-9]\d{0,2}(?:(?:[ .-]?\(\d{1,4}\)\d{0,8})?(?:[ .-]\d{1,8}){1,6}|\d{7,12})(?![\w.-]?\d)")
# and the way people write one at home: 07700 900123, (020) 7946 0958, (555) 010-1234, 06 12 34 56 78
HOME_PHONE_RE = re.compile(
    r"(?<![\w.:/+-])(?:\(0\d{2,4}\)[ -]?|0[1-9]\d{1,3}[ -])\d{3,4}[ -]?\d{3,4}(?![\w-]|[.:/]\d)"
    r"|(?<![\w.:/+-])0[1-9]\d{8,9}(?![\w-]|[.:/]\d)"
    r"|(?<![\w.:/+-])(?:1[ -])?(?:\(\d{3}\)[ ]?|\d{3}-)\d{3}-\d{4}(?![\w-]|[.:/]\d)"
    r"|(?<![\w.:/+-])(?<![0-9A-Fa-f] )0[1-9](?: \d{2}){4}(?! ?[0-9A-Fa-f]{2}\b|[\w-]|[.:/]\d)")
PHONE_VALUE_RE = re.compile(r"^\+?[\d ().-]{7,24}$")
# a MAC address without separators, after a label (ioreg "IOMACAddress" = <3c22fb9a417e>)
LABELLED_MAC_RE = re.compile(
    r"(?i)(?P<label>\b(?:IOMACAddress|MAC[ _-]?Address|HWaddr|lladdr|Physical Address)\b\"?(?:[ \t]*\.)*[ \t]*[:=]?[ \t]*<?)"
    r"(?P<val>[0-9A-Fa-f]{12})(?![0-9A-Za-z])")
# DHCPv6 DUID (holds the MAC address)
DUID_RE = re.compile(r"(?i)(?P<label>\bDUID\b(?:[ \t]*\.)*[ \t]*[:=][ \t]*)(?P<val>[0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5,})")
# card numbers written in groups (checked with the Luhn sum) and IBANs (checked with mod 97)
CARD_RE = re.compile(r"(?<![\w-])(?:\d{4}([ -])\d{4}\1\d{4}\1\d{1,7}|\d{4}([ -])\d{6}\2\d{5})(?![\w-])")
IBAN_RE = re.compile(r"(?<![A-Za-z0-9])[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?(?![A-Za-z0-9])")
SCAN_HEADER_RE = re.compile(r"(?m)^=== Scan & Fix: (?P<val>[^\n]{1,120}?), [^\n]{0,200} ===[ \t]*$")
UNAME_RE = re.compile(r"(?m)^[ \t]*(?:Linux|Darwin|FreeBSD)[ \t]+(?P<val>[A-Za-z0-9][\w.-]*)[ \t]+\d+\.\d+")
SYSLOG_RE = re.compile(
    r"(?m)^[ \t]*(?:[A-Z][a-z]{2}[ \t]+\d{1,2}[ \t]+\d\d:\d\d:\d\d|\d{4}-\d\d-\d\d[T ][\d:.]+(?:Z|[+-]\d\d:?\d\d)?)"
    r"[ \t]+(?P<val>[A-Za-z0-9][\w.-]*)[ \t]+[\w./@()-]+(?:\[\d+\])?:")
# user names as system logs and "id" write them
LOG_USER_RES = [re.compile(x) for x in (
    r"\b(?:uid|gid|euid)=\d+\((?P<val>[^()\s]{2,32})\)",
    r"(?i)\bsession (?:opened|closed) for user (?P<val>[\w.-]+)",
    r"\b(?:Accepted|Failed) [\w/-]+ for (?:invalid user )?(?P<val>[\w.-]+) from\b",
    r"\b[Ii]nvalid user (?P<val>[\w.-]+) from\b",
    r"\bsudo(?:\[\d+\])?:[ \t]+(?P<val>[\w.-]+) : ",
    r"(?<![\w-])(?:[Uu]ser|USER|ruser|username|LOGNAME|USERNAME)=[\"']?(?P<val>[A-Za-z][\w.-]*)",
    r"(?i)(?<!\S)user (?P<val>[\w.-]+) logged in\b",
)]
SSH_KEY_RE = re.compile(r"(?m)\b(?:ssh-\w+|ecdsa-sha2-\w+) AAAA\S+[ \t]+(?P<user>[\w.-]+)@(?P<host>[\w.-]+)")
UNC_RE = re.compile(r"(?<![\\\w:])\\\\(?P<val>[A-Za-z0-9][\w.-]*)\\(?=[\w$])")
# "Jane's iPhone" anywhere in a line
DEVICE_OWNER_RE = re.compile(r"\b(?P<val>[^\W\d_a-z][^\W\d_]{2,20})['\u2019]s (?=(?:Mac|MacBook|iMac|iPhone|iPad|AirPods|Watch|PC|Laptop|Computer|Phone|Galaxy|Pixel)\b)")
# "iPhone de Zelda", "MacBook Pro von Zelda": what Apple calls a device in French, Spanish, German, Italian, Dutch ...
DEVICE_OF_RE = re.compile(r"\b(?:MacBook(?: Pro| Air)?|iMac|Mac (?:mini|Pro|Studio)|iPhone|iPad(?: Pro| Air| mini)?|AirPods(?: Pro| Max)?|Apple Watch) (?:de|von|di|van|af|do|da) "
                          r"(?P<val>[^\W\d_a-z][^\W\d_]{2,20})\b")
# "Zelda [NAME]'s MacBook": the first name in front of a surname that is already hidden
FIRST_NAME_RE = re.compile(r"(?:\b[^\W\d_a-z][^\W\d_]+ ){1,2}(?=\[NAME(?:-\d+)?\]['\u2019]s )")
DEFAULT_PC_RE = re.compile(r"(?<![\w-])(?P<val>(?:DESKTOP|LAPTOP|WIN)-[A-Z0-9]{6,11})(?![\w-])")     # the name Windows gives a new PC
NOT_OWNERS = {"apple", "today", "that", "what", "here", "there", "microsoft", "google", "samsung", "unbrick", "this", "who", "everyone", "someone"}
VOLUME_RE = re.compile(r"(?<=/Volumes/)(?P<val>[^/\n\r\t\"'<>|*?:,;]{1,60})(?=/)")
KEEP_VOLUMES = {"macintosh hd", "macintosh hd - data", "data", "preboot", "recovery", "vm", "update", "bootcamp", "untitled",
                "no name", "unbrick", "repair", "com.apple.timemachine.localsnapshots", "..."}
PROMPT_RE = re.compile(r"(?<![\w.-])(?P<user>[a-z_][a-z0-9_.-]{0,31})@(?P<host>[A-Za-z0-9][A-Za-z0-9.-]{0,62})(?=:[ \t]*[~/]|[ \t]+~(?:/[^\s\]]*)?[ \t]*\]?[ \t]*[$#%])")
HOME_START_RE = re.compile(
    r"(?P<prefix>(?:(?<![A-Za-z0-9])[A-Za-z]:)?(?P<sep>\\\\|\\|/)"
    r"(?:Users|users|USERS|Documents and Settings|home|var/home|export/home|run/media|media)(?P=sep))"
    r"|(?P<tprefix>(?:(?<![\w~$%])~|\$HOME|\$\{HOME\}|%USERPROFILE%|%HOMEPATH%)(?P<tsep>\\\\|\\|/))")
# a document, photo or recording anywhere else (D:\\Scans\\passport.jpg, /mnt/data/tax.pdf): its name goes, its folder stays.
# Not "bill.pdf.exe": that double ending is what gives a virus away
DOC_FILE_RE = re.compile(r"(?i)(?<=[/\\])(?=\S)(?P<val>[^/\\\n\r\t\"'<>|*?:,;\[\]]{1,120})(?=\.(?:pdf|docx?|docm|odt|rtf|pages|xlsx?|xlsm|ods|numbers|csv|pptx?|odp"
                         r"|jpe?g|heic|mov|mp4|avi|mkv|m4a|mp3|eml|msg|pst|ost|mbox|vcf)\b(?!\.\w))")
PRIVATE_DIR_RE = re.compile(r"(?<![A-Za-z0-9_.-])(?P<dir>%s)(?P<sep>\\\\|\\|/)" % "|".join(PRIVATE_DIRS))
IPV4_RE = re.compile(
    r"(?<![\w.])((?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?:\.(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3})(?!\w)(?!\.\d)")
IPV6_RE = re.compile(r"(?<![\w:.])([0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,7})(%[\w.]+)?(?![\w:.])")
MAC_RE = re.compile(
    r"(?<![\w:.-])(?:[0-9A-Fa-f]{2}([:-])(?:[0-9A-Fa-f]{2}\1){4}[0-9A-Fa-f]{2}"
    r"|[0-9A-Fa-f]{1,2}(?::[0-9A-Fa-f]{1,2}){5}"
    r"|[0-9A-Fa-f]{4}\.[0-9A-Fa-f]{4}\.[0-9A-Fa-f]{4})(?![\w:.-])")
LONG_HEX_RE = re.compile(r"(?<![0-9A-Za-z])[0-9a-fA-F]{32,}(?![0-9A-Za-z])")
HASH_WORDS = ("sha", "md5", "hash", "checksum", "digest", "virustotal", "fingerprint",
              "commit", "sum", "signature")
ENTROPY_RE = re.compile(r"(?<![\w+/=.-])[A-Za-z0-9+/_-]{32,}={0,2}(?![\w+/=.-])")

# Wi-Fi network names, as printed by the usual tools
WIFI_LINE_RES = [
    # networksetup -getairportnetwork en0
    re.compile(r"(?im)^[ \t]*Current (?:Wi-Fi|AirPort) Network[ \t]*:[ \t]*(?P<val>\S(?:[^\n]*\S)?)[ \t]*$"),
    # airport -I, ipconfig getsummary, netsh wlan show interfaces / networks
    re.compile(r"(?im)^[ \t]*SSID(?:[ \t]+\d+)?[ \t]*:[ \t]*(?P<val>\S(?:[^\n]*\S)?)[ \t]*$"),
    # netsh wlan show interfaces / profiles
    re.compile(r"(?im)^[ \t]*(?:All User Profile|Current User Profile|Profile|SSID name|Profil(?: Tous les utilisateurs| f\u00fcr alle Benutzer)?|"
               r"Perfil de todos los usuarios)[ \t]*:[ \t]*(?P<val>\S(?:[^\n]*\S)?)[ \t]*$"),
    # iwgetid, iwconfig
    re.compile(r"(?i)\bESSID[ \t]*[:=][ \t]*\"(?P<val>[^\"\n]+)\""),
    # wpa_supplicant.conf, wpa_cli status
    re.compile(r"(?im)^[ \t]*ssid[ \t]*=[ \t]*\"?(?P<val>[^\"\n]+?)\"?[ \t]*$"),
    # nmcli dev status:  wlan0  wifi  connected  Name
    re.compile(r"(?im)^[ \t]*\S+[ \t]+wifi[ \t]+connected[ \t]+(?P<val>\S(?:[^\n]*\S)?)[ \t]*$"),
    # nmcli con show:  Name  uuid  wifi  wlan0
    re.compile(r"(?im)^(?P<val>[^\n]{1,64}?)[ \t]{1,64}[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}[ \t]+(?:wifi|802-11-wireless)\b"),
    # nmcli -t dev status:  wlan0:wifi:connected:Name
    re.compile(r"(?im)^[ \t]*(?:[\w.-]+:)?(?:802-11-wireless|wifi):(?:connect|activat)[^:\n]*:(?P<val>\S(?:[^\n]*\S)?)[ \t]*$"),
    # nmcli -t con show / nmcli -t -f active,ssid dev wifi
    re.compile(r"(?im)^(?P<val>[^:\n]+):(?:802-11-wireless|wifi)(?::(?!connect|disconnect|activat|unavail|unmanag)|[ \t]*$)"),
    re.compile(r"(?im)^(?:yes|no):(?P<val>[^:\n]+)$"),
    # nmcli dev wifi list (with or without the BSSID column)
    re.compile(r"(?im)^[ \t]*(?:\*[ \t]*)?(?:(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}[ \t]+)?(?P<val>\S[^\n]{0,63}?)[ \t]{1,64}(?:Infra|Ad-Hoc|Mesh)[ \t]+\d+[ \t]"),
    # nmcli dev show / con show <name>
    re.compile(r"(?im)^[ \t]*(?:GENERAL\.CONNECTION|connection\.id|802-11-wireless\.ssid)[ \t]*:[ \t]*(?P<val>\S(?:[^\n]*\S)?)[ \t]*$"),
    # plain words
    re.compile(r"(?im)\b(?:Wi-?Fi|wireless)[ \t]+(?:network|SSID)(?:[ \t]+name)?[ \t]*[:=][ \t]*(?P<val>\S(?:[^\n]*\S)?)[ \t]*$"),
    re.compile(r"(?i)\bconnected to (?:the )?(?:Wi-?Fi (?:network )?)\"(?P<val>[^\"\n]+)\""),
    re.compile(r"(?im)\bWi-?Fi:? connected to (?P<val>[^\s\"](?:[^\"\n]*[^\s\".])?)\.?[ \t]*$"),
    # quoted names in system logs (wpa_supplicant, NetworkManager) and in plain words
    re.compile(r"(?i)\bSSID[ \t]*[=:]?[ \t]*(?P<q>[\"'])(?P<val>[^\n]{1,64}?)(?P=q)(?!\w)"),
    re.compile(r"(?i)\bWi-?Fi(?: network)?[ \t]+(?P<q>[\"'])(?P<val>[^\n]{1,64}?)(?P=q)(?!\w)"),
    re.compile(r"\bactivat\w+:? (?:starting )?connection '(?!Wired connection|lo')(?P<val>[^\n]{1,64}?)'(?!\w)", re.I),
    re.compile(r"system-connections/(?!Wired connection)(?P<val>[^/\n]{1,64}?)\.nmconnection"),
]
# "wifi: Name", "Connected to Wi-Fi: Name": the same words also say how the Wi-Fi is doing ("Wi-Fi: on"), see _wifi_name
WIFI_COLON_RE = re.compile(r"(?im)^[ \t]*(?:[-*\u2022][ \t]+)?(?:connected to[ \t]+)?(?:Wi-?Fi|WLAN)[ \t]*:[ \t]*(?P<val>\S(?:[^\n]*\S)?)[ \t]*$")
WIFI_STATE = set("""on off ok okay yes no not none up down enabled disabled connected disconnected connecting working works good fine
weak strong slow fast poor excellent power signal interface hardware software driver adapter card chip turn switch check join press open
see ask try use needs need can't couldn't cannot could is are unknown missing found unavailable unmanaged blocked skipped failed error
warning fixed scanning searching idle ready active inactive supported unsupported radio channel""".split())
WIFI_BLOCK_HEAD_RE = re.compile(r"^([ \t]*)(?:Current Network Information|Other Local Wi-Fi Networks|Preferred networks on \S+):[ \t]*$")

# ----------------------------------------------------------------------------- helpers


def _norm(value):
    """Key used to give the same value the same placeholder ("Jane's Mac" == "Janes-Mac")."""
    k = re.sub(r"[^a-z0-9]", "", value.lower())
    return k or value.lower()


def _wifi_name(val):
    """The network's name in what follows "Wi-Fi:", or None when it says how the Wi-Fi is doing."""
    v = re.split(r"[ \t]*(?:[(,;]|[ \t]-[ \t])", val)[0].strip("\"'")
    first = re.split(r"[ \t.:!]", v.lower())[0]
    if not v or len(v.encode("utf-8")) > 32 or first in WIFI_STATE or re.fullmatch(r"(?:en|wl|wlan|wifi)\w*\d\w*", v) or re.match(r"\d+ ?(?:%|[GM]Hz|[GM]b)", v):
        return None
    return v


def _entropy(s):
    counts = {}
    for ch in s:
        counts[ch] = counts.get(ch, 0) + 1
    n = float(len(s))
    return -sum(c / n * math.log(c / n, 2) for c in counts.values())


def _run(cmd):
    try:
        out = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             timeout=3, check=False).stdout
        return out.decode("utf-8", "replace").strip()
    except Exception:
        return ""


@functools.lru_cache(maxsize=1)
def system_identity():
    """(users, real names, computer names) of the computer this runs on. Never raises."""
    users, names, hosts = set(), set(), set()
    for k in ("USER", "USERNAME", "LOGNAME", "SUDO_USER"):
        if os.environ.get(k):
            users.add(os.environ[k])
    try:
        import getpass
        users.add(getpass.getuser())
    except Exception:
        pass
    try:
        import pwd
        low = 500 if sys.platform == "darwin" else 1000
        for p in pwd.getpwall():
            if p.pw_uid < low or p.pw_uid >= 60000 or p.pw_name.startswith("_"):
                continue
            if p.pw_shell.endswith(("nologin", "false")):
                continue
            users.add(p.pw_name)
            full = (p.pw_gecos or "").split(",")[0].strip()
            if full:
                names.add(full)
    except Exception:
        pass
    homes = ["/Users", "/home"]
    if os.name == "nt":
        homes.append(os.path.join(os.environ.get("SystemDrive", "C:") + os.sep, "Users"))
    for base in homes:
        try:
            for d in os.listdir(base):
                if not d.startswith(".") and os.path.isdir(os.path.join(base, d)):
                    users.add(d)
        except Exception:
            pass
    for h in (_safe(socket.gethostname), _safe(platform.node), os.environ.get("COMPUTERNAME", ""),
              os.environ.get("HOSTNAME", "")):
        if h:
            hosts.add(h)
            hosts.add(h.split(".")[0])
    if sys.platform == "darwin":
        for key in ("ComputerName", "LocalHostName", "HostName"):
            v = _run(["scutil", "--get", key])
            if v and "not set" not in v:
                hosts.add(v)
        full = _run(["id", "-F"])
        if full:
            names.add(full)
    for f in ("/etc/hostname", "/etc/machine-info"):
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if line.startswith("PRETTY_HOSTNAME="):
                        hosts.add(line.split("=", 1)[1].strip("\"'"))
                    elif line and "=" not in line and not line.startswith("#"):
                        hosts.add(line)
        except Exception:
            pass
    return frozenset(users), frozenset(names), frozenset(hosts)


def _safe(fn):
    try:
        return fn() or ""
    except Exception:
        return ""


def stick_identity(stick):
    """Computer names the stick has seen: Vault/<pc>, Prepared/<pc>, report and quarantine names."""
    hosts, private = set(), set()
    if not stick:
        return hosts, private
    for sub in ("Vault", "Prepared"):
        try:
            hosts.update(d for d in os.listdir(os.path.join(stick, sub)) if not d.startswith("."))
        except Exception:
            pass
    try:
        private.update(d for d in os.listdir(os.path.join(stick, "Protected")) if not d.startswith("."))
    except Exception:
        pass
    for sub in ("Reports", "Quarantine"):
        try:
            for d in os.listdir(os.path.join(stick, sub)):
                m = re.match(r"^(.+?)-\d{4}-\d\d-\d\d_\d{4,6}(?:-ai)?(?:\.txt)?$", d)
                if m:
                    hosts.add(m.group(1))
        except Exception:
            pass
    return hosts, private


def _auto_stick():
    here = os.path.dirname(os.path.abspath(__file__))
    if os.path.basename(here) == "ScanAndFix":
        return os.path.dirname(here)
    return None

# ----------------------------------------------------------------------------- redactor


class Redactor:
    """Holds the list of personal words and the placeholder numbering for one report."""

    def __init__(self, extra_terms=None, system=True, stick="auto"):
        if isinstance(extra_terms, str):
            extra_terms = [extra_terms]
        self.extra = [t for t in (extra_terms or []) if t and t.strip()]
        self.system = system
        self.stick = _auto_stick() if stick == "auto" else stick
        self.terms = {}          # norm-insensitive lowercase term -> (category, original)
        self.wifi = {}           # case-sensitive SSID -> True
        self.tags = {}           # category -> {norm value: placeholder}
        self.counts = {}

    # -- placeholders
    def tag(self, cat, value):
        self.counts[cat] = self.counts.get(cat, 0) + 1
        if cat in UNNUMBERED:
            return "[%s]" % cat
        table = self.tags.setdefault(cat, {})
        key = _norm(value)
        if key not in table:
            n = len(table) + 1
            table[key] = "[%s]" % cat if n == 1 else "[%s-%d]" % (cat, n)
        return table[key]

    def count(self, cat):
        self.counts[cat] = self.counts.get(cat, 0) + 1

    # -- personal words
    def add(self, cat, value, min_len=3):
        if not value:
            return
        v = value.strip().strip("\"'").strip()
        low = v.lower()
        if len(v) < min_len or len(v) > 120 or low in EMPTY_VALUES or PLACEHOLDER_RE.fullmatch(v):
            return
        if v.isdigit():
            return
        if cat == "USER" and low in GENERIC_USERS:
            return
        if cat == "COMPUTER" and (low in GENERIC_HOSTS or low.split(".")[0] in GENERIC_HOSTS):
            return
        if cat == "NAME" and (low in NAME_STOPWORDS or low in GENERIC_USERS):
            return
        if cat == "WIFI":
            self.wifi.setdefault(v, True)
            return
        variants = {v}
        if "'" in v or "\u2019" in v:
            variants |= {v.replace("'", "\u2019"), v.replace("\u2019", "'")}
        for var in variants:
            self.terms.setdefault(var.lower(), (cat, var))
        if cat == "COMPUTER":
            short = v.split(".")[0]
            if short != v and len(short) >= 3 and short.lower() not in GENERIC_HOSTS:
                self.terms.setdefault(short.lower(), (cat, short))
            self._owner_from_device(v)
        if cat == "NAME" and " " in v:
            for part in re.split(r"[\s,]+", v):
                if len(part) >= 3 and part.isalpha():
                    self.add("NAME", part)

    def _owner_from_device(self, v):
        m = re.match(r"^(.+?)['\u2019]s\b", v)
        if m:
            self.add("NAME", m.group(1))
            return
        m = re.match(r"^([A-Za-z]{3,})-(?:MacBook|iMac|Mac|MBP|MBA|PC|Laptop|Desktop|iPhone|iPad|Air|Pro|Mini)\b", v, re.I)
        if m:
            self.add("NAME", m.group(1))

    def _collect_base(self):
        if self.system:
            users, names, hosts = system_identity()
            for u in sorted(users):
                self.add("USER", u)
            for h in sorted(hosts):
                self.add("COMPUTER", h)
            for n in sorted(names):
                self.add("NAME", n)
        hosts, private = stick_identity(self.stick)
        for h in sorted(hosts):
            self.add("COMPUTER", h)
        for p in sorted(private):
            self.add("PRIVATE", p, min_len=4)
        for t in self.extra:
            self.add("PRIVATE", t, min_len=2)

    def _collect_text(self, text):
        for m in SCAN_HEADER_RE.finditer(text):
            self.add("COMPUTER", m.group("val"))
        for m in UNAME_RE.finditer(text):
            self.add("COMPUTER", m.group("val"))
        for m in SYSLOG_RE.finditer(text):
            self.add("COMPUTER", m.group("val"))
        for m in PROMPT_RE.finditer(text):
            self.add("USER", m.group("user"))
            self.add("COMPUTER", m.group("host"))
        for rx in (UNC_RE, DEFAULT_PC_RE):
            for m in rx.finditer(text):
                self.add("COMPUTER", m.group("val"))
        for rx in LOG_USER_RES:
            for m in rx.finditer(text):
                self.add("USER", m.group("val"))
        pcs = [re.escape(o) for c, o in self.terms.values() if c == "COMPUTER"]
        if pcs:                          # QUIMBYPC\zelda: an account on a computer whose name is known
            for m in re.finditer(r"(?<![\w\\])(?:%s)\\([\w.-]{2,32})" % "|".join(pcs), text):
                self.add("USER", m.group(1))
        for m in SSH_KEY_RE.finditer(text):
            self.add("USER", m.group("user"))
            self.add("COMPUTER", m.group("host"))
        for rx in (DEVICE_OWNER_RE, DEVICE_OF_RE):
            for m in rx.finditer(text):
                if m.group("val").lower() not in NOT_OWNERS:
                    self.add("NAME", m.group("val"))
        for m in MAIL_NAME_RE.finditer(text):
            self.add("NAME", m.group(1))
        for m in NAME_LABEL_RE.finditer(text):
            cat = self._name_cat(m.group("key"))
            if cat == "PHONE" and not _is_phone(m.group("val")):
                continue
            self.add(cat, m.group("val").lstrip("\\"))

    @staticmethod
    def _name_cat(key):
        k = re.sub(r"[\s-]", "", key.lower())
        if "host" in k or k in ("computername", "devicename", "bluetoothname", "logonserver"):
            return "COMPUTER"
        if k in ("username", "loggedinuser", "currentuser", "accountname", "appleid", "benutzername", "nombredeusuario", "nomeutente") or "utilisateur" in k:
            return "USER"
        if k.startswith(("phone", "mobile", "cell", "tel")):
            return "PHONE"
        if "organi" in k:
            return "PRIVATE"
        return "NAME"

    # -- Wi-Fi
    def _wifi_spans(self, text):
        spans = []
        for rx in WIFI_LINE_RES:
            for m in rx.finditer(text):
                val = m.group("val").strip().strip("\"'")
                if val.lower() in EMPTY_VALUES or PLACEHOLDER_RE.search(val) or len(val) > 64:
                    continue
                if re.fullmatch(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}", val):
                    continue
                s, e = m.span("val")
                raw = text[s:e]
                lead = len(raw) - len(raw.lstrip("\"' "))
                spans.append((s + lead, s + lead + len(val), val))
        for m in WIFI_COLON_RE.finditer(text):
            val = _wifi_name(m.group("val"))
            if val and val.lower() not in EMPTY_VALUES and not PLACEHOLDER_RE.search(val):
                s = m.start("val") + m.group("val").index(val)
                spans.append((s, s + len(val), val))
        # system_profiler SPAirPortDataType and networksetup -listpreferredwirelessnetworks
        lines = text.split("\n")
        offs, pos = [], 0
        for ln in lines:
            offs.append(pos)
            pos += len(ln) + 1
        i = 0
        while i < len(lines):
            m = WIFI_BLOCK_HEAD_RE.match(lines[i])
            if not m:
                i += 1
                continue
            head_ind = len(m.group(1).expandtabs())
            pref = lines[i].strip().startswith("Preferred networks")
            child = None
            i += 1
            while i < len(lines):
                ln = lines[i]
                if not ln.strip():
                    i += 1
                    continue
                ind = len(ln) - len(ln.lstrip())
                ind_x = len(ln[:ind].expandtabs())
                if ind_x <= head_ind:
                    break
                if child is None:
                    child = ind_x
                if ind_x == child:
                    body = ln.strip()
                    name = body if pref else (body[:-1] if body.endswith(":") and ": " not in body else None)
                    if name and name.lower() not in EMPTY_VALUES:
                        s = offs[i] + ind
                        spans.append((s, s + len(name), name))
                i += 1
        return spans

    def _wifi_inline(self, text, spans):
        for s, e, val in spans:
            if not re.fullmatch(r"[a-z]+", val) or not WIFI_COLON_RE.match(text, text.rfind("\n", 0, s) + 1):
                self.add("WIFI", val)          # one ordinary word after "Wi-Fi:" is hidden there, not in the whole report
        out, last = [], 0
        for s, e, val in sorted(set(spans)):
            if s < last:
                continue
            out.append(text[last:s])
            out.append(self.tag("WIFI", val))
            last = e
        out.append(text[last:])
        return "".join(out)

    # -- secrets
    def _secrets(self, text):
        text = PRIVATE_KEY_RE.sub(lambda m: self.tag("SECRET", ""), text)
        text = URL_CRED_RE.sub(lambda m: m.group(1) + self.tag("SECRET", "") + "@", text)
        text = URL_QUERY_SECRET_RE.sub(lambda m: m.group(1) + self.tag("SECRET", ""), text)
        text = KNOWN_TOKEN_RE.sub(lambda m: self.tag("SECRET", ""), text)
        text = CARD_RE.sub(lambda m: self.tag("SECRET", "") if _luhn(m.group(0)) else m.group(0), text)
        text = IBAN_RE.sub(lambda m: self.tag("SECRET", "") if _iban_ok(m.group(0)) else m.group(0), text)

        def header(m):
            val = m.group("val")
            scheme = re.match(r"(?i)(bearer|basic|token|digest)\s+", val)
            keep = scheme.group(0) if scheme else ""
            return m.group("label") + m.group("sep") + keep + self.tag("SECRET", "")
        text = HEADER_SECRET_RE.sub(header, text)

        def line_pw(m):
            v = m.group("val").strip("\"'")
            if v.lower() in EMPTY_VALUES or PLACEHOLDER_RE.fullmatch(v):
                return m.group(0)
            return m.group("label") + self.tag("SECRET", "")
        text = LINE_PASSWORD_RE.sub(line_pw, text)
        text = PASS_OPTION_RE.sub(lambda m: m.group(1) + self.tag("SECRET", ""), text)
        text = COMMAND_LOGIN_RE.sub(lambda m: (m.group(1) or m.group(3)) + self.tag("SECRET", ""), text)
        text = PIN_RE.sub(lambda m: m.group(1) + self.tag("SECRET", ""), text)
        text = BEARER_RE.sub(lambda m: m.group(1) + m.group(2) + self.tag("SECRET", ""), text)

        def label(m):
            val = m.group("val")
            bare = val.strip("\"'")
            low = m.group("label").lower()
            if not bare or bare.lower() in EMPTY_VALUES or PLACEHOLDER_RE.fullmatch(bare) or bare.startswith("$"):
                return m.group(0)
            if m.group("sep").strip().lower() == "is" and not re.search(r"\d", bare):
                return m.group(0)                      # "the password is typed into ..."
            passwordish = any(w in low for w in ("pass", "pwd", "psk", "key content", "kennwort", "contrase"))
            if not passwordish and len(bare) < 8 and not (len(bare) >= 6 and re.search(r"\d", bare)):
                return m.group(0)
            q = val[0] if val[:1] in "\"'" and val[-1:] == val[:1] and len(val) > 1 else ""
            return m.group("label") + m.group("sep") + q + self.tag("SECRET", "") + q
        return SECRET_LABEL_RE.sub(label, text)

    # -- e-mail
    def _emails(self, text):
        def rep(m):
            local, tld = m.group(1), m.group(3).lower()
            if tld in FILE_TLDS or local.lower() in ("git", "noreply", "no-reply"):
                return m.group(0)
            # "jane.doe@..." when Jane is already known: Doe is her surname
            parts = [x for x in re.split(r"[._-]+", local) if x]
            if len(parts) > 1 and any(x.lower() in self.terms for x in parts):
                for x in parts:
                    if x.isalpha():
                        self.add("NAME", x)
            return self.tag("EMAIL", m.group(0))
        return EMAIL_RE.sub(rep, text)

    # -- paths
    HARD_STOP = set('\n\r\t"\'<>|`*?:,;')

    def _read_components(self, text, pos, sep, user_first=False):
        comps, n = [], len(text)
        while pos < n and len(comps) < 64:
            j = pos
            while j < n and not text.startswith(sep, j):
                c = text[j]
                if c in "'\u2019" and 0 < j < n - 1 and text[j - 1].isalpha() and text[j + 1].isalpha():
                    j += 1          # an apostrophe inside a word: "Mike's USB", "O'Brien"
                    continue
                if c in self.HARD_STOP or (sep != "/" and c == "/"):
                    break
                j += 1
            raw = text[pos:j]
            at_sep = j < n and text.startswith(sep, j)
            if at_sep and raw == "":
                pos = j + len(sep)
                continue
            if at_sep and raw == raw.strip() and "  " not in raw and len(raw) <= 120 and self._dir_ok(raw):
                comps.append((raw, True))
                pos = j + len(sep)
                continue
            if user_first and not comps:
                name = re.match(r"[^ ]*", raw).group(0).rstrip(".!?)]}")
            else:
                name = self._last_name(raw)
            if name:
                comps.append((name, False))
                pos += len(name)
            break
        return comps, pos

    @staticmethod
    def _dir_ok(raw):
        """A folder name with spaces, not "file.iso then ./next/command"."""
        if " " not in raw:
            return True
        words = raw.split(" ")
        if re.search(r"\.[A-Za-z0-9]{1,5}$", words[0]) and words[0].rsplit(".", 1)[1].lower() not in ("app", "d"):
            return False
        last = words[-1]
        return bool(last) and last not in (".", "..") and last[0] not in "-$~.&|>"

    @staticmethod
    def _last_name(raw):
        if not raw or raw[0] == " ":
            return ""
        raw = raw.split("  ")[0]          # two spaces: the next column of a listing
        words = raw.split(" ")
        best, acc, found = words[0], "", False
        for k, w in enumerate(words[:8]):
            acc = w if k == 0 else acc + " " + w
            if k and not w:
                break
            if re.search(r"\.[A-Za-z0-9]{1,8}$", acc.rstrip(".,;!?)]}")):
                best, found = acc, True
        # no extension: a folder or file name with spaces runs to the end of the column,
        # unless the first word is a standard folder (then the rest is ordinary text)
        if not found and len(words) > 1 and words[0].lower() not in KEEP_DIRS and len(words) <= 8:
            best = raw.rstrip()
        while best and best[-1] in ".!?)]}":
            if best[-1] == ")" and best.count("(") >= best.count(")"):
                break
            if best[-1] == "]" and best.count("[") >= best.count("]"):
                break
            best = best[:-1]
        return best

    @staticmethod
    def _keep_dir(name):
        low = name.lower()
        if low in KEEP_DIRS:
            return True
        if re.fullmatch(r"[a-z]{2,4}(?:\.[A-Za-z0-9_-]+){2,}", name) and name.split(".")[0] in TLD_LIKE:
            return True
        if re.search(r"\.(?:app|framework|bundle|plugin|kext|appex|xpc|photoslibrary|musiclibrary)$", low):
            return False if " " in name and re.search(r"\b[A-Z][a-z]+'?s\b", name) else True
        return False

    @staticmethod
    def _file_name(name):
        """Keep technical file names, hide personal-looking ones (keep their extension)."""
        if re.search(r"\d{7,}", name) or "@" in name:
            personal = True
        else:
            personal = None
        base, dot, ext = name.rpartition(".")
        if not dot or not base:
            if personal is None and (name.startswith(".") or name.lower() in KEEP_DIRS
                                     or re.fullmatch(r"[a-z0-9_.-]+", name) and len(name) <= 24
                                     and not re.search(r"\d{4}", name)):
                return name
            return "[file]"
        if personal is None:
            if ext.lower() in TECH_EXT:
                return name
            if re.fullmatch(r"[a-z]{2,4}(?:\.[A-Za-z0-9_-]+){2,}", name) and name.split(".")[0] in TLD_LIKE:
                return name
        return "[file]." + ext if re.fullmatch(r"[A-Za-z0-9]{1,8}", ext) else "[file]"

    def _rebuild(self, comps, sep, has_user):
        out, dropped = [], False
        items = list(comps)
        if has_user:
            user, is_dir = items.pop(0)
            if user.lower() in GENERIC_USERS or user.isdigit() or PLACEHOLDER_RE.fullmatch(user):
                out.append(user)
            else:
                self.add("USER", user, min_len=1)
                out.append(self.tag("USER", user))
            if is_dir:
                out.append(sep)
        changed = False
        for name, is_dir in items:
            if is_dir and name in PRIVATE_DIRS:
                out.append(name + sep + self.tag("PRIVATE", "folder"))
                changed = True
                break
            if is_dir:
                if self._keep_dir(name) or PLACEHOLDER_RE.fullmatch(name):
                    out.append(name + sep)
                    dropped = False
                else:
                    changed = True
                    if not dropped:
                        out.append("..." + sep)
                    dropped = True
            else:
                new = name if PLACEHOLDER_RE.fullmatch(name) else self._file_name(name)
                changed = changed or new != name
                out.append(new)
        if changed:
            self.count("PATH")
        return "".join(out)

    def _paths(self, text):
        out, last = [], 0
        for m in HOME_START_RE.finditer(text):
            if m.start() < last:
                continue
            has_user = m.group("prefix") is not None
            sep = m.group("sep") if has_user else m.group("tsep")
            comps, end = self._read_components(text, m.end(), sep, user_first=has_user)
            if has_user and not comps:
                continue
            out.append(text[last:m.start()])
            out.append(m.group(0))
            out.append(self._rebuild(comps, sep, has_user))
            last = end
        out.append(text[last:])
        text = "".join(out)
        text = VOLUME_RE.sub(lambda m: m.group(0) if m.group("val").lower() in KEEP_VOLUMES or PLACEHOLDER_RE.fullmatch(m.group("val"))
                             else self.tag("PRIVATE", m.group("val")), text)      # the name someone gave a disk

        text = DOC_FILE_RE.sub(lambda m: self.count("PATH") or "[file]", text)

        out, last = [], 0
        for m in PRIVATE_DIR_RE.finditer(text):
            if m.start() < last:
                continue
            comps, end = self._read_components(text, m.end(), m.group("sep"))
            if not comps or (len(comps) == 1 and PLACEHOLDER_RE.fullmatch(comps[0][0])):
                continue
            out.append(text[last:m.start()])
            out.append(m.group("dir") + m.group("sep") + self.tag("PRIVATE", "folder"))
            last = end
        out.append(text[last:])
        return "".join(out)

    # -- labelled values
    def _labels(self, text):
        def serial(m):
            val = m.group("val")
            if val.lower() in EMPTY_VALUES or len(val) < 4 or PLACEHOLDER_RE.fullmatch(val):
                return m.group(0)
            if set(val) <= set("0-"):
                return m.group(0)
            self.add("SERIAL", val, min_len=6)
            return m.group("label") + (m.groupdict().get("sep") or "") + self.tag("SERIAL", val)
        text = WWN_RE.sub(lambda m: m.group("label") + self.tag("SERIAL", m.group("val")), text)
        text = DISK_ID_RE.sub(lambda m: m.group("label") + self.tag("SERIAL", m.group("val")) + m.group("end")
                              if len(re.findall(r"\d", m.group("val"))) >= 2 else m.group(0), text)
        text = USB_ID_RE.sub(serial, text)
        text = SID_RE.sub(lambda m: self.tag("ID", m.group(0)), text)
        text = SERIAL_LABEL_RE.sub(serial, text)
        text = SERIAL_SPACE_RE.sub(serial, text)
        text = VIN_LABEL_RE.sub(serial, text)
        text = VIN_RE.sub(lambda m: self.tag("SERIAL", m.group(0)) if 3 <= sum(map(str.isalpha, m.group(0))) <= 12 else m.group(0), text)
        text = WMIC_SERIAL_RE.sub(serial, text)
        text = DMI_UUID_RE.sub(serial, text)

        def name(m):
            val = m.group("val")
            bare = val.lstrip("\\").strip("\"'")
            if not bare or bare.lower() in EMPTY_VALUES or PLACEHOLDER_RE.fullmatch(bare):
                return m.group(0)
            cat = self._name_cat(m.group("key"))
            if cat == "PHONE" and not _is_phone(bare):
                return m.group(0)
            if cat == "COMPUTER" and bare.lower() in GENERIC_HOSTS:
                return m.group(0)
            if cat == "USER" and bare.lower() in GENERIC_USERS:
                return m.group(0)
            return m.group("label") + val[:len(val) - len(val.lstrip("\\"))] + self.tag(cat, bare)
        return NAME_LABEL_RE.sub(name, text)

    # -- network addresses
    def _network(self, text):
        def v6(m):
            addr = m.group(1)
            if addr.count(":") < 2:
                return m.group(0)
            try:
                ip = ipaddress.IPv6Address(addr)
            except ValueError:
                return m.group(0)
            if ip.is_loopback or ip.is_unspecified or ip.is_multicast:
                return m.group(0)
            return self.tag("IPv6", str(ip))
        text = IPV6_RE.sub(v6, text)

        def mac(m):
            return mac_value(m.group(0))

        def mac_value(v):
            hexes = re.sub(r"[^0-9A-Fa-f]", "", v).lower()
            if set(hexes) <= {"0"} or set(hexes) <= {"f"}:
                return v
            return self.tag("MAC", hexes)
        text = MAC_RE.sub(mac, text)
        text = LABELLED_MAC_RE.sub(lambda m: m.group("label") + mac_value(m.group("val")), text)
        text = re.sub(r"\b(wlx|enx)([0-9a-f]{12})\b", lambda m: m.group(1) + mac_value(m.group(2)), text)   # Linux names a USB adapter after its address
        text = DUID_RE.sub(lambda m: m.group("label") + self.tag("ID", m.group("val")), text)
        text = PHONE_RE.sub(lambda m: self.tag("PHONE", m.group(0)) if _free_phone(m.group(0)) else m.group(0), text)
        text = HOME_PHONE_RE.sub(lambda m: self.tag("PHONE", m.group(0)) if 9 <= _digits(m.group(0)) <= 11 and m.group(0) != "0123456789" else m.group(0), text)

        def v4(m):
            a = m.group(1)
            if a in KEEP_IPV4 or a.startswith(("127.", "255.")) or a.startswith("0."):
                return a
            before = text_ref[max(0, m.start() - 12):m.start()].lower()
            if re.search(r"(?:version|ver\.?|build|release|v)\s*$", before):
                return a
            ip = ipaddress.IPv4Address(a)
            if ip.is_multicast:
                return a
            if ip.is_private or ip.is_link_local or ip in ipaddress.ip_network("100.64.0.0/10"):
                return self.tag("local-IP", a)
            return self.tag("IP", a)
        text_ref = text
        return IPV4_RE.sub(v4, text)

    # -- long IDs and random-looking secrets
    def _ids(self, text):
        def hexid(m):
            line_start = text_ref.rfind("\n", 0, m.start()) + 1
            before = text_ref[max(line_start, m.start() - 60):m.start()].lower()
            after = text_ref[m.end():m.end() + 3]
            if any(w in before for w in HASH_WORDS):
                return m.group(0)
            if m.start() == line_start and re.match(r" {1,2}\*?\S", after) and len(m.group(0)) in (32, 40, 64, 128):
                return m.group(0)
            return self.tag("ID", m.group(0))
        text_ref = text
        text = LONG_HEX_RE.sub(hexid, text)

        def rnd(m):
            tok = m.group(0)
            if tok.startswith("/") or "//" in tok or PLACEHOLDER_RE.search(tok):
                return tok
            if not (re.search(r"[a-z]", tok) and re.search(r"[A-Z]", tok) and re.search(r"\d", tok)):
                return tok
            core = tok.rstrip("=")
            if _entropy(core) < 4.2:
                return tok
            switches = sum(1 for a, b in zip(core, core[1:]) if _cls(a) != _cls(b))
            if switches / float(len(core)) < 0.3:
                return tok
            return self.tag("SECRET", "")
        return ENTROPY_RE.sub(rnd, text)

    # -- the personal words, everywhere
    def _term_regex(self, words, flags):
        alts = "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
        return re.compile(r"(?P<ph>%s)|(?<![A-Za-z0-9])(?P<t>%s)(?![A-Za-z0-9])" % (PLACEHOLDER, alts), flags)

    def _terms(self, text):
        if self.terms:
            rx = self._term_regex([o for _, o in self.terms.values()], re.I)

            def rep(m):
                if m.group("ph"):
                    return m.group(0)
                cat, _ = self.terms.get(m.group("t").lower(), ("PRIVATE", ""))
                return self.tag(cat, m.group("t"))
            text = rx.sub(rep, text)
        wifi = [w for w in self.wifi if len(w) >= 3]
        if wifi:
            rx = self._term_regex(wifi, 0)
            text = rx.sub(lambda m: m.group(0) if m.group("ph") else self.tag("WIFI", m.group("t")), text)
        # safety net: long personal words glued to other text ("janedoe2" -> still hidden)
        long_terms = [o for _, o in self.terms.values() if len(o) >= 5]
        if long_terms:
            alts = "|".join(re.escape(w) for w in sorted(long_terms, key=len, reverse=True))
            rx = re.compile(r"(?P<ph>%s)|(?P<t>%s)" % (PLACEHOLDER, alts), re.I)

            def rep2(m):
                if m.group("ph"):
                    return m.group(0)
                cat, _ = self.terms.get(m.group("t").lower(), ("PRIVATE", ""))
                return self.tag(cat, m.group("t"))
            text = rx.sub(rep2, text)
        return FIRST_NAME_RE.sub("", text)

    # -- everything
    def redact(self, text):
        if not text:
            return text or ""
        crlf = "\r\n" in text
        if crlf:
            text = text.replace("\r\n", "\n")
        self._collect_base()
        self._collect_text(text)
        text = self._wifi_inline(text, self._wifi_spans(text))
        text = self._secrets(text)
        text = self._emails(text)
        text = self._paths(text)
        text = self._labels(text)
        text = self._network(text)
        text = self._ids(text)
        text = self._terms(text)
        return text.replace("\n", "\r\n") if crlf else text

    def summary(self):
        parts = []
        for cat, one, many in PLURAL:
            n = self.counts.get(cat, 0)
            if cat == "IP":
                n += self.counts.get("local-IP", 0) + self.counts.get("IPv6", 0)
            if n:
                parts.append("%d %s" % (n, one if n == 1 else many))
        if not parts:
            return "No personal details found."
        return "Removed " + (", ".join(parts[:-1]) + " and " + parts[-1] if len(parts) > 1 else parts[0]) + "."


def _digits(s):
    return sum(c.isdigit() for c in s)


def _free_phone(tok):
    """+44 7700 900123 or +447700900123, but not a time zone (+1000 2026) or a byte count."""
    n = _digits(tok)
    if not 8 <= n <= 15 or re.match(r"\+\d{4}(?!\d)", tok):
        return False
    return bool(re.search(r"[ .()-]", tok)) or n >= 10


def _is_phone(s):
    s = s.strip()
    return bool(PHONE_VALUE_RE.match(s)) and 7 <= _digits(s) <= 15


def _luhn(s):
    d = [int(c) for c in s if c.isdigit()]
    if not 13 <= len(d) <= 19 or len(set(d)) < 3:
        return False
    total = 0
    for i, n in enumerate(reversed(d)):
        if i % 2:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _iban_ok(s):
    s = s.replace(" ", "")
    if not 15 <= len(s) <= 34:
        return False
    s = s[4:] + s[:4]
    try:
        return int("".join(str(int(c, 36)) for c in s)) % 97 == 1
    except ValueError:
        return False


def _cls(ch):
    return 0 if ch.islower() else 1 if ch.isupper() else 2 if ch.isdigit() else 3


def redact(text, extra_terms=None, system=True, stick="auto"):
    """Return `text` with personal details replaced by placeholders.

    extra_terms: more words to hide (names, company, street) -> [PRIVATE]
    system:      also hide this computer's user names, real names and computer names
    stick:       the stick folder ("auto" = the one this file is on, None = skip)
    """
    return Redactor(extra_terms, system, stick).redact(text)

# ----------------------------------------------------------------------------- command line


def _read(path):
    if path == "-":
        data = sys.stdin.buffer.read()
    else:
        with open(path, "rb") as fh:
            data = fh.read()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    if data[:3] == b"\xef\xbb\xbf":
        return data[3:].decode("utf-8", "replace")
    head = data[:400]
    if head and head[1::2].count(0) > len(head) // 4:
        return data.decode("utf-16-le", "replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


class _Quiet(Exception):
    pass


def main(argv=None):
    import argparse

    class Parser(argparse.ArgumentParser):
        def error(self, message):
            raise _Quiet("Usage: python3 redact.py <report> [-o out] [--term WORD] [--summary]")

    ap = Parser(add_help=True, description="Remove personal details from a scan report.")
    ap.add_argument("report")
    ap.add_argument("-o", "--output")
    ap.add_argument("--term", action="append", default=[], help="another word to hide (repeatable)")
    ap.add_argument("--terms-file", help="file with one word to hide per line")
    ap.add_argument("--summary", action="store_true", help="say what was removed (on stderr)")
    ap.add_argument("--force", action="store_true", help="replace the -o file if it exists")
    ap.add_argument("--stick", help="the stick folder (default: the one this file is on)")
    ap.add_argument("--no-stick", action="store_true")
    ap.add_argument("--no-system", action="store_true", help="don't look up this computer's names")
    a = ap.parse_args(argv)

    name = os.path.basename(a.report)
    if a.report != "-" and not os.path.isfile(a.report):
        raise _Quiet("Could not find the report '%s'. Check the name and try again." % name)
    terms = list(a.term)
    if a.terms_file:
        try:
            with open(a.terms_file, encoding="utf-8", errors="replace") as fh:
                terms += [ln.strip() for ln in fh if ln.strip() and not ln.startswith("#")]
        except OSError:
            raise _Quiet("Could not read the word list '%s'. Check the name and try again."
                         % os.path.basename(a.terms_file))
    if a.output:
        if a.report != "-" and os.path.exists(a.output) and os.path.samefile(a.report, a.output):
            raise _Quiet("The cleaned copy can't replace the original report. Choose another name with -o.")
        if os.path.exists(a.output) and not a.force:
            raise _Quiet("'%s' already exists. Choose another name, or add --force to replace it."
                         % os.path.basename(a.output))
    try:
        text = _read(a.report)
    except OSError:
        raise _Quiet("Could not open the report '%s'. Check it isn't open elsewhere and try again." % name)

    stick = None if a.no_stick else (a.stick or "auto")
    r = Redactor(terms, system=not a.no_system, stick=stick)
    clean = r.redact(text)

    if a.output:
        if os.path.isdir(a.output):
            raise _Quiet("'%s' is a folder. Give a file name with -o." % os.path.basename(a.output.rstrip("/\\")))
        tmp = None
        try:
            import tempfile
            d = os.path.dirname(os.path.abspath(a.output))
            os.makedirs(d, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".redact-", suffix=".part", dir=d)   # never an existing file
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
                fh.write(clean)
            os.replace(tmp, a.output)
            tmp = None
        except OSError:
            raise _Quiet("Could not save the cleaned copy. Check there is free space and the stick isn't locked.")
        finally:
            if tmp:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
    else:
        out = sys.stdout
        if hasattr(out, "reconfigure"):
            try:
                out.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
        out.write(clean)
        out.flush()
    if a.summary:
        sys.stderr.write(r.summary() + "\n")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except _Quiet as e:
        sys.stderr.write(str(e) + "\n")
        sys.exit(1)
    except KeyboardInterrupt:
        sys.stderr.write("Stopped. Nothing was saved.\n")
        sys.exit(1)
    except SystemExit:
        raise
    except BaseException:
        sys.stderr.write("Could not clean the report. Nothing was sent or saved; "
                         "try again, or share the report by hand after checking it.\n")
        sys.exit(1)
