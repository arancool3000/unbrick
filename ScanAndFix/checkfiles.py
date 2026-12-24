#!/usr/bin/env python3
"""Check installed system files against what their package shipped (Debian, Ubuntu, Raspberry Pi OS).

  python3 checkfiles.py                    contents: files that are missing or whose contents changed
  python3 checkfiles.py --perms            permissions: system files and folders whose access rights were broken
  python3 checkfiles.py --perms --fix [--backup FILE] [--stick DIR] [--download]
                                           put the right permissions back (the old ones are saved to FILE first)

Contents: finds what a failing SD card or a tampering virus leaves behind. Needs nothing installed: dpkg keeps
the fingerprints itself. Output matches debsums, so the repair step can read either:
  debsums: missing file /usr/bin/nano (from nano package)
  debsums: changed file /usr/bin/xxd (from xxd package)
Config files (/etc) are skipped on purpose: people are meant to edit those.

Permissions: dpkg --verify only compares contents, so access rights are compared with the package's own file
list (the .deb archive, from the stick's prepared copies or the computer's download cache) where one is
available, and with the rules every Debian system follows where it isn't: system files are never writable by
everyone, programs in bin folders can be run, admin tools keep their special bit, and nothing under /usr or
/etc belongs to a normal user. Only clear breakage is changed; anything uncertain is reported and left alone.
Lines start with "perms:" (a problem) or "FIXED:" (put right).
"""
import fnmatch, glob, hashlib, os, shlex, stat, subprocess, sys, tarfile, tempfile

INFO = "/var/lib/dpkg/info"
DPKG_CFG = ["/etc/dpkg/dpkg.cfg", "/etc/dpkg/dpkg.cfg.d/*"]


def out(t):
    try:
        print(t, flush=True)
    except (BrokenPipeError, OSError):
        pass


def note(t):
    try:
        print(t, file=sys.stderr, flush=True)
    except (BrokenPipeError, OSError):
        pass


def read_lines(path):
    try:
        with open(path, errors="replace") as f:
            return f.read().splitlines()
    except OSError:
        return []


# ---------------------------------------------------------------- contents (the original check)
def md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def diverted_paths():
    # Files another package has officially taken over ("diverted"): their original fingerprint no longer applies.
    # The diversions file is triplets of lines: the path, where the original went, and the package that took it.
    d = set(); lines = read_lines("/var/lib/dpkg/diversions")
    for i in range(0, len(lines) - 2, 3):
        d.add(lines[i]); d.add(lines[i + 1])
    return d


def left_out_rules():
    """dpkg's own list of files never to install (small systems leave out manuals and translations on purpose)."""
    rules = []
    for pat in DPKG_CFG:
        for c in sorted(glob.glob(pat)):
            for line in read_lines(c):
                k, _, v = line.strip().partition("="); k = k.strip().lstrip("-")
                if k in ("path-exclude", "path-include"): rules.append((k == "path-exclude", v.strip().strip("\"'")))
    return rules


def left_out(path, rules):
    r = False
    for exclude, pat in rules:       # as in dpkg: the last rule that matches decides
        if fnmatch.fnmatchcase(path, pat): r = exclude
    return r


def check_contents():
    conf = set(); rules = left_out_rules()
    for c in glob.glob(f"{INFO}/*.conffiles"):
        conf.update(l.strip().split(" ")[0] for l in read_lines(c) if l.strip())
    diverted = diverted_paths()
    bad = checked = 0
    for sums in sorted(glob.glob(f"{INFO}/*.md5sums")):
        pkg = os.path.basename(sums)[:-8].split(":")[0]
        for line in read_lines(sums):
            parts = line.split("  ", 1)
            if len(parts) != 2: continue
            want, rel = parts; path = "/" + rel
            if path in conf or path in diverted: continue
            checked += 1
            if not os.path.lexists(path):
                if rules and left_out(path, rules): continue
                out(f"debsums: missing file {path} (from {pkg} package)"); bad += 1
            elif os.path.isfile(path) and not os.path.islink(path):
                try:
                    if md5(path) != want:
                        out(f"debsums: changed file {path} (from {pkg} package)"); bad += 1
                except OSError:
                    out(f"debsums: unreadable file {path} (from {pkg} package)"); bad += 1
    note(f"checked {checked} files, {bad} problems")
    return 0


# ---------------------------------------------------------------- permissions
SCAN_ROOTS = ("/usr/", "/etc/", "/bin/", "/sbin/", "/lib/", "/lib64/", "/boot/")
BIN_DIRS = ("/usr/bin/", "/usr/sbin/", "/bin/", "/sbin/", "/usr/local/bin/", "/usr/local/sbin/")

