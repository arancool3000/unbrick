#!/usr/bin/env python3
"""Runs Unbrick for real on a throwaway computer (GitHub's Macs, Windows PCs and Linux) and says what went wrong.

  realcheck.py stick               make a stick: a small FAT32 disk called UNBRICK, or a folder where that can't be done
  realcheck.py units               read every script with this computer's own bash, Python and PowerShell; run the unit tests
  realcheck.py look                every tool's look-only command, as the app runs it (with admin rights)
  realcheck.py person              the same as an ordinary person: no admin rights, the computer's own Python (Mac and Linux)
  realcheck.py app                 the app's own server: every page it asks for, one tool, and Stop
  realcheck.py screens             pictures of the settings guide (Mac) and of the app's window (Mac and Windows)
  realcheck.py fix                 fix and undo round trips (tools.py); the computer must end up as it was
  realcheck.py auto                the main repair in automatic mode, then a look afterwards

A tool fails for: a traceback or script error (also one it hides in its details file), not finishing in time, more than
200 lines, asking for a password, or changing anything while only looking. Everything it said is printed, folded up.
fix and auto change the computer they run on, so they refuse to start anywhere but on GitHub or with REALCHECK_THROWAWAY=yes.
Only the Python standard library."""
import glob, json, os, platform, re, shutil, signal, subprocess, sys, tempfile, threading, time

HERE = os.path.dirname(os.path.abspath(__file__)); REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE); sys.dont_write_bytecode = True
import tools

OS = tools.OS; WIN = OS == "win"
TEMP = os.path.join(os.path.realpath(tempfile.gettempdir()), "unbrick-real-check")
STICK = os.environ.get("REALCHECK_STICK") or os.path.join(TEMP, "stick")
OUT = os.environ.get("REALCHECK_OUT") or os.path.join(TEMP, "out")
HOME = os.path.expanduser("~")
MAX_LINES = 200
# a computer someone just bought: none of the extras GitHub's machines have (GNU tools, Git's bash, Homebrew)
SYS = os.environ.get("SystemRoot", r"C:\Windows")
PLAIN_PATH = {"mac": "/usr/bin:/bin:/usr/sbin:/sbin", "linux": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
              "win": ";".join((SYS + r"\System32", SYS, SYS + r"\System32\Wbem", SYS + r"\System32\WindowsPowerShell\v1.0", SYS + r"\System32\OpenSSH"))}[OS]

# ---------- what counts as wrong ----------
SCRIPT_ERROR = [(re.compile(p, re.M), what) for p, what in (
    (r"Traceback \(most recent call last\)|^\s*(?:SyntaxError|NameError|TypeError|AttributeError|KeyError|IndexError|ValueError|UnicodeEncodeError|UnicodeDecodeError|ModuleNotFoundError|ImportError): ", "Python traceback"),
    (r"^\S*: line \d+: (?!.*(?:No such file|ermission denied|not permitted|Killed|Terminated|Broken pipe))|command not found|syntax error near|unbound variable|bad substitution|integer (?:expression )?expected|unary operator expected|ambiguous redirect", "shell script error"),
    (r"^\S+: (?:illegal|invalid|unrecognized|unknown) option|^usage: \S+", "a command was called the wrong way"),
    (r"At line:\d+ char:\d+|At .+\.ps1:\d+ char:\d+|\+ CategoryInfo|FullyQualifiedErrorId|ParserError|is not recognized as (?:the name of a cmdlet|an internal or external command)", "PowerShell error"),
    (r"^\S+:\d+: (?:Syntax|Deprecation|Resource|Runtime|Future|User)Warning: ", "Python warning"))]
GAVE_UP = re.compile(r"something unexpected|unexpected problem|stopped unexpectedly|could not finish on this|check couldn'?t run (?:here|on this computer)|couldn'?t run on this computer|problem it could not handle|failed unexpectedly", re.I)
PASSWORD = re.compile(r"(?im)^\s*(?:\[sudo\] .*|(?:\S+'s |admin )?password(?: for [^:]+)?: ?|enter (?:your )?pass(?:word|phrase)[^:]{0,40}: ?)$")
PROMPT_PROGRAMS = {"mac": r"SecurityAgent|authorizationhost", "win": r"consent\.exe|CredentialUIBroker\.exe", "linux": r"polkit-agent-helper-1|ssh-askpass|pinentry\S*"}[OS]
ALARM = re.compile(r"\b(PROBLEM|WARNING|ALERT|DANGER|FOUND)\b")
# where a look may write on the stick: its reports, and lists of what it found
STICK_OK = re.compile(r"^Tools/clamav-db/unbrick-|^(Reports|Quarantine|Learned|Logs|Recovered)(/|$)|__pycache__|\.gui-url$|^\.|^System Volume Information|^settings\.json$|^VERSION$")

# what a fix may leave on the stick after its undo, and why. Said in the table each time; anything else left behind is a fault
KEPT = [(re.compile(p), why) for p, why in ((r"^Tools/clamav-db/unbrick-\w+\.\w+$", "extra virus fingerprints made from this computer's own"), (r"^Undo/.+/undone-|^Undo/[^/]+/undone-", "its record of the finished undo"), (r"^Vault/", "originals for unlocking files after ransomware"),
                                             (r"^Tools/3rdparty/", "a free program it downloaded, for next time"))]
def on_purpose(change):
    m = re.match(r"new stick: (.+): \d+ bytes$", change); return next((why for rx, why in KEPT if m and rx.search(m.group(1))), None)

def judge(r, mode="look"):
    """(problems, notes) for one finished run."""
    bad, notes = [], []; text = "\n".join(r["lines"])
    if r["hung"]: bad.append(f"didn't finish in {r['limit']} seconds" + ("" if r["lines"] else " and said nothing"))
    for rx, what in SCRIPT_ERROR:
        m = rx.search(text)
        if m: bad.append(f"{what}: {line_at(text, m.start())}")
    m = PASSWORD.search(text)
    if m: bad.append(f"asked for a password: {m.group(0).strip()}")
    for p in r["prompts"]: bad.append(f"asked for a password: {p}")
    if len(r["lines"]) > MAX_LINES: bad.append(f"{len(r['lines'])} lines of output (at most {MAX_LINES})")
    m = GAVE_UP.search(text)
    if m: bad.append(f"a step crashed and was covered up: {line_at(text, m.start())}")
    if not r["hung"] and (r["rc"] is None or r["rc"] < 0 or r["rc"] >= 64): bad.append(f"ended with code {r['rc']}")
    if not r["lines"] and not r["hung"]: bad.append("said nothing at all")
    for l in r["hidden"]: bad.append(f"hidden in its details file: {l}")
    for t in r["trace"]:
        if t["k"] == "raise" and t["t"] in ("NameError", "UnboundLocalError"): bad.append(f"hidden {t['t']} in {t['f']} line {t['l']}: {t['m']}")
        elif t["k"] == "raise" and t["t"] in ("TypeError", "AttributeError", "UnicodeDecodeError", "UnicodeEncodeError", "SyntaxError"): notes.append(f"caught {t['t']} in {t['f']} line {t['l']}: {t['m']}")
        elif t["k"] == "odd": notes.append(f"this computer didn't understand: {t['c'][:160]}  ->  {t['m'][:120]}")
        elif t["k"] == "missing": notes.append(f"not on this computer: {t['c'][:120]}")
        elif t["k"] == "slow": notes.append(f"slow, {t['s']} s: {t['c'][:160]}")
        elif t["k"] == "timeout": notes.append(f"gave up waiting for: {t['c'][:160]}")
    if any("raise" == t["k"] for t in r["trace"]) and any("covered up" in b for b in bad):
        notes += [f"raised just before: {t['t']} in {t['f']} line {t['l']}: {t['m']}" for t in r["trace"] if t["k"] == "raise"][-12:]
    if r["first"] is not None and r["first"] > 5: notes.append(f"said nothing for the first {r['first']:.0f} seconds")
    if "\ufffd" in text or "â€" in text or "Ã©" in text: notes.append(f"garbled letters: {next(l for l in r['lines'] if any(g in l for g in (chr(0xfffd), 'â€', 'Ã©')))[:120]}")
    for p in r["left"]: (bad if mode == "look" else notes).append(f"left a program running: {p[:140]}")
    return list(dict.fromkeys(bad)), list(dict.fromkeys(notes))

