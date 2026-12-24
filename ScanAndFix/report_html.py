#!/usr/bin/env python3
"""The scan report as a page: one self-contained HTML file next to the plain-text report, plus a
"share for help" copy with personal details taken out.

  python3 report_html.py [report.txt] [--out <folder>] [--no-share] [--quiet]

  (no report given: the newest scan report in the stick's Reports/ folder)

Writes, next to the text report:
  <report>.html                   for the person: a green, amber or red badge for every check, what was fixed,
                                  what needs them, how to undo each change, and the full text at the bottom
  report-<date>-share.html        the same page with user names, real names, computer names, serial numbers
                                  and IDs, IP and MAC addresses, Wi-Fi network names, e-mail addresses and the
                                  files under home folders removed. Its file name carries no computer name.
                                  Nothing is sent anywhere: the person decides whether to send it to someone.

Reads the report the scan scripts write (Linux/Pi .sh, Mac .command, Windows .ps1): "[n/N] title" starts a check,
FIXED / WARNING / ALERT / FOUND / OK mark a line (Windows writes "HH:MM:SS FIXED ..."), "question -> answer"
records each fix that was offered, and "Copies of every system file that was changed: <folder>" names the backups.
If explain.py has saved "<report>-ai-explain.json", its "what probably broke" box is shown too.
Pages need no internet and no scripts (one tiny optional script adds Copy buttons and the light/dark switch).
Standard library only; never prints a traceback.
"""
import datetime, glob, html, json, os, platform, re, shlex, socket, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
OS = platform.system()

# ======================================================================================= reading the report
HEADER = re.compile(r"^=== Scan & Fix(?: \(([^)]*)\))?:?\s*(.*?)\s*===\s*$")


def header(m):
    """(host, date, mode) from "=== Scan & Fix: HOST, date (mode: auto) ===" or "=== Scan & Fix (Mac), date, mode: ask ==="."""
    body = m.group(2)
    mode = re.search(r"\bmode:\s*(\w+)", body)
    body = re.sub(r",?\s*\(?mode:\s*\w+\)?", "", body).strip(" ,")
    if m.group(1):
        return "", body, mode.group(1) if mode else ""
    host, _, date = body.partition(", ")
    return host, date, mode.group(1) if mode else ""
STEP = re.compile(r"^\[(?:(\d+)/(\d+)|([A-Za-z][\w -]{0,30}))\]\s+(.+?)\s*$")
MARK = re.compile(r"^(?:\d\d:\d\d:\d\d\s+)?(FIXED|WARNING|ALERT|FOUND|OK)\b:?\s*(.*)$")
ASKED = re.compile(r"^(.*?)\s*->\s*(yes \(automatic\)|yes|no|skipped \(scan only\)|skipped \(no one here to answer\)|"
                   r"left for you to decide.*|not done automatically.*)\s*$")
STILL = re.compile(r"changed file|missing file|could not unlock|repair incomplete|unpacked but not yet configured|"
                   r"could not restart|still differ|still failing|^locked: ", re.I)
COULDNT = re.compile(r"could not finish|couldn't finish|was skipped|^skipped\b|no virus scanner|needs python3|^not checked\b|were not checked|"
                     r"can't be checked now|is not on the stick|so it was not used|did not give its results", re.I)
CLEAR = re.compile(r"^(?:ClamAV: |Defender: )?nothing found\b", re.I)
UNDO_CMD = re.compile(r"(?:to undo(?: later)?(?: run)?|To undo)\s*:\s*(.+?)\)?\s*$")
OFF = re.compile(r"FIXED:? switched (\S+) off .*rename it back to undo")
BACKUPS = re.compile(r"^Copies of every system file that was changed: (.+?)(?: \(and (.+?) on this computer\))?\s*$")
QUAR = re.compile(r"locked in quarantine: (.+\.(?:zip|7z))\s*$")


class Check:
    def __init__(self, title, num=""):
        self.title, self.num, self.items = title, num, []    # items: (kind, text)

    def status(self):
        kinds = {k for k, _ in self.items}
        if kinds & {"red"}: return "red"
        if kinds & {"amber", "needs"}: return "amber"
        if kinds & {"fixed", "ok", "done"}: return "green"
        if kinds & {"skipped"} and not kinds - {"skipped", "info", "detail", "declined"}: return "grey"
        return "green"


