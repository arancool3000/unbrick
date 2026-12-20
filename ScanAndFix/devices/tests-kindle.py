#!/usr/bin/env python3
"""Tests for devices/kindle.py against fixture e-readers (no real Kindle needed). Developer file: build.sh leaves
tests-* off the stick. Folder tests run anywhere; disk-image tests need Linux and root (the Lima VM 'rstest'):

  limactl shell rstest -- sudo python3 <repo>/ScanAndFix/devices/tests-kindle.py [drivetools.py]

Everything happens under a scratch folder in /tmp; the fixtures hold made-up books and no personal data.
"""
import hashlib, json, os, re, shutil, sqlite3, struct, subprocess, sys, tempfile

SRC = os.path.dirname(os.path.abspath(__file__))
WORK = tempfile.mkdtemp(prefix="kindle-test-")
STICK = os.path.join(WORK, "stick")
MOD = os.path.join(STICK, "ScanAndFix", "devices", "kindle.py")
LINUX_ROOT = sys.platform.startswith("linux") and os.geteuid() == 0
RESULTS = []
ALL_OUTPUT = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond or not detail else f"  -- {detail}"), flush=True)

def sh(*cmd, check_rc=True):
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
    if check_rc and p.returncode != 0: raise RuntimeError(f"{cmd}: {p.stdout}")
    return p.stdout

