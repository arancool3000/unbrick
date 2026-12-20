#!/usr/bin/env python3
"""Unbrick community (opt-in): share what this stick caught, and get what other sticks caught.

  python3 community.py share  <report> [--show]  send an anonymous, redacted summary of a scan report
                                                 and the fingerprints (SHA-256 + size) of the files it
                                                 quarantined. Only if settings.json has "share": true.
                                                 --show prints exactly what would be sent and sends nothing.
  python3 community.py pull                      download the community blocklist, check its Ed25519
                                                 signature, write Tools/clamav-db/unbrick-community.hsb
  python3 community.py fixes  <report>           print fixes that worked on other sticks for the same
                                                 problems (suggestions only, never run automatically).
                                                 Only if settings.json has "share": true.

What is sent: a random stick number (made once, kept in Learned/community.json, not linked to you),
the platform ("linux-aarch64"), counts of problems found and fixed, short problem words from the
report (after redact.py has removed names, paths, addresses and keys), the steps of fixes this stick
learned and whether they worked, and SHA-256 + size + virus name of quarantined files.
Never sent: files, file names, paths, user or computer names, IP or MAC addresses.

Settings (<stick>/settings.json): "share": true|false (default false),
"community_url": "https://..."  (the community server, optional),
"community_mirrors": ["https://.../unbrick-blocklist.json", ...] (optional, extra blocklist copies).
Every line printed starts "HH:MM:SS" and FIXED / WARNING / ALERT like the other tools.
Standard library only. Exit code 0 = done (or nothing to do), 1 = could not do it.
"""
import base64
import hashlib
import json
import os
import platform
import re
import secrets
import socket
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ed25519verify  # noqa: E402

FORMAT = "unbrick-blocklist/1"
# Public half of the community signing key (64 hex characters). Filled in by the maintainer when
# the community server is set up (backend/DEPLOY.md, step 3). Until then "pull" refuses to run.
# Several keys may be listed so the key can be rotated without breaking older sticks.
PUBLIC_KEYS = [
]
DEFAULT_SERVER = ""   # e.g. "https://unbrick-community.<account>.workers.dev" once deployed
DEFAULT_MIRRORS = [   # copies of the same signed file; the signature, not the host, is what is trusted
    "https://github.com/arancool3000/unbrick/releases/latest/download/unbrick-blocklist.json",
]
UA = "Unbrick-community/1"
MAX_DOWNLOAD = 8 * 1024 * 1024
MAX_REPORT = 60 * 1024
TIMEOUT = 15

SHA_RE = re.compile(r"^[0-9a-f]{64}$")
KEY_RE = re.compile(r"^[a-z][a-z0-9_.-]{3,31}$")
SIG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._:/()+-]{0,79}$")
STOP = {"user", "host", "found", "error", "errors", "with", "from", "this", "that", "have", "been", "were",
        "will", "your", "could", "warning", "alert", "fixed", "file", "files", "into", "when", "then", "there"}
PLACEHOLDER = re.compile(r"^(user|name|host|computer|wifi|ip|mac|serial|hwid|id|email|path|key|token|secret|vault|term|redacted)-?\d*")
DOC_EXT = re.compile(r"\.(docx?|xlsx?|pptx?|pdf|txt|jpe?g|png|heic|mov|mp4|zip|csv|pages|numbers|key)$")

# Same checks as the server (backend/core.js PERSONAL). Anything matching is left out before sending,
# so one odd line can't get the whole report refused.
PERSONAL = [re.compile(x, f) for x, f in (
    (r"[\x00-\x1f\x7f]|[^\x00-\x7e]", 0),
    (r"[A-Za-z0-9._%+-]+@(?!\S*\.(service|socket|timer|mount|target|path|slice)\b)[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,24}\b", 0),
    (r"\b(?:\d{1,3}\.){3}\d{1,3}\b", 0),
    (r"\b(?:[0-9a-f]{1,4}:){3,7}[0-9a-f]{0,4}\b", re.I),
    (r"\b(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}\b", re.I),
    (r"/Users/|/home/|/root/|\\Users\\|\\Documents and Settings\\|~/|%USERPROFILE%|\$HOME", re.I),
    (r"[0-9a-f]{24,}", re.I),
    (r"[A-Za-z0-9+/_=-]{32,}", 0),
    (r"sk-[A-Za-z0-9]|gh[pousr]_|github_pat_|xox[abpr]-|AKIA[0-9A-Z]{8}|AIza|-----BEGIN|bearer\s|passw(or)?d\s*[=:]|"
     r"api[_-]?key\s*[=:]|token\s*[=:]|secret\s*[=:]", re.I),
    (r"\+?\d[\d ().-]{8,}\d", 0),
    (r"\b(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{12,}\b", 0),
    (r"https?://\S*[?@#]", re.I),
)]