def parse(text):
    rep = {"host": "", "date": "", "mode": "", "checks": [], "footer": [], "backups": [], "undo": [], "quarantine": []}
    cur = Check("Before the checks")
    for raw in text.splitlines():
        line = raw.rstrip()
        s = line.strip()
        if not s:
            continue
        m = HEADER.match(s)
        if m and not rep["date"]:
            rep["host"], rep["date"], rep["mode"] = header(m)
            continue
        if s.startswith("(scan only"):
            rep["mode"] = rep["mode"] or "scan"
        m = STEP.match(s)
        if m and not s.startswith("[[") and len(s) < 120:
            if cur.title != "Before the checks" or any(k not in ("info", "detail") for k, _ in cur.items):
                rep["checks"].append(cur)
            named = m.group(3) and m.group(4).startswith("(")               # "[Scam check] (remote control, ...)"
            cur = Check(m.group(3) if named else m.group(4), m.group(1) or m.group(3) or "")
            continue
        m = BACKUPS.match(s)
        if m:
            rep["backups"] += [x for x in (m.group(1), m.group(2)) if x]; continue
        if rep["footer"] or s.startswith("Done.") or s.startswith("Stopped before the end"):
            rep["footer"].append(s); continue
        m = UNDO_CMD.search(s)
        if m:
            rep["undo"].append((cur.title, cur.title, m.group(1).strip()))
        m = OFF.search(s)
        if m:
            f = m.group(1)
            rep["undo"].append((cur.title, cur.title, "sudo mv %s %s" % (shlex.quote(f + ".unbrick-off"), shlex.quote(f))))
        m = QUAR.search(s)
        if m: rep["quarantine"].append(m.group(1))
        cur.items.append(classify(line))
    if cur.items or cur.title != "Before the checks":
        rep["checks"].append(cur)
    # undo tuples -> (check, command), without duplicates
    seen, undo = set(), []
    for t, _, c in rep["undo"]:
        if c not in seen:
            seen.add(c); undo.append((t, c))
    rep["undo"] = undo
    return rep


def classify(line):
    indent = len(line) - len(line.lstrip())
    s = line.strip()
    m = MARK.match(s)
    if m:
        k, rest = m.group(1), m.group(2) or ""
        return ({"FIXED": "fixed", "WARNING": "amber", "ALERT": "red", "FOUND": "red", "OK": "ok"}[k],
                rest if k != "FOUND" else "Found: " + rest)
    m = ASKED.match(s)
    if m:
        q, a = m.group(1), m.group(2)
        if a.startswith("yes"): return ("done", "%s Done%s." % (q.rstrip("?").rstrip() + "?", " automatically" if "auto" in a else ""))
        if a == "no": return ("declined", "%s You said no." % q)
        # a check only offers a repair when it found something to repair, or a tidy-up it calls safe
        if a.startswith("skipped (scan only"): return ("declined" if "(safe" in q else "needs", "%s Not done (check only)." % q)
        return ("needs", "%s Left for you to decide." % q)
    if STILL.search(s): return ("amber", s)
    if COULDNT.search(s): return ("skipped", s)
    if CLEAR.search(s): return ("ok", s)
    if indent >= 4: return ("detail", s)
    return ("info", s)


# ========================================================================================== share version
GENERIC = {"root", "admin", "administrator", "guest", "user", "users", "pi", "ubuntu", "debian", "kali", "fedora",
           "test", "shared", "public", "default", "nobody", "daemon", "home", "live", "liveuser", "sysrescue",
           "rescue", "media", "system", "service", "owner", "unknown", "none", "local", "mnt", "lima", "localhost",
           "computer", "macbook", "imac", "raspberrypi", "workgroup", "host", "server", "all users", "default user",
           "defaultuser0", "the", "and", "for", "mac", "pc", "desktop", "laptop", "documents", "downloads", "~"}
KEEP_IPS = {"127.0.0.1", "0.0.0.0", "1.1.1.1", "1.0.0.1", "8.8.8.8", "8.8.4.4", "9.9.9.9", "149.112.112.112",
            "255.255.255.255", "255.255.255.0", "255.255.0.0", "255.0.0.0"}
SERIAL_KEYS = (r"serial(?:[ _-]?(?:number|no\.?|num))?|s/n|hardware uuid|platform uuid|provisioning udid|udid|uuid|"
               r"imei|meid|machine[ _-]?id|product[ _-]?id|asset[ _-]?tag|board[ _-]?serial|chassis[ _-]?serial|"
               r"identifyingnumber|sn")
SERIAL_KV = re.compile(r"\b(" + SERIAL_KEYS + r")(\s*[:=#]\s*|\s{2,}|\s+is\s+)([^\s,;]+(?: [A-Z0-9-]{4,})?)", re.I)
UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
SERIALISH = re.compile(r"\b(?!0x)(?!KB\d)(?=[A-Z0-9-]{10,24}\b)(?=(?:[A-Z0-9-]{0,23}[A-Z]){3})(?=(?:[A-Z0-9-]{0,23}\d){3})"
                       r"[A-Z0-9][A-Z0-9-]{9,23}\b")    # bounded: a long run of letters and digits can't make it slow