# Paths every Debian-family system sets the same way. (allowed modes, mode to restore, owner uid)
# Group is never forced here: it differs between systems (shadow, ssl-cert, crontab...).
TABLE = {
    "/":                  ({0o755}, 0o755, 0),
    "/etc":               ({0o755}, 0o755, 0),
    "/usr":               ({0o755}, 0o755, 0),
    "/usr/bin":           ({0o755}, 0o755, 0),
    "/usr/sbin":          ({0o755}, 0o755, 0),
    "/usr/lib":           ({0o755}, 0o755, 0),
    "/usr/share":         ({0o755}, 0o755, 0),
    "/var":               ({0o755}, 0o755, 0),
    "/var/lib":           ({0o755}, 0o755, 0),
    "/var/log":           ({0o755, 0o775}, 0o755, 0),
    "/boot":              ({0o755, 0o700}, 0o755, 0),
    "/tmp":               ({0o1777}, 0o1777, 0),
    "/var/tmp":           ({0o1777}, 0o1777, 0),
    "/dev/shm":           ({0o1777}, 0o1777, 0),
    "/root":              ({0o700, 0o750, 0o755}, 0o700, 0),
    "/home":              ({0o755, 0o751, 0o711}, 0o755, 0),
    "/etc/passwd":        ({0o644}, 0o644, 0),
    "/etc/group":         ({0o644}, 0o644, 0),
    "/etc/hosts":         ({0o644}, 0o644, 0),
    "/etc/nsswitch.conf": ({0o644}, 0o644, 0),
    "/etc/ld.so.cache":   ({0o644}, 0o644, 0),
    "/etc/shadow":        ({0o640, 0o600, 0o400, 0o000}, 0o640, 0),
    "/etc/gshadow":       ({0o640, 0o600, 0o400, 0o000}, 0o640, 0),
    "/etc/sudoers":       ({0o440}, 0o440, 0),
    "/etc/sudoers.d":     ({0o750, 0o755}, 0o750, 0),
    "/etc/ssl/private":   ({0o700, 0o710}, 0o700, 0),
    "/etc/ssh":           ({0o755}, 0o755, 0),
    "/usr/bin/sudo":      ({0o4755, 0o4111, 0o4711}, 0o4755, 0),
    "/usr/bin/su":        ({0o4755}, 0o4755, 0),
    "/usr/bin/passwd":    ({0o4755}, 0o4755, 0),
    "/usr/bin/mount":     ({0o4755}, 0o4755, 0),
    "/usr/bin/umount":    ({0o4755}, 0o4755, 0),
    "/usr/bin/newgrp":    ({0o4755}, 0o4755, 0),
    "/usr/bin/gpasswd":   ({0o4755}, 0o4755, 0),
    "/usr/bin/chsh":      ({0o4755}, 0o4755, 0),
    "/usr/bin/chfn":      ({0o4755}, 0o4755, 0),
    "/usr/bin/pkexec":    ({0o4755}, 0o4755, 0),
}
# Folders that are meant to be private: never opened up by the "folders must be enterable" rule
# Programs that must never run with admin powers for everyone: a setuid copy of one is a classic backdoor
NEVER_SETUID = {"bash", "dash", "sh", "zsh", "ksh", "fish", "busybox", "python3", "perl", "ruby", "lua", "php", "node",
                "find", "vim", "vi", "nano", "less", "more", "cp", "mv", "chmod", "chown", "env", "awk", "gawk", "mawk",
                "tar", "dd", "tee", "nice", "xargs", "nmap", "socat", "nc", "netcat", "openssl", "gdb", "strace"}
# programs that rightly get their admin bit from a set-up script, so the package archive doesn't show it
OFTEN_SETUID = {"fusermount", "fusermount3", "mount.cifs", "mount.nfs", "mount.ecryptfs_private", "ntfs-3g", "snap-confine", "chrome-sandbox", "bwrap",
                "Xorg.wrap", "ssh-keysign", "ssh-agent", "polkit-agent-helper-1", "dbus-daemon-launch-helper", "pppd", "vmware-user-suid-wrapper", "at", "dumpcap"}
RESTRICTED_DIRS = {"/etc/sudoers.d", "/etc/ssl/private", "/root", "/etc/polkit-1/rules.d",
                   "/usr/share/polkit-1/rules.d", "/etc/cups/ssl", "/etc/ppp/peers", "/etc/chatscripts"}


