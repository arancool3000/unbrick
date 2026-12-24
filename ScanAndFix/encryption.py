#!/usr/bin/env python3
"""Encrypted disks: check before any repair (Mac, Linux, Raspberry Pi, the stick's Linux rescue system).
On Windows the same check is encryption.ps1; this file hands over to it there.

A repair that writes to a disk (chkdsk, fsck, First Aid, boot or firmware changes, partitions) must know first
whether that disk is encrypted. A locked disk can't be repaired until it is unlocked, and some changes make an
encrypted PC ask for its recovery key at the next start. So, before the repair:
  - not encrypted, or already unlocked        -> proceed
  - locked                                     -> calm prompt: where the recovery key is, a field to type it,
                                                  unlock (cryptsetup / dislocker / diskutil), then repair
  - LUKS                                       -> a copy of the encryption header goes to the stick first
  - BitLocker seen from outside Windows        -> boot/firmware changes only after the person confirms they have
                                                  the recovery key
  - looks like VeraCrypt (or unformatted)      -> left untouched
Recovery keys and passphrases only ever reach the unlock tool through its standard input or its own prompt: never on a
command line (other programs can read those), in a file, a report or a log. UNBRICK_KEY_STDIN_ONLY, set by the app, makes
encryption.ps1 keep to that too: by hand in Windows PE it may otherwise fall back to manage-bde, which can't.

  python3 encryption.py gate <volume> <repair_kind> [--mode auto|ask|scan] [--key-stdin] [--json] [--confirmed]
      --key-stdin  the key comes on standard input (from the app's own key field), one line
      --confirmed  the person already said yes on the app's screen to "do you have your recovery key?"
      exit 0  = proceed   (stdout, last line: the device to repair)
      exit 10 = skip      (stdout, last line: the reason, in plain words)
      exit 11 = unlocked  (stdout, last line: the unlocked device to repair; lock it again afterwards)
      Earlier stdout lines are notes for the report. Prompts go to the screen (/dev/tty), not to stdout.
  python3 encryption.py status [<volume>]       what is encrypted, and whether it is locked (no secrets)
  python3 encryption.py lock <device>           close what 'gate' unlocked (only Unbrick's own unlocks)

  repair kinds: fs (chkdsk, fsck, First Aid)  boot (bootrec, bcdboot, grub)  firmware (BIOS/UEFI, fwupd)
                disk (partitions, resizing)    read (copying or looking only)
From Python:  from encryption import encryption_gate;  r = encryption_gate("/dev/sdb2", "fs")
              r.verdict in ("proceed", "skip", "unlocked"); r.reason; r.device; str(r) -> "skip: <reason>"
"""
import io, json, math, os, platform, plistlib, re, select, shutil, subprocess, sys, time
from collections import Counter

PROCEED, SKIP, UNLOCKED = "proceed", "skip", "unlocked"
EXIT = {PROCEED: 0, SKIP: 10, UNLOCKED: 11}
KINDS = {
    "fs": ("fs", "chkdsk", "fsck", "e2fsck", "ntfsfix", "firstaid", "first-aid", "repairvolume", "filesystem", "xfs_repair"),
    "boot": ("boot", "bootrec", "bcdboot", "bootloader", "grub", "efi", "mbr", "startup"),
    "firmware": ("firmware", "bios", "uefi", "fwupd", "secureboot", "secure-boot", "tpm", "microcode"),
    "disk": ("disk", "partition", "resize", "layout", "format", "migrate"),
    "read": ("read", "scan", "copy", "image", "backup", "ddrescue", "look"),
}
WORDS = {"fs": "file system repair", "boot": "boot repair", "firmware": "firmware change", "disk": "disk change", "read": "read"}
NAMES = {"bitlocker": "BitLocker", "luks": "LUKS encryption", "filevault": "FileVault",
         "apfs-encrypted": "APFS encryption", "veracrypt": "VeraCrypt"}
HERE = os.path.dirname(os.path.abspath(__file__))
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
OS = platform.system()

KEY_HELP = {
    "bitlocker": [
        "This disk is locked with BitLocker, the encryption built into Windows. That is normal, and your files are safe.",
        "To repair it, Unbrick needs its recovery key once: 48 digits in 8 blocks (like 123456-234567-...). It is never saved.",
        "Where to find it:",
        "  - On a phone or another computer, open aka.ms/myrecoverykey and sign in with the Microsoft account used on this PC.",
        "  - On paper, or in a file called \"BitLocker Recovery Key ...\" saved to a USB stick when BitLocker was turned on.",
        "  - Work or school PC: ask your IT department (or open aka.ms/aadrecoverykey with your work account).",
    ],
    "luks": [
        "This disk is encrypted with LUKS, Linux's standard disk encryption. That is normal, and your files are safe.",
        "To repair it, Unbrick needs the passphrase you type when this computer starts (or a recovery passphrase,",
        "if you made one). It is never saved. A safety copy of the disk's encryption header has already gone to the stick.",
        "Work computer: your IT department may hold a recovery passphrase.",
    ],
    "filevault": [
        "This Mac volume is locked with FileVault. That is normal, and your files are safe.",
        "To repair it, Unbrick needs the password of a user of this Mac, or its recovery key",
        "(24 letters and numbers, like ABCD-EFGH-...). It is never saved. Where to find the recovery key:",
        "  - Written down or printed when FileVault was turned on.",
        "  - If you chose to let your Apple Account unlock the disk, use your Apple Account password instead.",
        "  - Work or school Mac: ask your IT department (they usually keep the key).",
    ],
    "apfs-encrypted": [
        "This volume is encrypted. That is normal, and your files are safe.",
        "To repair it, Unbrick needs its password (the one you chose when you encrypted it). It is never saved.",
        "If you saved it in Keychain on another Mac, look it up in Keychain Access or the Passwords app.",
    ],
}


class Gate:
    def __init__(self, verdict, reason="", device="", scheme="none", needs_key=False, notes=None, help_=None):
        self.verdict, self.reason, self.device, self.scheme = verdict, reason, device, scheme
        self.needs_key, self.notes, self.help = needs_key, list(notes or []), list(help_ or [])

    def __str__(self):
        return f"skip: {self.reason}" if self.verdict == SKIP else self.verdict

    def as_dict(self):
        return {"verdict": self.verdict, "reason": self.reason, "device": self.device, "scheme": self.scheme,
                "needs_key": self.needs_key, "notes": self.notes, "help": self.help}