def personal(text):
    return any(r.search(text) for r in PERSONAL)


def say(text):
    print(time.strftime("%H:%M:%S ") + text, flush=True)


class Stop(Exception):
    """A plain-English reason to stop. Printed as one WARNING line, never as a traceback."""


# ------------------------------------------------------------------ settings and local state
def stick_root():
    return os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)


def settings(stick):
    try:
        with open(os.path.join(stick, "settings.json"), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def state_path(stick):
    return os.path.join(stick, "Learned", "community.json")


def load_state(stick):
    try:
        with open(state_path(stick), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(stick, st):
    p = state_path(stick)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    write_atomic(p, json.dumps(st, indent=1).encode())


def write_atomic(path, data):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def stick_id(stick):
    st = load_state(stick)
    sid = st.get("stick_id")
    if not (isinstance(sid, str) and re.match(r"^[0-9a-f]{32}$", sid)):
        sid = secrets.token_hex(16)          # random; says nothing about the computer or the person
        st["stick_id"] = sid
        save_state(stick, st)
    return sid


def server_url(cfg):
    u = cfg.get("community_url") or DEFAULT_SERVER
    return u.rstrip("/") if isinstance(u, str) and allowed_url(u) else ""


def allowed_url(u):
    try:
        p = urllib.parse.urlsplit(u)
    except ValueError:
        return False
    if p.scheme == "https" and p.hostname:
        return True
    return p.scheme == "http" and p.hostname in ("127.0.0.1", "localhost", "::1")   # local tests only


def platform_name():
    s = {"Darwin": "mac", "Windows": "windows", "Linux": "linux"}.get(platform.system(), "other")
    if s == "linux":
        try:
            with open("/proc/device-tree/model", "rb") as f:
                if b"Raspberry Pi" in f.read():
                    s = "pi"
        except OSError:
            pass
    m = platform.machine().lower()
    return s + "-" + m if re.match(r"^(x86_64|amd64|arm64|aarch64|armv7l|armv6l|i686|x86)$", m) else s


# ------------------------------------------------------------------ reading a scan report
PROBLEM = re.compile(r"error|fail|warn|found|corrupt|throttl|crash|stopped|not match|could not|problem|bsod|"
                     r"under-voltage|unable|alert|infected|locked", re.I)
NOT_PROBLEM = re.compile(r"no problems|nothing found|found no", re.I)
PATHISH = re.compile(r"(\S*[/\\]\S*)|(\b[A-Za-z]:\S*)")


def read_report(path):
    try:
        with open(path, "rb") as f:
            data = f.read(4 * 1024 * 1024)
    except OSError:
        raise Stop("can't open that report. Check the file name and try again.")
    return data.decode("utf-8", "replace")


def redactor():
    try:
        from redact import redact            # the stick's privacy filter (redact.py)
    except Exception:
        raise Stop("the privacy filter (redact.py) is missing from this stick, so nothing was sent. "
                   "Update the stick and try again.")
    return redact


def problem_keys(text, redact):
    lines = [l for l in text.splitlines() if PROBLEM.search(l) and not NOT_PROBLEM.search(l)]
    clean = redact("\n".join(lines[:200]))
    words = set()
    for line in clean.splitlines():
        line = PATHISH.sub(" ", line)                    # no paths or file names, ever
        line = re.sub(r"\[[^\]]*\]", " ", line)          # no redact.py placeholders
        for w in re.split(r"[^a-z0-9_.-]+", line.lower()):
            w = w.strip(".-_")
            if (KEY_RE.match(w) and w not in STOP and not PLACEHOLDER.match(w) and not DOC_EXT.search(w)
                    and not re.search(r"[0-9a-f]{12,}|\d{5,}", w) and w.count(".") < 2 and not personal(w)):
                words.add(w)
    return sorted(words)[:40]


def counts(text):
    found = len(re.findall(r"FOUND:|\bALERT\b", text))
    fixed = len(re.findall(r"\bFIXED\b", text))
    warns = len(re.findall(r"\bWARNING\b", text))
    return {"found": min(found, 10000), "fixed": min(fixed, 10000), "warnings": min(warns, 10000)}


def quarantined_files(text, stick):
    """SHA-256, size and virus name of each file this report locked in Quarantine/."""
    out, seen, sig, size = [], set(), "quarantined", None
    for line in text.splitlines():
        m = re.search(r"FOUND:\s*(\S+)\s+in\s", line)
        if m:
            sig, size = m.group(1), None
            continue
        if re.search(r"\bALERT\b", line) and re.search(r"behavio", line, re.I):
            sig, size = "behaviour", None
        m = re.search(r"size\s+(\d+)\s+bytes", line)
        if m:
            size = int(m.group(1))
        m = re.search(r"SHA-?256\s+([0-9A-Fa-f]{64})\b", line)
        if not m:
            continue
        h = m.group(1).lower()
        if h in seen:
            continue
        zp = os.path.join(stick, "Quarantine", h[:16] + ".zip")
        if not (os.path.isfile(zp) or os.path.isfile(zp[:-4] + ".7z")):
            continue                                  # only files that really were quarantined
        n = size
        if n is None and os.path.isfile(zp):          # Windows reports give KB; a .zip knows the exact size
            # (an encrypted .7z hides it: those are skipped until quarantine.ps1 logs "size N bytes")
            try:
                with zipfile.ZipFile(zp) as z:
                    infos = z.infolist()
                    n = infos[0].file_size if len(infos) == 1 else None
            except (OSError, zipfile.BadZipFile):
                n = None
        if not n or n <= 0:
            continue
        if sig.startswith("Unbrick.Community."):
            continue                                  # never echo the community list back to itself
        s = sig if SIG_RE.match(sig) and not personal(sig) else "quarantined"
        seen.add(h)
        out.append({"sha256": h, "size": n, "signature_or_reason": s})
        if len(out) >= 50:
            break
    return out


def learned_fixes(stick, keys, redact):
    """Fixes this stick learned (Learned/cases.jsonl) that match this report's problems."""
    out = []
    try:
        with open(os.path.join(stick, "Learned", "cases.jsonl"), encoding="utf-8", errors="replace") as f:
            cases = [json.loads(l) for l in f if l.strip()]
    except (OSError, ValueError):
        return out
    want = set(keys)
    for c in reversed(cases[-500:]):
        if not isinstance(c, dict) or c.get("fixed") not in ("yes", "no", "partly"):
            continue
        ck = [k for k in c.get("keys", []) if isinstance(k, str) and k in want]
        cmds = [x for x in c.get("commands", []) if isinstance(x, str)]
        if len(ck) < 2 or not cmds:
            continue
        steps = redact(" && ".join(cmds))
        steps = re.sub(r"\s+", " ", "".join(ch for ch in steps if 32 <= ord(ch) < 127)).strip()[:300]
        if len(steps) < 3 or personal(steps):
            continue
        out.append({"keys": sorted(ck)[:20], "steps": steps, "result": c["fixed"]})
        if len(out) >= 10:
            break
    return out


# ------------------------------------------------------------------ network
def http(url, data=None, limit=MAX_DOWNLOAD):
    if not allowed_url(url):
        raise Stop("the community address in settings.json isn't a secure https address. Fix it and try again.")
    hdr = {"User-Agent": UA, "Accept": "application/json"}
    if data is not None:
        hdr["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdr, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            body = r.read(limit + 1)
            if len(body) > limit:
                raise Stop("the server sent far more than expected, so it was ignored.")
            return r.status, body
    except urllib.error.HTTPError as e:
        try:
            body = e.read(4096)
        except Exception:
            body = b""
        return e.code, body
    except (urllib.error.URLError, socket.timeout, ConnectionError, OSError):
        return None, b""


def server_message(code, body):
    try:
        msg = json.loads(body.decode("utf-8")).get("error", "")
    except (ValueError, AttributeError, UnicodeDecodeError):
        msg = ""
    msg = msg if isinstance(msg, str) and re.match(r"^[ -~]{1,200}$", msg) else ""
    if code == 429:
        return "the community server is busy with this network. Try again in an hour."
    return (msg or "the community server refused it (code %s)." % code)


# ------------------------------------------------------------------ share
def build_report(stick, report):
    redact = redactor()
    text = read_report(report)
    keys = problem_keys(text, redact)
    payload = {"v": 1, "stick_id": stick_id(stick), "platform": platform_name(),
               "summary": dict(counts(text), keys=keys),
               "fixes": learned_fixes(stick, keys, redact),
               "files": quarantined_files(text, stick)}
    raw = json.dumps(payload, separators=(",", ":")).encode()
    while len(raw) > MAX_REPORT and (payload["fixes"] or payload["files"]):
        (payload["fixes"] or payload["files"]).pop()
        raw = json.dumps(payload, separators=(",", ":")).encode()
    return payload, raw


def cmd_share(stick, report, show=False):
    cfg = settings(stick)
    if not show and cfg.get("share") is not True:
        say("Sharing with the community is off, so nothing was sent. Turn on \"Share\" in Settings to help other sticks.")
        return 0
    payload, raw = build_report(stick, report)
    if show:
        print(json.dumps(payload, indent=1))
        say("That is everything that would be sent. Nothing was sent.")
        return 0
    url = server_url(cfg)
    if not url:
        raise Stop("no community server is set up on this stick yet, so nothing was sent.")
    code, body = http(url + "/v1/report", raw, limit=64 * 1024)
    if code is None:
        raise Stop("couldn't reach the community server (no internet?). Nothing was sent; try again later.")
    if code != 200:
        raise Stop("not shared: " + server_message(code, body))
    say("FIXED shared with the community: %d quarantined file fingerprint(s), %d learned fix(es). "
        "No names, paths or files were sent." % (len(payload["files"]), len(payload["fixes"])))
    return 0


# ------------------------------------------------------------------ pull
def check_blocklist(raw, keys):
    """Return the verified payload dict, or None. Never raises."""
    try:
        doc = json.loads(raw.decode("utf-8"))
        if not isinstance(doc, dict) or doc.get("format") != FORMAT:
            return None
        payload = base64.b64decode(doc["payload"], validate=True)
        sig = base64.b64decode(doc["signature"], validate=True)
    except (ValueError, KeyError, TypeError, UnicodeDecodeError):
        return None
    if not any(ed25519verify.verify(k, payload, sig) for k in keys):
        return None
    try:
        p = json.loads(payload.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(p, dict) or p.get("format") != FORMAT or not isinstance(p.get("serial"), int):
        return None
    entries = p.get("entries")
    if not isinstance(entries, list):
        return None
    lines = []
    for e in entries:
        if not isinstance(e, dict):
            return None
        h, n, i = e.get("sha256"), e.get("size"), e.get("id")
        if not (isinstance(h, str) and SHA_RE.match(h) and isinstance(n, int) and 0 < n < 2 ** 40
                and isinstance(i, int) and 0 < i < 10 ** 9):
            return None
        lines.append("%s:%d:Unbrick.Community.%d" % (h, n, i))
    hsb = "".join(l + "\n" for l in lines)
    if p.get("hsb") != hsb:          # the signed text must be exactly what the signed list says
        return None
    p["_hsb"] = hsb
    return p


def mirrors(cfg):
    urls = []
    s = server_url(cfg)
    if s:
        urls.append(s + "/v1/blocklist")
    extra = cfg.get("community_mirrors")
    for u in (extra if isinstance(extra, list) else []) + DEFAULT_MIRRORS:
        if isinstance(u, str) and allowed_url(u) and u not in urls:
            urls.append(u)
    return urls


def public_keys():
    keys = []
    for k in PUBLIC_KEYS:
        if isinstance(k, str) and re.match(r"^[0-9a-f]{64}$", k):
            keys.append(bytes.fromhex(k))
    return keys


def cmd_pull(stick):
    keys = public_keys()
    if not keys:
        raise Stop("this stick doesn't have the community signing key yet, so nothing was downloaded. "
                   "Update the stick to get it.")
    cfg = settings(stick)
    best, reached, bad = None, 0, 0
    for url in mirrors(cfg):
        code, body = http(url)
        if code is None:
            continue
        reached += 1
        if code != 200:
            continue
        p = check_blocklist(body, keys)
        if p is None:
            bad += 1
            continue
        if best is None or p["serial"] > best["serial"]:
            best = p
    if best is None:
        if bad:
            say("ALERT a downloaded community list failed its signature check and was thrown away. "
                "Your existing list was kept.")
            return 1
        if not reached:
            raise Stop("couldn't reach the community list (no internet?). Your existing list was kept; try again later.")
        raise Stop("the community list isn't available right now. Your existing list was kept; try again later.")
    st = load_state(stick)
    last = st.get("serial") if isinstance(st.get("serial"), int) else 0
    if best["serial"] < last:
        say("ALERT the community list offered is older than the one this stick already has, so it was ignored.")
        return 1
    db = os.path.join(stick, "Tools", "clamav-db")
    try:
        os.makedirs(db, exist_ok=True)
        write_atomic(os.path.join(db, "unbrick-community.hsb"), best["_hsb"].encode())
    except OSError:
        raise Stop("couldn't save the community list on the stick (is it full or read-only?). "
                   "Free some space and try again.")
    st["serial"] = best["serial"]
    st["pulled"] = time.strftime("%Y-%m-%d")
    try:
        save_state(stick, st)
    except OSError:
        pass
    gen = str(best.get("generated", ""))[:10]
    gen = gen if re.match(r"^\d{4}-\d{2}-\d{2}$", gen) else "recently"
    say("FIXED community blocklist up to date: %d known-bad file(s) other sticks caught (signed %s)."
        % (len(best["entries"]), gen))
    return 0


# ------------------------------------------------------------------ fixes
def cmd_fixes(stick, report):
    cfg = settings(stick)
    if cfg.get("share") is not True:
        say("Community fixes need \"Share\" turned on in Settings (the problem words are sent to look them up).")
        return 0
    url = server_url(cfg)
    if not url:
        raise Stop("no community server is set up on this stick yet.")
    keys = problem_keys(read_report(report), redactor())
    if len(keys) < 2:
        say("Not enough problem words in this report to look up community fixes.")
        return 0
    code, body = http(url + "/v1/fixes?keys=" + urllib.parse.quote(",".join(keys[:20]), safe=","), limit=256 * 1024)
    if code is None:
        raise Stop("couldn't reach the community server (no internet?). Try again later.")
    if code != 200:
        raise Stop(server_message(code, body))
    try:
        fixes = json.loads(body.decode("utf-8")).get("fixes", [])
        assert isinstance(fixes, list)
    except (ValueError, AttributeError, AssertionError, UnicodeDecodeError):
        raise Stop("the community server sent something unreadable. Try again later.")
    shown = 0
    for f in fixes[:6]:
        if not isinstance(f, dict):
            continue
        steps, ok, n = f.get("steps"), f.get("fixed"), f.get("sticks")
        if not (isinstance(steps, str) and isinstance(ok, int) and isinstance(n, int) and n > 0):
            continue
        steps = "".join(ch for ch in steps if 32 <= ord(ch) < 127)[:300]
        if not shown:
            say("Fixes that worked on other sticks for these problems (suggestions only; check each one fits this computer):")
        print("- community: tried on %d stick(s), fixed it on %d\n  ran: %s" % (n, ok, steps), flush=True)
        shown += 1
    if not shown:
        say("No community fixes for these problems yet.")
    return 0


def main(argv):
    stick = stick_root()
    if len(argv) >= 2 and argv[0] == "share":
        return cmd_share(stick, argv[1], show="--show" in argv[2:])
    if argv[:1] == ["pull"]:
        return cmd_pull(stick)
    if len(argv) >= 2 and argv[0] == "fixes":
        return cmd_fixes(stick, argv[1])
    say("WARNING usage: community.py share <report> [--show] | pull | fixes <report>")
    return 1


def run(argv):
    """main() with the stick's error rule: one plain line, never a traceback."""
    try:
        return main(argv)
    except Stop as e:
        say("WARNING " + str(e)[:1].upper() + str(e)[1:])
        return 1
    except KeyboardInterrupt:
        say("Stopped.")
        return 1
    except Exception:
        say("WARNING the community step hit an unexpected problem and stopped; nothing was changed. "
            "Try again, or carry on without it.")
        return 1


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