MACADDR = re.compile(r"\b(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}\b", re.I)
IPV4 = re.compile(r"(?<![\d.])((?:\d{1,3}\.){3}\d{1,3})(?![\d.])")
IPV6 = re.compile(r"(?<![\w:])((?:[0-9a-f]{1,4}:){2,7}[0-9a-f]{1,4}|(?:[0-9a-f]{1,4}:){1,7}:(?:[0-9a-f]{1,4}(?::[0-9a-f]{1,4}){0,5})?|::(?:[0-9a-f]{1,4}:){0,5}[0-9a-f]{1,4})(?:%\w+)?(?![\w:])", re.I)
EMAIL = re.compile(r"\b[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,8}\b")    # bounded: stays fast on long lines
SECRET = re.compile(r"\b(sk-[A-Za-z0-9_-]{12,}|sk-ant-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|"
                    r"xox[abp]-[A-Za-z0-9-]{10,})\b")
PASSWORD = re.compile(r"\b(pass(?:word)?|passwd|pwd|psk|wpa[-_ ]?key|key material|token|secret|api[_-]?key)(\s*[:=]\s*|\s+)(\S+)", re.I)
WIFI_KV = re.compile(r"(\b(?:E?SSID(?: \d+)?|Wi-?Fi network(?: name)?|Current Wi-?Fi Network|network name|(?:All User )?Profile|"
                     r"Wi-?Fi:? +connected to|connected to (?:the )?(?:Wi-?Fi|wireless)(?: network)?)\s*[:=]?\s*)\"?([^\"\n]{1,64}?)\"?(\s*$|\s*\()", re.I | re.M)
WINUSER = r"[A-Za-z]:\\Users\\(?:[^\\\n'\"<>|:*?]{1,64}(?=\\)|[^\\\s'\"]+)"     # "C:\Users\John Smith\..." too
HOME_ROOT = r"(?:/(?:Users|home)/[^/\s'\"]+|/root|/var/root|" + WINUSER + r"|~(?=[/\\]))"
SEG_MID = r"[/\\][^/\\\n'\"]*?(?=[/\\])"                       # a folder (may hold spaces) with more path after it
SEG_LAST = r"[/\\](?:[^/\\\n'\"]*?\.[A-Za-z0-9]{1,6}(?=$|[\s'\",;:)])|[^\s/\\'\"]*)"   # file.ext (spaces allowed) or a word
HOME_PATH = re.compile(HOME_ROOT + "(?:" + SEG_MID + ")*(?:" + SEG_LAST + ")?|\\[home\\]", re.M)


def _run(cmd, t=6):
    try:
        kw = {"creationflags": 0x08000000} if OS == "Windows" else {}
        return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                              timeout=t, **kw).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""


def _ok_term(t):
    t = (t or "").strip()
    return len(t) >= 2 and t.lower() not in GENERIC and not t.isdigit()


