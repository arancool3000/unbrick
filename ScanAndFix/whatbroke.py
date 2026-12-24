#!/usr/bin/env python3
"""Find what broke it.  Works on anything Unbrick can read: a computer's disk, a Raspberry Pi SD card,
a Kindle's USB storage, or any folder.

  python3 whatbroke.py baseline <root>        while it WORKS: save a fingerprint of every file on the stick
  python3 whatbroke.py suspects <root>        after it broke: list what was added, changed or removed,
                                              things that run at start-up first, then settings, then the rest
  python3 whatbroke.py bisect <root> start    find the one file that broke it by halving: each step moves half
  python3 whatbroke.py bisect <root> good     of the remaining suspects into a quarantine folder and tells you
  python3 whatbroke.py bisect <root> bad      what to try; answer good (problem gone) or bad (still there)
                                              (after it names a file, 'bad' again if the problem is STILL there:
                                              two files can each cause it, and it then finds the other one)
  python3 whatbroke.py bisect <root> status   where the search is, and what to do next
  python3 whatbroke.py bisect <root> undo     stop the search and put every moved file back
  python3 whatbroke.py undo <root>            put back every file this tool ever moved on that device

Nothing is ever deleted. Suspects are MOVED (renamed, on the same drive, so nothing is copied or erased) into
a ".unbrick-quarantine" folder on the device, keeping their folder layout, and every move is written to a
restore log (on the device and on the stick) before it happens. The search survives being stopped at any
point: run any bisect command again and it finishes the step it was on.

Options: --json (machine-readable suspects/status), --days N (no fingerprint: how far back to look, default 30),
--no-baseline (rank by date even if a fingerprint exists), --all (list every suspect), --stick DIR, --device ID.
Python 3 standard library only.
"""
import os, sys, re, json, stat, time, math, uuid, shlex, errno, shutil, subprocess, hashlib, argparse, datetime, platform, unicodedata

BIG = 50 * 1024 * 1024            # files this big or bigger are compared by size and date, not contents
QDIR = ".unbrick-quarantine"      # quarantine folder created on the device itself
MARKER = ".unbrick-id"            # tiny file holding a random id, so the device is recognised on any computer
DAY = 86400
FORMAT = 1


class Plain(Exception):
    """An error already worded for a person."""


def say(*a):
    print(*a, flush=True)


def progress(msg):
    try: print(msg, file=sys.stderr, flush=True)
    except Exception: pass


# ---------------------------------------------------------------- path patterns
# '*' matches within one folder, '**' matches any depth. Patterns marked ANY may sit anywhere in the full path
# (so they work whether the root is "/", a mounted SD card, /etc or a home folder); DEVICE patterns are anchored
# at the root (Kindle storage, Pi boot partition).

def _glob(p):
    out, i = "", 0
    while i < len(p):
        if p.startswith("**/", i): out += "(?:.*/)?"; i += 3
        elif p.startswith("**", i): out += ".*"; i += 2
        elif p[i] == "*": out += "[^/]*"; i += 1
        elif p[i] == "?": out += "[^/]"; i += 1
        else: out += re.escape(p[i]); i += 1
    return out


class Rules:
    def __init__(self, groups, anywhere, nocase=False):
        flags = re.I if nocase else 0
        pre = "(?:.*/)?" if anywhere else ""
        self.groups = [(label, re.compile(pre + "(?:" + "|".join(_glob(p) for p in pats) + ")", flags))
                       for label, pats in groups]
        self.any = re.compile(pre + "(?:" + "|".join(_glob(p) for _, pats in groups for p in pats) + ")", flags)

    def label(self, path):
        if not self.any.fullmatch(path): return None
        for label, rx in self.groups:
            if rx.fullmatch(path): return label
        return None


HOMES = ["home/*/", "root/", "Users/*/", "var/root/", ""]   # "" = the root itself is a home folder
SHELL_RC = [".bashrc", ".bash_profile", ".bash_login", ".bash_logout", ".profile", ".zshrc", ".zprofile",
            ".zshenv", ".zlogin", ".xprofile", ".xinitrc", ".xsessionrc", ".config/fish/config.fish"]

STARTUP_ANY = Rules([
    ("starts with the system (systemd)", ["etc/systemd/system/**", "etc/systemd/user/**", "lib/systemd/system/**",
        "usr/lib/systemd/system/**", "usr/lib/systemd/user/**", "etc/systemd/*.conf", "home/*/.config/systemd/user/**",
        "root/.config/systemd/user/**", "usr/local/lib/systemd/**"]),
    ("start-up script (init/rc)", ["etc/init.d/*", "etc/rc*.d/*", "etc/rc.local", "etc/init/*.conf",
        "private/etc/rc.common", "etc/rc.common"]),
    ("scheduled task (cron)", ["etc/crontab", "etc/cron.d/*", "etc/cron.hourly/*", "etc/cron.daily/*",
        "etc/cron.weekly/*", "etc/cron.monthly/*", "etc/anacrontab", "var/spool/cron/**", "private/var/at/tabs/*",
        "usr/lib/cron/tabs/*", "etc/periodic/**", "private/etc/periodic/**"]),
    ("runs at every login (shell start-up file)", ["etc/profile", "etc/profile.d/*", "etc/bash.bashrc", "etc/bashrc",
        "etc/zsh/*", "etc/zshrc", "etc/zprofile", "etc/zshenv", "etc/environment", "private/etc/profile",
        "private/etc/zshrc", "private/etc/zprofile", "private/etc/bashrc"] + [h + r for h in HOMES for r in SHELL_RC]),
    ("starts with the desktop (autostart)", ["etc/xdg/autostart/*", "home/*/.config/autostart/*",
        "etc/xdg/lxsession/**", "home/*/.config/lxsession/**", "home/*/.config/labwc/**", "etc/xdg/labwc/**",
        "home/*/.config/wayfire.ini", "etc/wayfire/**", "home/*/.config/openbox/autostart*"]),
    ("loaded into every program or at boot", ["etc/ld.so.preload", "etc/modules", "etc/modules-load.d/*",
        "etc/modprobe.d/*", "etc/udev/rules.d/*", "etc/network/if-*.d/*", "etc/NetworkManager/dispatcher.d/**",
        "etc/rc.conf", "etc/default/grub", "etc/default/grub.d/*"]),
    ("Raspberry Pi boot setting", ["boot/config.txt", "boot/cmdline.txt", "boot/firmware/config.txt",
        "boot/firmware/cmdline.txt", "boot/firstrun.sh", "boot/firmware/firstrun.sh", "boot/firmware/user-data",
        "boot/firmware/network-config", "boot/firmware/custom.toml", "boot/userconf.txt", "boot/firmware/userconf.txt"]),
    ("Mac start-up item (LaunchAgent/LaunchDaemon)", ["Library/LaunchAgents/*", "Library/LaunchDaemons/*",
        "Users/*/Library/LaunchAgents/*", "Library/StartupItems/**", "Library/Extensions/**",
        "Library/SystemExtensions/**", "Library/Security/SecurityAgentPlugins/**", "Library/ScriptingAdditions/**",
        "Library/Preferences/com.apple.loginwindow.plist", "Users/*/Library/Preferences/com.apple.loginwindow.plist",
        "Users/*/Library/Application Support/com.apple.backgroundtaskmanagementagent/**",
        "private/var/db/com.apple.backgroundtaskmanagement/**", "private/etc/launchd.conf"]),
], anywhere=True)