def line_at(text, i):
    a = text.rfind("\n", 0, i) + 1; b = text.find("\n", i); return text[a:b if b > 0 else None].strip()[:200]

# ---------- running one command ----------
def base_env(person=False):
    """The environment the app gives its tools: nothing of GitHub's, and the plain PATH of an ordinary computer."""
    e = {k: v for k, v in os.environ.items() if not re.match(r"(GITHUB|RUNNER|ACTIONS|AGENT|INPUT|REALCHECK|DOTNET|JAVA|ANDROID|NPM|PIPX|HOMEBREW|pythonLocation|PYTHON|LD_LIBRARY)", k, re.I)} if WIN else \
        {k: os.environ[k] for k in ("USER", "LOGNAME", "LANG", "TMPDIR", "TERM", "SHELL", "XDG_RUNTIME_DIR") if k in os.environ}
    shim = os.path.join(OUT, "standins-person" if person else "standins-admin")
    e.update(HOME=HOME, PATH=(PLAIN_PATH if WIN else shim + ":" + PLAIN_PATH), UNBRICK_STICK=STICK, UNBRICK_USER_HOME=HOME, UNBRICK_HOME=HOME, UNBRICK_NO_BRAIN="1",
             PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=os.path.join(HERE, "trace"), REALCHECK_PROMPTS=os.path.join(OUT, "prompts.txt"))
    if hasattr(os, "getuid"): e["UNBRICK_UID"] = str(os.getuid())
    return e

def stand_ins():
    """Mac and Linux: commands that would open a password window write that down instead."""
    os.chmod(tools.write(os.path.join(OUT, "prompts.txt"), ""), 0o666)
    if WIN: return
    say = 'echo "$(basename "$0") $*" | tr "\\n" " " | cut -c1-200 >>"$REALCHECK_PROMPTS"; echo >>"$REALCHECK_PROMPTS"'
    osa = ('#!/bin/sh\ncase "$*" in *"administrator privileges"*|*"hidden answer"*) ' + say + '; echo "execution error: User canceled. (-128)" >&2; exit 1;; esac\nexec /usr/bin/osascript "$@"\n')
    sudo = ('#!/bin/sh\nv=; for a in "$@"; do [ -n "$v" ] && { v=; continue; }; case "$a" in --non-interactive|-n*|-[a-zA-Z]*n*|-k|-K) echo "sudo: a password is required" >&2; exit 1;; -[ugUpCh]) v=1;; -*|*=*) ;; *) break;; esac; done\n' + say +
            '\necho "sudo: a password is required" >&2; exit 1\n')
    box = "#!/bin/sh\n" + say + "\nexit 126\n"
    for d, what in (("standins-admin", {"osascript": osa}), ("standins-person", {"osascript": osa, "sudo": sudo, "pkexec": box, "doas": box, "su": box})):
        d = os.path.join(OUT, d); os.makedirs(d, exist_ok=True)
        for n, text in what.items():
            if n in ("osascript",) and OS != "mac": continue
            with open(os.path.join(d, n), "w") as f: f.write(text)
            os.chmod(os.path.join(d, n), 0o755)

def processes():
    """{pid: (parent, command line)}"""
    try:
        if WIN:
            o = subprocess.run(["powershell", "-NoProfile", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-CimInstance Win32_Process | ForEach-Object { \"$($_.ProcessId) $($_.ParentProcessId) $($_.Name) $($_.CommandLine)\" }"],
                               capture_output=True, timeout=60).stdout
        else: o = subprocess.run(["ps", "-axww", "-o", "pid=", "-o", "ppid=", "-o", "command="], capture_output=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError): return {}
    out = {}
    for l in o.decode("utf-8", "replace").splitlines():
        m = re.match(r"\s*(\d+)\s+(\d+)\s+(.*)", l)
        if m: out[int(m.group(1))] = (int(m.group(2)), m.group(3))
    return out

def children(pid, ps):
    out = []; todo = [pid]
    while todo:
        p = todo.pop(); kids = [k for k, (pp, _) in ps.items() if pp == p and k not in out and k != p]; out += kids; todo += kids
    return out

def end(pids):
    if not pids: return
    if WIN:
        for p in pids: subprocess.run(["taskkill", "/F", "/T", "/PID", str(p)], capture_output=True)
        return
    subprocess.run((["sudo", "-n"] if os.geteuid() else []) + ["kill", "-KILL", *map(str, pids)], capture_output=True)

def prompt_programs():
    try:
        o = subprocess.run(["tasklist", "/fo", "csv", "/nh"] if WIN else ["ps", "-ax", "-o", "pid=", "-o", "comm="], capture_output=True, timeout=20).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError): return set()
    return {l.strip()[:80] for l in o.splitlines() if re.search(PROMPT_PROGRAMS, l)}