class Redactor:
    """Finds this computer's personal words, then takes them and every personal pattern out of a text."""

    def __init__(self, text="", report_name="", system=True):
        self.users, self.names, self.hosts, self.wifi = set(), set(), set(), set()
        for m in re.finditer(r"/(?:Users|home)/([^/\s'\"]+)|[A-Za-z]:\\Users\\([^\\\n'\"<>|:*?]{1,64}(?=\\)|[^\\\s'\"]+)", text):
            u = (m.group(1) or m.group(2)).strip()
            self.users.add(u)
            if " " in u: self.names.update(w for w in u.split() if len(w) >= 3)    # "John Smith" -> both names
        h = re.search(r"=== Scan & Fix: (.*?), ", text)
        if h: self.hosts.add(h.group(1).strip())
        m = re.match(r"(.+?)-\d{4}-\d\d-\d\d", report_name or "")
        if m: self.hosts.add(m.group(1))
        for m in WIFI_KV.finditer(text):
            self.wifi.add(m.group(2).strip())
        for m in re.finditer(r"(?:^|\s)([A-Z][a-z]+)(?:'s|’s) (?:MacBook|iMac|Mac|iPhone|iPad|PC|Laptop|Computer)", text):
            self.names.add(m.group(1))
        if system:
            self._system()
        self.users = {u for u in self.users if _ok_term(u)}
        self.hosts = {x for x in self.hosts if _ok_term(x)}
        self.names = {x for x in self.names if _ok_term(x) and len(x) >= 3}
        self.wifi = {x for x in self.wifi if _ok_term(x) and x.lower() not in ("off", "on", "none", "yes", "no")}

    def _system(self):
        try:
            hn = socket.gethostname()
            self.hosts.update({hn, hn.split(".")[0]})
        except OSError:
            pass
        for k in ("COMPUTERNAME", "USERDOMAIN"):
            if os.environ.get(k): self.hosts.add(os.environ[k])
        for k in ("USER", "USERNAME", "LOGNAME", "SUDO_USER"):
            if os.environ.get(k): self.users.add(os.environ[k])
        try:
            import pwd
            for p in pwd.getpwall():
                if 500 <= p.pw_uid < 60000 and (p.pw_dir.startswith(("/home/", "/Users/"))):
                    self.users.add(p.pw_name)
                    full = (p.pw_gecos or "").split(",")[0].strip()
                    for part in [full] + full.split():
                        if len(part) >= 3: self.names.add(part)
        except (ImportError, KeyError, OSError):
            pass
        if OS == "Darwin":
            for k in ("ComputerName", "LocalHostName", "HostName"):
                v = _run(["scutil", "--get", k]).strip()
                if v and "not set" not in v: self.hosts.add(v)
            for dev in ("en0", "en1"):
                out = _run(["networksetup", "-listpreferredwirelessnetworks", dev])
                self.wifi.update(l.strip() for l in out.splitlines()[1:] if l.startswith(("\t", " ")))
        elif OS == "Linux":
            out = _run(["nmcli", "-t", "-f", "NAME,TYPE", "connection", "show"])
            for l in out.splitlines():
                n, _, t = l.rpartition(":")
                if "wireless" in t: self.wifi.add(n.replace("\\:", ":"))
            for f in glob.glob("/etc/NetworkManager/system-connections/*") + ["/etc/wpa_supplicant/wpa_supplicant.conf"]:
                try:
                    with open(f, encoding="utf-8", errors="replace") as fh:
                        for m in re.finditer(r'^\s*ssid="?([^"\n]+)"?\s*$', fh.read(65536), re.M):
                            self.wifi.add(m.group(1))
                except OSError:
                    pass
        elif OS == "Windows":
            for m in re.finditer(r"All User Profile\s*:\s*(.+)", _run(["netsh", "wlan", "show", "profiles"], 10)):
                self.wifi.add(m.group(1).strip())
            d = os.path.join(os.environ.get("SystemDrive", "C:") + "\\", "Users")
            try:
                self.users.update(n for n in os.listdir(d) if os.path.isdir(os.path.join(d, n)))
            except OSError:
                pass

    @staticmethod
    def _words(text, terms, label):
        for t in sorted(terms, key=len, reverse=True):
            text = re.sub(r"(?<![A-Za-z0-9])" + re.escape(t) + r"(?![A-Za-z0-9])", label, text, flags=re.I)
        return text

    def __call__(self, text):
        def home(m):
            p = m.group(0)
            if p == "[home]": return p
            ext = re.search(r"\.([A-Za-z0-9]{1,6})$", p)
            last = re.split(r"[/\\]", p)[-1]
            depth = len(re.split(r"[/\\]", p))
            if depth <= 3 and not ext: return "[home]"
            return "[home]/…" + ("/[file].%s" % ext.group(1).lower() if ext and last != p else "")
        text = SECRET.sub("[secret]", text)
        text = PASSWORD.sub(lambda m: m.group(1) + m.group(2) + "[hidden]", text)
        text = HOME_PATH.sub(home, text)
        text = EMAIL.sub("[e-mail]", text)
        text = WIFI_KV.sub(lambda m: m.group(1) + "[Wi-Fi name]" + m.group(3), text)
        text = self._words(text, self.wifi, "[Wi-Fi name]")
        text = self._words(text, self.hosts, "[computer]")
        text = self._words(text, self.names, "[name]")
        text = self._words(text, self.users, "[user]")
        text = SERIAL_KV.sub(lambda m: m.group(1) + m.group(2) + "[serial]", text)
        text = UUID.sub("[ID]", text)
        text = MACADDR.sub("[MAC]", text)
        text = IPV4.sub(lambda m: m.group(1) if m.group(1) in KEEP_IPS or not _is_ip(m.group(1)) else
                        ("[local-IP]" if _private(m.group(1)) else "[IP]"), text)
        text = IPV6.sub(lambda m: m.group(0) if not _v6(m.group(1)) else "[IP]", text)
        # serial-looking codes, except a developer's public signing ID ("signed by Adobe Inc. (JQ525L2MZD)")
        text = SERIALISH.sub(lambda m: m.group(0) if re.search(r"signed by [^\n]{1,60}\($|Team ?ID\W*$",
                             m.string[max(0, m.start() - 80):m.start()], re.I) else "[serial]", text)
        return text


def _is_ip(s):
    try: return all(0 <= int(x) <= 255 for x in s.split("."))
    except ValueError: return False


def _private(s):
    a, b = [int(x) for x in s.split(".")[:2]]
    return a == 10 or (a == 172 and 16 <= b <= 31) or (a == 192 and b == 168) or (a == 169 and b == 254) or a == 100


def _v6(s):
    """A real IPv6 address (not a clock time like 12:30:05, not ::1)."""
    if s in ("::1", "::"): return False
    if re.fullmatch(r"\d{1,2}(:\d{2}){1,3}", s): return False
    return "::" in s or bool(re.search(r"[a-f]", s, re.I)) or s.count(":") >= 5


