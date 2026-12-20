#!/usr/bin/env python3
"""Ed25519 signature check (RFC 8032), pure Python, standard library only.

Used by community.py to make sure a downloaded blocklist really was signed by
the Unbrick community server and was not changed on the way.

    from ed25519verify import verify
    ok = verify(public_key_32_bytes, message_bytes, signature_64_bytes)

verify() never raises for bad input: anything malformed is simply False.
Strict rules (RFC 8032 section 5.1.7):
  - the public key and R must be valid, canonically encoded curve points;
  - S must be below the group order L (no "malleable" signatures);
  - public keys of small order are refused.
Verification is the cofactorless equation [S]B == R + [k]A.
This file only checks signatures. It cannot sign anything.
"""
import hashlib

P = 2 ** 255 - 19
L = 2 ** 252 + 27742317777372353535851937790883648493


def _inv(x):
    return pow(x, P - 2, P)


D = -121665 * _inv(121666) % P
SQRT_M1 = pow(2, (P - 1) // 4, P)

# Points are kept in extended coordinates (X, Y, Z, T) with x=X/Z, y=Y/Z, xy=T/Z.
IDENTITY = (0, 1, 1, 0)


def _add(p1, p2):
    a = (p1[1] - p1[0]) * (p2[1] - p2[0]) % P
    b = (p1[1] + p1[0]) * (p2[1] + p2[0]) % P
    c = 2 * p1[3] * p2[3] * D % P
    d = 2 * p1[2] * p2[2] % P
    e, f, g, h = b - a, d - c, d + c, b + a
    return (e * f % P, g * h % P, f * g % P, e * h % P)


def _mul(s, pt):
    q = IDENTITY
    while s > 0:
        if s & 1:
            q = _add(q, pt)
        pt = _add(pt, pt)
        s >>= 1
    return q


def _equal(p1, p2):
    if (p1[0] * p2[2] - p2[0] * p1[2]) % P:
        return False
    return (p1[1] * p2[2] - p2[1] * p1[2]) % P == 0


def _recover_x(y, sign):
    if y >= P:
        return None
    x2 = (y * y - 1) * _inv(D * y * y + 1) % P
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (P + 3) // 8, P)
    if (x * x - x2) % P:
        x = x * SQRT_M1 % P
    if (x * x - x2) % P:
        return None
    if (x & 1) != sign:
        x = P - x
    return x


def _decompress(s):
    if len(s) != 32:
        return None
    y = int.from_bytes(s, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    x = _recover_x(y, sign)
    if x is None:
        return None
    return (x, y, 1, x * y % P)


def _compress(pt):
    zi = _inv(pt[2])
    x, y = pt[0] * zi % P, pt[1] * zi % P
    return int.to_bytes(y | ((x & 1) << 255), 32, "little")


_GY = 4 * _inv(5) % P
_GX = _recover_x(_GY, 0)
BASE = (_GX, _GY, 1, _GX * _GY % P)


def verify(public, msg, signature):
    """True only if `signature` is a valid Ed25519 signature of `msg` by `public`."""
    try:
        public, msg, signature = bytes(public), bytes(msg), bytes(signature)
    except (TypeError, ValueError):
        return False
    if len(public) != 32 or len(signature) != 64:
        return False
    a = _decompress(public)
    if a is None or _compress(a) != public:          # non-canonical encoding
        return False
    if _equal(_mul(8, a), IDENTITY):                 # small-order key: refuse
        return False
    r_bytes = signature[:32]
    r = _decompress(r_bytes)
    if r is None or _compress(r) != r_bytes:
        return False
    s = int.from_bytes(signature[32:], "little")
    if s >= L:
        return False
    k = int.from_bytes(hashlib.sha512(r_bytes + public + msg).digest(), "little") % L
    return _equal(_mul(s, BASE), _add(r, _mul(k, a)))