def expand(argv, py, tmp):
    """PY, SH and PS in tools.py become this computer's Python, bash and PowerShell; STICK, HOME, TMP and REPORT the real places."""
    f = os.path.join(STICK, "ScanAndFix", argv[1])
    a = {"PY": [py, f], "SH": ["bash", f], "PS": ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", f]}[argv[0]]
    reports = sorted((p for p in glob.glob(os.path.join(STICK, "Reports", "*.txt"))), key=os.path.getmtime)
    here = {"STICK": STICK, "HOME": HOME, "TMP": tmp, "REPORT": reports[-1] if reports else os.path.join(STICK, "README.md")}
    return a + [place(x, here) for x in argv[2:]]

def place(x, here):
    for k, v in here.items():
        if x == k: return v
        if x.startswith(k + "/"): return os.path.join(v, *x.split("/")[1:])
    return x

def run(cmd, env=None, limit=120, admin=True, stdin=None, person=False):
    """Run one command the way the app does (no terminal, nothing typed) and record all it did."""
    log = tools.write(os.path.join(OUT, "trace.jsonl"), ""); os.chmod(log, 0o666)
    pf = tools.write(os.path.join(OUT, "prompts.txt"), "")
    e = base_env(person); e.update(env or {}); e["REALCHECK_LOG"] = log
    enc = "oem" if WIN and cmd[0] == "powershell" else "utf-8"      # as the app reads it
    full = list(cmd)
    if admin and not WIN and os.geteuid() != 0:
        if OS == "linux" and e["HOME"] == HOME: e["HOME"] = "/root"           # what pkexec does: "~" is then root's
        full = ["sudo", "-n", "env"] + [f"{k}={v}" for k, v in e.items()] + full
    before = prompt_programs(); seen = set(); t0 = time.time(); lines = []; first = [None]; hung = False
    old = {p: os.path.getsize(p) for p in details()}
    try:
        p = subprocess.Popen(full, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.PIPE if stdin else subprocess.DEVNULL, env=e,
                             cwd=os.path.join(STICK, "ScanAndFix"), **({} if WIN else {"start_new_session": True}))
    except OSError as ex: return dict(rc=127, lines=[f"couldn't start: {ex}"], secs=0, first=None, hung=False, limit=limit, prompts=[], hidden=[], trace=[], left=[], cmd=cmd)
    if stdin: p.stdin.write(stdin.encode()); p.stdin.close()
    def reader():
        for raw in iter(p.stdout.readline, b""):
            if first[0] is None: first[0] = time.time() - t0
            if len(lines) < 50000: lines.append(raw.decode(enc, "replace").rstrip("\r\n"))
    th = threading.Thread(target=reader, daemon=True); th.start(); look = 0
    while p.poll() is None:
        time.sleep(0.05)
        if time.time() - t0 > limit: hung = True; break
        if time.time() - look > 3: look = time.time(); seen |= prompt_programs() - before
    ps = processes()
    if hung: end(children(p.pid, ps) + [p.pid]); p.wait(20)
    secs = time.time() - t0; th.join(5)
    if not th.is_alive(): p.stdout.close()
    kids = [] if hung else leftovers(ps)
    trace = []
    for l in tools.read(log).splitlines():
        try: trace.append(json.loads(l))
        except ValueError: pass
    prompts = [l.strip() for l in tools.read(pf).splitlines() if l.strip()] + sorted(f"window opened ({s})" for s in seen)
    hidden = []
    for d in details():
        try:
            with open(d, "rb") as f: f.seek(old.get(d, 0)); text = f.read(3_000_000).decode("utf-8", "replace")
        except OSError: text = ""
        for rx, what in SCRIPT_ERROR[:4]:
            hidden += [f"{line_at(text, m.start())} ({os.path.basename(d)})" for m in rx.finditer(text)][:4]
    r = dict(rc=p.returncode, lines=lines, secs=secs, first=first[0], hung=hung, limit=limit, prompts=prompts, hidden=list(dict.fromkeys(hidden))[:8], trace=trace, left=[c for _, c in kids], cmd=cmd)
    end([k for k, _ in kids]); return r

def details():
    """Files where the scripts keep raw errors away from the screen."""
    t = tempfile.gettempdir()
    return [p for g in ("Quarantine/*/details.log", "Reports/details/*.log", "Prepared/*/details.log", "Reports/*error*.log") for p in glob.glob(os.path.join(STICK, *g.split("/")))] + \
           [p for p in (os.path.join(t, "unbrick-debug.log"), os.path.join(t, "unbrick-error.log")) if os.path.isfile(p)]

def leftovers(ps):
    """Programs from the stick that are still going after the tool ended."""
    mine = {os.getpid(), os.getppid()}; tag = os.path.join(STICK, "ScanAndFix")
    for _ in range(2):
        out = [(k, c) for k, (pp, c) in ps.items() if tag in c and k not in mine and "realcheck.py" not in c]
        if not out: return []
        time.sleep(2); ps = processes()      # it may just be closing
    return [(k, c) for k, (pp, c) in ps.items() if tag in c and k not in mine and "realcheck.py" not in c]

# ---------- before and after ----------
NOISE = set()
def snapshot():
    cmd = [sys.executable, os.path.join(HERE, "state.py"), "--home", HOME]
    if not WIN and os.geteuid() != 0: cmd = ["sudo", "-n", "env", f"UNBRICK_UID={os.getuid()}"] + cmd
    try: s = json.loads(subprocess.run(cmd, capture_output=True, timeout=240).stdout.decode("utf-8", "replace") or "{}")
    except (OSError, subprocess.SubprocessError, ValueError): s = {}
    if len(s) < 20:      # a check that can't see must never say all is well
        blind = "recording this computer's settings"
        if not any(r[1] == blind for r in ROWS): row(blind, ["it couldn't be done, so changes a tool makes can't be seen"])
        return {}
    for d, dirs, fs in os.walk(STICK):
        rel = os.path.relpath(d, STICK).replace(os.sep, "/"); rel = "" if rel == "." else rel + "/"
        dirs[:] = [x for x in dirs if not STICK_OK.search(rel + x)]
        for f in fs:
            if not STICK_OK.search(rel + f):
                try: s[f"stick: {rel}{f}"] = f"{os.path.getsize(os.path.join(d, f))} bytes"
                except OSError: pass
    return s

DEFENDER = re.compile(r"(Windows Defender.Platform.)[\d.\-]+", re.I)
def by_windows(k, x, y):
    """Defender replaces itself with a newer version whenever it likes: the same line with another version number, and its own two firewall
    rules under new names. Also Windows writing down that a protection is off, which it was without the note. By value, so a real change still counts."""
    if x and y and DEFENDER.search(x) and DEFENDER.sub(r"\1", x) == DEFENDER.sub(r"\1", y): return True
    if "RestrictedServices" in k and DEFENDER.search(x or y or ""): return True
    return k.endswith("\\Lsa\\RunAsPPL") and x is None and str(y) == "0"

SAID = set()
def changes(a, b):
    """What differs between two recordings, in words. Command output is compared line by line."""
    out = []
    if not a or not b: return out
    for k in sorted(set(a) | set(b)):
        x, y = a.get(k), b.get(k)
        if x == y or k in NOISE: continue
        if WIN and by_windows(k, x, y):
            if k not in SAID: SAID.add(k); print(f"  Windows' own doing, not counted: {k}: {str(x)[:110]} -> {str(y)[:110]}")      # never left out in silence
            continue
        if x is None: out.append((k, f"new {k}: {y[:120]}"))
        elif y is None: out.append((k, f"gone {k}"))
        elif "\n" in x + y or k.startswith("setting"):
            xs, ys = x.splitlines(), y.splitlines()
            d = [f"-{l.strip()[:110]}" for l in xs if l not in ys][:3] + [f"+{l.strip()[:110]}" for l in ys if l not in xs][:3]
            out.append((k, f"{k}: {'  '.join(d) or 'order changed'}"))
        else: out.append((k, f"{k}: {x[:90]} -> {y[:90]}"))
    return out

def real_changes(a, b):
    """Changes that hold still. What moves again with nothing running is the computer's own doing."""
    ch = changes(a, b)
    if not ch: return [], b or a
    time.sleep(4); c = snapshot(); again = {k for k, _ in changes(b, c)}
    for k in again: NOISE.add(k)
    if again: print("  changes by itself, no longer counted: " + ", ".join(sorted(again))[:600])
    return [t for k, t in changes(a, c or b)], c or b

def settle():
    # Mac: the first question to System Events (which names the login items) makes macOS switch its own Folder Actions helper on.
    # Ask it here first, so that isn't put down to a tool.
    if OS == "mac":
        a = snapshot(); subprocess.run(["osascript", "-e", 'tell application "System Events" to get the name of every login item'], capture_output=True, stdin=subprocess.DEVNULL, timeout=60); time.sleep(3)
        for _, t in changes(a, snapshot()): print("  macOS did this itself when System Events was asked: " + t)
    fold("every program that was open before anything ran", sorted({c[:160] for _, c in processes().values()}))
    print("Watching what changes by itself, before anything runs."); a = snapshot(); time.sleep(25 if not os.environ.get("REALCHECK_FAST") else 1); b = snapshot()
    for k, t in changes(a, b): NOISE.add(k)
    if b: print(f"Recorded {len(b)} settings and files. " + (f"{len(NOISE)} change by themselves and are left out: {', '.join(sorted(NOISE))[:900]}" if NOISE else "All of them hold still.")); return b

# ---------- telling people ----------
ROWS = []
def fold(title, lines):
    print(f"::group::{title}")
    for l in lines: print("  " + l.replace("::", ": :"))
    print("::endgroup::", flush=True)

def row(name, bad, notes=(), r=None, extra=""):
    word = "PROBLEM" if bad else "ok"
    ROWS.append((word, name, f"{r['secs']:.0f}" if r else "", f"{r['first']:.1f}" if r and r["first"] is not None else "", str(len(r["lines"])) if r else "", bad[0] if bad else extra))
    print(f"{word:8} {name}" + (f"  {r['secs']:.0f} s, {len(r['lines'])} lines" if r else "") + (f"  {extra}" if extra and not bad else ""))
    for b in bad: print(f"         -> {b}")
    if r:
        said = r["lines"] if len(r["lines"]) <= 260 else r["lines"][:200] + [f"... {len(r['lines']) - 260} lines left out ..."] + r["lines"][-60:]
        fold(f"{name}: everything it said" + (f", and {len(notes)} notes" if notes else ""), [" ".join(map(str, r["cmd"]))[:300], ""] + said + ([""] + ["note: " + n for n in notes] if notes else []))
    elif notes: fold(f"{name}: notes", list(notes))

def skip(name, why): ROWS.append(("not here", name, "", "", "", why)); print(f"not here {name}  {why}")

def table(title, cols=("", "tool", "secs", "first word", "lines", "")):
    bad = [r for r in ROWS if r[0] == "PROBLEM"]; ran = [r for r in ROWS if r[0] != "not here"]
    what = f"{platform.system()} {platform.mac_ver()[0] or platform.release()} {platform.machine()}"
    w = [max(len(str(r[i])[:46]) for r in ROWS + [cols]) for i in range(5)] if ROWS else [0] * 5
    print(f"\n==== {title}, {what}: {len(ran)} ran, {len(bad)} with a problem ====")
    print("  ".join(c.ljust(w[i]) for i, c in enumerate(cols[:5])))
    for r in sorted(ROWS, key=lambda r: ("PROBLEM", "ok", "not here").index(r[0])): print("  ".join(str(c)[:46].ljust(w[i]) for i, c in enumerate(r[:5])) + "  " + r[5][:150])
    f = os.environ.get("GITHUB_STEP_SUMMARY")
    if f:
        with open(f, "a", encoding="utf-8") as h:
            h.write(f"### {title}: {what}\n{len(ran)} ran, {len(bad)} with a problem\n\n| | tool | secs | lines | what |\n|---|---|---|---|---|\n")
            for r in bad + [r for r in ROWS if r[0] == "ok"]: h.write(f"| {r[0]} | {r[1]} | {r[2]} | {r[4]} | {r[5][:300].replace('|', '/').replace('<', '(')} |\n")
            h.write("\n")
    if bad: print("::error::" + f"{title}: " + ", ".join(r[1] for r in bad)[:900])
    sys.stdout.flush(); return 1 if bad else 0

# ---------- the stick ----------
def small_disk():
    """A 1 GB FAT32 disk called UNBRICK in a file, attached like a real stick. Returns where it shows up."""
    img = os.path.join(TEMP, "stick-disk"); os.makedirs(TEMP, exist_ok=True)
    def do(*a, text=None):
        r = subprocess.run(a, input=text, capture_output=True, text=True, errors="replace", timeout=180)
        if r.returncode: raise OSError(f"{a[0]}: {(r.stderr or r.stdout).strip()[-200:]}")
    if os.environ.get("REALCHECK_STICK"): raise OSError("a folder was named for it")
    if OS == "mac":
        at = "/Volumes/UNBRICK"
        try: do("hdiutil", "create", "-size", "1g", "-type", "SPARSE", "-fs", "MS-DOS FAT32", "-volname", "UNBRICK", img)
        except OSError: do("hdiutil", "create", "-size", "1g", "-type", "SPARSE", "-fs", "MS-DOS", "-volname", "UNBRICK", img)
        do("hdiutil", "attach", img + ".sparseimage")
    elif OS == "linux":
        at = f"/media/{os.environ.get('USER', 'me')}/UNBRICK"; do("truncate", "-s", "1G", img); do("mkfs.vfat", "-F", "32", "-n", "UNBRICK", img)
        do("sudo", "-n", "mkdir", "-p", at); do("sudo", "-n", "mount", "-o", f"loop,uid={os.getuid()},gid={os.getgid()},umask=022,shortname=mixed,utf8", img, at)
    else:
        at = "U:\\"; do("diskpart", text=f'create vdisk file="{img}.vhd" maximum=1024 type=expandable\nattach vdisk\ncreate partition primary\nformat fs=fat32 label=UNBRICK quick\nassign letter=U\n')
    for _ in range(20):
        if os.path.isdir(at): return at
        time.sleep(0.5)
    raise OSError("the disk didn't show up")

def boost(at):
    """Unbrick Boost, which app.yml builds for the stick: without it a Mac is sent to another maker's program."""
    out = os.path.join(TEMP, "boost")
    try: r = subprocess.run(["bash", os.path.join(REPO, "boost", "build.sh"), out], capture_output=True, text=True, errors="replace", timeout=300); why = (r.stderr or r.stdout).strip()[-200:]
    except (OSError, subprocess.SubprocessError) as ex: why = str(ex)
    z = os.path.join(out, "Unbrick-Boost.zip")
    if os.path.isfile(z): os.makedirs(os.path.join(at, "Tools", "Mac"), exist_ok=True); shutil.copyfile(z, os.path.join(at, "Tools", "Mac", "Unbrick-Boost.zip"))
    else: print(f"::warning::Unbrick Boost couldn't be built, so it isn't tried here: {why}")

def fill(at):
    """What app.yml puts on the stick, without the big downloads."""
    for d in ("ScanAndFix", "Guide", "Guides", "brand", "Tools"):
        shutil.copytree(os.path.join(REPO, d), os.path.join(at, d), dirs_exist_ok=True, copy_function=shutil.copyfile, ignore=shutil.ignore_patterns("__pycache__", "ransomlab", "*.pyc"))
    for f in ("README.md", "LICENSE", "Unbrick.desktop"): shutil.copyfile(os.path.join(REPO, f), os.path.join(at, f))
    for d in ("Reports", "Quarantine", "Learned"): os.makedirs(os.path.join(at, d), exist_ok=True)
    if OS == "mac": boost(at)
    tools.write(os.path.join(at, "VERSION"), "v0.2.0\n")
    r = subprocess.run([sys.executable, os.path.join(at, "ScanAndFix", "selfcheck.py"), "manifest", "--stick", at], capture_output=True, text=True, errors="replace"); print((r.stdout + r.stderr).strip()[-400:])

def cmd_stick():
    try: at = small_disk(); fill(at)
    except (OSError, shutil.Error, subprocess.SubprocessError) as ex: print(f"::notice::the stick is a plain folder here ({str(ex)[:200]})"); at = STICK; fill(at)
    if os.environ.get("GITHUB_ENV"):
        with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as f: f.write(f"REALCHECK_STICK={at}\n")
    print(f"The stick is {at}"); return 0

def belongings():
    """Ordinary, healthy files in the person's folders, so a false alarm about them shows. Nothing that is already there is touched."""
    import io, zipfile
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as f: f.writestr("minutes.txt", "Minutes of the meeting\n" * 50)
    body = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>", b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>"]; pdf = b"%PDF-1.4\n"; at = []
    for n, o in enumerate(body, 1): at.append(len(pdf)); pdf += b"%d 0 obj\n%s\nendobj\n" % (n, o)
    x = len(pdf); pdf += b"xref\n0 4\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % i for i in at) + b"trailer\n<</Size 4/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n" % x
    old = time.time() - 90 * 86400
    for p, data in (("Documents/Letter to the bank.txt", "Dear Sir or Madam,\n" * 20), ("Documents/Café menü.txt", "soup\n"), ("Pictures/holiday.png", tools.PNG), ("Desktop/to do.txt", "milk\n"),
                    ("Downloads/invoice.pdf", pdf), ("Downloads/committee papers.zip", z.getvalue())):
        f = os.path.join(HOME, *p.split("/"))
        if not os.path.exists(f): tools.write(f, data); os.utime(f, (old, old))

