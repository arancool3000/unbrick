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

  python3 lab.py <stick> --sample S [--folders DIR ...] [--seconds 90] [--share-yes] [--json]

Standard library only. Every line is plain English; errors never show as tracebacks.
"""
import argparse
import glob
import json
import os
import socket
import sys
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
    for d in (os.path.join(stick, "Quarantine", "%s-memory" % host), "/var/tmp/unbrick-memory"):
        try:
            os.makedirs(d, exist_ok=True)
            path = os.path.join(d, "keys.json")
            existing = {}
            if os.path.isfile(path):
                try:
                    existing = json.load(open(path))
                except Exception:
                    existing = {}
            existing["ransomlab-proven"] = sorted(set(working_keys))
            with open(path, "w") as f:
                json.dump(existing, f, indent=1)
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
        except Exception as e:
            say("WARNING could not prepare the Windows Sandbox (%s)" % type(e).__name__)
            return {"ran": False, "reason": type(e).__name__}
    say("live detonation isn't available on this system; analysing the sample without running it")
    return {"ran": False, "reason": "no-detonation-on-this-platform"}


def main(argv=None):
    a = argparse.ArgumentParser(description="Ransomware lab: safely recover files and catch leaked keys.")
    a.add_argument("stick")
    a.add_argument("--sample", required=True)
    a.add_argument("--folders", nargs="*", default=None, help="the person's locked folders (default: homes)")
    a.add_argument("--seconds", type=int, default=90)
    a.add_argument("--work", default=None, help="throwaway working folder (default under the system temp)")
    a.add_argument("--share-yes", action="store_true", help="the person agreed on screen to share")
    a.add_argument("--json", action="store_true")
    o = a.parse_args(argv)

    if not os.path.isfile(o.sample):
        say("WARNING can't find that sample file")
        return 2
    folders = [d for d in (o.folders or homes()) if os.path.isdir(d)]
    work = o.work or os.path.join("/var/tmp", "unbrick-ransomlab-%d" % os.getpid())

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
        submit.consent_screen(items, problems)
        if o.share_yes:
            lab_text = None
            if lab_log and os.path.isfile(lab_log):
                try:
                    lab_text = open(lab_log, encoding="utf-8", errors="replace").read(1024 * 1024)
                except OSError:
                    pass
            ok, res = submit.package(o.stick, items, lab_text, rating=rating)
            say(("FIXED sealed submission written: " + res) if ok else ("WARNING " + res))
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