# Kindle USB storage (/mnt/us inside the Kindle). Researched layout: books in documents/; KUAL menu extensions in
# extensions/<name>/ (config.xml, menu.json, bin/); packages queued in mrpackages/ are installed by the MR
# installer; long-standing homebrew hooks keep their files in usbnet/, linkss/ (screensavers), linkfonts/
# (fonts), launchpad/ and libkh/ and are started at boot; a firmware update_*.bin at the top is installed when
# the Kindle restarts or is told to update; ENABLE_DIAGS makes it start in diagnostics mode.
KINDLE_STARTUP = Rules([
    ("Kindle firmware update file (installed on restart)", ["update*.bin"]),
    ("Kindle start-up switch file", ["ENABLE_DIAGS", "DIAGS_*"]),
    ("Kindle extension (KUAL menu)", ["extensions/**"]),
    ("Kindle package waiting to be installed", ["mrpackages/**"]),
    ("Kindle start-up hook (homebrew)", ["usbnet/**", "linkss/**", "linkfonts/**", "launchpad/**", "libkh/**",
        "system/fonts/**"]),
], anywhere=False, nocase=True)

# A Pi's boot partition read on its own (FAT, "bootfs"): these are read or run when the Pi starts.
PIBOOT_STARTUP = Rules([("Raspberry Pi boot setting", ["config.txt", "cmdline.txt", "firstrun.sh", "user-data",
    "meta-data", "network-config", "userconf.txt", "userconf", "ssh", "ssh.txt", "wpa_supplicant.conf",
    "custom.toml", "usercfg.txt", "syscfg.txt", "extraconfig.txt"])], anywhere=False, nocase=True)

CONFIG_ANY = Rules([("settings file", ["etc/**", "private/etc/**", "usr/local/etc/**", "opt/*/etc/**",
    "Library/Preferences/**", "Users/*/Library/Preferences/**", "home/*/.config/**", "root/.config/**",
    "home/*/.*", "root/.*", "Users/*/.*", ".config/**", "koreader/settings*", "koreader/**/*.lua",
    "**/*.conf", "**/*.cfg", "**/*.ini", "**/*.json", "**/*.xml", "**/*.yaml", "**/*.yml", "**/*.toml",
    "**/*.plist", "**/*.rules", "**/*.properties", "**/*.prefs"])], anywhere=True)

# Left alone, never moved: files the system cannot start without, program files that belong to installed
# packages (use the system-file check for those), the Kindle's own index/sidecar files, and an existing
# jailbreak's support files, which are recognised as part of the system (never treated as suspects).
SYSTEM_ANY = Rules([
    ("needed to start; never moved", ["etc/passwd", "etc/passwd-", "etc/group", "etc/group-", "etc/shadow",
        "etc/shadow-", "etc/gshadow", "etc/gshadow-", "etc/subuid", "etc/subgid", "etc/fstab", "etc/crypttab",
        "etc/hostname", "etc/hosts", "etc/machine-id", "etc/ld.so.cache", "etc/ld.so.conf", "etc/ld.so.conf.d/*",
        "etc/resolv.conf", "etc/sudoers", "etc/sudoers.d/*", "etc/os-release", "etc/localtime", "etc/timezone",
        "etc/nsswitch.conf", "etc/pam.d/**", "etc/security/**", "etc/ssl/**", "etc/ssh/ssh_host_*", "etc/adjtime",
        "etc/mtab", "etc/alternatives/**", "etc/.pwd.lock", "etc/selinux/**", "etc/apparmor.d/**",
        "private/etc/master.passwd", "private/etc/passwd", "private/etc/group", "private/etc/hosts",
        "private/etc/sudoers", "private/etc/pam.d/**", "private/etc/ssh/ssh_host_*", "private/etc/fstab",
        "private/etc/resolv.conf", "private/etc/localtime"]),
    ("installed program file (check it with the system-file check)", ["usr/bin/**", "usr/sbin/**", "usr/lib/**",
        "usr/lib32/**", "usr/lib64/**", "usr/libexec/**", "usr/share/**", "usr/include/**", "bin/**", "sbin/**",
        "lib/**", "lib32/**", "lib64/**", "libx32/**", "System/**", "Library/Apple/**", "var/lib/dpkg/**",
        "var/lib/apt/**", "var/lib/rpm/**", "var/lib/systemd/**", "private/var/db/**", "var/db/**",
        "boot/vmlinu*", "boot/initrd*", "boot/System.map*", "boot/config-*", "boot/grub/**", "boot/efi/**",
        "boot/firmware/*.elf", "boot/firmware/*.dat", "boot/firmware/*.dtb", "boot/firmware/overlays/**",
        "boot/firmware/kernel*.img", "boot/firmware/initramfs*", "boot/firmware/bootcode.bin",
        "boot/*.elf", "boot/*.dat", "boot/*.dtb", "boot/overlays/**", "boot/kernel*.img", "boot/bootcode.bin"]),
], anywhere=True)

KINDLE_SYSTEM = Rules([
    ("existing jailbreak tools (part of the system)", ["extensions/MRInstaller/**", "documents/KUAL*.azw2",
        "documents/KindleLauncher*", "Update_KUALBooklet*.bin", "Update_hotfix*.bin", "Update_jb*.bin",
        "extensions/kual-helper/**", "extensions/jailbreak*/**"]),
    ("the Kindle's own files (it rebuilds them)", ["system/**", ".active_content_sandbox/**",
        "documents/**/*.sdr/**", "documents/*.sdr/**", ".vol/**"]),
], anywhere=False, nocase=True)

PIBOOT_SYSTEM = Rules([("Pi start-up firmware (check it with the system-file check)", ["*.elf", "*.dat", "*.dtb",
    "overlays/**", "kernel*.img", "initramfs*", "bootcode.bin", "LICENCE*", "COPYING*", "issue.txt"])],
    anywhere=False, nocase=True)

SKIP_EVERYWHERE = {QDIR, ".Trashes", ".Spotlight-V100", ".fseventsd", ".TemporaryItems", ".DocumentRevisions-V100",
                   "$RECYCLE.BIN", "System Volume Information", "__pycache__", ".DS_Store", "Thumbs.db"}
SKIP_OS = re.compile(r"(?:proc|sys|dev|run|tmp|mnt|media|lost\+found|Volumes|cores|snap|swapfile|swap\.img"
                     r"|private/tmp|private/var/vm|private/var/folders|private/var/log|var/tmp|var/log|var/cache"
                     r"|var/swap|System/Volumes|home/[^/]+/\.cache|root/\.cache|Users/[^/]+/Library/(?:Caches|Logs)"
                     r"|Library/(?:Caches|Logs)|var/lib/apt/lists)")
OS_KINDS = {"linux", "pi", "mac"}

KINDS = {"kindle": "Kindle (its USB storage)", "pi-boot": "Raspberry Pi SD card (boot part)",
         "pi": "Raspberry Pi system", "linux": "Linux system", "mac": "Mac system",
         "home": "home folder", "folder": "folder"}


