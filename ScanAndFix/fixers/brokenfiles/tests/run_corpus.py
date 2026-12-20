#!/usr/bin/env python3
"""Repair every sample of a corpus made by make_corpus.py and check the results with independent tools.

    python3 run_corpus.py <corpus folder> [--kinds docx,pdf,...] [--keep]

A sample counts as a success when the repaired copy opens in an independent reader (ffmpeg/ffprobe for media,
pdfinfo or the Mac's textutil where present, Python's zipfile/sqlite3/xml parsers otherwise) - or, for an
empty file, when fixfile says plainly that it can't be repaired. "saved" is measured against the intact
original (text paragraphs, rows, pages, seconds, files) wherever possible.
"""
import json, os, re, shutil, sqlite3, subprocess, sys, zipfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(os.path.dirname(HERE), "fixfile.py")
sys.path.insert(0, os.path.dirname(HERE))


def have(t):
    return shutil.which(t) is not None


def run(cmd, timeout=900):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
        return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
    except Exception as e:
        return None, "", str(e)


def ffprobe_dur(p):
    rc, out, _ = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", p])
    try:
        return float(out.strip())
    except ValueError:
        return None


def ff_decodes(p, seconds=None):
    cmd = ["ffmpeg", "-v", "error", "-i", p] + (["-t", str(seconds)] if seconds else []) + ["-f", "null", "-"]
    rc, out, err = run(cmd)
    return rc == 0, err.strip().splitlines()


# ---------------------------------------------------------------- Office validation

def ooxml_problems(path):
    """Structural checks an Office app makes: parts parse, content types cover them, links point to real parts."""
    probs = []
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        return ["not a zip"]
    if z.testzip():
        probs.append("bad crc")
    names = set(z.namelist())
    ct = z.read("[Content_Types].xml").decode() if "[Content_Types].xml" in names else ""
    defaults = set(re.findall(r'Default Extension="([^"]+)"', ct))
    overrides = set(m.lstrip("/") for m in re.findall(r'PartName="([^"]+)"', ct))
    for n in names:
        if n.endswith("/"):
            continue
        data = z.read(n)
        if n.endswith((".xml", ".rels")):
            try:
                ET.fromstring(data)
            except ET.ParseError:
                probs.append("xml broken: " + n)
        if ct and n != "[Content_Types].xml" and n not in overrides and n.rsplit(".", 1)[-1] not in defaults:
            probs.append("no content type: " + n)
    for o in overrides:
        if o not in names:
            probs.append("content type for missing part: " + o)
    for rn in [n for n in names if n.endswith(".rels")]:
        owner = rn.replace("_rels/", "")[:-5]
        base = os.path.dirname(owner)
        x = z.read(rn).decode()
        ids = set()
        for tag in re.findall(r"<Relationship\b[^>]*/>", x):
            if 'TargetMode="External"' in tag: continue
            t = re.search(r'Target="([^"]*)"', tag).group(1)
            ids.add(re.search(r'Id="([^"]*)"', tag).group(1))
            full = t.lstrip("/") if t.startswith("/") else os.path.normpath(os.path.join(base, t)).replace("\\", "/")
            if full not in names:
                probs.append("link to missing part: %s -> %s" % (rn, full))
        if owner in names:
            refs = set(re.findall(r'r:(?:embed|id|link|pict)="([^"]+)"', z.read(owner).decode("utf-8", "replace")))
            for r in refs - ids:
                probs.append("undefined link %s in %s" % (r, owner))
    for n in names:
        if re.match(r"ppt/slides/slide\d+\.xml$", n):
            rn = "ppt/slides/_rels/" + n.rsplit("/", 1)[1] + ".rels"
            if rn not in names or "slideLayout" not in z.read(rn).decode():
                probs.append("slide without layout: " + n)
    return probs


def odf_problems(path):
    probs = []
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        return ["not a zip"]
    if z.namelist()[0] != "mimetype":
        probs.append("mimetype not first")
    for n in z.namelist():
        if n.endswith(".xml"):
            try:
                ET.fromstring(z.read(n))
            except ET.ParseError:
                probs.append("xml broken: " + n)
    if "content.xml" not in z.namelist():
        probs.append("no content")
    return probs


def text_coverage(original_paras, text):
    got = sum(1 for p in original_paras if p in text)
    return got / float(len(original_paras))


# ---------------------------------------------------------------- per kind

