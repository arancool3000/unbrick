#!/usr/bin/env python3
"""Analyse ransomware and try to decrypt files without paying.  Runs on Windows, Mac and Linux (Python 3).

  python3 analyze-ransomware.py --encrypted FILE [--original FILE] [--binary SUSPECT.exe] [--decrypt-dir DIR]

It tries every known weakness, in order. Fallbacks, from strongest to weakest:
  1. Known-plaintext attack: with an original file (from the stick's Vault) and its encrypted copy,
     recover the keystream. If the ransomware used XOR, a repeating key, or reused one keystream for every
     file, that keystream decrypts the OTHER files too.
  2. Partial encryption: many families only encrypt the first part of each file. The rest is intact and
     can often be rebuilt (headers repaired) without any key.
  3. Analyse the binary: embedded keys, crypto libraries and constants, ransom extension, contact
     emails and onion addresses, all used to name the family and pick its free official decryptor.
  4. Entropy check: tells real strong encryption apart from scrambling that can be undone.
  5. Hand off: the exact files to upload to No More Ransom / ID Ransomware, and the recovery paths
     (Previous Versions, deleted originals, cloud history, the stick's Protected backups).
Strong, correctly used encryption (e.g. AES with the attacker's key) cannot be broken by anyone. This
script says plainly when that's the case, so you go straight to the recovery paths.
"""
import argparse, collections, hashlib, math, os, re, sys

def ent(b):
    if not b: return 0.0
    c = collections.Counter(b); n = len(b)
    return -sum(v / n * math.log2(v / n) for v in c.values())

def say(t=""): print(t)

def save(name, data):
    try:
        with open(name, "wb") as f: f.write(data)
        return True
    except OSError: say(f"  (could not save {name}: this folder can't be written to)"); return False