# ---------------------------------------------------------------- device
def detect_kind(root):
    try: names = set(os.listdir(root))
    except OSError as e: raise Plain(f"Can't open {root}: {why(e)}")
    low = {n.lower() for n in names}
    j = lambda *p: os.path.exists(os.path.join(root, *p))
    if ("documents" in names or "DOCUMENTS" in names) and (low & {"system", ".active_content_sandbox", "audible",
                                                                    "mrpackages", "extensions", "koreader"}):
        return "kindle"
    if j("System", "Library", "CoreServices", "SystemVersion.plist"): return "mac"
    if j("etc", "os-release") or j("usr", "lib", "os-release"):
        return "pi" if (j("boot", "config.txt") or j("boot", "firmware", "config.txt")) else "linux"
    if {"config.txt", "cmdline.txt"} <= low: return "pi-boot"
    if j("Library", "Preferences") or ".bashrc" in names or ".profile" in names or ".zshrc" in names: return "home"
    return "folder"


def stick_dir(args):
    s = getattr(args, "stick", None) or os.environ.get("UNBRICK_STICK")
    return os.path.abspath(s or os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))


def device_id(root, kind, args, create):
    if getattr(args, "device", None):
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", args.device):
            raise Plain("--device may only use letters, numbers, dots, dashes and underscores.")
        return args.device
    m = os.path.join(root, MARKER)
    try:
        with open(m) as f:
            v = f.read().strip()
        if re.fullmatch(r"[a-z-]+-[0-9a-f]{12}", v): return v
    except OSError: pass
    if create:
        v = f"{kind}-{uuid.uuid4().hex[:12]}"   # random: says nothing about the device or its owner
        try:
            with open(m, "w") as f: f.write(v + "\n")
            return v
        except OSError: pass
    # read-only device (or the running system's "/"): a one-way hash, so no name appears on the stick
    seed = kind + "|" + os.path.realpath(root) + "|" + (platform.node() if os.path.realpath(root) == "/" else
                                                         os.path.basename(os.path.realpath(root)))
    return f"{kind}-{hashlib.sha256(seed.encode()).hexdigest()[:12]}"


def prepared(args, dev):
    """This device's folder on the stick (made when something is first written there)."""
    return os.path.join(stick_dir(args), "Prepared", dev)


# ---------------------------------------------------------------- helpers
def why(e):
    n = getattr(e, "errno", None)
    return {errno.ENOENT: "it isn't there", errno.EACCES: "permission denied (try again with admin rights, sudo)",
            errno.EPERM: "the system refused (try again with admin rights, sudo)",
            errno.EROFS: "the drive is read-only (an SD card may have its lock switch on)",
            errno.ENOSPC: "the drive is full", errno.EIO: "a read/write error: the card or drive may be failing",
            errno.EXDEV: "it is on a different drive", errno.ENOTDIR: "part of the path is not a folder",
            errno.EBUSY: "it is in use", errno.ENAMETOOLONG: "its name or folder path is too long"}.get(n, (e.strerror or "an unexpected error").lower())


def save_json(path, obj):
    try: os.makedirs(os.path.dirname(path), exist_ok=True)
    except OSError as e: raise Plain(f"Can't write to the Unbrick stick ({why(e)}). Is it full or write-protected?")
    tmp = path + ".tmp"
    try:
        with open(tmp, "w") as f:
            json.dump(obj, f, separators=(",", ":"))
            f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path)   # atomic: a crash leaves the old or the new file, never half of one
    except OSError as e:
        try: os.remove(tmp)     # our own half-written temporary file
        except OSError: pass
        raise Plain(f"Can't save to the Unbrick stick ({why(e)}). Nothing was deleted and files already moved are "
                    "safe; make room on the stick (or unlock it) and run the same command again.")


def load_json(path, what):
    try:
        with open(path) as f: return json.load(f)
    except FileNotFoundError: return None
    except (OSError, ValueError):
        raise Plain(f"The {what} on the stick ({os.path.basename(path)}) can't be read; it may be damaged.")


def when(t):
    try: return datetime.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M")
    except (OverflowError, OSError, ValueError): return "an impossible date"


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()


def is_live(root):
    return os.path.realpath(root) == "/" or (platform.system() == "Windows" and len(os.path.realpath(root)) <= 3)