# ---------------------------------------------------------------- secrets never leave this process except via stdin
SECRET_SHAPES = [re.compile(r"\d{6}(?:[\s-]?\d{6}){7}"), re.compile(r"\b[A-Z0-9]{4}(?:-[A-Z0-9]{4}){5}\b")]


def scrub(text, *secrets):
    """A message that contains a key is dropped whole: replacing just the key would show where it was, and for a short
    key ("ss" in "pa***phra***e") that gives it away."""
    text = str(text)
    for s in secrets:
        if s and (s in text or (len(s) >= 4 and s.strip() and s.strip() in text)):
            return "(message hidden: it contained the key)"
    for r in SECRET_SHAPES: text = r.sub("***", text)
    return text


def _log(msg, *secrets):
    """Raw tool messages go to the details log, never to the screen (and never with a key in them)."""
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + "encryption: " + scrub(msg, *secrets).replace("\n", " | ")[:600] + "\n"
    try:                                         # (not to stderr either: the app shows a tool's stderr on its page)
        d = os.path.join(STICK, "Reports", "details"); os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "encryption.log"), "a", encoding="utf-8", errors="replace") as f: f.write(line)
    except (OSError, ValueError):
        pass


def _exec(cmd, data=None, timeout=120):
    """(rc, stdout bytes, stderr text). On a timeout the program is killed and, if it is stuck inside the system on a
    failing disk (where even a kill waits for the disk), left behind instead of waited for: the check never hangs."""
    try:
        kw = {"creationflags": 0x08000000} if os.name == "nt" else {}    # no console window flashing up behind the app
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)
    except FileNotFoundError:
        return 127, b"", "not installed"
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return 126, b"", str(e)
    try:
        out, err = p.communicate(data, timeout=timeout)
        return p.returncode, out, err.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        try: p.kill()
        except OSError: pass
        try: p.communicate(timeout=5)
        except (subprocess.TimeoutExpired, OSError, ValueError): pass
        return 124, b"", "timed out"
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return 126, b"", str(e)


def run(cmd, data=None, timeout=120, secret=None, shown=None):
    """Run a command; never raises. Returns (rc, stdout, stderr). `data` (bytes) goes to its stdin."""
    rc, out, err = _exec(cmd, data, timeout)
    out = out.decode("utf-8", "replace")
    if rc != 0:
        _log(f"{shown or ' '.join(cmd)} -> {rc}: {err.strip()}", secret)
    return rc, out, err


def have(tool):
    return shutil.which(tool) is not None


# ---------------------------------------------------------------- key formats (catch typos before trying)
def bitlocker_key_shape(s):
    """A BitLocker recovery password is 8 blocks of 6 digits, each divisible by 11.
    Returns (normalised, "") or (None, plain-English problem) or (s, "") for anything that isn't digits (a password)."""
    d = re.sub(r"[\s-]", "", s)
    if not re.fullmatch(r"[\d\s-]+", s.strip() or "x"):
        return s, ""                              # not digits: a BitLocker password, passed as it is
    if re.fullmatch(r"\d{8,35}", s.strip()):
        return s, ""                              # 8+ digits in one run, far from 48: a password made of digits
    if len(d) != 48:
        return None, f"A BitLocker recovery key has 48 digits; that was {len(d)}. Check it and try again."
    blocks = [d[i:i + 6] for i in range(0, 48, 6)]
    for n, b in enumerate(blocks, 1):
        v = int(b)
        if v % 11 or v // 11 > 65535:
            return None, f"Block {n} of the key ({'first second third fourth fifth sixth seventh eighth'.split()[n - 1]}) doesn't look right. Check that block and try again."
    return "-".join(blocks), ""


def filevault_key_shape(s):
    """A FileVault personal recovery key: 24 letters/numbers in 6 blocks. Anything else is a password: passed as typed."""
    d = re.sub(r"[\s-]", "", s)
    if re.fullmatch(r"[A-Za-z0-9]{24}", d) and ("-" in s or " " in s.strip()):
        return "-".join(d.upper()[i:i + 4] for i in range(0, 24, 4))
    return s


# ---------------------------------------------------------------- talking to the person
def read_stdin_line():
    """One line from standard input, as bytes decoded without loss (any language, any encoding: the unlock tool gets
    exactly the bytes that were sent). If standard input is a terminal, typing is hidden."""
    try:
        fd = sys.stdin.fileno()
    except (OSError, ValueError, AttributeError):
        return ""
    old = None
    try:
        if os.isatty(fd):
            import termios
            old = termios.tcgetattr(fd); new = termios.tcgetattr(fd); new[3] &= ~termios.ECHO
            termios.tcsetattr(fd, termios.TCSADRAIN, new)
    except (ImportError, OSError, ValueError, Exception):
        old = None
    try:
        buf = b""
        while not buf.endswith(b"\n"):
            c = os.read(fd, 1)
            if not c: break
            buf += c
        return buf.rstrip(b"\r\n").decode("utf-8", "surrogateescape")
    except (OSError, ValueError):
        return ""
    finally:
        if old is not None:
            try:
                import termios; termios.tcsetattr(fd, termios.TCSADRAIN, old)
            except Exception: pass


