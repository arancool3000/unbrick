#!/usr/bin/env python3
"""Reference files ("canaries") for unlocking ransomware.  python3 canary.py <stick>
Puts a few known files in each user's Documents, Desktop and Pictures, and keeps identical originals on the
stick (Vault/<computer>/). If ransomware locks them, comparing the locked copy with the original reveals how
it scrambles files, and weak ransomware can then be undone (unlock.py). Recreated if missing. A copy that was
changed without being locked is reported, because nothing but malware should touch them.
Windows, Mac and Linux. Standard library only.
"""
import os, sys, zlib, struct, hashlib, random, platform

NOTE = ("UNBRICK REFERENCE FILE - PLEASE DO NOT DELETE OR EDIT.\n"
        "Unbrick keeps an identical copy on its USB stick. If ransomware ever locks this file, comparing the two\n"
        "can reveal how to unlock your other files. It's safe, contains nothing personal, and uses about 1 MB.\n\n")

def body(seed):
    r = random.Random(seed)   # same content every time, so the stick copy always matches
    alpha = "ABCDEFGHIJKLMNOPQRSTUVWXYZ abcdefghijklmnopqrstuvwxyz 0123456789 .,;:!?()[]{}<>@#%&*+-=/\\|_~\n"
    text = NOTE + alpha * 64
    return text.encode() + bytes(r.getrandbits(8) for _ in range(900_000))

def png(seed):   # a real, viewable picture with known pixels
    r = random.Random(seed); w = h = 512
    raw = b"".join(b"\x00" + bytes(r.getrandbits(8) for _ in range(w * 3)) for _ in range(h))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw, 0)) + chunk(b"IEND", b"")

def pdf(seed):   # a real one-page PDF carrying the note, padded with known bytes
    txt = NOTE.replace("\n", " ").replace("(", "").replace(")", "")
    stream = f"BT /F1 9 Tf 40 780 Td ({txt[:180]}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out = b"%PDF-1.4\n"; offs = []
    for i, o in enumerate(objs, 1): offs.append(len(out)); out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    x = len(out); out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % o for o in offs)
    out += b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, x)
    return out + b"%" + body(seed)[: 600_000].replace(b"\n", b" ")

FILES = {  # folder -> (file name, maker)
    "Documents": ("Unbrick reference - do not delete.txt", body),
    "Desktop":   ("Unbrick reference - do not delete.pdf", pdf),
    "Pictures":  ("Unbrick reference - do not delete.png", png),
}

def homes():
    try:
        if platform.system() == "Windows":
            root = os.path.join(os.environ.get("SystemDrive", "C:") + "\\", "Users")
            return [os.path.join(root, d) for d in os.listdir(root) if d.lower() not in ("public", "default", "default user", "all users") and os.path.isdir(os.path.join(root, d, "Documents"))]
        base = "/Users" if platform.system() == "Darwin" else "/home"
        return [os.path.join(base, d) for d in os.listdir(base) if not d.startswith(".") and d != "Shared" and os.path.isdir(os.path.join(base, d))]
    except OSError:
        return []


def pixels(b):   # what a reference picture holds, however this Python's zlib happens to pack it
    i = b.find(b"IDAT")
    if not b.startswith(b"\x89PNG") or i < 4: return None
    try: return b[:i - 4] + zlib.decompress(b[i + 4:i + 4 + struct.unpack(">I", b[i - 4:i])[0]])
    except (zlib.error, struct.error): return None


def same(path, data):
    try:
        with open(path, "rb") as f: got = f.read()
    except OSError: return None
    return got == data or (pixels(got) is not None and pixels(got) == pixels(data))


def write(path, data):
    try: f = open(path, "xb")          # "x": never replaces a file that's already there
    except FileExistsError: return True
    except OSError: return False
    try:
        with f: f.write(data)
        return True
    except OSError:                    # full disk: a half-written one would look tampered with next time
        try: os.remove(path)
        except OSError: pass
        return False


def main(stick):
    vault = os.path.join(stick, "Vault", platform.node().split(".")[0] or "computer")
    try: os.makedirs(vault, exist_ok=True); vault_ok = True
    except OSError: vault_ok = False
    if not vault_ok:
        print("  reference files: skipped (the stick can't be written to, so there'd be no original to compare with)"); return 0
    made = kept = failed = 0; cache = {}
    for h in homes():
        try: st = os.stat(h)
        except OSError: continue
        for folder, (name, maker) in FILES.items():
            d = os.path.join(h, folder)
            if not os.path.isdir(d): continue
            if name not in cache: cache[name] = maker(name)
            data = cache[name]; p = os.path.join(d, name); ref = os.path.join(vault, name)
            if not os.path.exists(ref) and not write(ref, data):
                print("  reference files: the stick is full or read-only, so none were added"); return 0
            if os.path.exists(p):
                r = same(p, data)
                if r: kept += 1
                elif r is False: print(f"WARNING a reference file was changed: {p}  (something edited it; worth a virus scan)")
                continue
            try: locked = [f for f in os.listdir(d) if f.startswith(name + ".")]       # whatever ending it was given
            except OSError: locked = []
            if locked:                               # nothing but ransomware does this. Left as it is, for unlock.py
                print(f"WARNING a reference file has been locked: {os.path.join(d, locked[0])}  This is what ransomware does. Disconnect from the internet, then use Unlock files in Unbrick"); continue
            if write(p, data):
                made += 1
                try: os.chown(p, st.st_uid, st.st_gid)
                except (OSError, AttributeError): pass
            else: failed += 1
    msg = f"  reference files: {kept} in place, {made} created (originals on the stick)"
    if failed: msg += f", {failed} folder(s) couldn't be written to"
    print(msg)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    except KeyboardInterrupt:
        print("  reference files: stopped"); sys.exit(130)
    except Exception as e:
        print(f"  reference files: skipped ({type(e).__name__})"); sys.exit(0)