def share_text(text, report_name="", system=True):
    """Report text with personal details removed. Uses the privacy cleaner (redact.py) when it is on the stick,
    then this file's own cleaner on top, so either one missing something is covered by the other."""
    out = text
    try:
        sys.path.insert(0, HERE)
        import redact as _r                      # the stick's privacy cleaner, when present
        out = _r.redact(out)
    except Exception:
        pass
    return Redactor(text, report_name, system)(out)


# ============================================================================================== the page
CSS = """
:root{--bg:#f7f7f5;--card:#fff;--ink:#1d1d1f;--muted:#5f6368;--line:#e2e2dd;--code:#f1f1ee;
--g:#1e7b34;--gbg:#e3f4e7;--a:#8a5a00;--abg:#fff1d6;--r:#b3261e;--rbg:#fde4e1;--n:#5f6368;--nbg:#ececec;--acc:#2456c7}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#151517;--card:#1f1f22;--ink:#ececec;--muted:#a1a1a6;
--line:#333338;--code:#29292d;--g:#6fd58a;--gbg:#173322;--a:#f3c04f;--abg:#3a2d10;--r:#ff8a80;--rbg:#3d1a18;--n:#b0b0b5;--nbg:#2c2c30;--acc:#8fb0ff}}
:root[data-theme="dark"]{--bg:#151517;--card:#1f1f22;--ink:#ececec;--muted:#a1a1a6;--line:#333338;--code:#29292d;
--g:#6fd58a;--gbg:#173322;--a:#f3c04f;--abg:#3a2d10;--r:#ff8a80;--rbg:#3d1a18;--n:#b0b0b5;--nbg:#2c2c30;--acc:#8fb0ff}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Ubuntu,sans-serif}
main{max-width:860px;margin:0 auto;padding:24px 16px 64px}
h1{font-size:1.6rem;margin:0 0 4px}h2{font-size:1.15rem;margin:28px 0 10px}
.sub{color:var(--muted);margin:0 0 18px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px;margin:10px 0}
.sum{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px}.card,.banner,h1{overflow-wrap:anywhere}
.sum .card{margin:0}.big{font-size:1.7rem;font-weight:700;line-height:1.1}
.badge{display:inline-block;font-size:.78rem;font-weight:700;padding:2px 9px;border-radius:999px;white-space:nowrap;vertical-align:middle}
.b-green{color:var(--g);background:var(--gbg)}.b-amber{color:var(--a);background:var(--abg)}
.b-red{color:var(--r);background:var(--rbg)}.b-grey{color:var(--n);background:var(--nbg)}
.verdict{border-left:6px solid var(--g)}.verdict.amber{border-left-color:var(--a)}.verdict.red{border-left-color:var(--r)}
ul.items{list-style:none;padding:0;margin:6px 0 0}ul.items li{padding:5px 0 5px 26px;position:relative;border-top:1px solid var(--line);overflow-wrap:anywhere}
ul.items li:first-child{border-top:0}
ul.items li::before{position:absolute;left:4px;top:5px;font-weight:700}
li.fixed::before,li.ok::before,li.done::before{content:"✓";color:var(--g)}li.amber::before,li.needs::before{content:"!";color:var(--a)}
li.red::before{content:"✕";color:var(--r)}li.info::before,li.declined::before,li.skipped::before{content:"·";color:var(--muted)}
li.detail{color:var(--muted);font-size:.9rem;padding-left:40px}li.detail::before{content:""}
.where{color:var(--muted);font-size:.85rem}
details.check{background:var(--card);border:1px solid var(--line);border-radius:12px;margin:8px 0;padding:0 16px}
details.check>summary{cursor:pointer;padding:12px 0;display:flex;gap:10px;align-items:center;list-style:none}
details.check>summary::-webkit-details-marker{display:none}
details.check>summary .t{flex:1;min-width:0;overflow-wrap:anywhere}details.check[open]>summary{border-bottom:1px solid var(--line)}
details.check ul{padding-bottom:10px}
pre,code{font:13px/1.45 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
pre{background:var(--code);border-radius:8px;padding:10px 12px;margin:6px 0;white-space:pre-wrap;overflow-wrap:anywhere}
.cmd{position:relative}.cmd button{position:absolute;top:6px;right:6px}
button{font:inherit;font-size:.8rem;border:1px solid var(--line);background:var(--card);color:var(--ink);border-radius:6px;padding:2px 8px;cursor:pointer}
.banner{background:var(--abg);color:var(--ink);border:1px solid var(--a);border-radius:12px;padding:12px 16px;margin:0 0 16px}
.top{display:flex;justify-content:space-between;gap:12px;align-items:flex-start}
.muted{color:var(--muted)}a{color:var(--acc)}
@media print{button,#theme{display:none}details.check{break-inside:avoid}}
"""
JS = """
(function(){var r=document.documentElement,b=document.getElementById('theme');
try{var t=localStorage.getItem('unbrick-theme');if(t)r.setAttribute('data-theme',t)}catch(e){}
b.hidden=false;b.onclick=function(){var d=r.getAttribute('data-theme')||(matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light');
d=d==='dark'?'light':'dark';r.setAttribute('data-theme',d);try{localStorage.setItem('unbrick-theme',d)}catch(e){}};
document.querySelectorAll('.cmd').forEach(function(c){var k=document.createElement('button');k.textContent='Copy';
k.onclick=function(){var s=c.querySelector('pre').innerText;(navigator.clipboard?navigator.clipboard.writeText(s):Promise.reject()).then(
function(){k.textContent='Copied'},function(){var t=document.createElement('textarea');t.value=s;document.body.appendChild(t);t.select();
try{document.execCommand('copy');k.textContent='Copied'}catch(e){}document.body.removeChild(t)})};c.appendChild(k)})})();
"""
BADGE = {"green": ("green", "OK"), "amber": ("amber", "Check this"), "red": ("red", "Needs attention"), "grey": ("grey", "Not checked")}
E = html.escape


