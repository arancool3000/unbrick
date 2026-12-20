#!/usr/bin/env python3
"""Automatic ransomware unlock, run by Repair. No typing needed.
Finds locked files (.locked/.encrypted/... next to a ransom note), looks for any original of one of them in the
stick's Vault, recovers the key from that pair (known-plaintext), and unlocks every file it can prove it unlocked
correctly. A locked file is only replaced once its unlocked copy checks out; the locked copy goes to Quarantine.
Strong ransomware (a new key per file) can't be broken this way, and it says so plainly.

  python3 unlock.py <stick> <folder> [<folder> ...]
"""
import os, sys, re, shutil, hashlib

LOCK_EXT = re.compile(r"\.(locked|encrypted|enc|crypt|crypted|lock|[a-z0-9]{5,8}_?locked)$", re.I)
NOTE = re.compile(r"(read_?me|decrypt|restore|recover|how_?to|ransom|_help|instructions).*\.(txt|html?)$", re.I)

def xor_period(ks, maxp=4096):
    n = len(ks)
    for p in range(1, min(maxp, n // 2) + 1):
        if ks[:n - p] == ks[p:n]: return ks[:p]
    return None

def plausible(b):
    """Does this look like a real file? Known file headers, or mostly readable text."""
    heads = (b"%PDF", b"PK\x03\x04", b"\xff\xd8\xff", b"\x89PNG", b"GIF8", b"ID3", b"\x00\x00\x00\x18ftyp", b"{\\rtf")
    if b[:8].startswith(heads): return True
    sample = b[:4096]
    return bool(sample) and sum(32 <= c < 127 or c in (9, 10, 13) for c in sample) / len(sample) > 0.95


def try_caught_keys(stick, locked):
    """Keys caught by memcatch.py (Quarantine/*-memory/keys.json): try the usual ways ransomware applies AES.
    A file is only replaced if its unlocked copy checks out (plausible())."""
    import glob, json
    keys = []
    for f in glob.glob(os.path.join(stick, "Quarantine", "*-memory", "keys.json")):
        for ks in json.load(open(f)).values(): keys += [bytes.fromhex(k) for k in ks]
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
        if len(data) % 16 == 0: yield Cipher(A, modes.ECB()).decryptor().update(data)
    q = os.path.join(stick, "Quarantine", "locked-originals"); os.makedirs(q, exist_ok=True); done = 0
    for p in locked:
        if not os.path.exists(p): continue
        data = open(p, "rb").read()
        for k in keys:
            plain = next((x for x in attempts(data, k) if plausible(x)), None)
            if plain is not None:
                out = LOCK_EXT.sub("", p); open(out, "wb").write(plain); shutil.copystat(p, out)
                try: os.chown(out, os.stat(p).st_uid, os.stat(p).st_gid)
                except OSError: pass
                shutil.move(p, os.path.join(q, os.path.basename(p))); print(f"  unlocked '{os.path.basename(out)}' with a caught key"); done += 1; break
    return done

def main(stick, folders):
    vault_dirs = [os.path.join(stick, "Vault", d) for d in os.listdir(os.path.join(stick, "Vault"))] if os.path.isdir(os.path.join(stick, "Vault")) else []
    originals = {}
    for vd in vault_dirs:
        for root, _, fs in os.walk(vd):
            for f in fs: originals.setdefault(f, os.path.join(root, f))
    locked = []
    for d in folders:
        for root, _, fs in os.walk(d):
            for f in fs:
                if LOCK_EXT.search(f): locked.append(os.path.join(root, f))
    if not locked: print("  no locked files"); return 0
    print(f"  {len(locked)} locked files found")
    key = None
    for p in locked:
        name = LOCK_EXT.sub("", os.path.basename(p))
        if name in originals:
            enc = open(p, "rb").read(); org = open(originals[name], "rb").read()
            ks = bytes(a ^ b for a, b in zip(enc, org))
            key = xor_period(ks)
            if key: print(f"  key recovered from the Vault copy of '{name}' ({len(key)} bytes: weak ransomware)"); break
    if not key:
        n = try_caught_keys(stick, locked)
        if n: print(f"  {n} of {len(locked)} files unlocked with keys caught from the ransomware's memory"); return 0 if n == len(locked) else 1
        print("  WARNING: could not unlock: no Vault original matches, or the encryption is strong.")
        print("  Next: free decryptors at https://www.nomoreransom.org (upload the ransom note and one locked file).")
        return 1
    q = os.path.join(stick, "Quarantine", "locked-originals"); os.makedirs(q, exist_ok=True)
    done = 0
    for p in locked:
        d = open(p, "rb").read(); plain = bytes(b ^ key[i % len(key)] for i, b in enumerate(d))
        if not plausible(plain):
            print(f"  could not prove '{os.path.basename(p)}' unlocked correctly: left as it is"); continue
        out = LOCK_EXT.sub("", p)
        open(out, "wb").write(plain); shutil.copystat(p, out)
        try: os.chown(out, os.stat(p).st_uid, os.stat(p).st_gid)
        except OSError: pass
        shutil.move(p, os.path.join(q, os.path.basename(p)))
        print(f"  unlocked '{os.path.basename(out)}'"); done += 1
    for d in folders:
        for root, _, fs in os.walk(d):
            for f in fs:
                if NOTE.search(f) and done:
                    shutil.move(os.path.join(root, f), os.path.join(q, f)); print(f"  ransom note '{f}' removed (kept in quarantine)")
    print(f"  {done} of {len(locked)} files unlocked")
    return 0 if done == len(locked) else 1

if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2:]))
