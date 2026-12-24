"""Loaded by every Python tool while real-check runs it. It changes nothing the tool does; it only writes down
  - errors raised inside Unbrick's own files, also those the tool catches and hides behind a plain sentence
  - system commands this computer didn't understand or doesn't have, and commands that took over 10 seconds
in the file named by REALCHECK_LOG, one JSON object per line. Without REALCHECK_LOG it does nothing."""
import os, sys

def _start(path):
    import json, re, subprocess, time
    seen = set()
    def note(**d):
        key = tuple(sorted((k, str(v)) for k, v in d.items() if k != "s"))
        if key in seen or len(seen) > 300: return
        seen.add(key)
        try:
            with open(path, "a", encoding="utf-8", errors="replace") as f: f.write(json.dumps(d) + "\n")
        except OSError: pass

    odd = re.compile(r"(?im)^usage: .*|^.*(?:illegal option|invalid option|unrecognized option|unknown option|unrecognized argument|invalid argument|"
                     r"is not recognized as|CategoryInfo|ParserError|syntax error|command not found).*$")
    real = subprocess.run
    def run(*a, **k):
        cmd = k.get("args", a[0] if a else ""); t = time.time()
        shown = (cmd if isinstance(cmd, str) else " ".join(map(str, cmd)))[:300] if cmd else ""
        try: r = real(*a, **k)
        except FileNotFoundError: note(k="missing", c=shown); raise
        except subprocess.TimeoutExpired: note(k="timeout", c=shown); raise
        try:
            if time.time() - t > 10: note(k="slow", c=shown, s=round(time.time() - t))
            for part in (r.stderr, r.stdout if r.returncode else ""):
                text = part.decode("utf-8", "replace") if isinstance(part, bytes) else part or ""
                m = odd.search(text)
                if m: note(k="odd", c=shown, m=m.group(0).strip()[:200]); break
        except Exception: pass
        return r
    subprocess.run = run

    mon = getattr(sys, "monitoring", None)      # Python 3.12 and later
    if not mon: return
    try: mon.use_tool_id(4, "unbrick-real-check")
    except ValueError: return
    def raised(code, offset, ex):
        f = code.co_filename
        if "ScanAndFix" not in f: return
        line = 0; tb = ex.__traceback__
        while tb is not None:
            if tb.tb_frame.f_code is code: line = tb.tb_lineno
            tb = tb.tb_next
        note(k="raise", t=type(ex).__name__, m=str(ex)[:200], f=os.path.basename(f), l=line)
    mon.register_callback(4, mon.events.RAISE, raised)
    mon.set_events(4, mon.events.RAISE)

if os.environ.get("REALCHECK_LOG"):
    try: _start(os.environ["REALCHECK_LOG"])
    except Exception: pass