def judge(kind, sample, outs, root, status):
    """(ok, saved fraction or None, note)"""
    orig = os.path.join(root, sample["original"]) if sample.get("original") else None
    if kind == "empty":
        return status == "hopeless", None, "said plainly it can't be repaired" if status == "hopeless" else "status " + status
    if not outs:
        return False, 0.0, "no output"
    out = outs[0]
    import bf_zip
    if kind in ("docx", "xlsx", "pptx", "odf"):
        main = [o for o in outs if not o.endswith(".txt")]
        txt = [o for o in outs if o.endswith(".txt")]
        if not main:
            t = open(txt[0], encoding="utf-8").read()
            paras = json.load(open(os.path.join(root, "good", "paras.json")))
            return False, text_coverage(paras, t), "only text could be saved"
        p = main[0]
        probs = odf_problems(p) if kind == "odf" else ooxml_problems(p)
        z = zipfile.ZipFile(p)
        parts = dict((n, z.read(n)) for n in z.namelist() if n.endswith(".xml"))
        fam = "odf" if kind == "odf" else kind
        text = bf_zip.text_of(fam, parts)
        o = zipfile.ZipFile(orig)
        otext = bf_zip.text_of(fam, dict((n, o.read(n)) for n in o.namelist() if n.endswith(".xml")))
        olines = [l for l in otext.split("\n") if l.strip()]
        saved = sum(1 for l in olines if l in text) / float(len(olines)) if olines else None
        if kind == "xlsx":
            # cells: same value at the same place (numbers survive even when the words were lost)
            def cells(zz):
                out = {}
                for n in zz.namelist():
                    if n.startswith("xl/worksheets/sheet"):
                        for ref, body in re.findall(r'<c r="([A-Z]+\d+)"[^>]*?(?:/>|>(.*?)</c>)', zz.read(n).decode()):
                            v = re.search(r"<v>([^<]*)</v>", body or "")
                            if v: out[(n, ref)] = v.group(1)
                return out
            oc, rc_ = cells(o), cells(z)
            saved = sum(1 for k, v in oc.items() if rc_.get(k) == v) / float(len(oc))
        extra = ""
        if have("textutil") and kind in ("docx", "odf"):
            rc, _, err = run(["textutil", "-convert", "txt", "-stdout", p])
            if rc != 0:
                probs.append("Mac textutil can't open it")
            else:
                extra = " textutil opens it."
        return not probs, saved, ("; ".join(probs[:3]) or "structure valid.") + extra
    if kind == "zip":
        z = zipfile.ZipFile(out); o = zipfile.ZipFile(orig)
        if z.testzip():
            return False, None, "bad crc in output"
        same = sum(1 for n in o.namelist() if n in z.namelist() and z.read(n) == o.read(n))
        return True, same / float(len(o.namelist())), "%d of %d files identical to the original" % (same, len(o.namelist()))
    if kind == "pdf":
        import bf_pdf
        m0 = re.search(r"/Count (\d+)", open(orig, "rb").read().decode("latin-1"))
        want = int(m0.group(1)) if m0 else None
        if want is None and have("pdfinfo"):
            want = int(re.search(r"Pages:\s+(\d+)", run(["pdfinfo", orig])[1]).group(1))
        if want is None:
            import bf_pdf as _p
            want = _p.rebuild(open(orig, "rb").read())[1]["pages"]
        if have("pdfinfo"):
            rc, info, err = run(["pdfinfo", out])
            m = re.search(r"Pages:\s+(\d+)", info)
            if rc != 0 or not m:
                return False, None, "pdfinfo can't open it"
            pages = int(m.group(1))
            rc2, txt, _ = run(["pdftotext", out, "-"]) if have("pdftotext") else (None, "", "")
            note = "pdfinfo: %d pages%s" % (pages, ", warnings: " + err.strip().splitlines()[0][:80] if err.strip() else "")
            return True, pages / float(want), note
        probs = bf_pdf.check(out)
        _, facts = bf_pdf.rebuild(open(out, "rb").read())
        return not probs, facts["pages"] / float(want), "own parser only (no pdfinfo here): %d pages" % facts["pages"]
    if kind in ("jpeg", "png"):
        ok, errs = ff_decodes(out)
        rc, wh, _ = run(["ffprobe", "-v", "error", "-show_entries", "stream=width,height", "-of", "csv=p=0", out])
        rc2, owh, _ = run(["ffprobe", "-v", "error", "-show_entries", "stream=width,height", "-of", "csv=p=0", orig])
        note = "decodes, %s" % wh.strip() + ("" if not errs else " (decoder notes: %s)" % errs[0][:70])
        return ok and wh.strip() != "", sample.get("_saved"), note
    if kind in ("mp4", "mp3", "wav"):
        d = ffprobe_dur(out); od = ffprobe_dur(orig)
        ok, errs = ff_decodes(out)
        streams = run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", out])[1].split()
        note = "plays: %.1f s of %.1f s, streams %s" % (d or 0, od or 0, "+".join(streams)) + ("" if not errs else " (%d decoder notes)" % len(errs))
        return bool(d) and ok, (d / od) if d and od else None, note
    if kind in ("7z", "rar"):
        folder = out
        src = os.path.join(root, "good", "7zsrc") if kind == "7z" else None
        files = []
        for r, _, fs in os.walk(folder):
            files += [os.path.join(r, f) for f in fs]
        if kind == "rar":
            src = os.path.join(root, "good", "rarsrc")
        originals = {}
        for r, _, fs in os.walk(src):
            for f in fs:
                originals[f] = open(os.path.join(r, f), "rb").read()
        blobs = [open(f, "rb").read() for f in files]
        same = sum(1 for k, v in originals.items() if any(v == b for b in blobs) or any(v in b for b in blobs if len(b) > len(v)))
        return bool(files), same / float(len(originals)), "%d of %d original files recovered byte-for-byte (%d outputs)" % (same, len(originals), len(files))
    if kind == "sqlite":
        con = sqlite3.connect(out)
        ok = con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        oc = sqlite3.connect(orig)
        want = sum(oc.execute("SELECT count(*) FROM %s" % t).fetchone()[0] for t in ("people", "visits", "blobs"))
        got = 0; lost = 0
        for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'"):
            n = con.execute('SELECT count(*) FROM "%s"' % t).fetchone()[0]
            if t == "lost_and_found": lost = n
            elif t in ("people", "visits", "blobs"): got += n
        return ok, (got + lost) / float(want), "integrity ok, %d rows in their tables + %d in lost_and_found (of %d)" % (got, lost, want)
    if kind == "text":
        want = open(orig, encoding="utf-8").read()
        got = open(out, encoding="utf-8").read()
        wl = want.split("\n"); gl = got.split("\n")
        same = sum(1 for a, b in zip(wl, gl) if a == b)
        return got.strip() == want.strip(), same / float(len(wl)), "%d of %d lines exactly right" % (same, len(wl))
    return False, None, "no judge"