class Talk:
    """Questions go to the screen (/dev/tty). In auto mode a question waits a short while, then the safe answer."""

    def __init__(self, mode, key_stdin=False, json_mode=False, confirmed=False):
        self.mode, self.key_stdin, self.json_mode, self._stdin_key = mode, key_stdin, json_mode, None
        self.confirmed = confirmed               # the app already asked the question on its own screen
        self.wait = 90 if mode == "auto" else 600

    def _tty(self):
        if self.json_mode: return None
        try:                                     # a terminal can't seek, so not open("/dev/tty", "r+") (as getpass does it)
            fd = os.open("/dev/tty", os.O_RDWR | os.O_NOCTTY)
        except (OSError, AttributeError):
            return None
        try: return io.TextIOWrapper(io.FileIO(fd, "w+"), encoding="utf-8", errors="surrogateescape", line_buffering=True)
        except (OSError, ValueError):
            os.close(fd); return None

    def show(self, lines):
        t = self._tty()
        if not t: return
        with t:
            t.write("\n" + "\n".join("  " + l for l in lines) + "\n"); t.flush()

    def _read(self, t, secret):
        import termios
        fd = t.fileno(); old = None
        if secret:
            try:
                old = termios.tcgetattr(fd); new = termios.tcgetattr(fd); new[3] &= ~termios.ECHO
                termios.tcsetattr(fd, termios.TCSADRAIN, new)
            except termios.error:
                old = None
        try:
            r, _, _ = select.select([t], [], [], self.wait)
            return t.readline().rstrip("\r\n") if r else None
        finally:
            if old is not None:
                termios.tcsetattr(fd, termios.TCSADRAIN, old); t.write("\n"); t.flush()

    def key(self, prompt):
        """The recovery key / passphrase, or None (nobody there, or they pressed Enter)."""
        if self.mode == "scan": return None
        if self.key_stdin:
            if self._stdin_key is None:
                self._stdin_key = read_stdin_line()
                return self._stdin_key or None
            return None                            # one key per run from the app; it asks again if it was wrong
        t = self._tty()
        if not t: return None
        with t:
            t.write(f"  {prompt} (typing is hidden; press Enter on its own to skip): "); t.flush()
            try: return self._read(t, True) or None
            except (OSError, ValueError): return None

    def yes(self, question):
        """Only a person can say yes to these. Auto mode and scan mode answer no (the change is skipped)."""
        if self.mode == "scan": return False
        if self.confirmed: return True
        if self.mode != "ask": return False
        t = self._tty()
        if not t: return False
        with t:
            t.write(f"  {question} [y/N] "); t.flush()
            try: a = self._read(t, False) or ""
            except (OSError, ValueError): a = ""
        return a.strip().lower().startswith("y")

    def tell(self, line):
        t = self._tty()
        if t:
            with t: t.write("  " + line + "\n")


# ---------------------------------------------------------------- safety copies and the undo log (no secrets)
def _stamp():
    return time.strftime("%Y-%m-%d_%H%M")


def backup_dir():
    d = os.path.join(STICK, "Backups", "encryption")
    try:
        os.makedirs(d, exist_ok=True)
        t = os.path.join(d, ".write-test")
        with open(t, "w"): pass
        os.remove(t)
        return d
    except OSError:
        return None


def undo_note(what, how):
    d = backup_dir()
    if not d: return
    try:
        with open(os.path.join(d, "undo-log.txt"), "a", encoding="utf-8", errors="replace") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M')}  {what}\n    to undo: {how}\n")
    except OSError:
        pass


def luks_header_backup(dev, uuid, run=run):
    """Copy the LUKS header to the stick before anything changes. Returns (path, "") or (None, reason)."""
    d = backup_dir()
    if not d:
        return None, "the stick can't be written to (full or read-only), so the safety copy of the encryption header couldn't be made"
    if not uuid:                                 # the copy is named after the disk's own ID, never just "sdb2"
        rc, out, _ = run(["cryptsetup", "luksUUID", dev], timeout=15)
        uuid = out.strip() if rc == 0 else ""
    tag = re.sub(r"[^A-Za-z0-9-]", "", uuid or "")[:36]
    for f in os.listdir(d) if tag else []:       # one fresh copy per disk per day is enough
        if (f.startswith(f"luks-header-{tag}-{time.strftime('%Y-%m-%d')}") and f.endswith(".img")
                and os.path.getsize(os.path.join(d, f)) > 0):
            return os.path.join(d, f), ""
    tag = tag or "nouuid-" + re.sub(r"[^A-Za-z0-9]", "", os.path.basename(dev))
    path = os.path.join(d, f"luks-header-{tag}-{_stamp()}.img"); n = 2
    while os.path.exists(path):
        path = os.path.join(d, f"luks-header-{tag}-{_stamp()}-{n}.img"); n += 1
    rc, _, _ = run(["cryptsetup", "luksHeaderBackup", dev, "--header-backup-file", path])
    if rc != 0 or not os.path.isfile(path):
        try: os.remove(path)                     # half a copy (stick full) must never pass for today's good one next time
        except OSError: pass
        return None, "the safety copy of the encryption header couldn't be made"
    try: os.chmod(path, 0o600)
    except OSError: pass
    try:
        with open(os.path.join(d, "README-luks-headers.txt"), "w") as f:
            f.write("Safety copies of LUKS encryption headers, made by Unbrick before it changed anything.\n"
                    "If a disk ever says it is not a LUKS disk any more, put its header back with:\n"
                    "  sudo cryptsetup luksHeaderRestore /dev/<disk> --header-backup-file <this .img file>\n"
                    "Keep these files private: together with an OLD passphrase they can unlock the disk, even after\n"
                    "the passphrase has been changed. Delete them once you no longer need them.\n")
    except OSError:
        pass
    undo_note(f"LUKS header of {dev} copied to {os.path.basename(path)}",
              f"nothing to undo. To restore the header: sudo cryptsetup luksHeaderRestore {dev} --header-backup-file \"{path}\"")
    return path, ""


# ---------------------------------------------------------------- detection
def entropy(b):
    if not b: return 0.0
    n = len(b)
    return -sum(c / n * math.log2(c / n) for c in Counter(b).values())


def read_raw(dev, n=65536, timeout=20):
    """The first bytes of a device, read by a separate program so that a failing disk that never answers can't hang
    the check (it is given up on after `timeout` seconds). None if unreadable."""
    rc, out, _ = _exec([sys.executable or "python3", "-I", "-S", "-c",
                        "import sys\nwith open(sys.argv[1],'rb') as f: sys.stdout.buffer.write(f.read(int(sys.argv[2])))",
                        dev, str(n)], timeout=timeout)
    return out if rc == 0 else None


def raw_signature(head):
    """What the first bytes of a partition say, without trusting any tool. None if unreadable."""
    if head is None: return None
    if head[:6] in (b"LUKS\xba\xbe", b"SKUL\xba\xbe"): return "luks"
    if head[3:11] == b"-FVE-FS-": return "bitlocker"
    if len(head) >= 4096 and not head.strip(b"\x00"): return "blank"
    if len(head) >= 16384 and entropy(head) > 7.9: return "random"     # VeraCrypt header, or leftover random data
    return "other"


def vol(scheme="none", device="", locked=None, **kw):
    v = {"scheme": scheme, "device": device, "locked": locked, "open_as": "", "uuid": "", "tpm": False,
         "recovery_key": None, "os_volume": False, "notes": [], "error": "", "children": []}
    v.update(kw)
    return v


