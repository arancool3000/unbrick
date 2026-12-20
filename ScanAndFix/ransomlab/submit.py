#!/usr/bin/env python3
"""Offer to share an interesting ransomware sample with the community - only ever with the person's
explicit yes, and only the exact items shown on screen.

NOTHING LEAVES THE COMPUTER WITHOUT A YES. This builds a sealed (encrypted) package on the stick, ready
for upload; the actual upload stays switched off behind a config flag until the community backend is
live (see the community branch). The package can be opened only by the project's private key (the public
half below is a placeholder the maintainer replaces before the backend goes live).

What may go in (each shown to the person first, with its size):
  * the ransomware sample itself,
  * the ransom note,
  * one or two SMALL locked files the person chooses,
  * the lab log (requests the sample made, keys found - no personal data).
Never included: any of the person's other files, file names outside the chosen items, or anything that
redact.py would flag. The lab log is passed through redact.py when it is present on the stick.

  python3 submit.py <stick> --sample S --note N --locked F1 [--locked F2] --lab-log L [--yes CODE]

Without --yes it prints the consent screen and stops (nothing is written). The screen ends with a short
CONSENT CODE computed from exactly the items shown (their names, sizes and fingerprints, and the cleaned
lab log). --yes needs that code: if anything changed since the person looked (a different file, an edited
note, a longer log), the code no longer matches and nothing is packaged. Standard library; sealing
uses `openssl` (or `age` if an age recipient is configured in settings.json). Exit 0 done, 1 could not,
2 bad arguments.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCAN = os.path.dirname(HERE)

# Placeholder project public key. The maintainer replaces this with the real one (and keeps the private
# half offline) before the community backend accepts submissions. Until then packages can be built and
# kept on the stick, but only the holder of the matching private key could ever open them.
PROJECT_PUBLIC_PEM = """-----BEGIN PUBLIC KEY-----
MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAsREAQl70S4fmct/Cci+S
ncLLtl+UQY4YWGCQfnRylaNEIQj7DO4lVbNih8TLRRNAubnUN4tIlRu+NJOjMvRt
ciCi2HQWDJ8AmRHBL4wTgQHvQwzmVZJkg9V1htsDyCU8f7spBEUAks/PpTQC+9bv
PUJZT++y9zQtUdrrX6gMsyN77G3YWnATSEp1pd+hmnsch65Vip3CGuhwEAzYfuIg
ei4cUWfRpZP2j8sRRksuOt0A2dkxWgrO5blUocZHYCTNtbiQ+pdNvvZ8xnkz7sT1
46fdWWzSKJxtkb8FKYQDZ4fg7gtMBUFWDcv94M7ex5rKATxyMv3skl27ZnwqWZnW
VQIDAQAB
-----END PUBLIC KEY-----
"""
PLACEHOLDER_FINGERPRINT = hashlib.sha256(PROJECT_PUBLIC_PEM.encode()).hexdigest()[:16]

MAX_LOCKED_BYTES = 2 * 1024 * 1024          # a "small" locked file: at most 2 MB each
POINTERS = ("ID Ransomware: https://id-ransomware.malwarehunterteam.com",
            "No More Ransom (free decryptors): https://www.nomoreransom.org")


def say(t=""):
    print(t, flush=True)


def settings(stick):
    try:
        with open(os.path.join(stick, "settings.json"), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _local_identity():
    """This computer's own name and its people's account names (to scrub from the lab log)."""
    words = set()
    try:
        import socket
        h = socket.gethostname()
        words.update({h, h.split(".")[0]})
    except Exception:
        pass
    for base in ("/home", "/Users", "C:\\Users"):
        try:
            words.update(os.listdir(base))
        except OSError:
            pass
    for v in ("USER", "USERNAME", "LOGNAME", "SUDO_USER", "COMPUTERNAME"):
        if os.environ.get(v):
            words.add(os.environ[v])
    generic = {"", "root", "Shared", "Public", "Default", "All Users", "Guest", "nobody", "labuser", "labpc",
               "localhost", ".localized", "lost+found"}
    return sorted((w for w in words if w not in generic and len(w) >= 3), key=len, reverse=True)


def _redact(text):
    """Pass the lab log through the stick's privacy filter if it is present; otherwise do a careful
    scrub so the log can still be shown and packaged without personal data."""
    try:
        sys.path.insert(0, SCAN)
        from redact import redact
        return redact(text)
    except Exception:
        pass
    # Fallback: home paths, e-mail and network addresses, this computer's name and its account names.
    text = re.sub(r"(/Users/|/home/|C:\\\\?Users\\\\?)[^\s\"']+", "[path]", text, flags=re.I)
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "[email]", text)
    text = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "[ip]", text)
    text = re.sub(r"\b(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}\b", "[mac]", text)
    for w in _local_identity():
        text = re.sub(re.escape(w), "[name]", text, flags=re.I)
    return text


def lab_log_text(lab_log):
    """The cleaned lab log exactly as it would be packaged (None if there is none)."""
    if not lab_log or not os.path.isfile(lab_log):
        return None
    try:
        with open(lab_log, encoding="utf-8", errors="replace") as f:
            return _redact(f.read(1024 * 1024))
    except OSError:
        return None


def consent_code(items, clean_log):
    """A short code that stands for EXACTLY these items and this cleaned log. Any change -> new code."""
    h = hashlib.sha256()
    for it in items:
        if it["kind"] == "lab log":
            continue
        h.update(("%s|%s|%d|%s\n" % (it["kind"], it["name"], it["size"], it["sha256"])).encode())
    h.update(hashlib.sha256((clean_log or "").encode("utf-8", "replace")).digest())
    return h.hexdigest()[:8].upper()


def write_log_preview(stick, clean_log, code):
    """Put the cleaned lab log on the stick so the person can read every word before agreeing."""
    if clean_log is None:
        return None
    try:
        d = os.path.join(stick, "Reports", "submissions")
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, "preview-%s-lab-log.txt" % code)
        with open(p, "w", encoding="utf-8") as f:
            f.write(clean_log)
        return p
    except OSError:
        return None


def _sha_size(path):
    h = hashlib.sha256()
    n = 0
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
                n += len(chunk)
    except OSError:
        return None, 0
    return h.hexdigest(), n


def plan(stick, sample, note, locked, lab_log):
    """Build the list of exactly what would be sent. Returns (items, problems)."""
    items = []
    problems = []

    def add(kind, path, required=True):
        if not path:
            if required:
                problems.append("missing: " + kind)
            return
        if not os.path.isfile(path):
            problems.append("not found: %s (%s)" % (kind, path))
            return
        sha, size = _sha_size(path)
        if kind == "locked file" and size > MAX_LOCKED_BYTES:
            problems.append("too big to share: %s is %d KB (limit %d KB) - pick a smaller one"
                            % (os.path.basename(path), size // 1024, MAX_LOCKED_BYTES // 1024))
            return
        items.append({"kind": kind, "name": os.path.basename(path), "path": path,
                      "size": size, "sha256": sha})

    add("ransomware sample", sample)
    add("ransom note", note, required=False)
    for f in (locked or [])[:2]:
        add("locked file", f)
    add("lab log", lab_log, required=False)
    return items, problems


def consent_screen(items, problems, code=None, preview=None):
    say("=" * 64)
    say("SHARE WITH THE COMMUNITY - YOUR PERMISSION IS NEEDED")
    say("=" * 64)
    say("If you agree, ONLY these items would be sealed and (later) uploaded:")
    say("")
    for it in items:
        say("  - %-18s %s   (%d KB)" % (it["kind"] + ":", it["name"], max(1, it["size"] // 1024)))
    say("")
    say("These would NOT be sent: any of your other files, your name, your")
    say("computer's name, folder paths, email or network addresses. The lab log")
    say("is cleaned by the stick's privacy filter before it is included.")
    say("")
    if preview:
        say("The cleaned lab log, word for word as it would be included, is here")
        say("for you to read first: %s" % preview)
        say("")
    say("Nothing is sent now. With your yes, a SEALED (encrypted) package is")
    say("written to the stick's Reports/submissions folder. Uploading stays OFF")
    say("until you turn it on and the community server is set up.")
    if problems:
        say("")
        say("Note:")
        for p in problems:
            say("  * " + p)
    say("=" * 64)
    if code:
        say("CONSENT CODE: %s   (stands for exactly the items above)" % code)
        say("To share exactly these items, agree with this code (%s). To skip, do nothing." % code)
    else:
        say("To share these items, run again with --yes. To skip, do nothing.")
    say("")
    say("You can also get help right now, for free, without sharing anything here:")
    for p in POINTERS:
        say("  " + p)


def _seal(bundle_path, out_path, recipient_age=None):
    """Seal bundle_path -> out_path. Prefer age if a recipient is configured, else openssl hybrid RSA.
    Returns (ok, how)."""
    # age (if available and a recipient is configured)
    if recipient_age and shutil.which("age"):
        try:
            subprocess.run(["age", "-r", recipient_age, "-o", out_path, bundle_path],
                           check=True, capture_output=True, timeout=120)
            return True, "age (%s)" % recipient_age[:16]
        except Exception:
            pass
    # openssl hybrid: random AES key seals the bundle; the project's RSA public key seals the AES key.
    if not shutil.which("openssl"):
        return False, "no sealing tool (age or openssl) is available"
    tmp = tempfile.mkdtemp(prefix="seal-")
    try:
        pub = os.path.join(tmp, "project_pub.pem")
        with open(pub, "w") as f:
            f.write(PROJECT_PUBLIC_PEM)
        # The one-time secret never touches the disk or a command line (where any user of this computer
        # could read it with `ps`): it goes to openssl through a private pipe, and to the RSA step on stdin.
        secret = os.urandom(32).hex().encode()
        enc = os.path.join(tmp, "data.enc")
        r, w = os.pipe()
        try:
            os.write(w, secret + b"\n")
            os.close(w)
            w = None
            subprocess.run(["openssl", "enc", "-aes-256-ctr", "-pbkdf2", "-iter", "100000", "-md", "sha256",
                            "-salt", "-pass", "fd:%d" % r, "-in", bundle_path, "-out", enc],
                           check=True, capture_output=True, timeout=300, pass_fds=(r,))
        finally:
            os.close(r)
            if w is not None:
                os.close(w)
        ksealed = os.path.join(tmp, "key.enc")
        subprocess.run(["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", pub,
                        "-pkeyopt", "rsa_padding_mode:oaep", "-pkeyopt", "rsa_oaep_md:sha256",
                        "-out", ksealed], input=secret, check=True, capture_output=True, timeout=60)
        secret = None
        fmt = os.path.join(tmp, "FORMAT.txt")
        with open(fmt, "w") as f:
            f.write("key.enc  = RSA-OAEP-SHA256(project public key, 64-char passphrase)\n"
                    "data.enc = openssl enc -aes-256-ctr -pbkdf2 -iter 100000 -md sha256 -salt (that passphrase)\n"
                    "open:      openssl pkeyutl -decrypt -inkey PRIVATE.pem -pkeyopt rsa_padding_mode:oaep "
                    "-pkeyopt rsa_oaep_md:sha256 -in key.enc | openssl enc -d -aes-256-ctr -pbkdf2 -iter 100000 "
                    "-md sha256 -pass stdin -in data.enc > bundle.tgz\n")
        with tarfile.open(out_path, "w") as tar:
            tar.add(fmt, arcname="FORMAT.txt")
            tar.add(ksealed, arcname="key.enc")
            tar.add(enc, arcname="data.enc")
        return True, "openssl RSA-OAEP + AES-256-CTR/PBKDF2 (project key %s)" % PLACEHOLDER_FINGERPRINT
    except Exception as e:
        return False, "sealing failed (%s)" % type(e).__name__
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def package(stick, items, lab_log_text, rating=None, already_clean=True):
    """Build and seal the submission. Returns (ok, path_or_reason)."""
    subs = os.path.join(stick, "Reports", "submissions")
    try:
        os.makedirs(subs, exist_ok=True)
    except OSError:
        return False, "cannot write to the stick's Reports folder"
    sid = time.strftime("%Y%m%d-%H%M%S")
    staging = tempfile.mkdtemp(prefix="submission-")
    try:
        manifest = {"format": "unbrick-ransomlab-submission/1", "created": sid,
                    "sealed_to": PLACEHOLDER_FINGERPRINT, "rating": rating or {}, "items": []}
        for it in items:
            if it["kind"] == "lab log":
                continue
            dst = os.path.join(staging, it["kind"].replace(" ", "_") + "__" + it["name"])
            shutil.copyfile(it["path"], dst)
            manifest["items"].append({k: it[k] for k in ("kind", "name", "size", "sha256")})
        # the lab log goes in redacted, as text
        if lab_log_text is not None:
            with open(os.path.join(staging, "lab-log.txt"), "w", encoding="utf-8") as f:
                f.write(lab_log_text if already_clean else _redact(lab_log_text))
            manifest["items"].append({"kind": "lab log", "name": "lab-log.txt", "note": "redacted"})
        with open(os.path.join(staging, "manifest.json"), "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=1)
        bundle = os.path.join(staging, "bundle.tgz")
        with tarfile.open(bundle, "w:gz") as tar:
            for n in sorted(os.listdir(staging)):
                if n != "bundle.tgz":
                    tar.add(os.path.join(staging, n), arcname=n)
        out = os.path.join(subs, "submission-%s.sealed" % sid)
        ok, how = _seal(bundle, out, recipient_age=settings(stick).get("submit_recipient"))
        if not ok:
            return False, how
        with open(out + ".readme.txt", "w", encoding="utf-8") as f:
            f.write("Sealed ransomware-lab submission, %s.\nSealed with: %s\n"
                    "Only the project's private key can open it. Upload is OFF until you turn on\n"
                    "\"submit_upload\" in settings.json and the community server is configured.\n" % (sid, how))
        return True, out
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def main(argv=None):
    a = argparse.ArgumentParser(description="Offer to share a ransomware sample (with explicit consent).")
    a.add_argument("stick")
    a.add_argument("--sample", required=True)
    a.add_argument("--note")
    a.add_argument("--locked", action="append", default=[])
    a.add_argument("--lab-log")
    a.add_argument("--rating")
    a.add_argument("--yes", metavar="CODE", help="the consent code shown on screen, after the person agreed")
    o = a.parse_args(argv)

    items, problems = plan(o.stick, o.sample, o.note, o.locked, o.lab_log)
    if not any(it["kind"] == "ransomware sample" for it in items):
        say("WARNING nothing to share: the sample file was not found.")
        return 1

    clean = lab_log_text(o.lab_log)
    code = consent_code(items, clean)
    if not o.yes:
        consent_screen(items, problems, code=code, preview=write_log_preview(o.stick, clean, code))
        return 0
    if o.yes.strip().upper() != code:
        say("WARNING the items are not the ones you agreed to (or the code is wrong), so NOTHING was "
            "packaged. Please look at the list again:")
        consent_screen(items, problems, code=code, preview=write_log_preview(o.stick, clean, code))
        return 1
    lab_text = clean
    rating = None
    if o.rating and os.path.isfile(o.rating):
        try:
            rating = json.load(open(o.rating))
        except Exception:
            rating = None
    ok, res = package(o.stick, items, lab_text, rating=rating)
    if ok:
        say("FIXED sealed submission written to: %s" % res)
        say("Nothing has been uploaded. Upload stays off until you turn it on.")
        for p in POINTERS:
            say("  " + p)
        return 0
    say("WARNING could not build the submission: " + res)
    return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        say("stopped")
        sys.exit(130)
    except Exception as e:                                # plain English, never a traceback
        say("WARNING sharing could not be prepared (%s); nothing was sent" % type(e).__name__)
        sys.exit(1)