def badge(status, text=None):
    c, t = BADGE[status]
    return '<span class="badge b-%s">%s</span>' % (c, E(text or t))


def li(kind, text, where=""):
    return '<li class="%s">%s%s</li>' % (kind, E(text), (' <span class="where">(%s)</span>' % E(where)) if where else "")


def more(xs, n):
    return '<li class="info">and %d more (in the full text report below)</li>' % (len(xs) - n) if len(xs) > n else ""


def by_check(needs, each=3, most=60):
    """What needs the person, worst first: a few lines from each check, so one long list can't hide the rest."""
    out, seen, total = [], {}, {}
    for w, _, _ in needs: total[w] = total.get(w, 0) + 1
    for w, k, t in needs:
        seen[w] = seen.get(w, 0) + 1
        if k == "red" or seen[w] <= each: out.append(li(k, t, w))
        if seen[w] == total[w] > each and k != "red": out.append('<li class="info">and %d more under "%s" below</li>' % (total[w] - each, E(w)))
    return "".join(out[:most]) + more(out, most)


def backup_cmds(folder):
    """Restore commands for the copies the Linux/Mac scan keeps (<folder>/etc__sudoers -> /etc/sudoers)."""
    out = []
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return out
    for n in names[:40]:
        if n.startswith("."): continue
        if OS == "Windows":
            if '"' in n or "%" in n: continue                 # can't be quoted safely for cmd.exe
            out.append('copy "%s" "<where it was>"' % os.path.join(folder, n))
        else:
            # quoted for the shell: a file name with $(...) or quotes in it can't run anything when pasted
            out.append("sudo cp -a %s %s" % (shlex.quote(os.path.join(folder, n)), shlex.quote("/" + n.replace("__", "/"))))
    return out


def find_explain(report_path):
    stem = re.sub(r"\.txt$", "", report_path)
    for f in (stem + "-ai-explain.json",):
        if os.path.isfile(f): return f
    d = os.path.dirname(report_path)
    host = re.match(r"(.+?)-\d{4}-\d\d-\d\d", os.path.basename(report_path))
    try: rt = os.path.getmtime(report_path)
    except OSError: return None
    best = None
    for f in glob.glob(os.path.join(d, "*-ai-explain.json")):
        if host and not os.path.basename(f).startswith(host.group(1) + "-"): continue
        try: dt = abs(os.path.getmtime(f) - rt)
        except OSError: continue
        if dt < 6 * 3600 and (best is None or dt < best[0]): best = (dt, f)
    return best[1] if best else None