def kindle(*args, mode="auto", extra_env=None):
    env = dict(os.environ, MODE=mode, UNBRICK_STICK=STICK)
    if extra_env: env.update(extra_env)
    p = subprocess.run([sys.executable, MOD] + list(args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       stdin=subprocess.DEVNULL, universal_newlines=True, env=env)
    ALL_OUTPUT.append(p.stdout)
    return p.returncode, p.stdout

def sha(p):
    with open(p, "rb") as f: return hashlib.sha256(f.read()).hexdigest()

def tree_hashes(root):
    out = {}
    for d, ds, fs in os.walk(root):
        for f in fs:
            p = os.path.join(d, f); out[os.path.relpath(p, root)] = sha(p)
    return out


# ---------------------------------------------------------------- fixture content

def mobi(nrec=6, recsize=4000, title=b"Fixture Book"):
    """A minimal, structurally valid PalmDB/MOBI file."""
    hdr = bytearray(78 + 8 * nrec + 2)
    hdr[0:len(title)] = title
    hdr[60:68] = b"BOOKMOBI"
    struct.pack_into(">H", hdr, 76, nrec)
    off = len(hdr)
    body = b""
    for i in range(nrec):
        struct.pack_into(">II", hdr, 78 + 8 * i, off + len(body), i * 2)
        body += bytes([65 + i % 26]) * recsize
    return bytes(hdr) + body

def pdf(text="fixture"):
    return (f"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\n% {text}\n" + "x" * 3000 + "\ntrailer << >>\n%%EOF\n").encode()

def write(root, rel, data):
    p = os.path.join(root, rel); os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f: f.write(data)

def make_kindle(root, big=True):
    """A Kindle user storage the way it looks over USB: documents/, system/, add-ons, plus known troublemakers."""
    good = {}
    for rel, data in [
        ("documents/Fixture Book One.mobi", mobi()),
        ("documents/Fixture Book Two.azw3", mobi(8, 3000, b"Fixture Two")),
        ("documents/Fixture Manual.pdf", pdf()),
        ("documents/My Clippings.txt", "Fixture Book One\r\n- Your Highlight on page 1\r\n\r\nA made-up highlight.\r\n==========\r\n".encode()),
        ("documents/Fixture Book One.sdr/Fixture Book One.mbp", b"BPARMOBI" + b"\0" * 200),
        ("documents/dictionaries/Fixture Dictionary.mobi", mobi(4, 2000, b"Fixture Dict")),
        ("documents/Orphan Notes.sdr/Orphan Notes.mbp", b"BPARMOBI" + b"\1" * 100),
        ("system/collections.json", b'{"Fixture Shelf@en-US":{"items":[],"lastAccess":0}}'),
        ("system/version.txt", b"Kindle 5.16.2.1.1 (fixture build)\n"),
        ("system/thumbnails/thumbnail_FIXTURE_EBOK_portrait.jpg", b"\xff\xd8\xff\xe0" + b"\0" * 500),
        # add-ons from an existing jailbreak: recognised as system, never cleaned (dummy content only)
        ("extensions/helper-a/config.xml", b"<extension><name>Fixture A</name></extension>"),
        ("extensions/helper-a/menu.json", b'{"items":[]}'),
        ("extensions/helper-b/config.xml", b"<extension><name>Fixture B</name></extension>"),
        ("koreader/settings.reader.lua", b"return {}\n"),
        ("koreader/plugins/fixture.koplugin/main.lua", b"return {}\n"),
        ("mrpackages/.keep", b""),
        ("Update_hotfix_fixture.bin", b"dummy add-on package, not a real one" * 10),
    ]:
        write(root, rel, data); good[rel] = data
    vocab = os.path.join(root, "system", "vocabulary", "vocab.db")
    os.makedirs(os.path.dirname(vocab), exist_ok=True)
    c = sqlite3.connect(vocab); c.execute("create table words(id text, word text)"); c.execute("insert into words values('1','fixture')"); c.commit(); c.close()
    bad = {}
    trunc = mobi(10, 5000, b"Cut Short")[:20000]
    for rel, data in [
        ("documents/Empty Download.azw3", b""),                     # zero-byte book
        ("documents/Cut Short.mobi", trunc),                        # half-copied
        ("documents/Cut Short Manual.pdf", pdf()[:1500]),           # half-copied PDF
        ("documents/._Fixture Book One.mobi", b"\0\5\26\7" + b"\0" * 4000),   # macOS AppleDouble leftover
        ("documents/New Book.mobi.part", b"x" * 3000),              # unfinished copy
        ("documents/.goutputstream-AB12CD", b"y" * 3000),           # unfinished GNOME copy
        ("documents/Fixture Book Two.sdr/Fixture Book Two.azw3r", b""),   # empty reading-position file
        ("system/thumbnails/thumbnail_BROKEN_EBOK_portrait.jpg", b""),     # broken cover
        ("update_kindle_fixture_model_5.16.2.1.1.bin", b"\0" * 300000),   # update that never finished copying
        (".Trashes/501/Deleted Book.mobi", mobi(3, 1000, b"Deleted")),     # Mac bin still taking room
    ]:
        write(root, rel, data); bad[rel] = data
    if big:
        with open(os.path.join(root, "documents", "huge.tmp"), "wb") as f:   # huge leftover temporary file
            f.truncate(30 * 1024 * 1024)
        bad["documents/huge.tmp"] = None
    return good, bad

def make_kobo(root):
    write(root, ".kobo/version", b"N000000000000,4.1.15,4.38.21908,4.1.15,4.1.15,00000000-0000-0000-0000-000000000000\n")
    write(root, ".kobo/KoboReader.sqlite", b"SQLite format 3\0" + b"\x13" * 3000)      # damaged database
    write(root, "Books/Fixture Story.epub", b"PK\x03\x04" + b"z" * 2000 + b"PK\x05\x06" + b"\0" * 18)
    write(root, "Books/._Fixture Story.epub", b"\0\5\26\7" + b"\0" * 100)
    write(root, ".adds/fixture-addon/config", b"fixture\n")


# ---------------------------------------------------------------- folder tests (any OS)

def no_leaks(out, name):
    check(f"{name}: no tracebacks or raw errors", "Traceback" not in out and not re.search(r'File ".*", line \d+', out),
          out[-600:])

def test_folder():
    root = os.path.join(WORK, "Kindle")
    os.makedirs(root)
    good, bad = make_kindle(root)
    before = tree_hashes(root)
    rc, out = kindle("--root", root)
    print(out)
    no_leaks(out, "folder full run")
    rec = [d for d in os.listdir(os.path.join(STICK, "Recovered")) if d.startswith("kindle-")]
    check("rescue folder Recovered/kindle-<date> made", len(rec) == 1, rec)
    man = json.load(open(os.path.join(STICK, "Recovered", rec[0], "rescue-manifest.json")))
    check("rescue copy verified", man.get("verified") is True)
    rr = os.path.join(STICK, "Recovered", rec[0])
    for rel in ("documents/Fixture Book One.mobi", "documents/My Clippings.txt", "system/collections.json",
                "system/vocabulary/vocab.db", "documents/Fixture Book One.sdr/Fixture Book One.mbp"):
        check(f"rescued {rel}", os.path.isfile(os.path.join(rr, rel)) and sha(os.path.join(rr, rel)) == before[rel.replace('/', os.sep)])
    check("rescue skipped add-ons and update files", not os.path.exists(os.path.join(rr, "extensions"))
          and not os.path.exists(os.path.join(rr, "update_kindle_fixture_model_5.16.2.1.1.bin")))
    check("rescue happened before cleanup", out.find("rescue copy made and checked") < out.find("moved to quarantine"))
    for rel in bad:
        check(f"troublemaker moved off the device: {rel}", not os.path.exists(os.path.join(root, rel)))
    for rel in good:
        check(f"kept on the device: {rel}", os.path.exists(os.path.join(root, rel)))
    check("orphan notes reported, not moved", os.path.isdir(os.path.join(root, "documents", "Orphan Notes.sdr")))
    check("firmware version read", "5.16.2.1.1" in out)
    check("official Amazon update page given", "amazon.com/gp/help/customer/display.html?nodeId=GKMQC26VQQMM8XSW" in out)
    check("Update Your Kindle menu explained", "Update Your Kindle" in out)
    check("add-ons recognised as system", "treated as part of the e-reader's system" in out)
    qbase = os.path.join(STICK, "Quarantine", "e-readers")
    sess = open(os.path.join(qbase, "latest.txt")).read().strip()
    log = json.load(open(os.path.join(qbase, sess, "restore-log.json")))
    check("restore log lists every move", len(log["items"]) == len(bad), f"{len(log['items'])} vs {len(bad)}")
    check("how-to-undo note written", os.path.isfile(os.path.join(qbase, sess, "HOW-TO-UNDO.txt")))
    reps = [os.path.join(STICK, "Reports", f) for f in os.listdir(os.path.join(STICK, "Reports")) if f.startswith("e-reader-") and f.endswith(".txt")]
    rtext = "".join(open(p, encoding="utf-8").read() for p in reps)
    check("saved report has no book titles", "Fixture Book" not in rtext and "Cut Short" not in rtext)
    # undo: one command puts everything back, byte for byte
    rc, out2 = kindle("undo", "--root", root)
    print(out2)
    no_leaks(out2, "undo")
    after = tree_hashes(root)
    check("undo restored every moved file exactly", all(after.get(k) == v for k, v in before.items()),
          [k for k, v in before.items() if after.get(k) != v][:5])
    return root

def test_scan_mode():
    root = os.path.join(WORK, "Kindle-scan")
    os.makedirs(root); make_kindle(root, big=False)
    before = tree_hashes(root)
    rc, out = kindle("--root", root, mode="scan")
    no_leaks(out, "scan mode")
    check("MODE=scan changes nothing", tree_hashes(root) == before)

def test_addons(root):
    rc, out = kindle("baseline", "--root", root)
    check("baseline saved", "known-good list saved" in out, out[-300:])
    bdir = os.path.join(STICK, "Reports", "e-reader-baselines")
    btxt = "".join(open(os.path.join(bdir, f)).read() for f in os.listdir(bdir) if f.endswith(".json"))
    check("baseline holds no labels or ids in clear", "Kindle-" not in btxt.split('"units"')[0])
    rc, out = kindle("addons", "--root", root)
    check("unchanged add-ons are not suspects", "not the problem" in out, out[-300:])
    write(root, "extensions/helper-b/config.xml", b"<extension><name>Fixture B v2</name></extension>")
    write(root, "extensions/helper-c/config.xml", b"<extension><name>Fixture C</name></extension>")
    write(root, "koreader/history.lua", b"-- volatile, ignored\n")
    rc, out = kindle("addons", "--root", root)
    check("changed and new add-ons flagged (2), volatile files ignored", "2 add-on piece(s) changed" in out, out[-400:])
    # bisect: round 0 sets both aside; 'good' -> one half; 'bad' -> the other is the culprit
    rc, out = kindle("bisect", "start", "--root", root)
    check("bisect round 1 sets all suspects aside", not os.path.exists(os.path.join(root, "extensions", "helper-b"))
          and not os.path.exists(os.path.join(root, "extensions", "helper-c")), out[-400:])
    rc, out = kindle("bisect", "good", "--root", root)
    check("bisect round 2 sets half aside", os.path.exists(os.path.join(root, "extensions", "helper-c"))
          and not os.path.exists(os.path.join(root, "extensions", "helper-b")), out[-400:])
    rc, out = kindle("bisect", "bad", "--root", root)
    check("bisect names the culprit and quarantines it", "culprit" in out and os.path.exists(os.path.join(root, "extensions", "helper-b"))
          and not os.path.exists(os.path.join(root, "extensions", "helper-c")), out[-500:])
    check("other add-ons untouched", os.path.isfile(os.path.join(root, "extensions", "helper-a", "config.xml")))
    rc, out = kindle("undo", "--root", root)
    check("undo brings the culprit back", os.path.isfile(os.path.join(root, "extensions", "helper-c", "config.xml")), out[-300:])
    no_leaks(out, "bisect")

def test_kobo():
    root = os.path.join(WORK, "KOBOeReader")
    os.makedirs(root); make_kobo(root)
    rc, out = kindle("--root", root)
    print(out)
    no_leaks(out, "kobo")
    check("Kobo recognised as other e-reader", "Kobo e-reader" in out and "general e-reader steps" in out)
    check("Kobo firmware version read", "4.38.21908" in out)
    check("Kobo serial field never shown", "N000000000000" not in out)
    check("Kobo damaged database flagged but left (needs a person)", "library database is damaged" in out
          and os.path.isfile(os.path.join(root, ".kobo", "KoboReader.sqlite")))
    check("Kobo AppleDouble moved", not os.path.exists(os.path.join(root, "Books", "._Fixture Story.epub")))
    check("Kobo official update guide given", "help.kobo.com" in out)
    check("Kobo add-ons recognised", "jailbreak" in out and os.path.isdir(os.path.join(root, ".adds")))

def test_inprocess_gate():
    """A repair must never run without a verified rescue."""
    sys.path.insert(0, os.path.dirname(MOD))
    os.environ["UNBRICK_STICK"] = STICK
    import importlib
    k = importlib.import_module("kindle")
    called = []
    k.check_fs = lambda r: ("errors", ["fixture error"])
    k.repair_fs = lambda r: called.append(1) or True
    r = k.Reader("kindle", WORK, "/dev/null")
    k.FLAGS.add("--yes-repair")
    k.checkdrive(r, {})
    check("no repair without a rescue copy", not called)
    k.checkdrive(r, {"rescue": {"manifest": {"verified": False, "files": {}, "unreadable": [], "partial": []}}})
    check("no repair when the rescue copy didn't verify", not called)
    k.checkdrive(r, {"rescue": {"manifest": {"verified": True, "files": {"a": 1}, "unreadable": [], "partial": []}}})
    check("repair runs after a verified rescue (with permission)", called)


# ---------------------------------------------------------------- disk-image tests (Linux + root: the VM)

def fat32_geom(img_or_dev, part_off=0):
    with open(img_or_dev, "rb") as f:
        f.seek(part_off); bs = f.read(512)
    bps, spc, res, nf = struct.unpack_from("<H", bs, 11)[0], bs[13], struct.unpack_from("<H", bs, 14)[0], bs[16]
    fatsz = struct.unpack_from("<I", bs, 36)[0]
    total = struct.unpack_from("<I", bs, 32)[0]
    return bps, spc, res, nf, fatsz, total

def break_fat(dev, part_off=0):
    """Damage the FAT32 file system the way an unplug-while-copying does, but keep the files readable:
    lost cluster chains, FAT copies that disagree, a wrong free-space count."""
    bps, spc, res, nf, fatsz, total = fat32_geom(dev, part_off)
    fat1 = part_off + res * bps
    fat2 = fat1 + fatsz * bps
    nclus = (total - res - nf * fatsz) // spc
    with open(dev, "r+b") as f:
        f.seek(fat1); fat = bytearray(f.read(fatsz * bps))
        free = [c for c in range(nclus - 200, nclus) if struct.unpack_from("<I", fat, c * 4)[0] & 0x0FFFFFFF == 0][:12]
        a, b = free[0], free[1]
        struct.pack_into("<I", fat, a * 4, b); struct.pack_into("<I", fat, b * 4, 0x0FFFFFFF)   # lost chain a->b
        struct.pack_into("<I", fat, free[5] * 4, 0x0FFFFFFF)                                       # lost single
        f.seek(fat1); f.write(fat)
        f.seek(fat2); f.write(fat)
        f.seek(fat2 + free[8] * 4); f.write(struct.pack("<I", 0x0FFFFFFF))                         # FATs differ
        f.seek(part_off + 1 * bps + 488); f.write(struct.pack("<I", 12345))                        # FSInfo free count wrong
        f.flush(); os.fsync(f.fileno())

def test_image_broken_fs(drivetools):
    img = os.path.join(WORK, "kindle-broken.img")
    with open(img, "wb") as f: f.truncate(96 * 1024 * 1024)
    sh("mkfs.vfat", "-F", "32", "-n", "Kindle", img)
    mnt = "/mnt/Kindle"
    os.makedirs(mnt, exist_ok=True)
    loop = sh("losetup", "--find", "--show", img).strip()
    try:
        sh("mount", loop, mnt)
        good, bad = make_kindle(mnt, big=False)
        before = tree_hashes(mnt)
        sh("umount", mnt); sh("sync")
        break_fat(loop)
        rc = subprocess.run(["fsck.vfat", "-n", loop], stdout=subprocess.PIPE, stderr=subprocess.STDOUT).returncode
        check("fixture image really is broken (fsck.vfat -n finds errors)", rc == 1)
        sh("mount", "-o", "rw,uid=0", loop, mnt)        # like a desktop auto-mount
        rc, out = kindle("detect")
        check("detect finds the mounted Kindle image", "Kindle" in out and mnt in out, out)
        rc, out = kindle("--yes-repair")                 # no --root: found by itself
        print(out)
        no_leaks(out, "broken image run")
        i_res, i_err, i_fix = out.find("rescue copy made and checked"), out.find("file system has errors"), out.find("file system was repaired")
        check("order: rescue verified, then errors found, then repaired", -1 < i_res < i_err < i_fix, (i_res, i_err, i_fix))
        check("errors explained in plain English", "lost pieces" in out or "disagree" in out or "free-space count" in out)
        sh("umount", mnt)
        rc2 = subprocess.run(["fsck.vfat", "-n", loop], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        check("image file system clean after repair", rc2.returncode == 0, rc2.stdout[-400:])
        sh("mount", loop, mnt)
        rec = sorted(d for d in os.listdir(os.path.join(STICK, "Recovered")) if d.startswith("kindle-"))[-1]
        man = json.load(open(os.path.join(STICK, "Recovered", rec, "rescue-manifest.json")))
        check("rescue from the broken image verified", man["verified"] and "documents/My Clippings.txt" in man["files"])
        for rel in good:
            p = os.path.join(mnt, rel)
            check(f"after repair, intact: {rel}", os.path.isfile(p) and sha(p) == before[rel.replace('/', os.sep)])
        # without permission, a broken drive is rescued but never repaired
        sh("umount", mnt); break_fat(loop); sh("mount", loop, mnt)
        rc, out = kindle("checkdrive", mode="auto")
        check("MODE=auto alone does not repair (a person must say yes)", "Not repaired" in out or "skipped" in out, out[-500:])
        check("...but it rescued first", "rescue copy made and checked" in out)
        # putback: lose a book, then step 6 brings it back from the rescue copy
        os.remove(os.path.join(mnt, "documents", "Fixture Book One.mobi"))
        rc, out = kindle("putback", "--rescue-dir", os.path.join(STICK, "Recovered", rec))
        check("putback restores a lost book", os.path.isfile(os.path.join(mnt, "documents", "Fixture Book One.mobi"))
              and sha(os.path.join(mnt, "documents", "Fixture Book One.mobi")) == before[os.path.join("documents", "Fixture Book One.mobi")], out[-400:])
        no_leaks(out, "putback")
    finally:
        subprocess.run(["umount", mnt], stderr=subprocess.DEVNULL)
        subprocess.run(["losetup", "-d", loop])

def test_image_unreadable(drivetools):
    """Partitioned image: (a) partition table wiped -> hand over to drivetools; (b) boot sector wiped -> from backup."""
    img = os.path.join(WORK, "kindle-unreadable.img")
    with open(img, "wb") as f: f.truncate(96 * 1024 * 1024)
    sh("bash", "-c", f"printf 'label: dos\\nstart=2048, type=c\\n' | sfdisk -q {img}")
    loop = sh("losetup", "--find", "--show", "-P", img).strip()
    part = loop + "p1"
    mnt = "/mnt/Kindle"
    try:
        sh("mkfs.vfat", "-F", "32", "-n", "Kindle", part)
        sh("mount", part, mnt); make_kindle(mnt, big=False); before = tree_hashes(mnt); sh("umount", mnt)
        # (b) damaged boot sector, healthy backup
        with open(loop, "r+b") as f:
            f.seek(2048 * 512); f.write(b"\0" * 512); f.flush(); os.fsync(f.fileno())
        sh("blockdev", "--flushbufs", loop)
        r = subprocess.run(["mount", part, mnt], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        check("fixture: damaged boot sector stops the drive mounting", r.returncode != 0)
        rc, out = kindle("unreadable", "--device", loop, "--yes-repair")
        print(out)
        no_leaks(out, "boot sector")
        check("boot sector damage diagnosed", "start-up record (boot sector) is" in out, out)
        check("boot sector restored from its backup", "restored from its backup" in out)
        sh("blockdev", "--flushbufs", loop)
        r = subprocess.run(["fsck.vfat", "-n", part], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        sh("mount", part, mnt)
        ok = all(sha(os.path.join(mnt, k)) == v for k, v in before.items())
        sh("umount", mnt)
        check("drive mounts again with every file intact", ok)
        bk = os.listdir(os.path.join(STICK, "Reports", "drive-backups"))
        check("damaged sector saved on the stick before writing", any(b.startswith("boot-sector-") for b in bk))
        # (a) empty partition table
        with open(loop, "r+b") as f:
            f.seek(446); f.write(b"\0" * 64); f.flush(); os.fsync(f.fileno())
        sh("blockdev", "--flushbufs", loop)
        rc, out = kindle("unreadable", "--device", loop)
        print(out)
        no_leaks(out, "empty table")
        check("empty partition table diagnosed", "partition table is there but empty" in out, out)
        if drivetools:
            check("handed over to drivetools fixunreadable", "fixunreadable" in out and "Hand over" in out, out)
        else:
            check("points to the 'Drive unreadable' fix", "fixunreadable" in out, out)
        with open(loop, "rb") as f: s0 = f.read(512)
        check("diagnosis wrote nothing (MODE=auto never rebuilds a table)", s0[446:510] == b"\0" * 64)
    finally:
        subprocess.run(["umount", mnt], stderr=subprocess.DEVNULL)
        subprocess.run(["losetup", "-d", loop])

def test_image_bad_data():
    """A file whose directory entry claims more data than its cluster chain holds: Linux returns I/O errors part
    way through. The rescue must save the readable part, carry on, and still let the repair run afterwards."""
    img = os.path.join(WORK, "kindle-baddata.img")
    with open(img, "wb") as f: f.truncate(64 * 1024 * 1024)
    sh("mkfs.vfat", "-F", "32", "-n", "Kindle", img)
    mnt = "/mnt/Kindle"
    loop = sh("losetup", "--find", "--show", img).strip()
    try:
        sh("mount", loop, mnt)
        make_kindle(mnt, big=False)
        write(mnt, "documents/Damaged.pdf", pdf("damaged") * 40)
        sh("umount", mnt); sh("sync")
        # find the directory entry for DAMAGED.PDF and make its size claim 10x the data
        with open(loop, "rb") as f: raw = f.read(32 * 1024 * 1024)
        i = raw.find(b"DAMAGED PDF")
        check("fixture: found the damaged file's directory entry", i > 0)
        size = struct.unpack_from("<I", raw, i + 28)[0]
        with open(loop, "r+b") as f:
            f.seek(i + 28); f.write(struct.pack("<I", size * 10)); f.flush(); os.fsync(f.fileno())
        sh("mount", "-o", "errors=continue", loop, mnt)
        rc, out = kindle("--yes-repair")
        print(out)
        no_leaks(out, "bad data")
        check("rescue kept going past the damaged file", "rescue copy made and checked" in out
              and ("couldn't be read" in out or "unreadable spots" in out or "partly" in out), out[-1500:])
        check("repair ran after the rescue", "file system was repaired" in out or "file system is healthy" in out, out[-800:])
    finally:
        subprocess.run(["umount", mnt], stderr=subprocess.DEVNULL)
        subprocess.run(["losetup", "-d", loop])


def main():
    os.makedirs(os.path.dirname(MOD))
    shutil.copy2(os.path.join(SRC, "kindle.py"), MOD)
    dt = sys.argv[1] if len(sys.argv) > 1 and os.path.isfile(sys.argv[1]) else None
    if dt: shutil.copy2(dt, os.path.join(STICK, "ScanAndFix", "drivetools.py"))
    for d in ("Recovered", "Quarantine", "Reports"): os.makedirs(os.path.join(STICK, d))
    print(f"scratch: {WORK}   drivetools: {'yes' if dt else 'no'}   disk images: {'yes' if LINUX_ROOT else 'no (needs Linux + root)'}")
    test_inprocess_gate()
    root = test_folder()
    test_scan_mode()
    test_addons(root)
    test_kobo()
    if LINUX_ROOT:
        test_image_broken_fs(dt)
        test_image_unreadable(dt)
        test_image_bad_data()
    allout = "\n".join(ALL_OUTPUT)
    check("never printed a serial-like id or volume UUID", not re.search(r"\b[0-9A-F]{4}-[0-9A-F]{4}\b", allout))
    n_ok = sum(1 for _, ok in RESULTS if ok)
    print(f"\n{n_ok}/{len(RESULTS)} passed")
    shutil.rmtree(WORK, ignore_errors=True)
    return 0 if n_ok == len(RESULTS) else 1

if __name__ == "__main__":
    sys.exit(main())