# ---------- the jobs ----------
def load_gui():
    os.environ.update(UNBRICK_STICK=STICK, UNBRICK_USER_HOME=HOME, UNBRICK_NO_BRAIN="1"); sys.path.insert(0, os.path.join(STICK, "ScanAndFix"))
    import gui
    return gui

def looks(gui, py):
    """(name, command, env, stdin, seconds, needs admin as the app sees it) for every look-only command; a reason instead when it isn't for this computer."""
    def app(action, p): c, e, s = gui.build(action, p); return [py if x == gui.PY else x for x in c], e or {}, s
    c, e, s = app("scan", {}); yield "the main check", c, e, s, 1500
    tmp = work()
    for t in tools.app_ids(gui):
        p = {"id": t, "what": "check", **tools.TYPED.get(t, {})}
        if t == "disksurgeon": p["name"] = tools.write(os.path.join(tmp, "card.img"), b"\0" * 4_000_000)
        try: c, e, s = app("tool", p)
        except gui.Nope as ex: yield t, None, str(ex), None, 0; continue
        yield t, c, e, s, tools.LIMITS.get(t, 120)
    for n, (systems, argv, secs) in tools.MORE.items():
        if OS in systems.split() or systems == "all": yield n, expand(argv, py, tmp), {"MODE": "scan"}, None, secs