def statoverrides():
    """dpkg-statoverride entries: the admin (or a package) set these on purpose. path -> (uid, gid, mode)."""
    o = {}
    for line in read_lines("/var/lib/dpkg/statoverride"):
        p = line.split(None, 3)
        if len(p) != 4: continue
        user, group, mode, path = p
        try:
            uid = int(user[1:]) if user.startswith("#") else __import__("pwd").getpwnam(user).pw_uid
        except (KeyError, ValueError): uid = None
        try:
            gid = int(group[1:]) if group.startswith("#") else __import__("grp").getgrnam(group).gr_gid
        except (KeyError, ValueError): gid = None
        try: o[path] = (uid, gid, int(mode, 8))
        except ValueError: pass
    return o


def owners():
    """Every path listed by an installed package under the system folders. path -> package."""
    own = {}
    for lst in glob.glob(f"{INFO}/*.list"):
        pkg = os.path.basename(lst)[:-5].split(":")[0]
        for p in read_lines(lst):
            if p.startswith(SCAN_ROOTS) or p in ("/usr", "/etc", "/bin", "/sbin", "/lib", "/boot"):
                own.setdefault(p, pkg)
    return own


class Debs:
    """File modes as the package archive (.deb) records them, for packages whose archive can be found."""
    def __init__(self, stick, download):
        host = os.uname().nodename
        self.dirs = [d for d in ([os.path.join(stick, "Prepared", host, "debs")] if stick else []) + ["/var/cache/apt/archives"] if os.path.isdir(d)]
        self.download = download; self.cache = {}; self.tmp = None; self.looked = 0

    def version(self, pkg):
        try:
            r = subprocess.run(["dpkg-query", "-W", "-f=${Version}", pkg], capture_output=True, text=True, timeout=20)
            return r.stdout.strip().replace(":", "%3a")
        except (OSError, subprocess.SubprocessError): return ""

    def find(self, pkg):
        ver = self.version(pkg); best = None
        for d in self.dirs:
            for f in glob.glob(os.path.join(d, f"{pkg}_*.deb")):
                if ver and os.path.basename(f).startswith(f"{pkg}_{ver}_"): return f
                best = best or f
        if best or not self.download: return best
        try:
            if self.tmp is None: self.tmp = tempfile.mkdtemp(prefix="unbrick-debs-")
            subprocess.run(["apt-get", "download", "-qq", pkg], cwd=self.tmp, capture_output=True, timeout=120)
            got = glob.glob(os.path.join(self.tmp, f"{pkg}_*.deb"))
            return got[0] if got else None
        except (OSError, subprocess.SubprocessError): return None

    def modes(self, pkg):
        if pkg in self.cache: return self.cache[pkg]
        m = {}
        if self.looked < 60:          # keep a badly broken system from taking forever
            self.looked += 1
            deb = self.find(pkg)
            if deb:
                try:
                    p = subprocess.Popen(["dpkg-deb", "--fsys-tarfile", deb], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                    with tarfile.open(fileobj=p.stdout, mode="r|*") as t:
                        for ti in t:
                            name = "/" + ti.name.lstrip("./") if ti.name not in (".", "./") else "/"
                            m[name.rstrip("/") or "/"] = (ti.mode & 0o7777, ti.uname, ti.gname, ti.isdir())
                    p.wait(timeout=60)
                except (OSError, tarfile.TarError, subprocess.SubprocessError, EOFError): m = {}
        self.cache[pkg] = m
        return m

    def cleanup(self):
        if self.tmp:
            import shutil
            shutil.rmtree(self.tmp, ignore_errors=True)


def uid_of(name):
    try: return __import__("pwd").getpwnam(name).pw_uid
    except (KeyError, TypeError): return None


def gid_of(name):
    try: return __import__("grp").getgrnam(name).gr_gid
    except (KeyError, TypeError): return None


def has_setuid(path):
    try: return bool(os.stat(path).st_mode & 0o4000)
    except OSError: return False


def find_problems(stick, download):
    """Return a list of findings: dict(path, pkg, cur, want, uid, want_uid, gid, want_gid, why, sure)."""
    over = statoverrides(); own = owners(); debs = Debs(stick, download)
    seen = set(); found = []
    paths = sorted(set(own) | set(TABLE))
    for path in paths:
        try: st = os.lstat(path)
        except OSError: continue
        if stat.S_ISLNK(st.st_mode): continue
        key = (st.st_dev, st.st_ino)
        if key in seen: continue
        seen.add(key)
        cur = stat.S_IMODE(st.st_mode); isdir = stat.S_ISDIR(st.st_mode); pkg = own.get(path, "")
        want = cur; want_uid = st.st_uid; want_gid = st.st_gid; why = []; sure = True
        if path in over:
            ou, og, om = over[path]
            if om != cur: want = om; why.append("set differently on purpose (dpkg-statoverride)")
            if ou is not None and ou != st.st_uid: want_uid = ou; why.append("wrong owner")
            if og is not None and og != st.st_gid: want_gid = og
            if why: found.append(dict(path=path, pkg=pkg, cur=cur, want=want, uid=st.st_uid, want_uid=want_uid,
                                      gid=st.st_gid, want_gid=want_gid, why=", ".join(why), sure=True))
            continue
        if path in TABLE and (not pkg or path in ("/etc/sudoers", "/etc/sudoers.d") or path.count("/") <= 2):
            allowed, fix, tu = TABLE[path]
            if cur not in allowed: want = fix; why.append("not the standard setting")
            if st.st_uid != tu: want_uid = tu; why.append("not owned by the administrator (root)")
            if why: found.append(dict(path=path, pkg=pkg, cur=cur, want=want, uid=st.st_uid, want_uid=want_uid,
                                      gid=st.st_gid, want_gid=want_gid, why=", ".join(why), sure=True))
            continue
        if not pkg: continue
        # cheap rules first; the package archive is only opened when one of them trips
        susp = []
        if cur & 0o002 and not (isdir and cur & 0o1000): susp.append("w")          # anyone can change it
        if cur & 0o020 and (st.st_gid == 0 or st.st_gid >= 1000): susp.append("g")  # a normal group can change it
        if 1000 <= st.st_uid < 65534: susp.append("u")                             # belongs to a normal user
        if 1000 <= st.st_gid < 65534: susp.append("gid")
        if isdir and (cur & 0o700) != 0o700: susp.append("d")                       # even root's own tools can't enter it
        if isdir and (cur & 0o005) != 0o005 and path not in RESTRICTED_DIRS: susp.append("o")
        if not isdir and stat.S_ISREG(st.st_mode) and path.startswith(BIN_DIRS) and not cur & 0o111: susp.append("x")
        if not isdir and stat.S_ISREG(st.st_mode) and path.startswith("/usr/") and not cur & 0o004 and st.st_gid == 0: susp.append("r")
        if path in TABLE and cur not in TABLE[path][0]: susp.append("t")
        if susp == ["t"] and path == "/usr/bin/pkexec" and cur == 0o755 and has_setuid("/usr/bin/sudo"):
            continue        # switched off on purpose (the well-known advice for its 2022 security hole): not our call
        if not isdir and cur & 0o6000 and path not in TABLE:
            base = os.path.basename(path); bare = base.rstrip("0123456789.")
            if base in NEVER_SETUID or bare in NEVER_SETUID: susp.append("S")             # admin backdoor for sure
            elif cur & 0o4000: susp.append("s")                                          # check against the package
        if not susp: continue
        ref = debs.modes(pkg).get(path)
        if ref:
            rmode, runame, rgname, _ = ref
            ru = uid_of(runame); rg = gid_of(rgname)
            # the package's own setting; special bits a setup script added later (setgid groups etc.) are kept
            if "S" in susp: want = rmode
            elif set(susp) - {"u", "gid", "s"}: want = (rmode & 0o777) | ((cur | rmode) & 0o7000)
            else: want = cur | (rmode & 0o7000 if set(susp) - {"s"} else 0)
            # outside the program folders a tighter setting is somebody's choice (/etc/credstore holds secrets): never open it up
            if "d" not in susp and not path.startswith(("/usr/", "/bin/", "/sbin/", "/lib")): want &= cur | 0o7700
            if susp == ["s"] and not rmode & 0o4000:
                if os.path.basename(path) in OFTEN_SETUID: continue
                sure = False; why.append("has a special admin bit its package doesn't list (a set-up script or somebody may have added it)")
            if want & 0o4000 == 0 and cur & 0o4000: why.append("has a special admin bit the package doesn't give it")
            if want != cur: why.append(f"package sets {rmode:04o}")
            if ru is not None and ru != st.st_uid and ("u" in susp): want_uid = ru; why.append("wrong owner")
            if rg is not None and rg != st.st_gid and ("gid" in susp or "u" in susp): want_gid = rg
        else:
            if "w" in susp or "g" in susp: want &= ~0o022; why.append("anyone could change it" if "w" in susp else "a normal group could change it")
            if "u" in susp: want_uid = 0; why.append("owned by a normal user")
            if "gid" in susp: want_gid = 0
            if "d" in susp: want |= 0o700; why.append("folder can't be opened")
            if "x" in susp:
                want |= (cur & 0o444) >> 2 or 0o111; why.append("program can't be run")
            if "r" in susp: want |= 0o044; why.append("can't be read")
            if "t" in susp: want = TABLE[path][1]; why.append("not the standard setting")
            if "S" in susp: want &= ~0o6000; why.append("lets anyone act as the administrator (backdoor)")
            if "o" in susp:
                if st.st_gid == 0 and "d" in susp: want |= 0o055; why.append("folder can't be opened")
                elif not why:
                    sure = False; why.append("others can't open this folder (may be on purpose)")
        if want == cur and want_uid == st.st_uid and want_gid == st.st_gid and sure: continue
        found.append(dict(path=path, pkg=pkg, cur=cur, want=want, uid=st.st_uid, want_uid=want_uid,
                          gid=st.st_gid, want_gid=want_gid, why=", ".join(dict.fromkeys(why)) or "unusual", sure=sure))
    debs.cleanup()
    return found


def describe(f):
    s = f"perms: {f['path']} is {f['cur']:04o}"
    if f["uid"] != f["want_uid"]: s += f" (owner {f['uid']})"
    if f["sure"]:
        s += f", should be {f['want']:04o}"
        if f["uid"] != f["want_uid"]: s += f" (owner {f['want_uid']})"
    s += f": {f['why']}"
    if f["pkg"]: s += f" ({f['pkg']} package)"
    if not f["sure"]: s += ": left as it is"
    return s


def perms(args):
    stick = None; backup = None; fix = "--fix" in args; download = "--download" in args
    if "--stick" in args:
        i = args.index("--stick"); stick = args[i + 1] if i + 1 < len(args) else None
    if "--backup" in args:
        i = args.index("--backup"); backup = args[i + 1] if i + 1 < len(args) else None
    if os.geteuid() != 0:
        out("perms: needs administrator rights (run with sudo): skipped"); return 0
    found = find_problems(stick, download)
    shown = 0
    for f in found:
        if shown < 40: out(describe(f))
        shown += 1
    if shown > 40: out(f"perms: ... and {shown - 40} more")
    note(f"{len(found)} permission problems")
    if not fix or not found: return 0
    todo = [f for f in found if f["sure"]]
    if not todo: return 0
    # save how things were first, as a script that puts them back exactly
    if backup:
        try:
            os.makedirs(os.path.dirname(backup) or ".", exist_ok=True)
            with open(backup, "a") as b:
                b.write("#!/bin/sh\n# Permissions before Unbrick changed them. To undo: sudo sh this-file\n")
                for f in todo:
                    q = shlex.quote(f["path"])
                    b.write(f"chown {f['uid']}:{f['gid']} {q}; chmod {f['cur']:04o} {q}\n")
        except OSError:
            out("WARNING: could not save a copy of the old permissions, so nothing was changed"); return 1
    done = failed = 0
    for f in todo:
        try:
            if (f["uid"], f["gid"]) != (f["want_uid"], f["want_gid"]):
                os.lchown(f["path"], f["want_uid"], f["want_gid"])   # (changing owner clears setuid, so mode goes after)
            os.chmod(f["path"], f["want"])
            st = os.lstat(f["path"])
            if (stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid) != (f["want"], f["want_uid"], f["want_gid"]):
                raise OSError("the change did not stick")       # some drives accept it and ignore it
            done += 1
            if done <= 40: out(f"FIXED: {f['path']} restored to {f['want']:04o}")
        except OSError:
            failed += 1
            out(f"WARNING: could not change {f['path']} (read-only or protected file)")
    if done > 40: out(f"FIXED: ... and {done - 40} more restored")
    if backup and done: out(f"  (old permissions saved; to undo run: sudo sh '{backup}')")
    return 0 if not failed else 1


def main():
    if not os.path.isdir(INFO):
        out("not a Debian-family system: nothing to check"); return 0
    args = sys.argv[1:]
    if "--perms" in args: return perms(args)
    return check_contents()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        out("stopped before the end"); sys.exit(130)
    except MemoryError:
        out("WARNING: not enough memory to finish the file check"); sys.exit(1)
    except Exception as e:  # never show a traceback to the person
        out(f"WARNING: the file check stopped unexpectedly ({type(e).__name__}); the rest of the scan carries on")
        sys.exit(1)
