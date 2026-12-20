#!/usr/bin/env python3
"""Adversarial checks of fixfile.py's safety net (stdlib only, Mac/Linux, run as a normal user).

    python3 adversarial.py [work folder]

Makes its own broken files (made-up content, no personal data), then checks:
running twice adds nothing; undo puts the folder back exactly; restore brings the copies back exactly and
they can be undone again; odd names (tab, line break, emoji, 250-character names, no extension); a read-only
folder repaired twice gives one copy on the stick; a run stopped with SIGINT/SIGTERM leaves nothing behind
and one killed with SIGKILL leaves only a .part that --undo moves away; a damaged undo log still undoes;
a stick that can't hold the undo log makes fixfile refuse to write; no traceback ever reaches the output.
"""
import hashlib, json, os, shutil, signal, struct, subprocess, sys, tempfile, time, zipfile

FIX = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fixfile.py")
FAILS = []


def snap(root):
    out = {}
    for r, ds, fs in os.walk(root):
        for d in ds:
            out[os.path.relpath(os.path.join(r, d), root) + "/"] = "dir"
        for f in fs:
            p = os.path.join(r, f)
            x = hashlib.sha256()
            with open(p, "rb") as h:
                for b in iter(lambda: h.read(1 << 20), b""):
                    x.update(b)
            out[os.path.relpath(p, root)] = (x.hexdigest(), int(os.stat(p).st_mtime))
    return out


def fix(stick, *args, sig=None, after=0.4):
    env = dict(os.environ, UNBRICK_STICK=stick)
    p = subprocess.Popen([sys.executable, FIX] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
                         preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))
    if sig:
        time.sleep(after); p.send_signal(sig)
    o, e = p.communicate()
    text = o.decode("utf-8", "replace") + e.decode("utf-8", "replace")
    for bad in ("Traceback", 'File "/', "Errno"):
        if bad in text:
            FAILS.append("error text leaked (%s) for %s" % (bad, " ".join(args)))
    return text


def expect(cond, what):
    print(("PASS  " if cond else "FAIL  ") + what, flush=True)
    if not cond:
        FAILS.append(what)


def wav(path, mb):
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", 0) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 2, 48000, 192000, 4, 16)
                + b"data" + struct.pack("<I", 0))
        blk = os.urandom(1 << 20)
        for _ in range(mb):
            f.write(blk)


def docx(path):
    import io
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/'
                   'package/2006/content-types"><Default Extension="xml" ContentType="application/xml"/></Types>')
        body = "".join("<w:p><w:r><w:t>Paragraph %d about a repair stick.</w:t></w:r></w:p>" % i for i in range(400))
        z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/'
                   '2006/main"><w:body>%s</w:body></w:document>' % body)
    d = b.getvalue()
    open(path, "wb").write(d[:int(len(d) * 0.7)])


def main():
    base = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="bf-adv-")
    stick = os.path.join(base, "stick"); w = os.path.join(base, "files")
    for p in (stick, w):
        shutil.rmtree(p, ignore_errors=True); os.makedirs(p)
    names = ["report.docx", "tab\there.docx", "line\nbreak.docx", "Café \U0001F389.docx", "L" * 245 + ".docx",
             "noext", "-dash.docx"]
    for n in names:
        docx(os.path.join(w, n))
    wav(os.path.join(w, "memo.wav"), 2)
    s0 = snap(w)
    out = fix(stick, w)
    s1 = snap(w)
    made = set(s1) - set(s0)
    expect(len(made) >= len(names) + 1, "first run made a repaired copy of every file (%d)" % len(made))
    expect(all(s1[k] == s0[k] for k in s0), "originals unchanged")
    fix(stick, w)
    expect(snap(w) == s1, "second run on the folder adds nothing")
    fix(stick, os.path.join(w, "noext"))
    expect(snap(w) == s1, "second run on one file (no extension) adds nothing")
    fix(stick, "--undo", "all")
    expect(snap(w) == s0, "undo all puts the folder back exactly")
    q = sorted(os.listdir(os.path.join(stick, "Quarantine")))[-1]
    fix(stick, "--restore", os.path.join(stick, "Quarantine", q))
    expect(snap(w) == s1, "restore brings every copy back exactly (odd names too)")
    fix(stick, "--undo")
    expect(snap(w) == s0, "restored copies can be undone again")

    # read-only folder: one copy on the stick, however often it runs
    ro = os.path.join(base, "ro"); shutil.rmtree(ro, ignore_errors=True); os.makedirs(ro)
    docx(os.path.join(ro, "letter.docx")); os.chmod(ro, 0o555)
    if os.access(ro, os.W_OK):
        print("SKIP  read-only folder (running as root)")
    else:
        fix(stick, ro); fix(stick, ro); fix(stick, "--scan", ro)
        rep = os.path.join(stick, "Recovered", "Repaired")
        firsts = [n for n in os.listdir(rep) if "(repaired 2)" in n]
        expect(os.listdir(rep) and not firsts, "read-only folder run 3 times -> repaired once, copy on the stick")
        fix(stick, "--undo", "all")
        expect(len(os.listdir(rep)) == 0, "undo takes the stick copy away")
    os.chmod(ro, 0o755)

    # stopping mid-repair
    big = os.path.join(base, "big"); shutil.rmtree(big, ignore_errors=True); os.makedirs(big)
    wav(os.path.join(big, "long recording.wav"), 1000)
    b0 = snap(big)
    for sig in (signal.SIGINT, signal.SIGTERM):
        t = fix(stick, os.path.join(big, "long recording.wav"), sig=sig, after=0.3)
        if "saved as" not in t:
            expect(snap(big) == b0, "stopped with %s: nothing left behind" % sig.name)
    fix(stick, os.path.join(big, "long recording.wav"), sig=signal.SIGKILL, after=0.3)
    fix(stick, "--undo", "all")
    expect(snap(big) == b0, "killed with SIGKILL: --undo moves the half-written file away")

    # damaged undo log (power cut mid-line) still undoes
    log = os.path.join(stick, "Reports", "brokenfiles-undo.jsonl")
    with open(log, "a") as f:
        f.write('{"run": "2026')
    fix(stick, w)
    fix(stick, "--undo")
    expect(snap(w) == s0, "undo works with a half-written line in the undo log")

    # a stick that can't hold the undo log: nothing may be written
    ro_stick = os.path.join(base, "rostick"); shutil.rmtree(ro_stick, ignore_errors=True); os.makedirs(ro_stick)
    os.chmod(ro_stick, 0o555)
    if not os.access(ro_stick, os.W_OK):
        t = fix(ro_stick, w)
        expect(snap(w) == s0 and "undo list" in t, "read-only stick: refuses to write copies it couldn't undo")
    os.chmod(ro_stick, 0o755)

    shutil.rmtree(big, ignore_errors=True)
    print("\n%s" % ("ALL PASSED" if not FAILS else "FAILED: " + "; ".join(FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