WORK = []
def work():
    if not WORK: WORK.append(os.path.realpath(tempfile.mkdtemp(prefix="real check ")))
    return WORK[0]

def forgotten():
    """Scripts nobody listed: a new tool must be run here, or have a reason not to be."""
    used = json.dumps([v[1] for v in tools.MORE.values()]) + " ".join(tools.NOT_RUN.values()) + open(os.path.join(STICK, "ScanAndFix", "gui.py"), encoding="utf-8").read().split("def tool_cmd", 1)[-1].split("def build", 1)[0]
    fs = [f for f in os.listdir(os.path.join(STICK, "ScanAndFix")) if re.search(r"\.(py|sh|ps1)$", f) and "Scan and Fix" not in f and "Start Here" not in f]
    gone = [f for f in sorted(fs) if f not in used and f[:-3] not in used and f != "windows-scan-fix.ps1"]
    if gone: print("::warning::never run by real-check (add to .github/scripts/real-check/tools.py): " + ", ".join(gone))

def cmd_look(person=False, only=()):
    stand_ins(); belongings(); gui = load_gui(); py = sys.executable
    if person:
        if WIN: print("Windows: the app always runs as administrator, so there is nothing to do here."); return 0
        py = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else py; print("With", py, subprocess.run([py, "--version"], capture_output=True, text=True).stdout.strip())
    else: forgotten()
    was = settle()
    for name, cmd, env, stdin, secs in looks(gui, py):
        if only and name not in only: continue
        if cmd is None: skip(name, env); continue
        r = run(cmd, env, secs, admin=not person, stdin=stdin, person=person); bad, notes = judge(r)
        ch, was = real_changes(was, snapshot())
        bad += [f"changed something while only looking: {c}" for c in ch[:12]]
        n = sum(1 for l in r["lines"] if ALARM.search(l)); row(name, bad, notes, r, f"{n} warning(s) on a healthy computer" if n else "")
    return table("As an ordinary person, no admin rights" if person else "Looking only")

