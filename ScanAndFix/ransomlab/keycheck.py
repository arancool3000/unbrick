#!/usr/bin/env python3
"""Try a candidate key against a locked file and return the plaintext only if it is clearly correct.

The ransomware lab catches key-like material in three places (memory, network traffic, disk/registry).
Each candidate is tried here against our known honeypot files first - because we hold the originals, a
correct key is proven instantly - and only a key that unlocks a honeypot is ever tried on the person's
own files (see lab.py). The same routine covers the handful of ways ordinary ransomware applies a key:
AES in CTR / CBC / GCM / ECB (with the IV or nonce taken from the front of the file, the usual place),
and a plain repeating-XOR key for the weak families.

Standard library, except AES needs the `cryptography` package; without it only XOR keys are tried and a
plain-English note says so. Nothing here reaches the network or changes any file.
"""
import os

try:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    _HAVE_AES = True
except Exception:                       # library missing: XOR still works, AES keys can't be tried here
    _HAVE_AES = False


def have_aes():
    return _HAVE_AES


# Known file headers and "looks like text" - the same test unlock.py uses to prove a guess is right.
_HEADS = (b"%PDF", b"PK\x03\x04", b"\xff\xd8\xff", b"\x89PNG", b"GIF8", b"ID3",
          b"\x00\x00\x00\x18ftyp", b"{\\rtf", b"UNBRICK-HONEYPOT")


def looks_real(b):
    if not b:
        return False
    if b[:16].startswith(_HEADS):
        return True
    sample = b[:4096]
    printable = sum(32 <= c < 127 or c in (9, 10, 13) for c in sample)
    return printable / len(sample) > 0.95


def _aes_attempts(data, key):
    """Yield candidate plaintexts for the common ways AES is used, IV/nonce read from the front."""
    A = algorithms.AES(key)
    for n in (16, 12, 8):                        # IV / nonce length kept at the start of the file
        if len(data) <= n:
            continue
        iv, body = data[:n], data[n:]
        try:
            if n == 16:
                yield Cipher(A, modes.CTR(iv)).decryptor().update(body)
        except Exception:
            pass
        try:
            if n == 16 and len(body) % 16 == 0:
                out = Cipher(A, modes.CBC(iv)).decryptor().update(body)
                yield out[:-out[-1]] if 0 < out[-1] <= 16 else out
        except Exception:
            pass
        try:
            if n == 12 and len(body) > 16:
                yield Cipher(A, modes.GCM(iv, body[-16:])).decryptor().update(body[:-16])
        except Exception:
            pass
    try:
        if len(data) % 16 == 0:
            yield Cipher(A, modes.ECB()).decryptor().update(data)
    except Exception:
        pass
    # A few families write the IV/nonce at the end, or use an all-zero IV.
    try:
        yield Cipher(A, modes.CTR(b"\x00" * 16)).decryptor().update(data)
    except Exception:
        pass


def _xor(data, key):
    if not key:
        return b""
    return bytes(b ^ key[i % len(key)] for i, b in enumerate(data))


def try_key(data, key, known_plain=None):
    """Return the decrypted bytes if `key` clearly unlocks `data`, else None.

    `data`        the locked bytes.
    `key`         bytes, any length (16/24/32 for AES; any length for XOR).
    `known_plain` optional: the exact original bytes (a honeypot). When given, a candidate counts only
                  if it reproduces that original exactly - no guessing at all.
    """
    if not data or not key:
        return None
    candidates = []
    if _HAVE_AES and len(key) in (16, 24, 32):
        candidates.extend(_aes_attempts(data, key))
    candidates.append(_xor(data, key))                      # also try the key as a repeating XOR key

    for plain in candidates:
        if plain is None:
            continue
        if known_plain is not None:
            # Honeypot: accept only an exact match (allowing the ransomware to have appended a footer).
            if plain[:len(known_plain)] == known_plain or plain == known_plain:
                return plain
        elif looks_real(plain):
            return plain
    return None


def unlocks_any(locked_pairs, key):
    """Does `key` unlock at least one honeypot? `locked_pairs` is a list of (locked_bytes, original_bytes).
    Returns the (locked, original, plaintext) of the first it unlocks, or None."""
    for locked, original in locked_pairs:
        plain = try_key(locked, key, known_plain=original)
        if plain is not None:
            return locked, original, plain
    return None