def _unescape(name):
    """lsblk -r writes odd characters as \\xNN (a dash in a mapper name becomes \\x2d)."""
    return re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), name)


def _lsblk_dev(name, type_):
    """The device path for one lsblk row: LVM, encryption and multipath live under /dev/mapper, the rest under /dev."""
    return ("/dev/mapper/" if type_ in ("lvm", "crypt", "mpath", "dm") else "/dev/") + _unescape(name)


def _kv(text):
    out = {}
    for line in text.splitlines():
        if "=" in line:
            k, _, val = line.partition("="); out[k.strip()] = val.strip().strip('"')
    return out


def linux_resolve(volume, run=run):
    """A folder, mount point or device -> the block device behind it."""
    if volume.startswith("/dev/"): return volume
    rc, out, _ = run(["findmnt", "-n", "-o", "SOURCE", "-T", volume], timeout=15)
    src = out.strip().splitlines()[0] if rc == 0 and out.strip() else ""
    return re.sub(r"\[.*\]$", "", src) or volume


def _luks_tpm(dev, run=run):
    rc, dump, _ = run(["cryptsetup", "luksDump", dev], timeout=30)
    return bool(re.search(r"systemd-tpm2|clevis|tpm2", dump, re.I)) if rc == 0 else False


def detect_linux(volume, run=run, read=read_raw):
    dev = linux_resolve(volume, run)
    if not os.path.exists(dev) and not dev.startswith("/dev/"):
        return vol("unknown", dev, error="not found")
    # an already-open mapping (/dev/mapper/x, /dev/dm-N), maybe with LVM or RAID on top: look at what it sits on
    rc, out, _ = run(["lsblk", "-s", "-n", "-r", "-o", "NAME,TYPE,FSTYPE", dev], timeout=15)
    rows = [l.split(" ") + ["", "", ""] for l in out.splitlines() if l.strip()] if rc == 0 else []
    crypt = [i for i, r in enumerate(rows) if r[1] == "crypt"]
    if crypt:
        for r in rows[crypt[0] + 1:]:
            fst = r[2].lower()
            if fst in ("crypto_luks", "bitlocker"):
                under = "/dev/" + _unescape(r[0])
                v = vol("luks" if fst == "crypto_luks" else "bitlocker", under, locked=False, open_as=dev)
                if fst == "crypto_luks":
                    v["tpm"] = _luks_tpm(under, run)
                    rc2, u, _ = run(["cryptsetup", "luksUUID", under], timeout=15)
                    v["uuid"] = u.strip() if rc2 == 0 else ""
                else:
                    v["recovery_key"] = bitlocker_has_recovery(under, run)
                return v
        return vol("luks", dev, locked=False, open_as=dev, notes=["an open encrypted mapping"], plain=True)
    rc, out, _ = run(["blkid", "-p", "-o", "export", dev], timeout=30)
    if rc == 124:                                # the disk doesn't answer: don't keep reading it
        return vol("unknown", dev, error="not responding")
    info = _kv(out) if rc in (0, 2) else {}
    typ = info.get("TYPE", "").lower()
    head = read(dev)
    sig = raw_signature(head)
    if typ == "crypto_luks" or sig == "luks" or (typ == "" and have("cryptsetup") and run(["cryptsetup", "isLuks", dev], timeout=15)[0] == 0):
        v = vol("luks", dev, uuid=info.get("UUID", ""))
        v["locked"], v["open_as"] = _linux_open_child(dev, run)
        v["tpm"] = _luks_tpm(dev, run)
        return v
    if typ == "bitlocker" or sig == "bitlocker":
        v = vol("bitlocker", dev, uuid=info.get("UUID", ""))
        v["locked"], v["open_as"] = _linux_open_child(dev, run)
        if v["locked"] and _dislocker_mount(dev, run):
            v["locked"], v["open_as"] = False, os.path.join(_dislocker_mount(dev, run), "dislocker-file")
        v["recovery_key"] = bitlocker_has_recovery(dev, run)
        return v
    if typ:
        return vol("none", dev)
    if info.get("PTTYPE"):                       # a whole disk: boot and layout changes also concern its partitions
        return vol("none", dev, children=linux_children(dev, run))
    if head is None:
        return vol("unknown", dev, error="unreadable")
    if sig == "random":
        return vol("veracrypt", dev, locked=None, notes=["no file system, and the start looks like random data"])
    return vol("none", dev, notes=["no file system recognised"])


def linux_children(dev, run=run):
    """The encrypted partitions (and LVM or RAID volumes) on a whole disk, by what blkid's database says; no disk reads."""
    rc, out, _ = run(["lsblk", "-n", "-r", "-o", "NAME,TYPE,FSTYPE", dev], timeout=15)
    kids = []
    for line in out.splitlines()[1:] if rc == 0 else []:
        p = line.split(" ") + ["", ""]
        if p[2].lower() in ("crypto_luks", "bitlocker"): kids.append(_lsblk_dev(p[0], p[1]))
    return list(dict.fromkeys(kids))


def _linux_open_child(dev, run=run):
    """(locked?, mapper path) for a LUKS/BitLocker partition on Linux."""
    rc, out, _ = run(["lsblk", "-n", "-r", "-o", "NAME,TYPE", dev], timeout=15)
    for line in out.splitlines()[1:] if rc == 0 else []:
        p = line.split()
        if len(p) >= 2 and p[1] == "crypt":
            return False, "/dev/mapper/" + _unescape(p[0])
    return True, ""


def _dislocker_dir(dev):
    return os.path.join("/run/unbrick", "bitlocker-" + (re.sub(r"[^A-Za-z0-9_-]", "", os.path.basename(dev)) or "disk"))


def _dislocker_mount(dev, run=run):
    m = _dislocker_dir(dev)
    return m if os.path.isfile(os.path.join(m, "dislocker-file")) else ""


def bitlocker_has_recovery(dev, run=run):
    """True / False / None (couldn't tell): does this BitLocker disk have a 48-digit recovery key protector?"""
    rc, out, _ = run(["cryptsetup", "bitlkDump", dev], timeout=30)
    if rc == 0 and out:
        return bool(re.search(r"recovery passphrase", out, re.I))
    rc, out, _ = run(["dislocker-metadata", "-V", dev], timeout=30)
    if rc == 0 and out:
        return bool(re.search(r"recovery (password|passphrase)", out, re.I))
    return None