def cmd_fix(only=()):
    throwaway(); stand_ins(); belongings(); settle()
    for t in tools.TRIPS:
        if OS not in t.systems.split() or only and t.name not in only: continue
        x = {"HOME": HOME, "TMP": work(), "STICK": STICK}; bad, notes, all_, kept = [], [], [], []; secs = 0; planted = False
        env = {"MODE": "auto", **{k: place(v, x) for k, v in t.env.items()}}
        def go(part, cmds):
            nonlocal secs
            for c in cmds or ():
                r = run(expand(c, sys.executable, x["TMP"]), env, t.seconds); b, n = judge(r, "fix"); secs += r["secs"]
                bad.extend(f"{part}: {i}" for i in b); notes.extend(f"{part}: {i}" for i in n); all_.extend([f"--- {part}: {' '.join(c[1:])}"] + r["lines"])
        try:
            t.plant(x); planted = True; before = snapshot()
            go("fix", t.fix); w = t.fixed(x)
            if w: bad.append(w)
            did = [c for _, c in changes(before, snapshot())]; notes += [f"the fix changed {c}" for c in did[:25]]
            if t.undo: go("undo", t.undo); w = t.back(x)
            if t.undo and w: bad.append(w)
            left, _ = real_changes(before, snapshot())
            told = [c for c in left if any(re.search(rx, c) and re.search(says, "\n".join(all_)) for rx, says in t.told)]       # only if the person was told in so many words
            notes += [f"left like this, and it said so: {c}" for c in told]
            kept = [(c, on_purpose(c)) for c in left if c not in told]; left = [c for c, why in kept if not why]; kept = [(c, why) for c, why in kept if why]
            notes += [f"kept on the stick on purpose, {why}: {c}" for c, why in kept]
            if t.same: bad += [f"{'after undo' if t.undo else 'no undo, but it changed'}: {c}" for c in left[:12]]
            else: notes += [f"after undo: {c}" for c in left[:12]]
        except Exception as ex: bad.append(f"the test itself stopped: {type(ex).__name__}: {str(ex)[:200]}")
        finally:
            if planted:
                try: t.clean(x)
                except Exception as ex: notes.append(f"cleaning up: {type(ex).__name__}: {ex}")
        row(t.name, bad, notes, dict(secs=secs, first=None, lines=all_, cmd=["fix, look, undo, look"]), ("fixed, undone, nothing left behind" if t.undo else "no lasting change") + "".join(f"; kept on the stick on purpose: {w}" for w in dict.fromkeys(w for _, w in kept)))
    print(tools.NOT_FIXED_HERE); return table("Fix, then undo")

def cmd_auto():
    """The main repair button, for real. What it changed is printed; only errors, hangs and floods fail."""
    throwaway(); stand_ins(); belongings(); gui = load_gui(); a = settle()
    c, e, s = gui.scan_cmd("auto"); r = run(c, e, 2400); bad, notes = judge(r, "fix"); b = snapshot()
    row("the main repair, automatic", bad, notes + [f"it changed {t}" for _, t in changes(a, b)[:80]], r)
    c, e, s = gui.scan_cmd("scan"); r = run(c, e, 1500); bad, notes = judge(r)
    row("the check afterwards", bad, notes, r); return table("The main repair")

def cmd_app(only=()):
    """Start the app's helper the way the app does, then ask it for everything the page asks for."""
    import urllib.request
    stand_ins(); d = tempfile.mkdtemp(prefix="realcheck-app-"); port = os.path.join(d, "port"); token = "real-check-token"
    tools.write(os.path.join(d, "token"), token); e = base_env()
    cmd = [sys.executable, os.path.join(STICK, "ScanAndFix", "gui.py"), "--serve", port]
    full = ["sudo", "-n", "env"] + [f"{k}={v}" for k, v in e.items()] + cmd if not WIN and os.geteuid() else cmd
    t0 = time.time(); h = subprocess.Popen(full, env=e, stdout=open(os.path.join(OUT, "app.txt"), "wb"), stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    while not os.path.exists(port) and h.poll() is None and time.time() - t0 < 60: time.sleep(0.1)
    if not os.path.exists(port): row("the app's helper starts", ["it never started: " + tools.read(os.path.join(OUT, "app.txt"))[-300:]]); return table("The app's server")
    row("the app's helper starts", [], extra=f"{time.time() - t0:.1f} s"); base = f"http://127.0.0.1:{open(port).read().strip()}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    def ask(path, body=None, t=60):
        q = "&" if "?" in path else "?"
        rq = urllib.request.Request(f"{base}{path}{q}t={token}", data=None if body is None else json.dumps(body).encode(), method="GET" if body is None else "POST")
        with opener.open(rq, timeout=t) as f: return f.read().decode("utf-8", "replace")
    def stream(job, limit):
        out = []; t = time.time()
        with opener.open(f"{base}/stream?job={job}&t={token}", timeout=limit) as f:
            for raw in f:
                l = raw.decode("utf-8", "replace").strip()
                if l.startswith("event: done"): return out, True
                if l.startswith("data: "): out.append(str(json.loads(l[6:])))
                if time.time() - t > limit: break
        return out, False
    def check(name, fn):
        t = time.time()
        try: bad, extra = fn()
        except Exception as ex: bad, extra = [f"{type(ex).__name__}: {str(ex)[:200]}"], ""
        s = time.time() - t
        if s > 20 and not name.startswith(("a tool", "stop")): bad = bad + [f"took {s:.0f} seconds"]
        row(name, bad, extra=f"{s:.1f} s {extra}")
    def page():
        h = ask("/"); return ([] if "__TOKEN__" not in h and "</html>" in h.lower() else ["the page came back incomplete"]), f"{len(h) // 1000} KB"
    def data(path, want):
        def f():
            j = json.loads(ask(path)); t = json.dumps(j); bad = ["it answered with an error: " + t[:200]] if '"error"' in t else []
            return bad + ([] if want(j) else [f"unexpected answer: {t[:200]}"]), t[:160]
        return f
    check("the page", page)
    check("this computer", data("/info", lambda j: j.get("os") and j.get("disk_total_gb") and j.get("uptime_h") is not None and j.get("os_version")))
    check("drives", data("/drives", lambda j: isinstance(j, list) and j and any(x.get("system") for x in j)))
    check("folders", data("/folders", lambda j: isinstance(j, list) and any(x["label"] == "Home folder" and os.path.samefile(x["path"], HOME) for x in j)))
    check("browse", data("/browse", lambda j: j.get("dirs") is not None)); check("settings", data("/settings", lambda j: j["can"]["os"]))
    check("privacy facts", data("/privacy", lambda j: j)); check("reports", data("/reports", lambda j: isinstance(j, list))); check("stick mending", data("/heal", lambda j: "done" in j))
    def a_tool():
        j = json.loads(ask("/run", {"action": "tool", "id": "startup", "what": "check"})); out, done = stream(j["job"], 120); return ([] if done and out else ["it never finished"]) + [f"the page would show a failure: {l[:200]}" for l in out if l.startswith("[[fail")], f"{len(out)} lines"
    check("a tool, from button to answer", a_tool)
    def stop():
        j = json.loads(ask("/run", {"action": "tool", "id": "diskspace", "what": "check"})); time.sleep(4); r = json.loads(ask("/stop", {"job": j["job"]})); time.sleep(3)
        left = [c for k, (pp, c) in processes().items() if os.path.join(STICK, "ScanAndFix") in c and "gui.py" not in c and "realcheck.py" not in c and "selfcheck.py heal" not in c]      # (the stick mending itself in the background isn't the stopped job)
        return ([] if r.get("stopped") else ["it said the job is still running"]) + [f"still running after Stop: {c[:140]}" for c in left], ""
    check("stop stops everything", stop)
    try: ask("/quit", {})
    except Exception: pass
    time.sleep(2); up = {k: c for k, (pp, c) in processes().items() if "gui.py" in c and "--serve" in c}; end(list(up)); bad = [c[:140] for c in up.values()]
    row("closes when asked", [f"still running: {b}" for b in bad]); said = tools.read(os.path.join(OUT, "app.txt")).strip()
    if said: row("the helper's own output", [f"it printed: {line_at(said, len(said) - 1)}"] if "Traceback" in said else [], said.splitlines()[:40])
    return table("The app's server")

# ---------- pictures ----------
def shoot(f, why):
    """A picture of the whole screen in f. Where the computer forbids it, the reason goes in why: that is never the tool's fault."""
    try:
        if WIN:
            ps = ("$ErrorActionPreference='Stop'; Add-Type -AssemblyName System.Windows.Forms,System.Drawing; $b=[Windows.Forms.SystemInformation]::VirtualScreen; $i=New-Object Drawing.Bitmap $b.Width,$b.Height; "
                  f"[Drawing.Graphics]::FromImage($i).CopyFromScreen($b.Location,[Drawing.Point]::Empty,$b.Size); $i.Save('{f}')")
            r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, timeout=60)
        else: r = subprocess.run(["/usr/sbin/screencapture", "-x", f], capture_output=True, timeout=60)
        if r.returncode or not os.path.isfile(f): why.append((r.stderr or r.stdout).decode("utf-8", "replace").strip()[:120] or "no reason given")
    except (OSError, subprocess.SubprocessError) as ex: why.append(type(ex).__name__)

