#!/usr/bin/env python3
"""Ransomware lab: try to make a ransomware sample give the files back by itself - safely - and catch
any keys it leaks. This is the one command the app runs; it ties the pieces together and never touches
the person's real files until a key has been PROVEN correct on our own honeypots.

What it does, fully OFFLINE (nothing ever reaches a real server, no payment is ever made):
  1. Detonates a COPY of the sample in isolation against throwaway honeypot files
       - Linux / Raspberry Pi: in a private network + filesystem sandbox wired only to a fake internet;
       - Windows: by writing a Windows Sandbox (.wsb) to run on a Pro/Enterprise PC (or saying plainly
         when Windows Sandbox is not available).
  2. Collects every key it can: a key the sample leaked to the fake internet, a key found in its memory,
     or the files it decrypted by itself after the fake "you have paid" reply.
  3. Checks each key against the honeypots (we hold the originals, so this is instant and certain), and
     only a key that unlocks a honeypot is written to the stick's caught-keys file and then used by the
     normal Unlock step on the person's real locked files.
  4. Rates how interesting the sample is and, if it is, shows a consent screen listing EXACTLY what would
     be shared - and only on a yes seals it for the community (upload stays off until that is set up).

  python3 lab.py <stick> --sample S [--folders DIR ...] [--seconds 90] [--json]
  python3 lab.py <stick> --share-yes CODE

Sharing is two steps on purpose: the lab run shows the consent screen (exactly the items, plus the
cleaned lab log to read) and a CONSENT CODE; only `--share-yes <that code>` (after the person agreed on
screen) packages - and only if the items are still exactly the ones shown. It does not run the sample again.

Standard library only. Every line is plain English; errors never show as tracebacks.
"""
import argparse
import json
import os
import socket
import stat
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCAN = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import honeypot   # noqa: E402
import rate       # noqa: E402
import submit     # noqa: E402


def say(t="", kind=""):
    print(time.strftime("%H:%M:%S ") + (kind + " " if kind else "") + t, flush=True)


def homes():
    out = []
    for base in ("/home", "/Users"):
        try:
            out += [os.path.join(base, d) for d in os.listdir(base) if os.path.isdir(os.path.join(base, d))]
        except OSError:
            pass
    return out or [os.path.expanduser("~")]


def find_note_and_locked(folders):
    """Find a ransom note and the smallest locked files in the person's folders (for the consent screen)."""
    note = None
    locked = []
    note_re = submit.re.compile(r"(read_?me|decrypt|restore|recover|how_?to|ransom|_help|instructions)",
                                submit.re.I)
    lock_re = submit.re.compile(r"\.(locked|encrypted|enc|crypt|crypted|lock)$", submit.re.I)
    for d in folders:
        for root, _, fs in os.walk(d):
            if "/Quarantine" in root:
                continue
            for f in fs:
                p = os.path.join(root, f)
                if note is None and note_re.search(f) and f.lower().endswith((".txt", ".html", ".htm")):
                    note = p
                if lock_re.search(f):
                    try:
                        locked.append((os.path.getsize(p), p))
                    except OSError:
                        pass
    locked.sort()
    return note, [p for _, p in locked]


def write_caught_keys(stick, working_keys):
    """Write proven keys where unlock.py already looks (Quarantine/<host>-memory/keys.json), so the
    normal Unlock step applies them to the real files. Only honeypot-proven keys are written."""
    if not working_keys:
        return None
    host = socket.gethostname()
    for d, shared in ((os.path.join(stick, "Quarantine", "%s-memory" % host), False),
                      ("/var/tmp/unbrick-memory", True)):
        try:
            os.makedirs(d, mode=0o700, exist_ok=True)
            if shared:
                # A folder in a place every user can write to: only use it if it really is ours (not a
                # link someone planted to make us overwrite another file).
                st = os.lstat(d)
                if not stat.S_ISDIR(st.st_mode) or (hasattr(os, "geteuid") and st.st_uid != os.geteuid()):
                    continue
            path = os.path.join(d, "keys.json")
            existing = {}
            try:
                fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                with os.fdopen(fd) as f:
                    existing = json.load(f)
                if not isinstance(existing, dict):
                    existing = {}
            except (OSError, ValueError):
                existing = {}
            existing["ransomlab-proven"] = sorted(set(working_keys))
            tmp = path + ".tmp-%d" % os.getpid()
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump(existing, f, indent=1)
            os.replace(tmp, path)                        # replaces a planted link itself, never its target
            return path
        except OSError:
            continue
    return None


def run_unlock(stick, folders):
    """Hand off to the existing unlock.py (which re-checks every file before replacing it)."""
    unlock = os.path.join(SCAN, "unlock.py")
    if not os.path.isfile(unlock):
        say("(the Unlock step is on another part of the stick; the proven keys are saved for it to use)")
        return
    import subprocess
    try:
        r = subprocess.run([sys.executable, unlock, stick] + folders, capture_output=True, text=True, timeout=1800)
        for line in (r.stdout or "").splitlines():
            say("  " + line.strip())
    except Exception:
        say("WARNING the Unlock step could not run here; the proven keys are saved on the stick for it")


def _offer_path(stick, code):
    return os.path.join(stick, "Reports", "submissions", "offer-%s.json" % "".join(c for c in code if c.isalnum())[:16])


def remember_offer(stick, code, sample, note, locked, lab_log, rating):
    """Remember what was offered, so a later yes packages exactly that (without running the sample again)."""
    try:
        os.makedirs(os.path.join(stick, "Reports", "submissions"), exist_ok=True)
        with open(_offer_path(stick, code), "w", encoding="utf-8") as f:
            json.dump({"sample": sample, "note": note, "locked": locked, "lab_log": lab_log,
                       "rating": rating}, f, indent=1)
    except OSError:
        pass