# ---------------------------------------------------------------- scanning and classifying
class Device:
    def __init__(self, root, args, create_id=False):
        if not os.path.isdir(root): raise Plain(f"Can't find a folder or drive at {root}.")
        try: empty = not os.listdir(root)
        except OSError as e: raise Plain(f"Can't open {root}: {why(e)}")
        if empty: raise Plain(f"{root} is empty. Is the device plugged in, switched on and unlocked?")
        # identity for the unplug check. Holding the folder open keeps its inode number steady (FAT makes them up
        # when a folder is read from the card); where a folder can't be held open, the drive number is enough.
        try: self._pin = os.open(root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        except OSError: self._pin = None
        st = os.stat(root)
        self.root_id = (st.st_dev, st.st_ino if self._pin is not None else 0)
        self.root = root
        self.kind = detect_kind(root)
        self.id = device_id(root, self.kind, args, create_id)
        self.args = args
        self.logical_prefix = "" if self.kind in ("kindle", "pi-boot") else \
            os.path.realpath(root).replace("\\", "/").strip("/")
        self.dpkg_owned, self.dpkg_conf = self._dpkg()

    def _dpkg(self):
        owned, conf = set(), set()
        info = os.path.join(self.root, "var", "lib", "dpkg", "info")
        if self.kind not in ("linux", "pi") or not os.path.isdir(info): return owned, conf
        for n in os.listdir(info):
            tgt = owned if n.endswith(".list") else conf if n.endswith(".conffiles") else None
            if tgt is None: continue
            try:
                with open(os.path.join(info, n), errors="replace") as f:
                    for line in f:
                        p = line.strip().lstrip("/")
                        if p: tgt.add(p)
            except OSError: pass
        return owned, conf

    def close(self):
        if getattr(self, "_pin", None) is not None:
            try: os.close(self._pin)
            except OSError: pass
            self._pin = None

    __del__ = close

    def check_present(self):
        """Stop (keeping the search where it is) if the device was unplugged or its folder replaced."""
        try: st = os.stat(self.root)
        except OSError: st = None
        if st is None or (st.st_dev, st.st_ino if self.root_id[1] else 0) != self.root_id:
            raise Plain("The device was disconnected (or its folder disappeared) in the middle of a step. Nothing is "
                        "lost: plug it back in and run the same command again to finish the step, or 'undo' to put "
                        "everything back.")

    def logical(self, rel):
        return (self.logical_prefix + "/" + rel) if self.logical_prefix else rel

    def classify(self, rel):
        """-> (tier, reason): 0 = part of the system (never moved), 1 = start-up, 2 = settings, 3 = the rest"""
        if self.kind == "kindle":
            r = KINDLE_SYSTEM.label(rel)
            if r: return 0, r
            r = KINDLE_STARTUP.label(rel)
            if r: return 1, r
        elif self.kind == "pi-boot":
            r = PIBOOT_SYSTEM.label(rel)
            if r: return 0, r
            r = PIBOOT_STARTUP.label(rel)
            if r: return 1, r
        lg = self.logical(rel)
        if self.kind in OS_KINDS:
            r = SYSTEM_ANY.label(lg)
            if r and not (r.startswith("installed") and rel in self.dpkg_conf): return 0, r
            if rel in self.dpkg_owned and rel not in self.dpkg_conf:
                return 0, "installed program file (check it with the system-file check)"
        r = STARTUP_ANY.label(lg)
        if r: return 1, r
        r = CONFIG_ANY.label(lg)
        if r: return 2, r
        return 3, "file"

    def skip(self, rel, name):
        if name in SKIP_EVERYWHERE or name.startswith("._") or rel == MARKER: return True   # ._ = Mac AppleDouble
        return self.kind in OS_KINDS and bool(SKIP_OS.fullmatch(rel))

    def scan(self, hashing=True):
        """{rel: [size, mtime, sha256 or '' (big/unreadable), symlink target or '', tier]}"""
        out, root = {}, self.root
        root_dev = os.lstat(root).st_dev
        stick = os.path.realpath(stick_dir(self.args))
        unread = [0]
        self.unread_dirs = []
        stack, n, t0 = [""], 0, time.time()
        while stack:
            d = stack.pop()
            try: it = os.scandir(os.path.join(root, d) if d else root)
            except OSError: unread[0] += 1; self.unread_dirs.append(d + "/" if d else ""); continue
            with it:
                for e in it:
                    rel = f"{d}/{e.name}" if d else e.name
                    if self.skip(rel, e.name): continue
                    try: st = e.stat(follow_symlinks=False)
                    except OSError: unread[0] += 1; continue
                    if stat.S_ISDIR(st.st_mode):
                        if st.st_dev != root_dev and self.kind != "mac" and rel not in ("boot", "boot/firmware", "boot/efi"):
                            continue   # another drive mounted inside: not part of this one
                        if os.path.realpath(e.path) == stick: continue
                        stack.append(rel)
                        continue
                    if stat.S_ISLNK(st.st_mode):
                        try: link = os.readlink(e.path)
                        except OSError: link = "?"
                        out[rel] = [0, round(st.st_mtime, 3), "", "->" + link, self.classify(rel)[0]]
                    elif stat.S_ISREG(st.st_mode):
                        h = ""
                        if hashing and st.st_size < BIG:
                            try: h = sha256(e.path)
                            except OSError: unread[0] += 1
                        out[rel] = [st.st_size, round(st.st_mtime, 3), h, "", self.classify(rel)[0]]
                    else: continue
                    n += 1
                    if n % 5000 == 0: progress(f"  checked {n:,} files ({int(time.time() - t0)} s)...")
        self.unreadable = unread[0]
        return out


def same(b, n):
    if b[3] or n[3]: return b[3] == n[3]
    if b[0] != n[0]: return False
    if b[2] and n[2]: return b[2] == n[2]
    d = abs(b[1] - n[1])        # no contents to compare: dates, allowing FAT's 2 s steps and time-zone/DST shifts
    r = d % 3600
    return d <= 2 or (d <= 15 * 3600 + 2 and (r <= 2 or r >= 3598))


def find_suspects(dev, args):
    """-> dict(mode, suspects[ranked], system[...], notes[...], baseline_made)"""
    pdir = prepared(args, dev.id)
    base = None if getattr(args, "no_baseline", False) else load_json(os.path.join(pdir, "baseline.json"), "fingerprint")
    now = time.time()
    progress("Reading every file (this can take a while on a big drive)...")
    cur = dev.scan(hashing=base is not None)
    notes, found = [], []
    future = lambda m: m > now + DAY
    if base:
        bf = base.get("files", {})
        touched = 0
        gone = {}   # a name written in another Unicode form (Mac vs Linux or the Kindle) is still the same file
        for rel in bf:
            if rel not in cur: gone.setdefault(unicodedata.normalize("NFC", rel), []).append(rel)
        for rel, n in cur.items():
            b = bf.get(rel)
            if b is None:
                twin = gone.get(unicodedata.normalize("NFC", rel))
                if twin: b = bf[twin.pop()]
            if b is None: found.append((rel, "added", n))
            elif not same(b, n): found.append((rel, "changed", n))
            elif b[1] != n[1]: touched += 1
        for rels in gone.values():
            for rel in rels:   # in a folder that can't be opened now, files are hidden, not removed
                if not rel.startswith(tuple(dev.unread_dirs)): found.append((rel, "removed", bf[rel]))
        mode = "baseline"
        if touched: notes.append(f"{touched:,} files only had their date changed (same contents): ignored.")
        if base.get("made_epoch", 0) > now + DAY:
            notes.append("This computer's clock is earlier than when the fingerprint was saved; files were "
                         "compared by contents, so that does not matter.")
    else:
        days = getattr(args, "days", 30) or 30
        since = now - days * DAY
        for rel, n in cur.items():
            if n[1] >= since: found.append((rel, "changed recently", n))
        mode = "dates"
        notes.append(f"No fingerprint was saved for this device, so suspects are files dated in the last {days} days "
                     "(or in the future). Run 'baseline' while it works to make this exact next time.")
    nfut = sum(1 for rel, ch, e in found if ch != "removed" and future(e[1]) and dev.classify(rel)[0])
    if nfut:
        notes.append(f"{nfut:,} changed files are dated in the future, so the device's clock was probably wrong "
                     "when they were written. " + ("They were found by comparing contents, so the result is not "
                     "affected." if base else "They are treated as the most recent and listed first in their group."))
    sus, system = [], []
    for rel, ch, e in found:
        tier, reason = dev.classify(rel)
        item = {"path": rel, "change": ch, "tier": tier, "why": reason, "mtime": e[1], "size": e[0],
                "future": future(e[1]), "movable": ch != "removed" and tier != 0}
        (system if tier == 0 else sus).append(item)
    sus.sort(key=lambda s: (s["tier"], s["change"] == "removed", not s["future"], -s["mtime"], s["path"]))
    system.sort(key=lambda s: s["path"])
    if getattr(dev, "unreadable", 0):
        notes.append(f"{dev.unreadable:,} files or folders could not be read and were skipped.")
    return {"mode": mode, "suspects": sus, "system": system, "notes": notes,
            "baseline_made": base.get("made") if base else None}


# ---------------------------------------------------------------- commands: baseline, suspects
def cmd_baseline(dev, args):
    pdir = prepared(args, dev.id)
    st = load_json(os.path.join(pdir, "bisect.json"), "search state")
    if st and st.get("phase") != "done":
        raise Plain("A search is still running on this device, so some files are in quarantine. Finish it, or run "
                    "'bisect <device> undo' first, then save the fingerprint.")
    progress("Reading every file (this can take a while on a big drive)...")
    files = dev.scan(hashing=True)
    p = os.path.join(pdir, "baseline.json")
    if os.path.exists(p):   # copy, not rename: a crash here still leaves a complete baseline.json
        try: shutil.copyfile(p, os.path.join(pdir, "baseline-previous.json"))
        except OSError as e: raise Plain(f"Can't save to the Unbrick stick ({why(e)}).")
    save_json(p, {"format": FORMAT, "device": dev.id, "kind": dev.kind, "made": when(time.time()),
                  "made_epoch": time.time(), "big_limit": BIG, "files": files})
    nstart = sum(1 for v in files.values() if v[4] == 1)
    if getattr(args, "json", False):
        say(json.dumps({"device": dev.id, "kind": dev.kind, "files": len(files), "startup": nstart}))
        return 0
    say(f"Saved a fingerprint of {len(files):,} files from this {KINDS[dev.kind]}; {nstart:,} of them run at "
        "start-up or from a menu.")
    say(f"It is on the stick in Prepared/{dev.id}/baseline.json.")
    if dev.unreadable: say(f"{dev.unreadable:,} files or folders could not be read and were left out.")
    say("If it ever breaks, run:  " + command(args, "suspects"))
    return 0


TIER_TITLES = {1: "Runs at start-up, from a menu, or at login (check these first)",
               2: "Settings files", 3: "Everything else"}


def cmd_suspects(dev, args):
    r = find_suspects(dev, args)
    if getattr(args, "json", False):
        say(json.dumps({"device": dev.id, "kind": dev.kind, **r}, indent=1))
        return 0
    say(f"{KINDS[dev.kind][0].upper() + KINDS[dev.kind][1:]}  (id {dev.id})")
    if r["mode"] == "baseline": say(f"Compared with the fingerprint saved on {r['baseline_made']}.")
    for n in r["notes"]: say("Note: " + n)
    s = r["suspects"]
    cnt = {k: sum(1 for x in s if x["change"] == k) for k in ("added", "changed", "removed", "changed recently")}
    if not s:
        say(("Nothing has changed apart from files that are part of the system" if r["system"] else "Nothing has changed")
            + (" in the files that could be read." if getattr(dev, "unreadable", 0) else "."))
    else:
        parts = [f"{v:,} {k}" for k, v in cnt.items() if v]
        say(f"\n{len(s):,} suspects: " + ", ".join(parts) + ".")
    limit = None if getattr(args, "all", False) else 40
    i = 0
    for tier in (1, 2, 3):
        group = [x for x in s if x["tier"] == tier]
        if not group: continue
        say(f"\n{TIER_TITLES[tier]} ({len(group):,}):")
        for x in group[:limit]:
            i += 1
            date = when(x["mtime"]) + (" (dated in the future)" if x["future"] else "")
            what = x["change"] if x["change"] != "changed recently" else "changed"
            say(f"  {i:>4}. {x['path']}  -  {what}, {date}" + ("" if tier == 3 else f"  [{x['why']}]"))
        if limit and len(group) > limit: say(f"        ...and {len(group) - limit:,} more (add --all to see them)")
    if r["system"]:
        say(f"\nLeft alone ({len(r['system']):,} changed files that are part of the system):")
        reasons = {}
        for x in r["system"]: reasons.setdefault(x["why"], []).append(x["path"])
        for why_, paths in reasons.items():
            say(f"  {why_}: {len(paths):,}, e.g. {paths[0]}")
    if any(x["movable"] for x in s):
        say("\nTo find the one that broke it, a few files at a time:  " + command(args, "bisect", "start"))
    if any(x["change"] == "removed" for x in s):
        say("Removed files can't be tested by moving; if one of them is needed, restore it from a backup.")
    return 0


# ---------------------------------------------------------------- moving (never deleting)
# errors that concern the whole device, not one file: stop the step (it is finished by running the command again)
DEVICE_ERRORS = {errno.EROFS, errno.ENOSPC, errno.EIO, errno.ENODEV, errno.ENXIO,
                 getattr(errno, "EDQUOT", -1), getattr(errno, "ESTALE", -1)}


class Mover:
    """Renames files between their place and the quarantine, writing each move to the restore log first."""

    def __init__(self, dev, args, session):
        self.dev, self.root, self.session = dev, dev.root, session
        self.stick_log = os.path.join(prepared(args, dev.id), "restore-log.jsonl")

    def _log(self, entry, qrel, required):
        line = json.dumps({"t": when(time.time()), "session": self.session, **entry}) + "\n"
        top = qrel.split(QDIR)[0] + QDIR + "/" + self.session
        for p in (os.path.join(self.root, top, "restore-log.jsonl"), self.stick_log):
            try:
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "a") as f:
                    f.write(line); f.flush(); os.fsync(f.fileno())
            except OSError as e:
                if required and p == self.stick_log:
                    raise Plain(f"Can't write the restore log on the Unbrick stick ({why(e)}), so nothing more was "
                                "moved. Files already moved are safe and listed in the log on the device; make room on "
                                "the stick (or unlock it) and run the same command again.")

    def where(self, item):
        o = os.path.lexists(os.path.join(self.root, item["p"]))
        q = os.path.lexists(os.path.join(self.root, item["q"]))
        return "both" if o and q else "orig" if o else "quarantine" if q else "gone"

    def _rename(self, a, b):
        os.rename(a, b)

    def move(self, item, to_quarantine):
        self.dev.check_present()   # never create folders where an unplugged device used to be
        src, dst = (item["p"], item["q"]) if to_quarantine else (item["q"], item["p"])
        A, B = os.path.join(self.root, src), os.path.join(self.root, dst)
        self._mkdirs(os.path.dirname(B))
        if to_quarantine: self._readme(item["q"])
        op = "move" if to_quarantine else "restore"
        # a move is logged (on the stick at least) before it happens; a restore needs no log to be undone
        self._log({"op": op, "from": item["p"], "to": item["q"], "state": "starting"}, item["q"], to_quarantine)
        self._rename(A, B)   # same drive: the file is only renamed, never copied or erased
        self._log({"op": op, "from": item["p"], "to": item["q"], "state": "done"}, item["q"], False)

    def _mkdirs(self, d):
        os.makedirs(d, exist_ok=True)

    def _readme(self, qrel):
        top = os.path.join(self.root, qrel.split(QDIR)[0] + QDIR, self.session)
        p = os.path.join(top, "READ ME.txt")
        if os.path.exists(p): return
        os.makedirs(top, exist_ok=True)
        with open(p, "w") as f:
            f.write("Files in this folder were moved here by Unbrick's 'Find what broke it' (whatbroke.py).\n"
                    "Nothing was deleted. Each file keeps its original folder layout under this folder.\n"
                    "To put every file back where it was, plug in the Unbrick stick and run:\n"
                    "    python3 ScanAndFix/whatbroke.py undo <this device>\n"
                    "restore-log.jsonl lists every move (original place -> place in here).\n")

    def tidy(self):
        """Remove folders left EMPTY inside our own quarantine folder (only folders this tool made)."""
        for top in {os.path.join(self.root, x) for x in quarantine_bases(self.root)}:
            s = os.path.join(top, self.session)
            for d, subs, files in os.walk(s, topdown=False):
                if d != s and not os.listdir(d):
                    try: os.rmdir(d)
                    except OSError: pass