def detect_mac(volume, run=run, read=read_raw):
    rc, out, _ = run(["diskutil", "info", "-plist", volume], timeout=30)
    try: info = plistlib.loads(out.encode()) if rc == 0 and out.strip() else {}
    except Exception: info = {}
    if not info:
        return vol("unknown", volume, error="not found")
    dev = "/dev/" + info.get("DeviceIdentifier", volume.replace("/dev/", ""))
    if info.get("FilesystemType") == "apfs" or info.get("APFSContainerReference"):
        fv, locked = bool(info.get("FileVault")), bool(info.get("Locked"))
        proper = info.get("EncryptionThisVolumeProper")
        if not fv and not locked and proper is False:
            return vol("none", dev, notes=["only the Mac's own hardware encryption"])
        if fv or locked or proper:
            return vol("filevault" if fv else "apfs-encrypted", dev, locked=locked, os_volume=info.get("MountPoint") in ("/", "/System/Volumes/Data"))
        return vol("none", dev)
    if info.get("CoreStorageEncrypted") or info.get("CoreStorageLVFRole"):
        return vol("filevault", dev, locked=not info.get("MountPoint"), notes=["older FileVault (Core Storage)"])
    if info.get("WholeDisk") and info.get("Content", "") in ("GUID_partition_scheme", "FDisk_partition_scheme",
                                                             "Apple_partition_scheme"):
        return vol("none", dev, children=mac_children(dev, run))
    # a Windows or Linux disk plugged into the Mac: only its first bytes can tell
    sig = raw_signature(read("/dev/r" + dev[5:]) if dev.startswith("/dev/disk") else read(dev))
    if sig is None and not info.get("FilesystemType"):
        return vol("unknown", dev, error="unreadable")
    if sig in ("luks", "bitlocker"):
        return vol(sig, dev, locked=True, notes=["this Mac can't unlock it"])
    if sig == "random" and not info.get("FilesystemType") and not info.get("WholeDisk"):
        return vol("veracrypt", dev, locked=None, notes=["no file system, and the start looks like random data"])
    return vol("none", dev)


def mac_children(dev, run=run):
    rc, out, _ = run(["diskutil", "list", "-plist", dev], timeout=30)
    try: pl = plistlib.loads(out.encode()) if rc == 0 and out.strip() else {}
    except Exception: pl = {}
    kids = []
    for d in pl.get("AllDisksAndPartitions", []):
        for p in d.get("Partitions", []) + d.get("APFSVolumes", []):
            if p.get("DeviceIdentifier"): kids.append("/dev/" + p["DeviceIdentifier"])
    return kids


def mac_crypto_users(dev, run=run):
    rc, out, _ = run(["diskutil", "apfs", "listCryptoUsers", "-plist", dev], timeout=30)
    try: users = plistlib.loads(out.encode()).get("Users", []) if rc == 0 else []
    except Exception: users = []
    return [u.get("APFSCryptoUserUUID") for u in users if u.get("APFSCryptoUserUUID")]


def detect(volume, run=run, read=read_raw, os_name=None):
    os_name = os_name or OS
    try:
        if os_name == "Darwin": return detect_mac(volume, run, read)
        if os_name == "Linux": return detect_linux(volume, run, read)
    except Exception as e:                       # detection must never crash a repair run
        _log(f"detect {volume}: {type(e).__name__}: {e}")
    return vol("unknown", volume, error="could not check")


# ---------------------------------------------------------------- unlocking
def _map_name(dev):
    return "unbrick-" + re.sub(r"[^A-Za-z0-9_-]", "", os.path.basename(dev))[:40]


# dislocker asks for a recovery key only on a terminal of its own, so this small separate program gives it one: the key comes in
# on standard input and is typed when dislocker asks. What dislocker prints is thrown away, because it repeats the key.
TYPE_KEY = r"""
import os, pty, select, sys
key = sys.stdin.buffer.read(); pid, fd = pty.fork()
if pid == 0:
    try: os.execvp(sys.argv[1], sys.argv[1:])
    except OSError: os._exit(127)
seen = b""
while True:
    try: got = os.read(fd, 4096)
    except OSError: break
    if not got: break
    if key:
        seen += got
        if b"password" in seen.lower(): os.write(fd, key); key = b""
s = os.waitpid(pid, 0)[1]; sys.exit(os.WEXITSTATUS(s) if os.WIFEXITED(s) else 1)
"""


def unlock(v, key, run=run, os_name=None):
    """Try to unlock with this key. Returns (device to repair, "") or ("", plain-English problem)."""
    s, dev = v["scheme"], v["device"]
    data = key.encode("utf-8", "surrogateescape")
    if s == "luks":
        if not have("cryptsetup"): return "", "the unlock tool (cryptsetup) isn't on this system"
        name = _map_name(dev)
        rc, _, _ = run(["cryptsetup", "open", "--type", "luks", "--key-file=-", dev, name], data=data, secret=key, timeout=180)
        if rc == 0:
            undo_note(f"{dev} unlocked as /dev/mapper/{name} for a repair", f"sudo cryptsetup close {name}")
            return "/dev/mapper/" + name, ""
        return "", "That passphrase didn't unlock it." if rc == 2 else "It couldn't be unlocked right now."
    if s == "bitlocker":
        if (os_name or OS) == "Darwin": return "", "a Mac can't unlock BitLocker disks"
        name = _map_name(dev)
        if have("cryptsetup"):
            rc, _, _ = run(["cryptsetup", "bitlkOpen", "--key-file=-", dev, name], data=data, secret=key, timeout=180)
            if rc == 0:
                undo_note(f"{dev} (BitLocker) unlocked as /dev/mapper/{name} for a repair", f"sudo cryptsetup close {name}")
                return "/dev/mapper/" + name, ""
            if rc == 2: return "", "That key didn't unlock it."
        if have("dislocker"):                    # older rescue systems. -p and -u with nothing after them: it asks for the key
            m = _dislocker_dir(dev)
            try: os.makedirs(m, mode=0o700, exist_ok=True)
            except OSError: return "", "It couldn't be unlocked right now."
            if re.fullmatch(r"[\d-]{48,55}", key):
                rc, _, _ = run([sys.executable or "python3", "-I", "-S", "-c", TYPE_KEY, "dislocker", "-V", dev, "-p", "--", m],
                               data=data, secret=key, timeout=180, shown=f"dislocker -V {dev} -p -- {m}")
            else: rc, _, _ = run(["dislocker", "-V", dev, "-u", "--", m], data=data + b"\n", secret=key, timeout=180)
            if rc == 0 and os.path.isfile(os.path.join(m, "dislocker-file")):
                undo_note(f"{dev} (BitLocker) unlocked at {m} for a repair", f"sudo umount {m}")
                return os.path.join(m, "dislocker-file"), ""
            return "", "It couldn't be unlocked right now." if rc in (124, 126, 127) else "That key didn't unlock it."
        return "", "this system has no BitLocker unlock tool (cryptsetup 2.3 or newer, or dislocker)"
    if s in ("filevault", "apfs-encrypted"):
        base = ["diskutil", "apfs", "unlockVolume", dev, "-nomount", "-stdinpassphrase"]
        rc, _, _ = run(base, data=data, secret=key, timeout=180)
        if rc != 0:                                  # try each of the volume's users (incl. the recovery key's own)
            for u in mac_crypto_users(dev, run):
                rc, _, _ = run(base + ["-user", u], data=data, secret=key, timeout=180)
                if rc == 0: break
        if rc == 0:
            undo_note(f"{dev} unlocked for a repair", f"diskutil apfs lockVolume {dev}")
            _remember(dev)
            return dev, ""
        return "", "That password or key didn't unlock it."
    return "", "Unbrick can't unlock this kind of encryption"