def app_window(pid):
    """(left, top, right, bottom) of the app's window, then of the part of the screen beside the taskbar, the Dock or the menu bar. None if it can't be found."""
    try:
        if WIN:
            import ctypes; from ctypes import wintypes; u = ctypes.windll.user32; r, s = wintypes.RECT(), wintypes.RECT(); h = u.FindWindowW(None, "Unbrick")
            if not h or not u.GetWindowRect(h, ctypes.byref(r)) or not u.SystemParametersInfoW(0x30, 0, ctypes.byref(s), 0): return None
            return r.left, r.top, r.right, r.bottom, s.left, s.top, s.right, s.bottom
        import Quartz; from AppKit import NSScreen
        f, whole = NSScreen.mainScreen().visibleFrame(), NSScreen.mainScreen().frame(); top = whole.size.height - f.origin.y - f.size.height      # AppKit counts from the bottom, Quartz from the top
        mine = [w["kCGWindowBounds"] for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, 0) if w.get("kCGWindowOwnerPID") == pid and w.get("kCGWindowLayer") == 0]
        b = max(mine, key=lambda b: b["Width"] * b["Height"]); return b["X"], b["Y"], b["X"] + b["Width"], b["Y"] + b["Height"], f.origin.x, top, f.origin.x + f.size.width, top + f.size.height
    except Exception as ex: print(f"  (couldn't measure the window: {type(ex).__name__}: {str(ex)[:120]})"); return None

def cmd_screens():
    """What a person sees: the settings guide beside the Mac's Settings, and the app's own window. Someone has to look at the pictures."""
    if OS == "linux": print("Linux: these computers have no screen."); return 0
    stand_ins(); shots = os.path.join(OUT, "pictures"); shutil.rmtree(shots, ignore_errors=True); os.makedirs(shots)
    if os.environ.get("GITHUB_ENV"):
        with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as f: f.write(f"REALCHECK_PICTURES={shots}\n")
    said = lambda why, names: (f"no picture, this computer doesn't allow one: {why[0]}" if why else "picture: " + ", ".join(names))
    if OS == "mac":
        for perm in ("full-disk", "notifications"):
            why = []; names = [f"settings-{perm}-6s.png", f"settings-{perm}-10s.png"]
            timers = [threading.Timer(t, shoot, (os.path.join(shots, n), why)) for t, n in zip((6, 10), names)]
            for t in timers: t.start()
            r = run([sys.executable, os.path.join(STICK, "ScanAndFix", "settingsguide.py"), "open", perm, "--seconds", "12"], limit=90, admin=False)
            for t in timers: t.cancel(); t.join()
            text = "\n".join(r["lines"]); tools.write(os.path.join(shots, f"settings-{perm}.txt"), text + "\n"); on = "already on" in text; bad, notes = judge(r, "fix")
            subprocess.run(["pkill", "-x", "System Settings"], capture_output=True)
            if not on and "[2/2] Stash is next to Settings" not in text: bad.append("the window beside Settings didn't open" + (", so the steps went to the browser" if "open in your browser" in text else ""))
            row(f"settings guide: {perm}", bad, notes, r, "already on here, so nothing was shown" if on else said(why, names))
            if not on: break
    # the app itself. "Preview" is its own setting for this: the countdown to an automatic repair stands still
    log = os.path.join(shots, "app-window.txt"); shown = os.path.join(OUT, "shown"); why = []; bad = []; tools.write(shown, ""); os.remove(shown)
    e = base_env(); e.update(UNBRICK_PREVIEW="1", UNBRICK_SHOWN=shown); t0 = time.time()
    with open(log, "wb") as f: p = subprocess.Popen([sys.executable, os.path.join(STICK, "ScanAndFix", "gui.py")], env=e, stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=STICK)
    while not os.path.exists(shown) and p.poll() is None and time.time() - t0 < 60: time.sleep(0.2)
    took = time.time() - t0
    if not os.path.exists(shown): bad.append("the window never asked for its page")
    time.sleep(8)
    if p.poll() is not None: bad.append(f"it closed by itself with code {p.returncode}")
    where = app_window(p.pid)
    if where: x, y, r, b, l, t, sr, sb = where; took_up = f"window {r - x:.0f} x {b - y:.0f} on a {sr - l:.0f} x {sb - t:.0f} screen, "
    else: took_up = "couldn't measure the window, "
    if where and (x < l - 8 or y < t - 8 or r > sr + 8 or b > sb + 8): bad.append(f"part of the window is off the screen: {took_up[:-2]}")
    shoot(os.path.join(shots, "app-window.png"), why); end(children(p.pid, processes()) + [p.pid]); text = tools.read(log)
    if "Unbrick is open at" in text: bad.append("it opened in the browser, not in its own window")
    if "Traceback" in text: bad.append("Python traceback: " + (text.strip().splitlines() or [""])[-1][:200])
    row("the app's window", bad, text.splitlines()[-40:], extra=f"page asked for after {took:.1f} s, {took_up}" + said(why, ["app-window.png"])); return table("What a person sees")

OLDER = ("tests-car/test_cardoctor.py", "tests-bambu/test_bambudoctor.py", "tests-community/test_community.py", "tests-community/test_ed25519.py", "tests-community/test_adversarial_client.py",
         "tests-diskguard/test_diskguard.py", "tests-paperprinter/test_paperprinter.py", "tests-printer/test_printer.py", "tests-reportai/test_reportai.py", "tests-reportai/test_adversarial.py", "tests-whatbroke.py",
         "ScanAndFix/fixers/undo/tests/test_undo.py", "ScanAndFix/fixers/apps/tests/test_browsers.py", "ScanAndFix/fixers/mcu/test_mcureviver.py")