def quarantine_bases(root):
    out = [QDIR]
    alt = "Users/Shared/" + QDIR
    if os.path.isdir(os.path.join(root, alt)): out.append(alt)
    for b in ("boot", "boot/firmware", "boot/efi"):
        if os.path.isdir(os.path.join(root, b, QDIR)): out.append(b + "/" + QDIR)
    return out


def qbase_for(dev, rel):
    """Quarantine folder on the SAME drive as the file, so a move is a rename."""
    root = dev.root
    base = ("Users/Shared/" + QDIR) if dev.kind == "mac" and is_live(root) else QDIR   # / is read-only on a Mac
    try:
        fdev = os.lstat(os.path.join(root, rel)).st_dev
        if fdev == os.lstat(root).st_dev: return base
        parts = rel.split("/")[:-1]
        for i in range(1, len(parts) + 1):       # the top folder of the drive this file is on (e.g. boot/firmware)
            if os.lstat(os.path.join(root, *parts[:i])).st_dev == fdev:
                return "/".join(parts[:i] + [QDIR])
    except OSError: pass
    return base


def preflight(dev, args, session, bases):
    """Before anything moves: can we write on the device at all? (read-only, locked or full)"""
    for b in sorted(set(bases)):
        mv = Mover(dev, args, session)
        try: mv._readme(b + "/" + session + "/x")
        except OSError as e:
            raise Plain(f"Can't write to the device ({why(e)}), so nothing can be moved out of the way to test. "
                        "Nothing was changed. A read-only, locked or completely full device can't be searched this "
                        "way: unlock it or make some room, then start again.")


