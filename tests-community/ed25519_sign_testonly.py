"""Ed25519 signing for TESTS ONLY (RFC 8032 section 5.1.6). Not shipped on the stick.
Lets the tests make signed blocklists for the fake server without Node or a real key."""
import hashlib
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ScanAndFix"))
import ed25519verify as ev  # noqa: E402


def _expand(secret):
    h = hashlib.sha512(secret).digest()
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    return a, h[32:]


def public_key(secret):
    a, _ = _expand(secret)
    return ev._compress(ev._mul(a, ev.BASE))


def sign(secret, msg):
    a, prefix = _expand(secret)
    pub = ev._compress(ev._mul(a, ev.BASE))
    r = int.from_bytes(hashlib.sha512(prefix + msg).digest(), "little") % ev.L
    rb = ev._compress(ev._mul(r, ev.BASE))
    k = int.from_bytes(hashlib.sha512(rb + pub + msg).digest(), "little") % ev.L
    s = (r + k * a) % ev.L
    return rb + int.to_bytes(s, 32, "little")