def page(rep, text, share=False, explain=None, local_undo=None):
    checks = rep["checks"]
    fixed = [(c.title, t) for c in checks for k, t in c.items if k == "fixed"]
    done = [(c.title, t) for c in checks for k, t in c.items if k == "done"]
    needs = [(c.title, k, t) for c in checks for k, t in c.items if k in ("red", "amber", "needs")]
    needs.sort(key=lambda x: {"red": 0, "needs": 1, "amber": 2}[x[1]])
    counts = {s: sum(1 for c in checks if c.status() == s) for s in BADGE}
    if not checks: rep = dict(rep, footer=[])
    unfinished = not any(f.startswith("Done.") for f in rep["footer"])      # stopped, crashed or cut off part-way
    worst = "red" if counts["red"] else "amber" if counts["amber"] or unfinished else "green"
    verdict = {"green": "Everything checked looks fine." + (" %d thing%s fixed." % (len(fixed), "" if len(fixed) == 1 else "s were") if fixed else ""),
               "amber": "Mostly fine, but some things need a look.",
               "red": "Some problems need your attention."}[worst]
    if fixed and worst == "green":
        verdict = "Everything checked looks fine now. %d problem%s fixed." % (len(fixed), " was" if len(fixed) == 1 else "s were")
    if not checks: verdict = "This report has no finished checks in it, so it can't say whether the computer is fine. Run Check only again."
    elif unfinished: verdict = ("This scan stopped before the end, so some checks never ran. " + ("Some problems need your attention." if worst == "red" else "Run it again to be sure."))
    elif counts["grey"]: verdict += " %d check%s couldn't be done." % (counts["grey"], "" if counts["grey"] == 1 else "s")
    if any(k == "needs" and t.endswith("Not done (check only).") for _, k, t in needs):
        verdict += " Next: run Repair, which keeps a copy of every system file it changes."
    mode = {"auto": "Repair (automatic)", "scan": "Check only (nothing changed)", "ask": "Asked before each fix"}.get(rep["mode"], "")
    title = "Scan & Fix report" + (" (for sharing)" if share else "")
    when = rep["date"] or ""
    h = ['<!doctype html><html lang="en"><head><meta charset="utf-8">',
         '<meta name="viewport" content="width=device-width,initial-scale=1">',
         '<meta name="color-scheme" content="light dark">',
         "<title>%s</title><style>%s</style></head><body><main>" % (E(title), CSS)]
    h.append('<div class="top"><div><h1>%s</h1><p class="sub">%s%s%s</p></div>'
             '<button id="theme" hidden title="Switch light and dark">Light / dark</button></div>'
             % (E(title), E("" if share else rep["host"]), (" · " if rep["host"] and not share else "") + E(when),
                (" · " + E(mode)) if mode else ""))
    if share:
        h.append('<div class="banner"><strong>Personal details removed.</strong> User names, real names, the computer\'s '
                 'name, serial numbers and IDs, network addresses, Wi-Fi names, e-mail addresses and the files in your '
                 'home folders have been replaced with [user], [computer], [serial] and so on. Please read it through '
                 'before you send it to anyone. Nothing has been sent: you choose who gets it.</div>')
    h.append('<div class="card verdict %s"><strong>%s</strong> %s</div>' % (worst, E(verdict), badge(worst, {"green": "All good", "amber": "Check", "red": "Needs attention"}[worst])))
    h.append('<div class="sum">')
    for n, label, st in ((len(fixed) + len(done), "fixed", "green"), (len(needs), "need you", "amber" if needs else "green"),
                         (counts["green"], "checks OK", "green"), (counts["amber"] + counts["red"], "checks with problems", worst)):
        h.append('<div class="card"><div class="big">%d</div>%s</div>' % (n, badge(st, label)))
    h.append("</div>")
    if explain:
        conf = explain.get("confidence", "low")
        st = "grey" if explain.get("action") != "none" else "green"
        h.append("<h2>What probably broke</h2><div class=\"card\"><p><strong>%s</strong> %s</p><p>%s</p>"
                 % (E(explain.get("what", "")), badge(st, "how sure: " + conf), E(explain.get("action_text", ""))))
        if explain.get("note"): h.append('<p class="muted">%s</p>' % E(explain["note"]))
        src = {"ai": "the stick's offline AI, checked against built-in rules",
               "both": "the stick's offline AI and its built-in checks, which agree"}.get(explain.get("source"), "the stick's built-in checks")
        h.append('<p class="muted">From the computer\'s own error logs, worked out by %s. Nothing was sent anywhere.</p></div>' % E(src))
    h.append("<h2>What needs you</h2>")
    if needs:
        h.append('<div class="card"><ul class="items">%s</ul></div>' % by_check(needs))
    else:
        h.append('<div class="card">Nothing. %s</div>' % badge("green", "All good"))
    h.append("<h2>What was fixed</h2>")
    if fixed or done:
        h.append('<div class="card"><ul class="items">%s</ul></div>' % "".join(
            [li("fixed", t, w) for w, t in fixed] + [li("done", t, w) for w, t in done if not any(t2 in t for _, t2 in fixed)][:60]))
    else:
        h.append('<div class="card muted">Nothing was changed%s.</div>' % (" (check only)" if rep["mode"] == "scan" else ""))
    h.append("<h2>Every check</h2>")
    for c in checks:
        st = c.status()
        items = [(k, t) for k, t in c.items]
        h.append('<details class="check"%s><summary>%s<span class="t">%s</span></summary><ul class="items">%s</ul></details>'
                 % (" open" if st in ("red", "amber") else "", badge(st), E(c.title),
                    "".join(li(k, t) for k, t in items[:200]) + more(items, 200) or '<li class="info">Nothing to report.</li>'))
    undo = list(rep["undo"])
    backups = []
    for b in rep["backups"]:
        backups.append(b)
    cmds = []
    for b in backups:
        cmds += local_undo.get(b, []) if local_undo else []
    if undo or backups or rep["quarantine"]:
        h.append("<h2>How to undo</h2><div class=\"card\">")
        h.append("<p>Unbrick keeps a copy of every system file before it changes it, and nothing it removes is deleted "
                 "for good. Run a line below in a Terminal (Windows: an administrator Command Prompt) to put one thing back.</p>")
        for w, c in undo:
            h.append('<p class="where">%s</p><div class="cmd"><pre>%s</pre></div>' % (E(w), E(c)))
        if backups:
            h.append("<p><strong>Copies of the changed system files:</strong> %s</p>" % E(" and ".join(backups)))
            if cmds:
                h.append('<p class="where">To put a file back as it was before the repair:</p>')
                for c in cmds:
                    h.append('<div class="cmd"><pre>%s</pre></div>' % E(c))
        for q in rep["quarantine"]:
            h.append('<p class="where">A flagged file is locked in quarantine (password <code>infected</code>). Only take it '
                     'out if you are sure it is safe:</p><div class="cmd"><pre>%s</pre></div>'
                     % E('unzip -P infected %s -d "<folder to put it in>"' % shlex.quote(q)))
        h.append("</div>")
    h.append('<h2>The full text report</h2><details class="check"><summary><span class="t">Show every line</span></summary>'
             "<pre>%s</pre></details>" % E(text))
    h.append('<p class="muted">Made by Unbrick on %s. This page works offline and loads nothing from the internet.</p>'
             % E(datetime.date.today().isoformat()))
    h.append("<script>%s</script></main></body></html>" % JS)
    return "\n".join(h)


