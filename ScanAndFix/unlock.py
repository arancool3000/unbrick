#!/usr/bin/env python3
"""Automatic ransomware unlock, run by Repair. No typing needed.
Finds locked files (.locked, .encrypted, report.docx.enc ...), looks for any original of one of them in the
stick's Vault, recovers the key from that pair (known-plaintext), and unlocks every file it can prove it unlocked
correctly. A locked file is only replaced once its unlocked copy checks out; the locked copy goes to Quarantine.
Strong ransomware (a new key per file) can't be broken this way, and it says so plainly.

  python3 unlock.py <stick> <folder> [<folder> ...]
"""
import os, sys, re, shutil, time
from collections import Counter

LOCK_EXT = re.compile(r"\.(locked|encrypted|enc|crypt|crypted|lock|[a-z0-9]{5,8}_?locked)$", re.I)
NOTE = re.compile(r"(read_?me|decrypt|restore|recover|how_?to|ransom|_help|instructions).*\.(txt|html?)$", re.I)

MAX_FILE = 1 << 30      # bigger files are left alone: reading one whole could use up the computer's memory
SURE = re.compile(r"(\.(locked|encrypted|crypted)|locked)$", re.I)
DOC = re.compile(r"\.(docx?|xlsx?|pptx?|od[tsp]|pdf|rtf|txt|csv|jpe?g|png|gif|heic|tiff?|bmp|webp|cr[23]|nef|arw|dng|mp[34]|mov|m4v|avi|mkv|wmv|m4a|flac|wav|zip|rar|7z|psd|ai|indd|dwg|epub|mdb|accdb|eml|pst|key|pages|numbers)$", re.I)
NOTE_TEXT = re.compile(rb"bitcoin|\bbtc\b|monero|\.onion|tor browser|ransom|decrypt|(files|data)[^.\n]{0,40}(encrypted|locked)", re.I)

def looks_locked(p, known=()):
    """Locked by ransomware, not an ordinary "yarn.lock" or "backup.enc": those endings count only on a document's name,
    or on the name of a file whose original is in the Vault (known)."""
    n = os.path.basename(p); was = LOCK_EXT.sub("", n)
    if not LOCK_EXT.search(n) or not (SURE.search(n) or DOC.search(was) or was in known): return False
    try: return os.path.isfile(p) and not os.path.islink(p) and os.path.getsize(p) > 0
    except OSError: return False

def is_note(p):
    """A ransom note, going by its name and its words (a person's own "How to.txt" or "Recovery codes.txt" stays)."""
    n = os.path.basename(p)
    if not NOTE.search(n) or not os.path.isfile(p) or os.path.islink(p): return False
    if re.search(r"decrypt|ransom", n, re.I): return True
    try:
        with open(p, "rb") as f: return bool(NOTE_TEXT.search(f.read(65536).replace(b"\0", b"")))
    except OSError: return False