def stopped(e):
    return Plain(f"Stopped: files can't be moved on the device right now ({why(e)}). Nothing was deleted, and files "
                 f"already moved are safe in its {QDIR} folder. Fix that (make room, unlock it, or plug it in again) "
                 "and run the same command again to finish this step, or 'undo' to put everything back.")


# ---------------------------------------------------------------- bisect
# How the search works. Each step moves some suspects out (the test set T) and asks whether the problem is gone.
# - Until the first "gone" answer, it assumes one file is to blame: "still there" rules T out (put back), and
#   "gone" means the culprit is in T. That is the fastest search for the usual case.
# - "Still there" can also mean TWO files each cause it, one in T and one not. So the search never says "none of
#   them" without one test with EVERY suspect moved out; if that one is good, it narrows down from there.
# - After the first "gone" answer it narrows down safely for any number of culprits: "still there" keeps T out
#   of the way ("parked") and searches the rest; "gone" puts the rest back for good.
# - When it names a culprit, everything else goes back. If the problem is STILL there, 'bad' carries on among
#   the parked files, with the culprit kept in quarantine, until every cause is found.
def instructions(dev, args):
    good, bad = command(args, "bisect", "good"), command(args, "bisect", "bad")
    if dev.kind == "kindle":
        steps = ["Eject the Kindle safely (Eject in Finder / Safely Remove in Windows) and unplug it.",
                 "Restart it: hold the power button for about 40 seconds until the screen goes blank and it "
                 "starts again (or Settings > Device Options > Restart).",
                 "Use it the way that showed the problem (open the book, the menu or the setting that failed).",
                 "Plug it back into this computer and run ONE of these:"]
    elif dev.kind in ("pi-boot", "pi") and not is_live(dev.root):
        steps = ["Eject the SD card from this computer.", "Put it in the Raspberry Pi and switch it on.",
                 "Check whether the problem is still there.",
                 "Switch the Pi off, put the card back into this computer and run ONE of these:"]
    elif is_live(dev.root):
        steps = ["Restart this computer and keep the Unbrick stick plugged in.",
                 "Check whether the problem is still there.", "Then run ONE of these:"]
    elif dev.kind in OS_KINDS:
        steps = ["Disconnect this drive and put it back in its own computer.", "Start that computer and check "
                 "whether the problem is still there.", "Connect the drive to this computer again and run ONE of these:"]
    else:
        steps = ["Try again whatever was going wrong (open the program, game or document that failed).",
                 "Then run ONE of these:"]
    out = [f"  {i}. {s}" for i, s in enumerate(steps, 1)]
    out += [f"       problem GONE:         {good}", f"       problem STILL THERE:  {bad}"]
    return "\n".join(out)


def command(args, *words):
    script = os.path.abspath(__file__)
    w = list(words)
    head = ["python3", script, w[0], args.root] + w[1:]
    if os.name == "nt": return subprocess.list2cmdline([sys.executable or "python"] + head[1:])   # no python3, and other quotes, there
    return " ".join(shlex.quote(x) for x in head)


def state_path(args, dev): return os.path.join(prepared(args, dev.id), "bisect.json")


def upgrade(st):
    st.setdefault("mode", "halve" if st.get("none_possible") else "narrow")
    for k in ("parked", "found", "dropped", "problems"): st.setdefault(k, [])
    if st.get("culprit") and not st["found"] and st.get("phase") == "done": st["found"] = [st["culprit"]]
    return st


def total(st): return len(st["candidates"]) + (1 if st["none_possible"] else 0)