STATE = "/var/run/unbrick-unlocked"              # Mac: volumes the gate unlocked (device names only, no secrets)


def _remember(dev, forget=False):
    try:
        have_ = set(open(STATE).read().split()) if os.path.isfile(STATE) else set()
        have_ = (have_ - {dev}) if forget else (have_ | {dev})
        fd = os.open(STATE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f: f.write("\n".join(sorted(have_)) + "\n")
    except OSError:
        pass


def _remembered(dev):
    try: return os.path.isfile(STATE) and os.stat(STATE).st_uid == 0 and dev in open(STATE).read().split()
    except OSError: return False


def lock(device, run=run, os_name=None):
    """Close only what Unbrick opened: mapper names unbrick-..., our own dislocker mounts, and (Mac) volumes the gate
    itself unlocked. Names are matched exactly, so a path like /dev/mapper/unbrick-x/../other is refused."""
    m = re.fullmatch(r"/dev/mapper/(unbrick-[A-Za-z0-9_-]{1,48})", device or "")
    if m:
        for _ in range(5):                       # just after a repair the system may still be looking at it: retry
            if have("udevadm"): run(["udevadm", "settle", "--timeout=10"], timeout=15)
            if run(["cryptsetup", "close", m.group(1)])[0] == 0: return True
            time.sleep(1)
        return False
    m = re.fullmatch(r"(/run/unbrick/bitlocker-[A-Za-z0-9_-]+)(/dislocker-file)?", device or "")
    if m:
        return run(["umount", m.group(1)])[0] == 0
    if (os_name or OS) == "Darwin" and re.fullmatch(r"/dev/disk\d+s\d+", device or "") and _remembered(device):
        if run(["diskutil", "apfs", "lockVolume", device])[0] == 0:
            _remember(device, forget=True); return True
    return False


# ---------------------------------------------------------------- the gate
def kind_of(repair_kind):
    k = (repair_kind or "").strip().lower()
    for kind, words in KINDS.items():
        if k in words: return kind
    return "disk"                                 # unknown repairs get the most careful treatment


def encryption_gate(volume, repair_kind, mode=None, key_stdin=False, json_mode=False, confirmed=False, run=run,
                    read=read_raw, os_name=None, talk=None, tries=3):
    """Call before any repair. Returns a Gate: verdict proceed | skip (with .reason) | unlocked (.device = what to repair).
    Never raises: if anything goes wrong the answer is skip, with a plain reason."""
    if kind_of(repair_kind) == "read":           # copying or looking: no need to touch (or hammer) the disk at all
        dev = volume
        if (os_name or OS) == "Linux" and not volume.startswith("/dev/"):
            try: dev = linux_resolve(volume, run)
            except Exception: dev = volume
        return Gate(PROCEED, "", dev, "unknown")
    try:
        return _gate(volume, repair_kind, mode, key_stdin, json_mode, confirmed, run, read, os_name, talk, tries)
    except Exception as e:
        _log(f"gate {volume} {repair_kind}: {type(e).__name__}: {e}")
        return Gate(SKIP, f"Unbrick couldn't check whether {volume} is encrypted, so the repair was skipped to be safe.",
                    volume, "unknown")


def _gate(volume, repair_kind, mode, key_stdin, json_mode, confirmed, run, read, os_name, talk, tries, depth=0):
    mode = (mode or os.environ.get("MODE") or "ask").lower()
    if mode not in ("auto", "ask", "scan"): mode = "ask"
    kind = kind_of(repair_kind)
    talk = talk or Talk(mode, key_stdin, json_mode, confirmed)
    os_name = os_name or OS
    if os_name == "Windows":
        return _windows_gate(volume, kind, mode, key_stdin, confirmed, run)
    v = detect(volume, run, read, os_name)
    s, dev, name = v["scheme"], v["device"] or volume, NAMES.get(v["scheme"], v["scheme"])
    notes = []
    G = lambda verdict, reason="", device=None, **kw: Gate(verdict, reason, device if device is not None else (v["open_as"] or dev), s, notes=notes, **kw)

    if kind == "read":
        return G(PROCEED, device=dev)
    if s == "none" and v["children"] and kind in ("boot", "firmware", "disk") and depth == 0:
        # a whole disk: a boot or layout change also concerns the encrypted partitions on it
        for child in v["children"]:
            known = detect(child, run, read, os_name)["scheme"]
            if known == "none" or (known == "unknown" and os_name == "Darwin"):
                continue                         # only encrypted partitions change the answer (Linux lists only those, so
                                                 # one that can't be read is still encrypted: the gate below says no)
            g = _gate(child, kind, mode, key_stdin, json_mode, confirmed, run, read, os_name, talk, tries, depth + 1)
            notes.extend(g.notes)
            if g.verdict == SKIP:
                return G(SKIP, f"{dev} holds an encrypted partition ({child}): {g.reason}", device=dev)
        return G(PROCEED, device=dev)
    if s == "none":
        return G(PROCEED, device=dev)
    if s == "unknown":
        if kind == "fs":
            return G(PROCEED, device=dev)        # file system tools refuse a locked disk by themselves
        return G(SKIP, f"Unbrick couldn't check whether {volume} is encrypted, so the {WORDS[kind]} wasn't made. "
                       "Run it again with administrator rights.")
    if s == "veracrypt":
        return G(SKIP, f"{dev} has no file system Unbrick recognises and looks like it may be VeraCrypt-encrypted "
                       "(or simply unformatted), so it was left untouched. If it's VeraCrypt: open VeraCrypt, mount it "
                       "with your password, and repair the mounted drive instead.")
    if mode == "scan":                           # scan only: never a reason to go ahead with a change on encrypted disks
        if kind == "fs" and not v["locked"]:
            return G(PROCEED)
        return G(SKIP, f"{dev} is locked ({name}): it can be checked once it's unlocked" if v["locked"] and kind == "fs"
                 else f"{dev} is encrypted ({name}); in scan-only mode no {WORDS[kind]} is made.")

    # LUKS: a safety copy of the header before any change
    if s == "luks" and not v.get("plain"):
        path, why = luks_header_backup(v["device"], v["uuid"], run)
        if not path:
            return G(SKIP, f"{dev} is encrypted (LUKS) and {why}, so nothing was changed.")
        notes.append(f"Safety copy of {v['device']}'s encryption header saved to the stick (Backups/encryption/{os.path.basename(path)}).")

    # boot, firmware and disk-layout changes
    if kind in ("boot", "firmware", "disk"):
        if s == "bitlocker":
            have_key = v.get("recovery_key")
            q = (f"{dev} is a Windows disk locked with BitLocker. Changing the {'firmware' if kind == 'firmware' else 'boot setup'} "
                 "from outside Windows can make it ask for the 48-digit recovery key at the next start. "
                 "Do you have that key (aka.ms/myrecoverykey, on paper or from IT)?")
            if have_key is False:
                return G(SKIP, f"{dev} is locked with BitLocker and has no recovery key, so the {WORDS[kind]} was not made: "
                               "start Windows and make the change there (Unbrick pauses BitLocker for one restart first).")
            talk.show(KEY_HELP["bitlocker"][2:])
            if talk.yes(q):
                return G(PROCEED, device=dev)
            return G(SKIP, f"{dev} is locked with BitLocker, and a {WORDS[kind]} from outside Windows could make it ask for "
                           "the recovery key, so it wasn't made. Have the key ready (aka.ms/myrecoverykey) and run this "
                           "again choosing 'ask me before each fix', or make the change from Windows.")
        if s == "luks" and v["tpm"] and kind in ("boot", "firmware"):
            if talk.yes(f"{dev} unlocks itself with this computer's security chip (TPM). After a {WORDS[kind]} it may ask "
                        "for its passphrase once. Do you know the passphrase or have a recovery key?"):
                return G(PROCEED)
            return G(SKIP, f"{dev} unlocks with the security chip (TPM), and after a {WORDS[kind]} it may ask for its "
                           "passphrase once. The change wasn't made: make sure you know the passphrase, then run again "
                           "choosing 'ask me before each fix'.")
        if v["locked"] and kind == "disk":
            return G(SKIP, f"{dev} is locked ({name}), so its size and layout weren't changed. Unlock it first.")
        if s in ("filevault", "apfs-encrypted") and kind in ("boot", "firmware"):
            notes.append("FileVault stays on during firmware and boot updates; the Mac will ask for a password at the next start.")
        return G(PROCEED, device=dev)

    # file system repairs need the disk unlocked
    if not v["locked"]:
        if v["open_as"]: notes.append(f"{dev} is encrypted and already unlocked: repairing {v['open_as']}.")
        return G(PROCEED)
    if (s == "bitlocker" and os_name == "Darwin") or "this Mac can't unlock it" in v["notes"]:
        return G(SKIP, f"{dev} is encrypted ({name}) and a Mac can't unlock it. Repair it on a "
                       f"{'Windows PC' if s == 'bitlocker' else 'Linux computer'}, or start a PC from the stick's rescue system.")
    help_ = KEY_HELP.get(s, KEY_HELP["apfs-encrypted"])
    talk.show(help_)
    problem = ""
    for _ in range(max(1, tries)):
        key = talk.key("Recovery key or passphrase")
        if not key:
            break
        candidates = [key]
        if s == "bitlocker":
            k2, problem = bitlocker_key_shape(key)
            if not k2:
                talk.tell(problem); continue
            candidates = [k2]
        elif s == "filevault" and filevault_key_shape(key) != key:
            candidates.append(filevault_key_shape(key))
        talk.tell("Unlocking... (this can take a minute)")
        out = ""
        for c in candidates:
            out, problem = unlock(v, c, run, os_name)
            if out: break
        key = candidates = None
        if out:
            notes.append(f"{dev} unlocked with the key you typed (the key was not saved).")
            return G(UNLOCKED, device=out)
        talk.tell(problem)
    if key_stdin and problem:                    # the person is looking at the app's key box: just say why
        return G(SKIP, f"{dev} is still locked. {problem} Your files are untouched.", needs_key=True, help_=help_)
    return G(SKIP, f"{dev} is locked ({name}), so the {WORDS[kind]} was skipped. "
                   + (problem + " " if problem else "") + "Your files are untouched: run this again once you have the key.",
             needs_key=True, help_=help_)


def _windows_gate(volume, kind, mode, key_stdin, confirmed=False, run=run):
    """On Windows the PowerShell version does the work (it knows BitLocker from the inside)."""
    ps1 = os.path.join(HERE, "encryption.ps1")
    cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps1, "-Gate", "-Volume", volume,
           "-RepairKind", kind, "-Mode", mode, "-Json"] + (["-KeyStdin"] if key_stdin else []) + (["-Confirmed"] if confirmed else [])
    key = read_stdin_line() if key_stdin else None
    data = (key + "\n").encode("utf-8", "surrogateescape") if key is not None else None
    rc, out, _ = run(cmd, data=data, timeout=600, secret=key)
    key = data = None
    try:
        j = json.loads(out.strip().splitlines()[-1])
        return Gate(j.get("verdict", SKIP), j.get("reason", ""), j.get("device", volume), j.get("scheme", "unknown"),
                    j.get("needs_key", False), j.get("notes"), j.get("help"))
    except (ValueError, IndexError, AttributeError):
        return Gate(SKIP, f"Unbrick couldn't check whether {volume} is encrypted, so the repair was skipped to be safe.", volume, "unknown")


