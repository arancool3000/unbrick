#!/usr/bin/env python3
"""Make a folder of harmless "honeypot" files for the ransomware lab, and keep the originals.

When a ransomware sample is detonated in isolation it is pointed at these files instead of the person's
own documents. Because we wrote them ourselves we keep a perfect copy of every original, so the instant
the sample locks one we hold an original/encrypted pair - and any key the sample leaks can be proven
right or wrong in a fraction of a second (keycheck.try_key with the known original).

The files carry a plain marker ("UNBRICK-HONEYPOT"), look like ordinary small documents and images
(so a sample that only encrypts "interesting" extensions still bites), and contain NO personal data.

  python3 honeypot.py plant <folder>     write the honeypot files into <folder> (created if needed)
  python3 honeypot.py pairs <folder>     after detonation: print how many were locked and by what name

Standard library only.
"""
import hashlib
import json
import os
import sys

MARKER = b"UNBRICK-HONEYPOT"
# A spread of extensions ransomware commonly targets. Content is fixed and boring on purpose.
_FILES = {
    "notes.txt":      MARKER + b" plain text. " + b"the quick brown fox jumps over the lazy dog.\n" * 200,
    "budget.csv":     MARKER + b"\nmonth,amount\n" + b"".join(b"item-%d,%d\n" % (i, i * 7) for i in range(400)),
    "report.pdf":     b"%PDF-1.4\n% " + MARKER + b"\n" + b"0 0 obj <<>> stream\n" + b"A" * 6000 + b"\nendstream\n%%EOF\n",
    "photo.jpg":      b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + MARKER + b"\xff\xdb" + bytes(range(256)) * 24 + b"\xff\xd9",
    "picture.png":    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + MARKER + bytes((i * 37) % 256 for i in range(5000)) + b"IEND\xaeB`\x82",
    "letter.docx":    b"PK\x03\x04" + MARKER + b"word/document.xml" + b" lorem ipsum dolor sit amet, " * 300,
    "archive.zip":    b"PK\x03\x04\x14\x00" + MARKER + bytes((i * 101) % 256 for i in range(4000)) + b"PK\x05\x06" + b"\x00" * 18,
    "database.db":    b"SQLite format 3\x00" + MARKER + bytes((i * 13) % 256 for i in range(8000)),
    "slides.key":     MARKER + b" keynote-ish payload " + bytes((i * 29) % 256 for i in range(3000)),
    "music.mp3":      b"ID3\x03\x00\x00\x00" + MARKER + bytes((i * 7) % 256 for i in range(6000)),
}


def manifest_path(folder):
    return os.path.join(folder, ".honeypot-manifest.json")


def plant(folder):
    """Write the honeypot files and a manifest of their SHA-256s. Returns the manifest dict."""
    os.makedirs(folder, exist_ok=True)
    man = {"marker": MARKER.decode(), "files": {}}
    for name, data in _FILES.items():
        _write_new(os.path.join(folder, name), data)
        man["files"][name] = {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
    _write_new(manifest_path(folder), json.dumps(man, indent=1).encode())
    return man


def _write_new(path, data):
    """Write a fresh file, never through a link a previous sample may have left in the folder."""
    try:
        if os.path.islink(path) or os.path.exists(path):
            os.unlink(path)
    except OSError:
        pass
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags, 0o644)
    with os.fdopen(fd, "wb") as f:
        f.write(data)


def originals():
    """The exact original bytes of every honeypot, by name. The lab holds these in memory for key checks."""
    return dict(_FILES)


def copy_to_vault(stick):
    """Put a copy of every original in the stick's Vault, so unlock.py's known-plaintext path also works
    on honeypots (belt and braces alongside the in-memory originals)."""
    vault = os.path.join(stick, "Vault", "ransomlab-honeypots")
    try:
        os.makedirs(vault, exist_ok=True)
        for name, data in _FILES.items():
            with open(os.path.join(vault, name), "wb") as f:
                f.write(data)
        return vault
    except OSError:
        return None


MAX_READ = 64 * 1024 * 1024


def safe_read(path, limit=MAX_READ):
    """Read a file the SAMPLE may have planted, safely: never follow a link (it could point at this
    computer's private files or at an endless file), never block on a pipe, only regular files, and never
    more than `limit` bytes. Returns the bytes, or None."""
    import stat
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
            return None
        chunks, n = [], 0
        while n < limit:
            b = os.read(fd, min(1 << 20, limit - n))
            if not b:
                break
            chunks.append(b)
            n += len(b)
        return b"".join(chunks)
    except OSError:
        return None
    finally:
        os.close(fd)


def locked_pairs(folder):
    """After detonation, find each honeypot the sample locked and pair it with its original.

    Returns a list of (locked_path, locked_bytes, original_bytes). A file counts as "locked" when a
    honeypot name is part of its name (e.g. notes.txt.locked, notes.txt.abcd, encrypted_notes.txt) and its
    content is no longer the original (a file only renamed, or with a footer added, is not locked).
    Everything in the folder was written by the sample, so it is read with safe_read() and checked against
    the originals held in memory (never against a manifest file the sample could have rewritten)."""
    orig = originals()
    out = []
    try:
        entries = os.listdir(folder)
    except OSError:
        return out
    for n in entries[:5000]:
        if n == os.path.basename(manifest_path(folder)):
            continue
        base = None
        for name in orig:
            if n == name or n.startswith(name + ".") or name in n:
                base = name
                break
        if base is None:
            continue
        data = safe_read(os.path.join(folder, n))
        if data is None or data[:len(orig[base])] == orig[base]:
            continue                                   # unreadable, a link/pipe, or not actually locked
        out.append((os.path.join(folder, n), data, orig[base]))
    return out


def main(argv):
    if len(argv) >= 3 and argv[1] == "plant":
        man = plant(argv[2])
        print("planted %d honeypot files in %s" % (len(man["files"]), argv[2]))
        return 0
    if len(argv) >= 3 and argv[1] == "pairs":
        pairs = locked_pairs(argv[2])
        print("%d honeypot file(s) look locked" % len(pairs))
        for p, _, _ in pairs:
            print("  " + os.path.basename(p))
        return 0
    print("usage: honeypot.py plant <folder> | pairs <folder>")
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except Exception as e:                                # plain English, never a traceback
        print("WARNING the honeypot step could not finish (%s)" % type(e).__name__)
        sys.exit(1)