# ================================================================================================= main
def find_stick():
    if os.environ.get("UNBRICK_STICK"): return os.environ["UNBRICK_STICK"]
    return os.path.dirname(HERE)


def newest_report(stick):
    fs = [f for f in glob.glob(os.path.join(stick, "Reports", "*.txt"))
          if not re.search(r"-ai(-|\.txt$)|-explain", os.path.basename(f))]
    for f in sorted(fs, key=os.path.getmtime, reverse=True):          # other tools keep their logs in Reports too
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                if "=== Scan & Fix" in fh.read(4096): return f
        except OSError: continue
    return None


def _write_new(path, text):
    """Write a page without following a link someone may have put in its place."""
    if os.path.islink(path): os.remove(path)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)


def make(report, out=None, share=True, system=True):
    """Write the page(s); returns (page path, share path or None)."""
    with open(report, encoding="utf-8", errors="replace") as f:
        text = f.read()
    text = text.replace("\r\n", "\n").lstrip("\ufeff")
    rep = parse(text)
    explain = None
    ej = find_explain(report)
    if ej:
        try:
            with open(ej, encoding="utf-8") as f:
                explain = json.load(f)
            if not isinstance(explain, dict) or not isinstance(explain.get("what"), str): explain = None
            else:      # a damaged or hand-edited file: keep only plain text, so it can't stop the page being made
                explain = {k: v for k, v in explain.items() if isinstance(v, str)}
                if explain.get("confidence") not in ("low", "medium", "high"): explain["confidence"] = "low"
        except (OSError, ValueError):
            explain = None
    local = {b: backup_cmds(b) for b in rep["backups"]}
    d = out or os.path.dirname(os.path.abspath(report))
    os.makedirs(d, exist_ok=True)
    base = re.sub(r"\.txt$", "", os.path.basename(report))
    p1 = os.path.join(d, base + ".html")
    _write_new(p1, page(rep, text, False, explain, local))
    p2 = None
    if share:
        clean = share_text(text, os.path.basename(report), system)
        srep = parse(clean)
        sx = None
        if explain:
            r = Redactor(text, os.path.basename(report), system)
            sx = {k: (r(v) if isinstance(v, str) else v) for k, v in explain.items() if k in
                  ("what", "confidence", "action", "action_text", "note", "source")}
        slocal = {b: [share_text(c, os.path.basename(report), system) for c in v] for b, v in local.items()}
        slocal = {share_text(b, os.path.basename(report), system): v for b, v in slocal.items()}
        date = re.search(r"\d{4}-\d\d-\d\d(?:_\d{4,6})?", base)
        p2 = os.path.join(d, "report-%s-share.html" % (date.group(0) if date else datetime.date.today().isoformat()))
        _write_new(p2, page(srep, clean, True, sx, slocal))
    return p1, p2


def main(argv):
    args = [a for a in argv if not a.startswith("--")]
    out = None
    if "--out" in argv:
        i = argv.index("--out")
        out = argv[i + 1] if i + 1 < len(argv) else None
        if out in args: args.remove(out)
    quiet = "--quiet" in argv
    report = args[0] if args else newest_report(find_stick())
    if not report or not os.path.isfile(report):
        print("There's no scan report yet. Run Check only or Repair first; the report page is made from its report.")
        return 1
    p1, p2 = make(report, out, share="--no-share" not in argv, system="--no-system" not in argv)
    if not quiet:
        print("Report page saved: " + p1)
        if p2: print("Share-for-help page (personal details removed, nothing sent): " + p2)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        sys.exit(130)
    except OSError:
        print("The report page couldn't be saved (the stick may be full or read-only). The text report is unchanged.")
        sys.exit(1)
    except Exception:
        print("The report page couldn't be made this time. The text report is unchanged and still has everything.")
        sys.exit(1)