# ---------------------------------------------------------------- status listing
def status(volume=None, run=run, read=read_raw, os_name=None):
    """One line per encrypted disk. Raises if the system won't list its disks: that is "couldn't check", never "none"."""
    os_name = os_name or OS
    vols, names, kinds = [], {}, {}
    if volume:
        vols = [volume]
    elif os_name == "Linux":
        rc, out, _ = run(["lsblk", "-n", "-r", "-o", "NAME,TYPE,FSTYPE"], timeout=30)
        if rc != 0: raise OSError("lsblk failed")
        for l in out.splitlines():
            p = l.split(" ") + ["", ""]
            if p[2].lower() in ("crypto_luks", "bitlocker"):
                d = _lsblk_dev(p[0], p[1])
                vols.append(d); kinds[d] = "luks" if p[2].lower() == "crypto_luks" else "bitlocker"
    elif os_name == "Darwin":
        rc, out, _ = run(["diskutil", "apfs", "list", "-plist"], timeout=60)
        try: pl = plistlib.loads(out.encode()) if rc == 0 else None
        except Exception: pl = None
        if pl is None: raise OSError("diskutil failed")
        for c in pl.get("Containers", []):
            by_role = {r: vv for vv in c.get("Volumes", []) for r in vv.get("Roles") or []}
            for vv in c.get("Volumes", []):
                roles = set(vv.get("Roles") or [])
                # one Mac disk is several volumes: list it once, by the name people see, without macOS's helper volumes
                if roles & {"VM", "Preboot", "Recovery", "Update", "xART", "Hardware"} or ("System" in roles and "Data" in by_role): continue
                if vv.get("FileVault") or vv.get("Locked"):
                    vols.append(vv.get("DeviceIdentifier", ""))
                    names[vols[-1]] = (by_role.get("System", vv) if "Data" in roles else vv).get("Name") or ""
        if not vols: vols = ["/"]                # an older Mac's FileVault (Core Storage) isn't in that list
    rows = []
    for x in dict.fromkeys(vols):
        v = detect(x, run, read, os_name)
        if v["scheme"] == "none": continue
        if v["scheme"] == "unknown" and x in kinds:        # not allowed to read the disk itself, but the system knows this much
            v = vol(kinds[x], x, locked=_linux_open_child(x, run)[0])
        where = v["device"] or x
        if names.get(x): where = f"{names[x]} ({where})"
        if v["scheme"] == "unknown":
            rows.append(f"{where}: couldn't be checked"); continue
        state = {True: "locked", False: "unlocked", None: "can't tell"}[v["locked"]]
        rows.append(f"{where}: {NAMES.get(v['scheme'], v['scheme'])}, {state}"
                    + (", has a recovery key" if v.get("recovery_key") else "")
                    + (", unlocks with the security chip (TPM)" if v.get("tpm") else ""))
    return rows


