#!/usr/bin/env python3
"""Rate how "interesting" a ransomware sample is - i.e. how likely it is that sharing it with the
community (and researchers) could help this person, or others, get their files back.

A sample scores higher when:
  * a key was actually recovered in the lab (leaked key, key in memory, or it decrypted by itself);
  * there are signs of weak or misused crypto (low entropy, a repeating XOR key, partial encryption);
  * a key is hard-coded in the program (a PEM block or a high-entropy constant found by static analysis);
  * the family is unknown (no match to a known ransom-note family) - a new family is worth studying;
  * a ransom note was found (needed by ID Ransomware / No More Ransom to name the family).

The score is only used to decide whether to OFFER sharing. Nothing is ever sent without the person
saying yes on screen (see submit.py). Standard library only; nothing here touches the network.
"""
import math
import os
import re

# Very small sample of well-known ransom-note / family markers. A hit means "known family" (still useful,
# but less novel). Kept deliberately short; the point is novelty detection, not identification.
KNOWN_MARKERS = [
    rb"\.onion\b", rb"wannacry", rb"wncry", rb"lockbit", rb"blackcat", rb"\balphv\b", rb"\bconti\b(?!nu)",
    rb"\bryuk\b", rb"\brevil\b", rb"sodinokibi", rb"\bdjvu\b", rb"\bphobos\b", rb"\bdharma\b", rb"\bmakop\b",
    rb"globeimposter", rb"hive_?ransom", rb"\bcl0p\b", rb"blackbasta", rb"royal_?ransom", rb"\bakira\b",
    rb"how_to_decrypt", rb"restore[-_]?files", rb"recover[-_]?your[-_]?files",
]
# (Short or ordinary words - "stop", "hive", "royal", "conti"nue - are matched only as whole words or
# not at all: as plain substrings they matched almost every program, so nothing ever looked "new".)
NOTE_NAME = re.compile(r"(read[_-]?me|decrypt|restore|recover|how[_-]?to|ransom|_help|instructions)",
                       re.I)


def _entropy(b):
    if not b:
        return 0.0
    counts = [0] * 256
    for c in b:
        counts[c] += 1
    n = len(b)
    return -sum((c / n) * math.log2(c / n) for c in counts if c)


def static_findings(sample_path):
    """Cheap static signals from the sample's own bytes. Never executes it."""
    out = {"embedded_pem": False, "high_entropy_const": False, "known_family": False,
           "overall_entropy": 0.0, "is_executable": False}
    try:
        with open(sample_path, "rb") as f:
            data = f.read(8 * 1024 * 1024)
    except OSError:
        return out
    out["overall_entropy"] = round(_entropy(data), 2)
    out["is_executable"] = data[:2] == b"MZ" or data[:4] == b"\x7fELF"
    if re.search(rb"-----BEGIN [A-Z ]*KEY-----", data):
        out["embedded_pem"] = True
    # A 32/48/64-byte run of high-entropy printable-hex or raw bytes that isn't the whole file:
    for m in re.finditer(rb"[0-9a-fA-F]{64,}", data):
        if len(set(m.group(0))) > 12:
            out["high_entropy_const"] = True
            break
    low = data.lower()
    out["known_family"] = any(re.search(p, low) for p in KNOWN_MARKERS)
    return out


def score(detonation=None, sample_path=None, note_found=False):
    """Return {"score": 0..100, "interesting": bool, "reasons": [...], "static": {...}}.

    `detonation` is detonate.py's report dict (or None if it couldn't run).
    """
    reasons = []
    s = 0
    det = detonation or {}

    if det.get("working_keys"):
        s += 45
        reasons.append("a key that unlocks the files was recovered in the lab")
    if det.get("restored_by_itself"):
        s += 25
        reasons.append("the sample decrypts files by itself after a 'paid' reply (recoverable offline)")
    if det.get("keys_in_traffic"):
        s += 15
        reasons.append("the sample leaks key-like material over the network")
    if det.get("keys_in_memory"):
        s += 10
        reasons.append("key-like material was found in the sample's memory")

    stat = static_findings(sample_path) if sample_path else {}
    if stat.get("embedded_pem"):
        s += 20
        reasons.append("a key (PEM block) is built into the program")
    if stat.get("high_entropy_const"):
        s += 5
        reasons.append("a long high-entropy constant is built in (possible hard-coded key)")
    if stat.get("overall_entropy", 0) and stat["overall_entropy"] < 6.5 and stat.get("is_executable") is False:
        s += 10
        reasons.append("low overall entropy: the scrambling may be weak (breakable)")

    if note_found:
        s += 10
        reasons.append("a ransom note was found (lets ID Ransomware / No More Ransom name the family)")

    if stat and not stat.get("known_family"):
        s += 20
        reasons.append("does not match a known ransomware family (a new family is worth studying)")
    elif stat.get("known_family"):
        reasons.append("matches a known family (a free decryptor may already exist)")

    s = max(0, min(100, s))
    return {"score": s, "interesting": s >= 40, "reasons": reasons, "static": stat}


if __name__ == "__main__":
    import json
    import sys
    try:
        sample = sys.argv[1] if len(sys.argv) > 1 else None
        print(json.dumps(score(sample_path=sample), indent=1))
    except Exception as e:                                # plain English, never a traceback
        print("WARNING the rating could not be worked out (%s)" % type(e).__name__)
        sys.exit(1)