def plan(st):
    """Quarantine the top-ranked half (counting 'none of these' as one possible answer)."""
    return st["candidates"][: total(st) // 2]


def settled(st):
    C = st["candidates"]
    return (st["none_possible"] and not C) or (not st["none_possible"] and len(C) <= 1)


def decide(st):
    """Choose the next step (sets phase and target) after an answer, or after files dropped out of the search."""
    C, F = st["candidates"], st["found"]
    if st["none_possible"] and not C:
        rest = [u["p"] for u in st["universe"] if u["p"] not in F and u["p"] not in st["dropped"]]
        if st.get("checked_all") or not rest or not st["history"]:
            st["phase"], st["target"] = "finishing", list(F)
            return
        # every suspect was ruled out one at a time, which is only sure if ONE file is to blame: test once with
        # all of them moved out before saying "none of them"
        st.update(candidates=rest, none_possible=False, mode="narrow", check_all=True, checked_all=True, parked=[])
        st["phase"], st["target"] = "moving", F + rest
        return
    if not st["none_possible"] and len(C) <= 1:
        if C:
            F.append(C[0]); st["candidates"] = []; st["open_problem"] = False
        st["phase"], st["target"] = "finishing", list(F)
        return
    st["phase"], st["target"] = "moving", F + st["parked"] + plan(st)


def answer(st, ans):
    T = set(st["test_set"])
    C = st["candidates"]
    h = {"step": st["step"], "moved": len(T), "left": len(C), "answer": ans, "at": when(time.time())}
    if st.get("check_all"): h["check"] = "all"
    st["history"].append(h)
    st["step"] += 1
    if st.pop("check_all", False):
        if ans == "bad": st["candidates"] = []      # still there with every suspect out: none of them did it
        return                                      # gone: it is among them; narrow down from "all out"
    if ans == "good":
        st["candidates"] = [c for c in C if c in T]
        st["none_possible"], st["mode"] = False, "narrow"
    else:
        if st["mode"] == "narrow": st["parked"] += [c for c in C if c in T]
        st["candidates"] = [c for c in C if c not in T]


def reopen(st):
    """Done, culprit in quarantine, but the problem is still there: carry on among the parked files."""
    st["history"].append({"step": st["step"], "moved": len(st["found"]), "left": len(st["parked"]), "answer": "bad",
                          "at": when(time.time()), "check": "culprit out"})
    st["step"] += 1
    st.update(candidates=st["parked"], parked=[], mode="narrow", none_possible=False, open_problem=True)
    st.pop("finished", None); st.pop("confirmed", None)
    decide(st)


def reach(dev, args, st, target, mover=None):
    """Make the quarantine hold exactly `target` (of this session's files). Safe to repeat after a crash."""
    mv = mover or Mover(dev, args, st["session"])
    target, problems, dropped = set(target), [], []
    live = set(st["candidates"]) | set(st["parked"])
    try:
        for item in st["universe"]:
            dev.check_present()
            p = item["p"]
            want_q = p in target
            loc = mv.where(item)
            try:
                if want_q and loc == "orig": mv.move(item, True)
                elif not want_q and loc == "quarantine": mv.move(item, False)
                elif loc == "both" and p in live:
                    problems.append(f"{p}: a new copy appeared while the old one was in quarantine; both kept "
                                    f"(the old one is in {item['q']}).")
                    dropped.append(p)
                elif loc == "gone" and p in live:
                    problems.append(f"{p}: no longer there (something else removed it); left out of the search.")
                    dropped.append(p)
            except OSError as e:
                dev.check_present()   # unplugged just now: stop, don't blame the file
                if e.errno in DEVICE_ERRORS: raise stopped(e)
                if want_q:
                    problems.append(f"{p}: could not be moved ({why(e)}); left out of the search.")
                else:
                    problems.append(f"{p}: could not be put back ({why(e)}); it is safe in {item['q']} and left "
                                    "out of the search.")
                if p in live: dropped.append(p)
    finally:
        mv.tidy()
    if dropped:
        st["candidates"] = [c for c in st["candidates"] if c not in dropped]
        st["parked"] = [c for c in st["parked"] if c not in dropped]
        st["dropped"] += [d for d in dropped if d not in st["dropped"]]
    st["test_set"] = [c for c in st["candidates"] if c in target]
    st["problems"].extend(problems)
    return problems


def steps_left(st):
    n = math.ceil(math.log2(total(st))) if total(st) > 1 else 0
    return n + (1 if st.get("check_all") else 0)


def cmd_bisect(dev, args):
    act = args.action
    if act == "undo": return cmd_undo(dev, args)
    sp = state_path(args, dev)
    st = load_json(sp, "search state")
    if st: upgrade(st)
    if act == "start" and not (st and st.get("phase") in ("moving", "finishing", "undoing")):
        # (if the last command was stopped part-way, running start again finishes it, below)
        if st and st.get("phase") != "done":
            raise Plain(f"A search is already running on this device (step {st['step']}). Answer it with good or "
                        f"bad, see where it is with 'status', or stop it with:  {command(args, 'bisect', 'undo')}")
        r = find_suspects(dev, args)
        cands = [x for x in r["suspects"] if x["movable"]]
        if not cands:
            say("There is nothing to test: no added or changed files outside the system were found.")
            for n in r["notes"]: say("Note: " + n)
            return 0
        session = "search-" + time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
        uni = [{"p": x["path"], "q": f"{qbase_for(dev, x['path'])}/{session}/{x['path']}", "tier": x["tier"]}
               for x in cands]
        preflight(dev, args, session, [u["q"].split("/" + session + "/")[0] for u in uni])
        if st:
            os.replace(sp, os.path.join(os.path.dirname(sp), f"bisect-{st['session']}.json"))
            if st.get("found"):
                say(f"Note: {', '.join(st['found'])} (found last time) is still in quarantine; 'undo' puts it back.")
        st = {"format": FORMAT, "session": session, "kind": dev.kind, "started": when(time.time()),
              "universe": uni, "candidates": [u["p"] for u in uni], "none_possible": True, "test_set": [],
              "step": 1, "history": [], "phase": "moving", "problems": [], "mode": "halve", "parked": [],
              "found": [], "dropped": []}
        decide(st)
        save_json(sp, st)
        for n in r["notes"]: say("Note: " + n)
        say(f"Searching {len(uni):,} suspects. This takes about {steps_left(st)} restarts.")
        return run_moves(dev, args, st, sp)
    if not st:
        raise Plain("No search is running on this device. Start one with:  " + command(args, "bisect", "start"))
    if st.get("phase") == "undoing":
        say("An undo was interrupted before it finished; finishing it now.")
        return cmd_undo(dev, args)
    if st.get("phase") in ("moving", "finishing"):
        say("The last step was interrupted before it finished; finishing it now.")
        if act in ("good", "bad"):
            say("(Your answer was already counted. Test again with the files as they are now.)")
        return run_moves(dev, args, st, sp)
    if act == "status": return show_status(dev, args, st)
    if st["phase"] == "done":
        if st["found"] and not st.get("open_problem") and not st.get("undone"):
            if act == "bad":
                say(f"The problem is still there with {', '.join(st['found'])} in quarantine, so something else is "
                    "involved too. Carrying on (that file stays in quarantine).")
                reopen(st); save_json(sp, st)
                return run_moves(dev, args, st, sp)
            st["confirmed"] = when(time.time()); save_json(sp, st)
            say("Good: it works with " + ", ".join(st["found"]) + " in quarantine. The search is finished.")
            say("If you want it back anyway:  " + command(args, "undo"))
            return 0
        say("This search has finished.")
        return show_status(dev, args, st)
    # act is good or bad, phase is testing
    answer(st, act)
    decide(st)
    save_json(sp, st)   # the answer is recorded before anything moves
    return run_moves(dev, args, st, sp)


def run_moves(dev, args, st, sp, mover=None):
    before = len(st["problems"])
    for _ in range(len(st["universe"]) + 5):
        reach(dev, args, st, st["target"], mover)
        if st["phase"] == "finishing" or (st["test_set"] and not settled(st)): break
        decide(st); save_json(sp, st)   # files dropped out of the search: plan the step again
    probs = st["problems"][before:]
    if st["phase"] == "finishing":
        st["phase"] = "done"
        st["culprit"] = st["found"][0] if st["found"] else None
        st["culprits"] = list(st["found"])
        st["finished"] = when(time.time())
    else:
        st["phase"] = "testing"
    save_json(sp, st)
    for p in probs[:8]: say("Note: " + p)
    if len(probs) > 8: say(f"Note: ...and {len(probs) - 8:,} more like these ({command(args, 'bisect', 'status')} --json lists them).")
    if st["phase"] == "done": return show_result(dev, args, st)
    T, C, P, F = st["test_set"], st["candidates"], st["parked"], st["found"]
    if st.get("check_all"):
        say(f"\nStep {st['step']}: every remaining suspect ({len(T):,} files) is now in quarantine (the folder {QDIR} "
            "on the device), to check whether the problem is among them at all.")
    else:
        say(f"\nStep {st['step']}: moved {len(T):,} of the {len(C):,} remaining suspects into quarantine (the folder "
            f"{QDIR} on the device).")
        if P: say(f"  {len(P):,} other suspects stay there too while the search narrows down.")
        if T[:3]: say("  For example: " + ", ".join(T[:3]) + ("..." if len(T) > 3 else ""))
    if F: say(f"  Found earlier and still in quarantine: {', '.join(F)}")
    say(f"  About {steps_left(st)} step(s) to go.\n")
    say(instructions(dev, args))
    return 0


def show_result(dev, args, st):
    n = len(st["history"])
    F = st.get("found") or []
    mv = Mover(dev, args, st["session"])
    stuck = [u for u in st["universe"] if u["p"] not in F and mv.where(u) in ("quarantine", "both")]
    back = "Everything else has been put back" if not stuck else \
        f"{len(stuck):,} other file(s) could not be put back yet (see the notes); run 'undo' to try again"
    untested = len(st["dropped"])
    if F and st.get("open_problem"):
        say(f"\nAfter {n} step(s): with {', '.join(F)} in quarantine the problem is still there, and none of the other "
            "suspects causes it on its own, so the rest of the problem is not caused by a suspect.")
        say(f"{back}. {'It stays' if len(F) == 1 else 'They stay'} in quarantine.")
        say("Next: run the full Scan & Fix, or the system-file check for program files.")
        say("To put it back as well:  " + command(args, "undo"))
    elif F:
        item = {u["p"]: u for u in st["universe"]}
        if len(F) == 1:
            say(f"\nFound it after {n} step(s): {F[0]}")
            say(f"{back}. This one file stays in quarantine ({item[F[0]]['q']}), so the device should work now.")
        else:
            say(f"\nFound {len(F)} files after {n} step(s); each one causes the problem on its own:")
            for f in F: say(f"  {f}   (in quarantine: {item[f]['q']})")
            say(f"{back}. These files stay in quarantine, so the device should work now.")
        say("Check it once more. If the problem is STILL there, something else is involved too; carry on with:  "
            + command(args, "bisect", "bad"))
        say("If you want it back anyway:  " + command(args, "undo"))
    elif not n:
        say("\nNothing could be tested: none of the suspects could be moved (see the notes above). " + back.replace(
            "Everything else has", "Anything that was moved has") + ".")
    else:
        say(f"\nAfter {n} step(s): the problem is still there with every suspect moved out of the way, so it is "
            f"not caused by any of them. {back.replace('Everything else', 'Everything')}.")
        say("Next: run the full Scan & Fix, or the system-file check for program files.")
    if untested: say(f"({untested:,} suspect(s) could not be moved and were not tested; see 'status --json'.)")
    return 0


def show_status(dev, args, st):
    if getattr(args, "json", False):
        say(json.dumps({k: st.get(k) for k in ("session", "phase", "mode", "step", "candidates", "test_set", "parked",
                                                 "found", "culprit", "dropped", "history", "problems")}, indent=1))
        return 0
    if st["phase"] == "done": return show_result(dev, args, st)
    say(f"Search started {st['started']}: step {st['step']}, {len(st['candidates']):,} suspects left, "
        f"about {steps_left(st)} step(s) to go.")
    say(f"In quarantine now for this test: {len(st['test_set']) + len(st['parked']) + len(st['found']):,} files.")
    for h in st["history"]:
        say(f"  step {h['step']}: {h['moved']:,} of {h['left']:,} moved out -> problem "
            + ("gone" if h["answer"] == "good" else "still there"))
    say("")
    say(instructions(dev, args))
    return 0


# ---------------------------------------------------------------- undo
def safe_rel(p):
    return isinstance(p, str) and bool(p) and "\0" not in p and not p.startswith(("/", "\\")) and \
        not re.match(r"[A-Za-z]:", p) and ".." not in re.split(r"[\\/]", p)


def read_logs(dev, args):
    pairs = {}
    paths = [os.path.join(prepared(args, dev.id), "restore-log.jsonl")]
    for b in quarantine_bases(dev.root):
        top = os.path.join(dev.root, b)
        try: sessions = os.listdir(top)
        except OSError: continue
        paths += [os.path.join(top, s, "restore-log.jsonl") for s in sessions]
    for p in paths:
        try:
            with open(p) as f:
                for line in f:
                    try: e = json.loads(line)
                    except ValueError: continue   # a line cut short by a power cut: harmless
                    if not isinstance(e, dict) or e.get("op") != "move": continue
                    src, dst = e.get("from"), e.get("to")
                    # never follow a log entry out of the device, or to anywhere but its quarantine folder
                    if safe_rel(src) and safe_rel(dst) and QDIR in dst.split("/")[:-1]:
                        pairs[(src, dst)] = str(e.get("session", ""))
        except OSError: pass
    return pairs


def cmd_undo(dev, args):
    sp = state_path(args, dev)
    try: st = load_json(sp, "search state")
    except Plain: st = None   # a damaged search record must not stop files going back: the restore logs list them
    if st and st.get("phase") != "done":
        st["phase"] = "undoing"
        try: save_json(sp, st)
        except Plain: pass   # a full or locked stick must not stop files going back
    pairs = read_logs(dev, args)
    restored, problems, sessions = 0, [], set()
    for (p, q), sess in sorted(pairs.items(), reverse=True):   # the same file moved twice: the newest version goes back
        dev.check_present()
        mv = Mover(dev, args, sess or "unknown")
        item = {"p": p, "q": q}
        loc = mv.where(item)
        if loc == "quarantine":
            try: mv.move(item, False); restored += 1; sessions.add(sess)
            except OSError as e: problems.append(f"{p}: could not be put back ({why(e)}); it is safe in {q}.")
        elif loc == "both":
            problems.append(f"{p}: there is a newer file in its place, so the old one was left in {q}.")
    for s in sessions: Mover(dev, args, s).tidy()
    if st:   # the search is over: keep its record on the stick under its own name
        st.update(phase="done", undone=when(time.time()), culprit=None, culprits=[], found=[])
        try:
            save_json(sp, st)
            os.replace(sp, os.path.join(os.path.dirname(sp), f"bisect-{st['session']}.json"))
        except (Plain, OSError):
            problems.append("the search record on the stick could not be updated (is it full?); the files "
                            "themselves are handled as described here.")
    for p in problems: say("Note: " + p)
    if restored and not problems: say(f"Put back {restored:,} file(s) where they were. Nothing is in quarantine any more.")
    elif restored: say(f"Put back {restored:,} file(s) where they were.")
    elif not problems: say("Nothing to put back: no files from this device are in quarantine.")
    if problems: say(f"{len(problems)} problem(s) (see the notes above). Run undo again after fixing them.")
    return 0 if not problems else 1


# ---------------------------------------------------------------- main
class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Plain(f"I didn't understand that ({message}). Try:  python3 whatbroke.py --help")


def main(argv=None):
    ap = Parser(prog="whatbroke.py", description="Find what broke it: compare a device with a saved fingerprint "
                "and find the one changed file that broke it.", formatter_class=argparse.RawDescriptionHelpFormatter,
                epilog=__doc__.split("\n\n")[1])
    ap.add_argument("command", choices=["baseline", "suspects", "bisect", "undo"])
    ap.add_argument("root", help="the drive or folder: /, /Volumes/Kindle, /media/you/rootfs ...")
    ap.add_argument("action", nargs="?", choices=["start", "good", "bad", "undo", "status"])
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--no-baseline", action="store_true")
    ap.add_argument("--stick")
    ap.add_argument("--device")
    for stream in (sys.stdout, sys.stderr):   # a file name the console can't show must not stop the tool
        try: stream.reconfigure(errors="backslashreplace")
        except Exception: pass
    try:
        args = ap.parse_args(argv)
        if args.command == "bisect" and not args.action:
            raise Plain("Say what to do: bisect <device> start | good | bad | status | undo")
        if args.days < 1: raise Plain("--days must be 1 or more.")
        dev = Device(args.root, args, create_id=args.command == "baseline")
        try:
            return {"baseline": cmd_baseline, "suspects": cmd_suspects, "bisect": cmd_bisect, "undo": cmd_undo}[
                args.command](dev, args)
        finally:
            dev.close()   # let go of the device, so it can be ejected
    except Plain as e:
        say(str(e)); return 1
    except KeyboardInterrupt:
        say("\nStopped. Nothing is lost: run the same command again to carry on, or 'undo' to put everything back.")
        return 130
    except OSError as e:
        say(f"Couldn't finish: {why(e)}. Nothing was deleted; if files were moved, 'undo' puts them back.")
        return 1
    except Exception as e:   # never show a traceback to the person
        say(f"Something unexpected went wrong ({type(e).__name__}). Nothing was deleted; if files were moved, "
            "run 'undo' to put them back.")
        return 2


if __name__ == "__main__":
    sys.exit(main())