COULD_NOT_CHECK = "Couldn't check the disks for encryption this time. Run it again as administrator."


def summary(rows):
    """The last line: what was found and the one thing to do next."""
    if rows is None: return COULD_NOT_CHECK
    if not rows: return "No encrypted disks found."
    n = len(rows); disks = "disk" if n == 1 else "disks"
    if any(r.endswith("couldn't be checked") for r in rows):
        return "Not every disk could be checked. Run it again as administrator."
    if any(", locked" in r for r in rows):
        return "A locked disk is not a fault: the files are safe. Unlock it with its own password or recovery key before repairing it."
    if any("can't tell" in r for r in rows):
        return "Unbrick leaves a disk it can't recognise alone. If it's VeraCrypt, open it in VeraCrypt."
    return (f"{n} encrypted {disks}, unlocked and working as normal. "
            "Make sure the recovery key or password is also written down, away from this computer.")


def windows_status(run=run):
    """encryption.ps1 knows BitLocker from the inside and already ends with its own summary."""
    rc, out, _ = run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(HERE, "encryption.ps1"), "-Status"], timeout=180)
    return [l.rstrip() for l in out.splitlines() if l.strip()] if rc == 0 and out.strip() else [COULD_NOT_CHECK]


def main(argv):
    mode, a, flags, skip = None, [], [], False
    for i, x in enumerate(argv):
        if skip: skip = False; continue
        if x == "--mode":
            mode = argv[i + 1] if i + 1 < len(argv) else None; skip = True
        elif x.startswith("--mode="): mode = x.split("=", 1)[1]
        elif x.startswith("--"): flags.append(x)
        else: a.append(x)
    json_mode = "--json" in flags
    if OS == "Windows" and a[:1] == ["status"]:
        print("Looking for encrypted disks...", flush=True)
        for l in windows_status(): print(l)
        return 0
    if OS == "Windows" and a and a[0] != "gate":
        print("On Windows use encryption.ps1."); return 1
    if a[:1] == ["gate"] and len(a) >= 3:
        try:
            r = encryption_gate(a[1], a[2], mode=mode, key_stdin="--key-stdin" in flags, json_mode=json_mode,
                                confirmed="--confirmed" in flags)
        except Exception as e:                   # never a traceback on screen
            _log(f"gate {a[1]} {a[2]}: {type(e).__name__}: {e}")
            r = Gate(SKIP, f"Unbrick couldn't check whether {a[1]} is encrypted, so the repair was skipped to be safe.", a[1], "unknown")
        if json_mode:
            print(json.dumps(r.as_dict()))
        else:
            for n in r.notes: print(n)
            print(r.reason if r.verdict == SKIP else r.device)
        return EXIT[r.verdict]
    if a[:1] == ["status"]:
        print("Looking for encrypted disks...", flush=True)
        try: rows = status(a[1] if len(a) > 1 else None)
        except Exception as e:
            _log(f"status: {type(e).__name__}: {e}"); rows = None
        for r in rows or []: print(r)
        print(f"{a[1]}: not encrypted." if rows == [] and len(a) > 1 else summary(rows))
        return 0
    if a[:1] == ["lock"] and len(a) == 2:
        ok = lock(a[1])
        print(f"{a[1]} locked again." if ok else f"{a[1]} was left as it is (Unbrick only locks what it unlocked).")
        return 0 if ok else 1
    print(__doc__.split("\n\n")[2] if len(__doc__.split("\n\n")) > 2 else __doc__)
    return 1


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        print("Stopped. Nothing was changed."); sys.exit(10)
