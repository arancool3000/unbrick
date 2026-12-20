"""Klipper printer.cfg: check it the way Klipper reads it, and find the last good copy Klipper kept.

Klipper keeps a copy of printer.cfg every time SAVE_CONFIG runs (printer-YYYYMMDD_HHMMSS.cfg, same folder), and
writes the whole configuration it started with into klippy.log ("===== Config file ====="). Both are candidates.
Standard library only; nothing here writes anything.
"""
import configparser, glob, io, os, re

AUTOSAVE = "#*# <---------------------- SAVE_CONFIG ---------------------->"
BACKUP_RX = re.compile(r"^printer-(\d{8})_(\d{6})\.cfg$")
CONFIG_DIRS = ("printer_data/config", "klipper_config", "usr/data/printer_data/config")


def _read(path, limit=4 * 1024 * 1024):
    with open(path, "rb") as f: return f.read(limit + 1)


def _parser():
    return configparser.RawConfigParser(strict=False, inline_comment_prefixes=(";", "#"))


def split_autosave(text):
    """(regular part, autosave part, autosave_ok) the way Klipper splits SAVE_CONFIG."""
    i = text.find(AUTOSAVE)
    if i < 0: return text, "", True
    regular, auto = text[:i], text[i + len(AUTOSAVE):]
    lines = [l.rstrip() for l in auto.strip().splitlines() if l.strip()]
    lines = [l for l in lines if not l.startswith("#*# DO NOT EDIT") and l.strip() != "#*#"]   # Klipper's own header
    ok = all(l.startswith("#*#") for l in lines)
    body = "\n".join(l[3:].lstrip() if l.startswith("#*# ") else l[3:] for l in lines) if ok else ""
    return regular, body, ok


def validate(path, _depth=0, _seen=None):
    """(ok, [plain-English problems], parser or None). Follows [include ...] like Klipper does."""
    problems = []
    _seen = _seen if _seen is not None else set()
    try:
        data = _read(path)
    except OSError:
        return False, ["the file can't be read"], None
    if not data.strip(): return False, ["the file is empty"], None
    if len(data) > 4 * 1024 * 1024: return False, ["the file is far too big to be a printer configuration"], None
    if b"\0" in data: return False, ["the file contains blank (zero) bytes: typical of a card that lost power while saving"], None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return False, ["the file contains garbled (non-text) characters"], None
    bad = sum(1 for c in text if (ord(c) < 32 and c not in "\r\n\t"))
    if bad: return False, ["the file contains garbled control characters"], None
    regular, auto, auto_ok = split_autosave(text)
    if not auto_ok: problems.append("the SAVE_CONFIG block at the end is damaged (Klipper will ignore your saved calibration)")
    cp = _parser()
    try:
        cp.read_file(io.StringIO(_strip_includes(regular)), path)
        if auto: cp.read_file(io.StringIO(auto), path + " (SAVE_CONFIG)")
    except configparser.MissingSectionHeaderError as e:
        return False, [f"line {e.lineno}: settings appear before any [section] heading"], None
    except configparser.ParsingError as e:
        ln = e.errors[0][0] if getattr(e, "errors", None) else "?"
        return False, [f"line {ln}: a line Klipper can't understand"], None
    except configparser.Error:
        return False, ["the file's layout is broken"], None
    # includes
    base = os.path.dirname(path)
    for sec in [s for s in _include_sections(regular)]:
        pattern = os.path.join(base, sec)
        hits = sorted(glob.glob(pattern))
        if not hits and not glob.has_magic(pattern):
            return False, [f"it includes a file that isn't there ({os.path.basename(sec)})"], None
        for h in hits:
            rp = os.path.realpath(h)
            if rp in _seen or _depth > 10: continue
            _seen.add(rp)
            ok, sub, scp = validate(h, _depth + 1, _seen)
            if not ok: return False, [f"included file {os.path.basename(h)}: {sub[0]}"], None
            for s in scp.sections():
                if not cp.has_section(s): cp.add_section(s)
                for k, v in scp.items(s): cp.set(s, k, v)
    if _depth == 0:
        if not cp.has_section("printer"): return False, ["there is no [printer] section"], None
        if not cp.has_option("printer", "kinematics"): return False, ["[printer] has no 'kinematics' setting"], None
        if not cp.has_section("mcu"): return False, ["there is no [mcu] section (how Klipper reaches the printer board)"], None
        if not (cp.has_option("mcu", "serial") or cp.has_option("mcu", "canbus_uuid")):
            return False, ["[mcu] has no 'serial' or 'canbus_uuid' setting"], None
    return (not problems), problems, cp


def _include_sections(text):
    out = []
    for line in text.splitlines():
        m = re.match(r"^\s*\[\s*include\s+([^\]]+?)\s*\]", line)
        if m: out.append(m.group(1))
    return out


def _strip_includes(text):
    return "\n".join("" if re.match(r"^\s*\[\s*include\s", l) else l for l in text.splitlines())


def log_configs(cfgdir):
    """[(label, text)] the configurations klippy.log files say Klipper last started with (newest log first)."""
    logs = []
    for d in (os.path.join(cfgdir, "..", "logs"), cfgdir, "/tmp"):
        logs += glob.glob(os.path.join(d, "klippy.log*"))
    logs = sorted(set(os.path.realpath(p) for p in logs), key=lambda p: os.path.getmtime(p), reverse=True)
    out = []
    for p in logs[:6]:
        try:
            with open(p, "rb") as f: t = f.read(64 * 1024 * 1024).decode("utf-8", "replace")
        except OSError:
            continue
        blocks = re.findall(r"===== Config file =====\n(.*?)\n=======================", t, re.S)
        if blocks: out.append((os.path.basename(p), blocks[-1] + "\n"))
    return out


def candidates(cfg):
    """Backups of printer.cfg, newest first: [(label, path_or_None, text_or_None, sort_key)]."""
    d = os.path.dirname(cfg)
    out = []
    try: names = os.listdir(d)
    except OSError: names = []
    for n in names:
        m = BACKUP_RX.match(n)
        if m: out.append((f"Klipper's backup {n}", os.path.join(d, n), None, m.group(1) + m.group(2)))
    out.sort(key=lambda x: x[3], reverse=True)
    for label, text in log_configs(d):
        out.append((f"the configuration Klipper last started with (from {label})", None, text, "0"))
    return out


def find_configs(roots):
    """printer.cfg files under the given folders (a Pi system card, a home folder, a K1's /usr/data)."""
    found, seen = [], set()
    for r in roots:
        if not r or not os.path.isdir(r): continue
        pats = [os.path.join(r, "printer.cfg")]
        for cd in CONFIG_DIRS:
            pats += [os.path.join(r, cd, "printer.cfg"), os.path.join(r, "home", "*", cd, "printer.cfg"),
                     os.path.join(r, "*", cd, "printer.cfg")]
        for p in pats:
            for h in glob.glob(p):
                # the path as found, not where a link points: Klipper keeps its backups next to the printer.cfg it was
                # started with, even when that is a link to a file somewhere else
                rp = os.path.realpath(h)
                if rp not in seen: seen.add(rp); found.append(os.path.abspath(h))
    return found
