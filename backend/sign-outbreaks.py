#!/usr/bin/env python3
"""Sign the outbreak recipes for GET /outbreaks.

    python3 sign-outbreaks.py --keygen     make ~/RepairStick/secrets/outbreak-signing-key.txt (once) and print its public key
    python3 sign-outbreaks.py              sign ../ScanAndFix/outbreaks/*.json -> outbreaks.signed.json (served by outbreaks.js)
    python3 sign-outbreaks.py --key FILE --out FILE --recipes DIR   (tests)

The key file holds the 32-byte Ed25519 private seed as 64 hex characters. It never leaves ~/RepairStick/secrets/
and is never committed. Put the printed public key in ScanAndFix/outbreak.py OUTBREAK_PUBLIC_KEYS.
Then deploy the Worker (DEPLOY.md) so /outbreaks serves the new file.
Needs the 'cryptography' package (pip install cryptography).
"""
import os, sys, json, glob, time, base64
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "ScanAndFix"))
import outbreak  # noqa: E402  (same validation the sticks use)

def arg(name, default):
    a = sys.argv
    return a[a.index(name) + 1] if name in a and a.index(name) + 1 < len(a) else default

KEY = arg("--key", os.path.expanduser("~/RepairStick/secrets/outbreak-signing-key.txt"))
OUT = arg("--out", os.path.join(HERE, "outbreaks.signed.json"))
RECIPES = arg("--recipes", os.path.join(HERE, "..", "ScanAndFix", "outbreaks"))

def pub_hex(k):
    return k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()

if "--keygen" in sys.argv:
    if os.path.exists(KEY): sys.exit(f"{KEY} already exists; not overwriting it.")
    os.makedirs(os.path.dirname(KEY), exist_ok=True)
    k = Ed25519PrivateKey.generate()
    seed = k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    fd = os.open(KEY, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f: f.write(seed.hex() + "\n")
    print("PUBLIC_KEY=" + pub_hex(k)); sys.exit(0)

k = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(open(KEY).read().strip()))
recipes = []
for f in sorted(glob.glob(os.path.join(RECIPES, "*.json"))):
    r = json.load(open(f, encoding="utf-8")); bad = outbreak.validate(r)
    if bad: sys.exit(f"{os.path.basename(f)} refused: {bad}")
    recipes.append(r)
payload = json.dumps({"format": outbreak.FORMAT, "serial": int(time.time()), "recipes": recipes},
                     sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
doc = {"format": outbreak.FORMAT, "payload": base64.b64encode(payload).decode(), "signature": base64.b64encode(k.sign(payload)).decode()}
assert outbreak.verify_bundle(doc, [pub_hex(k)]) is not None
json.dump(doc, open(OUT, "w"))
print(f"signed {len(recipes)} recipes -> {OUT} (public key {pub_hex(k)})")