def xor_period(ks, maxp=4096):
    if not ks.strip(b"\0"): return None                      # the "locked" file is the same as the original: not locked
    n = len(ks); h = min(n, 65536)                           # try each length on the start only: a big file would take hours
    for p in range(1, min(maxp, n // 2) + 1):
        if ks.startswith(ks[p:min(p + 32, n)]) and ks[:h - p] == ks[p:h] and ks[:n - p] == ks[p:n]: return ks[:p]
    return None

def xor(data, key):
    """data with the repeating key taken off (in blocks: byte by byte takes minutes for a video)."""
    step = len(key) * max(1, (1 << 20) // len(key)); pad = key * (step // len(key)); out = bytearray()
    for i in range(0, len(data), step):
        b = data[i:i + step]
        out += (int.from_bytes(b, "little") ^ int.from_bytes(pad[:len(b)], "little")).to_bytes(len(b), "little")
    return bytes(out)

HEADS = (b"%PDF", b"PK\x03\x04", b"\xff\xd8\xff", b"\x89PNG", b"GIF8", b"ID3", b"{\\rtf", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", b"RIFF",
         b"II*\0", b"MM\0*", b"Rar!", b"7z\xbc\xaf", b"OggS", b"fLaC", b"\x1aE\xdf\xa3", b"8BPS", b"SQLite format 3", b"!BDN")

def plausible(b):
    """Does this look like a real file? Known file headers (old Office, photos, music, video, archives), or readable text."""
    if b.startswith(HEADS) or b[4:8] in (b"ftyp", b"moov", b"mdat"): return True
    if b[:2] == b"BM" and int.from_bytes(b[2:6], "little") == len(b): return True      # BMP: two letters prove little, its size does
    sample = b[:4096]
    if sample and sum(32 <= c < 127 or c in (9, 10, 13) for c in sample) / len(sample) > 0.95: return True
    if len(sample) < 64: return False                       # too short to tell another alphabet from chance
    try: t = sample.decode("utf-8")
    except UnicodeDecodeError as e:
        if len(b) <= 4096 or e.start < len(sample) - 3: return False      # (a letter cut in half at the end of the sample is fine)
        t = sample[:e.start].decode("utf-8")
    return not any(ord(c) < 32 and c not in "\t\n\r" for c in t)


SHOWN = Counter()

def note(kind, line, most=8):
    """Print the first few lines of a kind; thousands of files must not bury the result (the last line has the total)."""
    SHOWN[kind] += 1
    if SHOWN[kind] <= most: print(line, flush=True)
    elif SHOWN[kind] == most + 1: print("  ... and more like that", flush=True)


def unique(path):
    """A name that doesn't exist yet: never overwrite anything."""
    if not os.path.lexists(path): return path
    base, ext = os.path.splitext(path); n = 2
    while os.path.lexists(f"{base} ({n}){ext}"): n += 1
    return f"{base} ({n}){ext}"


def read(p, most=-1):
    try:
        if os.path.getsize(p) > MAX_FILE: return None
        with open(p, "rb") as f: return f.read(most)
    except (OSError, MemoryError): return None


def put_back(p, plain, q, how):
    """Write the unlocked copy next to the locked file (never over an existing file), keep owner and dates,
    then move the locked copy into quarantine. Returns True when done."""
    out = LOCK_EXT.sub("", p)
    if os.path.lexists(out):
        if read(out) == plain: out = None                   # the original is already there and identical
        else: out = unique(out)                             # something else has that name: keep both
    try:
        if out:
            try:
                with open(out, "xb") as f: f.write(plain)
            except FileExistsError: raise
            except OSError:                                     # disk full: don't leave half a file with the real name
                try: os.remove(out)
                except OSError: pass
                raise
            try: shutil.copystat(p, out)
            except OSError: pass
            try: os.chown(out, os.stat(p).st_uid, os.stat(p).st_gid)
            except (OSError, AttributeError): pass              # Windows has no such thing: without this, nothing could ever be unlocked there
        shutil.move(p, unique(os.path.join(q, os.path.basename(p))))
    except OSError:
        note("write", f"  WARNING: could not write the unlocked copy of '{os.path.basename(p)}' (disk full or read-only?): left as it is")
        return False
    note("unlocked", f"  unlocked '{os.path.basename(out or LOCK_EXT.sub('', p))}'{how}")
    return True


def quarantine_dir(stick):
    for q in (os.path.join(stick, "Quarantine", "locked-originals"), "/var/tmp/unbrick-locked-originals"):
        try: os.makedirs(q, exist_ok=True); return q
        except OSError: continue
    return None


def try_caught_keys(stick, locked):
    """Keys caught by memcatch.py (Quarantine/*-memory/keys.json): try the usual ways ransomware applies AES.
    A file is only replaced if its unlocked copy checks out (plausible())."""
    import glob, json
    keys = []
    for f in glob.glob(os.path.join(stick, "Quarantine", "*-memory", "keys.json")) + glob.glob("/var/tmp/unbrick-memory/keys.json"):
        try:
            with open(f) as fh:
                for ks in json.load(fh).values():
                    for k in ks:
                        try:
                            b = bytes.fromhex(k)
                            if len(b) in (16, 24, 32): keys.append(b)
                        except (ValueError, TypeError): pass
        except (OSError, ValueError, AttributeError): continue
    if not keys: return 0
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    except ImportError:
        print("  (keys were caught, but this computer has no AES library: run Unbrick on another computer to unlock)"); return 0
    def attempts(data, k):
        A = algorithms.AES(k)
        for n in (16, 12, 8):                       # nonce/IV stored at the front (common)
            if len(data) > n:
                for m in ("ctr", "cbc", "gcm"):
                    try:
                        iv, body = data[:n], data[n:]
                        if m == "ctr" and n == 16: yield Cipher(A, modes.CTR(iv)).decryptor().update(body)
                        if m == "cbc" and n == 16 and len(body) % 16 == 0:
                            out = Cipher(A, modes.CBC(iv)).decryptor().update(body); yield out[:-out[-1]] if 0 < out[-1] <= 16 else out
                        if m == "gcm" and n == 12 and len(body) > 16: yield Cipher(A, modes.GCM(iv, body[-16:])).decryptor().update(body[:-16])
                    except Exception: pass
        try:
            if len(data) % 16 == 0: yield Cipher(A, modes.ECB()).decryptor().update(data)
        except Exception: pass
    q = quarantine_dir(stick); done = 0
    if not q: print("  WARNING: nowhere to keep the locked copies (stick full or read-only): nothing changed"); return 0
    for p in locked:
        data = read(p)
        if not data: continue
        for k in keys:
            plain = next((x for x in attempts(data, k) if plausible(x)), None)
            if plain is not None:
                if put_back(p, plain, q, " with a caught key"): done += 1
                break
    return done


def finish(done, total, how=""):
    """The last line: the result and the one thing to do next."""
    if not done:
        print("  WARNING: could not unlock any of them safely, so nothing was changed. Keep them. Next: try the free unlockers at https://www.nomoreransom.org"); return 1
    print(f"  {done} of {total} files unlocked{how}. " + (
          "Next: run Scan & Fix, so what locked them is gone too. The locked copies are in Quarantine (locked-originals)." if done == total else
          "Keep the others, they were not changed. Next: try the free unlockers at https://www.nomoreransom.org"))
    return 0 if done == total else 1


def main(stick, folders):
    folders = [d for d in folders if os.path.isdir(d)]
    if not folders: print("  no folders to check"); return 0
    vroot = os.path.join(stick, "Vault"); originals = {}
    try: vault_dirs = [os.path.join(vroot, d) for d in os.listdir(vroot)] if os.path.isdir(vroot) else []
    except OSError: vault_dirs = []
    slow = [time.monotonic() + 1]                            # say so if looking takes more than a moment
    def tick():
        if slow and time.monotonic() > slow[0]: slow.clear(); print("  looking through your files for locked ones (this can take a few minutes)...", flush=True)
    for vd in vault_dirs:
        for root, _, fs in os.walk(vd):
            tick()
            for f in fs: originals.setdefault(f, os.path.join(root, f))
    locked = []
    for d in folders:
        for root, _, fs in os.walk(d):
            tick()
            if "/Quarantine" in root.replace(os.sep, "/"): continue
            for f in fs:
                if LOCK_EXT.search(f) and looks_locked(os.path.join(root, f), originals): locked.append(os.path.join(root, f))
    if not locked: print("  no locked files"); return 0
    print(f"  locked files found: {len(locked)}", flush=True)
    key = None
    for p in locked:
        name = LOCK_EXT.sub("", os.path.basename(p))
        if name in originals:
            enc, org = read(p, 65536), read(originals[name], 65536)     # the start is enough to rule out strong encryption
            if not enc or not org or not xor_period(xor(enc[:len(org)], org[:len(enc)])): continue
            enc, org = read(p), read(originals[name])
            if not enc or not org: continue
            n = min(len(enc), len(org)); ks = xor(enc[:n], org[:n])
            key = xor_period(ks)
            if key: print(f"  key recovered from the Vault copy of '{name}' ({len(key)} bytes: weak ransomware)"); break
    if not key:
        n = try_caught_keys(stick, locked)
        if n: return finish(n, len(locked), " with keys caught from the ransomware's memory")
        print("  WARNING: could not unlock them: no original in the Vault matches, or the lock is too strong. Nothing was changed.")
        print("  If you locked these files yourself (with a password), nothing is wrong: leave them as they are.")
        print("  Next: keep the files, and try the free unlockers at https://www.nomoreransom.org (upload the ransom note and one locked file).")
        return 1
    q = quarantine_dir(stick)
    if not q: print("  WARNING: nowhere to keep the locked copies (stick full or read-only): nothing changed"); return 1
    done = 0
    for p in locked:
        d = read(p)
        if d is None: note("read", f"  could not read '{os.path.basename(p)}' (damaged, or too big to unlock here): left as it is"); continue
        plain = xor(d, key)
        if not plausible(plain):
            note("proof", f"  could not prove '{os.path.basename(p)}' unlocked correctly: left as it is"); continue
        if put_back(p, plain, q, ""): done += 1
    if done:   # ransom notes, only in folders that held locked files (a person's own read-me files elsewhere stay)
        for root in sorted({os.path.dirname(p) for p in locked}):
            try: fs = os.listdir(root)
            except OSError: continue
            for f in fs:
                    if is_note(os.path.join(root, f)):
                        try:
                            shutil.move(os.path.join(root, f), unique(os.path.join(q, f))); note("note", f"  ransom note '{f}' removed (kept in quarantine)")
                        except OSError: pass
    return finish(done, len(locked))


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("  usage: python3 unlock.py <stick folder> <folder to unlock> [...]"); sys.exit(2)
    try:
        sys.exit(main(sys.argv[1], sys.argv[2:]))
    except KeyboardInterrupt:
        print("  stopped: files not yet unlocked were left as they are"); sys.exit(130)
    except Exception as e:
        print(f"  WARNING: unlocking stopped unexpectedly ({type(e).__name__}); locked files were left as they are"); sys.exit(1)