def share(stick, code):
    """The person said yes to consent code `code`: package exactly those items, if they are unchanged."""
    code = (code or "").strip().upper()
    try:
        with open(_offer_path(stick, code), encoding="utf-8") as f:
            offer = json.load(f)
    except (OSError, ValueError):
        say("WARNING there is no sharing offer with that code, so nothing was packaged")
        return 1
    items, problems = submit.plan(stick, offer.get("sample"), offer.get("note"), offer.get("locked") or [],
                                  offer.get("lab_log"))
    clean = submit.lab_log_text(offer.get("lab_log"))
    now = submit.consent_code(items, clean)
    if now != code:
        say("WARNING the items to share changed since you agreed, so NOTHING was packaged. Please look again:")
        submit.consent_screen(items, problems, code=now, preview=submit.write_log_preview(stick, clean, now))
        return 1
    ok, res = submit.package(stick, items, clean, rating=offer.get("rating"))
    say(("FIXED sealed submission written: " + res) if ok else ("WARNING " + res))
    if ok:
        say("Nothing has been uploaded. Upload stays off until you turn it on.")
    return 0 if ok else 1


def detonate_sample(sample, work, seconds):
    """Dispatch to the right detonation for this platform. Returns detonate.py's report dict."""
    if sys.platform.startswith("linux"):
        try:
            import detonate
            return detonate.detonate(sample, work, seconds=seconds)
        except Exception as e:
            say("WARNING detonation could not run (%s); the real files were never touched" % type(e).__name__)
            return {"ran": False, "reason": type(e).__name__}
    if sys.platform == "win32":
        try:
            import winsandbox
            avail, reason = winsandbox.availability()
            if avail is False:
                say("WARNING " + reason)
                return {"ran": False, "reason": reason}
            wsb = winsandbox.generate(sample, os.path.join(work, "winsandbox"), seconds=seconds)
            say("a Windows Sandbox was prepared: open %s to run the sample safely against honeypots" % wsb)
            return {"ran": False, "reason": "windows-sandbox-prepared", "wsb": wsb}
        except RuntimeError as e:
            say("WARNING " + str(e))
            return {"ran": False, "reason": "windows-sandbox-unavailable"}
        except Exception as e:
            say("WARNING could not prepare the Windows Sandbox (%s)" % type(e).__name__)
            return {"ran": False, "reason": type(e).__name__}
    say("live detonation isn't available on this system; analysing the sample without running it")
    return {"ran": False, "reason": "no-detonation-on-this-platform"}


def main(argv=None):
    a = argparse.ArgumentParser(description="Ransomware lab: safely recover files and catch leaked keys.")
    a.add_argument("stick")
    a.add_argument("--sample")
    a.add_argument("--folders", nargs="*", default=None, help="the person's locked folders (default: homes)")
    a.add_argument("--seconds", type=int, default=90)
    a.add_argument("--work", default=None, help="throwaway working folder (default: a new private one)")
    a.add_argument("--share-yes", metavar="CODE", help="the consent code the person agreed to on screen")
    a.add_argument("--json", action="store_true")
    o = a.parse_args(argv)

    if o.share_yes:
        return share(o.stick, o.share_yes)
    if not o.sample or not os.path.isfile(o.sample):
        say("WARNING can't find that sample file")
        return 2
    folders = [d for d in (o.folders or homes()) if os.path.isdir(d)]
    # A NEW private (0700) folder with an unguessable name, so nobody else on this computer can prepare
    # it in advance (e.g. as a link) or read the caught keys.
    base = "/var/tmp" if os.path.isdir("/var/tmp") else tempfile.gettempdir()
    work = o.work or tempfile.mkdtemp(prefix="unbrick-ransomlab-", dir=base)

    say("Ransomware lab starting. It is fully offline: nothing is sent, no payment is ever made.")
    report = detonate_sample(o.sample, work, o.seconds)

    working = report.get("working_keys") or []
    if working:
        path = write_caught_keys(o.stick, working)
        say("FIXED %d proven key(s) saved for the Unlock step%s" % (len(working), (" (%s)" % path) if path else ""))
        say("applying the proven key(s) to your locked files (each file is checked before it is replaced):")
        run_unlock(o.stick, folders)
    elif report.get("restored_by_itself"):
        say("the sample gave the honeypots back by itself; your own files may come back the same way - "
            "the Unlock step and No More Ransom are the next steps")

    note, locked = find_note_and_locked(folders)
    rating = rate.score(detonation=report, sample_path=o.sample, note_found=bool(note))
    say("interest rating: %d/100 (%s)" % (rating["score"], "worth sharing" if rating["interesting"] else "low"))
    for r in rating["reasons"]:
        say("  - " + r)

    if rating["interesting"]:
        say("")
        lab_log = report.get("fakenet_log")
        items, problems = submit.plan(o.stick, o.sample, note, locked[:2], lab_log)
        clean = submit.lab_log_text(lab_log)
        code = submit.consent_code(items, clean)
        remember_offer(o.stick, code, o.sample, note, locked[:2], lab_log, rating)
        submit.consent_screen(items, problems, code=code,
                              preview=submit.write_log_preview(o.stick, clean, code))
    else:
        say("not worth sharing automatically. Free help without sharing anything:")
        for p in submit.POINTERS:
            say("  " + p)

    if o.json:
        print(json.dumps({"detonation": report, "rating": rating,
                          "note": bool(note), "locked_found": len(locked)}, indent=1, default=str))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        say("stopped")
        sys.exit(130)
    except Exception as e:                                # plain English, never a traceback
        say("WARNING the lab stopped (%s); your real files were not changed by it" % type(e).__name__)
        sys.exit(1)