# Most tests drive the Mac and Linux tools with pretend shell commands, which Windows can't run. These are the ones that work there.
ON_WINDOWS = re.compile(r"\.ps1$|test_(audit_(app|claims|windows)|encryption|passwordhelp|privacy|revive|round2_(app_page|app_server|consoles|realmachines|revive|win_check|win_guard)|scamcheck|ed25519|diskguard)\.py$|tests-reportai/test_adversarial\.py$")

# These drive the Linux tools, or a pretend Mac built from Linux's own commands (GNU date, /proc), so a real Mac can't run them.
NOT_ON_MAC = re.compile(r"test_(audit_(app|disks|files|gadgets|linux|mac|servers|undo)|mac_check|round2_(mac_check|drives|everyday|linux_check|linuxdeep|mac_guard|network|phones|undo|virus|pi_rescue))\.py$")

def cmd_units(only=()):
    """Can this computer's own bash, Python and PowerShell read every script? Then the unit tests, with no internet."""
    names = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=REPO, capture_output=True, text=True).stdout.splitlines()
    src = [f for f in names if f.startswith("ScanAndFix/") and "ransomlab" not in f and os.path.isfile(os.path.join(REPO, f))]; q = lambda f: os.path.join(REPO, f)
    code = ("import sys, warnings; warnings.simplefilter('error')\nbad = 0\nfor f in sys.stdin.read().splitlines():\n    try:\n        with open(f, encoding='utf-8') as h: t = h.read()\n        compile(t, f, 'exec')\n"
            "    except Exception as e: bad = 1; print(f'{f}: {type(e).__name__}: {e}')\nsys.exit(bad)")
    for py in dict.fromkeys([sys.executable] + ([] if WIN else [p for p in ("/usr/bin/python3",) if os.path.exists(p)])):
        r = subprocess.run([py, "-c", code], input="\n".join(q(f) for f in src if f.endswith(".py")), capture_output=True, text=True, errors="replace")
        v = subprocess.run([py, "--version"], capture_output=True, text=True).stdout.strip(); row(f"every tool can be read by {v}", (r.stdout + r.stderr).strip().splitlines()[:20] if r.returncode else [], extra=py)
    if not WIN:
        bad = []
        for f in (f for f in src if f.endswith((".sh", ".command"))):
            r = subprocess.run(["/bin/bash", "-n", q(f)], capture_output=True, text=True, errors="replace")
            if r.returncode or r.stderr.strip(): bad.append(f"{f}: {r.stderr.strip()[:200]}")
        row("every shell script can be read by " + subprocess.run(["/bin/bash", "--version"], capture_output=True, text=True).stdout.split("(")[0].strip(), bad, extra=subprocess.run(["/bin/bash", "-c", "echo $BASH_VERSION"], capture_output=True, text=True).stdout.strip())
    else:
        ps = "$bad=0; foreach($f in [Console]::In.ReadToEnd() -split \"`r?`n\"){ if($f){ $t=$null; $e=$null; [void][Management.Automation.Language.Parser]::ParseFile($f,[ref]$t,[ref]$e); foreach($x in $e){ $bad=1; \"$f line $($x.Extent.StartLineNumber): $($x.Message)\" } } }; exit $bad"
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], input="\n".join(q(f) for f in src if f.endswith(".ps1")), capture_output=True, text=True, errors="replace")
        row("every PowerShell script can be read by Windows PowerShell 5.1", (r.stdout + r.stderr).strip().splitlines()[:20] if r.returncode else [])
    suites = [[sys.executable, f] for f in sorted(f for f in names if re.fullmatch(r"tests/test_\w+\.py", f)) + [f for f in OLDER if f in names]]
    if WIN: suites += [["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", f] for f in ("tests/test_encryption.ps1", "ScanAndFix/fixers/undo/tests/test-undo.ps1")]
    else: suites += [["/bin/bash", "ScanAndFix/fixers/apps/tests/test-common.sh"]] + ([["/bin/bash", "ScanAndFix/fixers/undo/tests/test-mac.sh"]] if OS == "mac" else [])
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "RUNNER_", "ACTIONS_", "REALCHECK_"))}
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8", PYTHONUTF8="1", UNBRICK_NO_BRAIN="1", HTTPS_PROXY="http://127.0.0.1:9", HTTP_PROXY="http://127.0.0.1:9",
               NO_PROXY="localhost,127.0.0.1,::1", no_proxy="localhost,127.0.0.1,::1")      # no internet, but the tests' own little servers must answer
    for s in suites:
        if only and s[-1] not in only: continue
        if OS == "mac" and NOT_ON_MAC.search(s[-1]): skip(s[-1], "made with pretend Linux commands; the real tools run below"); continue
        if WIN and not ON_WINDOWS.search(s[-1]): skip(s[-1], "made with pretend Mac and Linux commands"); continue
        t0 = time.time(); hung = False
        with tempfile.TemporaryFile() as f:
            p = subprocess.Popen(s, cwd=REPO, env=env, stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **({} if WIN else {"start_new_session": True}))
            try: p.wait(240)
            except subprocess.TimeoutExpired: hung = True; end(children(p.pid, processes()) + [p.pid]); p.wait(20)
            f.seek(0); lines = f.read().decode("utf-8", "replace").splitlines()
        fails = [l.strip() for l in lines if re.match(r"\s*(FAIL|ERROR)\b[: ]", l) and not re.search(r"FAIL(ED|URES)?: 0", l)]
        bad = ["didn't finish in 240 seconds"] if hung else ([f"{len(fails) or 'some'} failed: " + "; ".join(l[:110] for l in fails[:5])] if p.returncode else [])
        ran = next((l for l in lines if l.startswith("Ran ")), ""); sk = re.search(r"skipped=(\d+)", "\n".join(lines[-3:]))
        r = dict(secs=time.time() - t0, first=None, lines=lines[-250:], cmd=s) if bad else None
        row(s[-1], bad, (), r, f"{time.time() - t0:.0f} s  {ran}" + (f", {sk.group(1)} skipped here" if sk else ""))
    return table("Scripts and unit tests")

def throwaway():
    if os.environ.get("GITHUB_ACTIONS") != "true" and os.environ.get("REALCHECK_THROWAWAY") != "yes":
        sys.exit("This changes the computer it runs on. It only runs on GitHub's throwaway computers.")

def main(a):
    jobs = {"stick": lambda _: cmd_stick(), "units": cmd_units, "look": lambda o: cmd_look(False, o), "person": lambda o: cmd_look(True, o), "app": cmd_app, "screens": lambda _: cmd_screens(), "fix": cmd_fix, "auto": lambda _: cmd_auto()}
    if not a or a[0] not in jobs: print(__doc__); return 2
    for s in (sys.stdout, sys.stderr): s.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    os.makedirs(OUT, exist_ok=True)
    try: return jobs[a[0]](tuple(a[1:]))
    finally:
        for d in WORK: shutil.rmtree(d, ignore_errors=True)

if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