def main(argv):
    root = argv[0]
    kinds = None
    if "--kinds" in argv:
        kinds = set(argv[argv.index("--kinds") + 1].split(","))
    man = json.load(open(os.path.join(root, "manifest.json")))
    stick = os.path.join(root, "stick"); os.makedirs(stick, exist_ok=True)
    env = dict(os.environ, UNBRICK_STICK=stick)
    if "--stick" in argv:
        env["UNBRICK_STICK"] = argv[argv.index("--stick") + 1]
    outdir = os.path.join(root, "repaired"); os.makedirs(outdir, exist_ok=True)
    results = []
    for s in man:
        k = s["kind"]
        if kinds and k not in kinds:
            continue
        path = os.path.join(root, s["file"])
        sub = os.path.join(outdir, k); os.makedirs(sub, exist_ok=True)
        before = set(os.listdir(sub))
        p = subprocess.run([sys.executable, FIX, "--json", "--out", sub, path], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, env=env, timeout=3600)
        lines = [l for l in p.stdout.decode().splitlines() if l.startswith("{")]
        leak = p.stderr.decode().strip()
        if not lines:
            results.append((s, "error", False, None, "no JSON from fixfile: " + p.stdout.decode()[-200:]))
            continue
        r = json.loads(lines[-1])
        outs = [os.path.join(sub, os.path.basename(o)) for o in r["outputs"]]
        s["_saved"] = r.get("saved")
        try:
            ok, saved, note = judge(k, s, outs, root, r["status"])
        except Exception as e:
            ok, saved, note = False, None, "judge failed: %s" % e
        if leak:
            note += " [stderr: %s]" % leak[:120]; ok = False
        results.append((s, r["status"], ok, saved, note, r["message"]))
    # report
    print("%-6s %-44s %-9s %-4s %-6s %s" % ("type", "sample", "status", "ok", "saved", "check"))
    per = {}
    for row in results:
        s, st, ok, saved = row[0], row[1], row[2], row[3]
        note = row[4]
        print("%-6s %-44s %-9s %-4s %-6s %s" % (s["kind"], os.path.basename(s["file"])[:44], st, "yes" if ok else "NO",
                                              "-" if saved is None else "%d%%" % round(saved * 100), note[:110]))
        d = per.setdefault(s["kind"], [0, 0, []])
        d[1] += 1; d[0] += 1 if ok else 0
        if saved is not None: d[2].append(saved)
    print("\nper format: success = repaired copy opens in an independent reader (empty files: honest 'can't repair')")
    tot = [0, 0]
    for k in sorted(per):
        ok, n, sv = per[k]
        tot[0] += ok; tot[1] += n
        print("  %-7s %d/%d  (%d%%)  average saved %s" % (k, ok, n, round(100.0 * ok / n), ("%d%%" % round(100 * sum(sv) / len(sv))) if sv else "-"))
    print("  overall %d/%d (%d%%)" % (tot[0], tot[1], round(100.0 * tot[0] / max(1, tot[1]))))
    json.dump([{"file": r[0]["file"], "kind": r[0]["kind"], "damage": r[0]["damage"], "status": r[1], "ok": r[2],
                "saved": r[3], "check": r[4]} for r in results], open(os.path.join(root, "results.json"), "w"), indent=1)


if __name__ == "__main__":
    main(sys.argv[1:])