def known_plaintext(enc, org):
    n = min(len(enc), len(org)); ks = bytes(a ^ b for a, b in zip(enc[:n], org[:n]))
    same = sum(1 for a, b in zip(enc[:n], org[:n]) if a == b) / max(n, 1)
    result = {"keystream": ks, "identical_fraction": same, "period": None, "key": None}
    if n < 16 or enc[:n] == org[:n]: return result       # not changed at all: there is nothing to break
    # smallest repeating period in the keystream = a repeating XOR key
    m = min(n, 1 << 16)                  # try a short stretch first: comparing a whole video 4,096 times takes hours
    for p in range(1, min(4096, n // 2) + 1):
        if ks[:m - p] == ks[p:m] and ks[:n - p] == ks[p:n]:
            result["period"] = p; result["key"] = ks[:p]; break
    # first region where the file stops being changed (partial encryption)
    first_same = next((i for i in range(0, n - 64, 64) if enc[i:i + 64] == org[i:i + 64]), None)
    if first_same and enc[first_same:n] != org[first_same:n]: first_same = None      # changed again further on
    result["encrypted_prefix"] = first_same
    return result

def xor_repeat(data, key): return bytes(b ^ key[i % len(key)] for i, b in enumerate(data))

INDICATORS = {
    "Windows CryptoAPI": rb"CryptEncrypt|CryptGenKey|CryptImportKey|CryptAcquireContext",
    "Windows CNG": rb"BCryptEncrypt|BCryptGenerateSymmetricKey|BCryptImportKeyPair",
    "AES": rb"AES|Rijndael", "ChaCha/Salsa": rb"expand 32-byte k|expand 16-byte k",
    "RSA public key": rb"BEGIN (RSA )?PUBLIC KEY|RSA1|RSA2", "Curve25519": rb"curve25519|x25519",
    "deletes shadow copies": rb"vssadmin|shadowcopy|wbadmin|bcdedit.*recoveryenabled",
    "kills databases/backups": rb"sqlservr|vss|veeam|backup", "Tor contact": rb"[a-z2-7]{56}\.onion|[a-z2-7]{16}\.onion",
    "Bitcoin address": rb"\b(bc1[a-z0-9]{25,60}|[13][a-km-zA-HJ-NP-Z1-9]{25,34})\b",
    "email contact": rb"[\w.+-]+@(protonmail|tutanota|onionmail|cock\.li|gmail|airmail|mail\.ru)\.[a-z]+",
}
AES_SBOX = bytes.fromhex("637c777bf26b6fc53001672bfed7ab76")

def analyse_binary(path):
    data = open(path, "rb").read()
    say(f"\n== The ransomware program: {path}")
    say(f"  size {len(data):,} bytes   SHA-256 {hashlib.sha256(data).hexdigest()}")
    say(f"  VirusTotal: https://www.virustotal.com/gui/file/{hashlib.sha256(data).hexdigest()}")
    kind = "Windows program" if data[:2] == b"MZ" else "ELF (Linux)" if data[:4] == b"\x7fELF" else "script or other"
    packed = "(packed or encrypted: real code hidden)" if ent(data) > 7.2 else ""
    say(f"  type: {kind}   overall entropy {ent(data):.2f}/8 {packed}")
    for name, pat in INDICATORS.items():
        hits = sorted(set(m.group(0)[:80] for m in re.finditer(pat, data, re.I)))[:3]
        if hits: say(f"  {name}: {', '.join(h.decode('latin1') for h in hits)}")
    if AES_SBOX in data: say("  AES S-box built in (its own AES code)")
    for m in re.finditer(rb"-----BEGIN [A-Z ]*KEY-----[\s\S]{20,2000}?-----END [A-Z ]*KEY-----", data):
        say("  EMBEDDED KEY FOUND (saved as embedded-key.pem). A PRIVATE key here would decrypt everything.")
        save("embedded-key.pem", m.group(0))
    exts = sorted(set(m.group(1).decode() for m in re.finditer(rb"\.([a-z0-9]{4,12})\x00", data)))[:10]
    if exts: say(f"  possible ransom file extensions: {', '.join(exts)}")
    for tool in ("capa", "yara"):
        if any(os.access(os.path.join(p, tool), os.X_OK) for p in os.environ.get("PATH", "").split(os.pathsep)):
            say(f"  ({tool} is installed: run `{tool} {path}` for a deeper capability report)")

def main():
    a = argparse.ArgumentParser(); a.add_argument("--encrypted", required=True); a.add_argument("--original")
    a.add_argument("--binary"); a.add_argument("--decrypt-dir"); o = a.parse_args()
    enc = open(o.encrypted, "rb").read()
    say(f"== Encrypted file: {o.encrypted} ({len(enc):,} bytes)")
    e_head, e_all = ent(enc[:65536]), ent(enc)
    say(f"  entropy: start {e_head:.2f}/8, whole file {e_all:.2f}/8")
    if e_all < 7.5 and e_head > 7.5: say("  -> only the START is scrambled. The rest of the file is probably intact.")
    elif e_all < 6.5: say("  -> low entropy: this is NOT strong encryption. Likely XOR or simple scrambling (breakable).")
    else: say("  -> high entropy everywhere: strong encryption, unless the steps below find a weakness.")

    weak = same = False; ok = 0; out = ""
    if o.original:
        org = open(o.original, "rb").read()
        say(f"\n== Known-plaintext attack using the original from the Vault: {o.original}")
        say(f"  size change: {len(enc) - len(org):+d} bytes ({'ransomware appended a key/footer block' if len(enc) > len(org) else 'same size'})")
        r = known_plaintext(enc, org)
        if r["period"]:
            weak = True
            say(f"  BROKEN: repeating XOR key of {r['period']} bytes: {r['key'][:32].hex()}{'...' if r['period'] > 32 else ''}")
            save("recovered-key.bin", r["key"])
        if r.get("encrypted_prefix"):
            weak = True
            say(f"  PARTIAL: only the first {r['encrypted_prefix']:,} bytes were changed; the rest is untouched.")
        say(f"  bytes left unchanged: {r['identical_fraction']*100:.1f}%")
        if r["identical_fraction"] == 1:
            say("  The two files match, so this file is not locked. Pick a locked file and its original."); o.decrypt_dir = None; same = True
        elif not weak:
            save("keystream.bin", r["keystream"])
            say("  No repeating key. Testing whether the SAME keystream was reused for every file..." if o.decrypt_dir else
                "  No repeating key. Give the folder of locked files too, to test whether what was learned here opens them.")
        if o.decrypt_dir:
            out = o.decrypt_dir.rstrip("/\\") + "-decrypted"; os.makedirs(out, exist_ok=True)
            bad = 0
            for root, _, fs in os.walk(o.decrypt_dir):
                for f in fs:
                    p = os.path.join(root, f)
                    if not os.path.isfile(p): continue
                    try:
                        with open(p, "rb") as fh: d = fh.read()
                    except OSError: bad += 1; continue
                    if r["period"]: plain = xor_repeat(d, r["key"])
                    else:
                        ks = r["keystream"]; plain = bytes(b ^ ks[i] for i, b in enumerate(d[:len(ks)])) + d[len(ks):]
                    if ent(plain[:4096]) < ent(d[:4096]) - 1.0 or plain[:4] in (b"%PDF", b"PK\x03\x04", b"\xff\xd8\xff\xe0", b"\x89PNG"):
                        to = os.path.join(out, os.path.relpath(root, o.decrypt_dir), f)       # same folders inside, so two files of one name both survive
                        try:
                            os.makedirs(os.path.dirname(to), exist_ok=True)
                            with open(to, "wb") as fh: fh.write(plain)
                            ok += 1
                        except OSError: bad += 1
            if bad: say(f"  {bad} file(s) could not be read or saved (no permission, or the disk is full)")
            say(f"  decrypted {ok} files into {out}" if ok else "  the keystream does not decrypt other files (a new key per file: strong encryption)")
            weak = weak or ok > 0
    else:
        say("\n(No original given. Use the stick's Vault copy of the same file for the strongest test.)")

    if o.binary: analyse_binary(o.binary)

    say("\n== What to do next")
    say("  1. No More Ransom (free official decryptors): https://www.nomoreransom.org/crypto-sheriff.php")
    say("     Upload the ransom note plus this encrypted file. Many decryptors also need this original/encrypted pair.")
    say("  2. ID Ransomware (names the family): https://id-ransomware.malwarehunterteam.com")
    say("  3. Recovery without the key: Windows Previous Versions, deleted originals (menu: Recover deleted files),")
    say("     cloud version history, and the stick's Protected folders (menu: Protect / heal).")
    say("  Keep all encrypted files: a decryptor may be released later.")
    say("\nResult: " + ("this file is not locked." if same else
        f"{ok} file(s) unlocked into {out}. Open a few to check them before you trust the rest." if ok else
        "this lock is weak. Run this again with the folder of locked files to unlock them." if weak and not o.decrypt_dir else
        "only part of each file was changed. Try step 1 above, then a file repair tool for this kind of file." if weak else
        "no way in was found without the key. Try step 1 above first: it's free." if o.original else
        "not enough to go on yet. Add the original of this file (from the stick's Vault folder) and run this again."))

if __name__ == "__main__":
    try: main()
    except (OSError, MemoryError) as e:
        say(f"  WARNING stopped: {'this file is too big for this computer' if isinstance(e, MemoryError) else 'could not open ' + str(e.filename or 'a file')}. Nothing was changed."); sys.exit(1)
