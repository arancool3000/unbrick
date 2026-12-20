"""Ed25519 verifier against the RFC 8032 section 7.1 test vectors, plus tampering cases.
    python3 -m unittest discover -s tests-community -v"""
import hashlib
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "ScanAndFix"))
sys.path.insert(0, HERE)
import ed25519verify as ev  # noqa: E402
import ed25519_sign_testonly as signer  # noqa: E402

# RFC 8032, 7.1: TEST 1, TEST 2, TEST 3, TEST SHA(abc)   (secret, public, message, signature)
RFC_VECTORS = [
    ("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60",
     "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a", "",
     "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
     "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"),
    ("4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb",
     "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c", "72",
     "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da"
     "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00"),
    ("c5aa8df43f9f837bedb7442f31dcb7b166d38535076f094b85ce3a2e0b4458f7",
     "fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025", "af82",
     "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac"
     "18ff9b538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a"),
    ("833fe62409237b9d62ec77587520911e9a759cec1d19755b7da901b96dca3d42",
     "ec172b93ad5e563bf4932c70e1245034c35467ef2efd4d64ebf819683467e2bf",
     hashlib.sha512(b"abc").hexdigest(),
     "dc2a4459e7369633a52b1bf277839a00201009a3efbf3ecb69bea2186c26b589"
     "09351fc9ac90b3ecfdfbc7c66431e0303dca179c138ac17ad9bef1177331a704"),
]


class RFC8032(unittest.TestCase):
    def test_vectors_verify(self):
        for sk, pk, msg, sig in RFC_VECTORS:
            self.assertTrue(ev.verify(bytes.fromhex(pk), bytes.fromhex(msg), bytes.fromhex(sig)), pk)

    def test_test_signer_matches_rfc(self):   # proves the test-only signer used by other tests is right
        for sk, pk, msg, sig in RFC_VECTORS:
            self.assertEqual(signer.public_key(bytes.fromhex(sk)).hex(), pk)
            self.assertEqual(signer.sign(bytes.fromhex(sk), bytes.fromhex(msg)).hex(), sig)

    def test_tampered_message(self):
        sk, pk, msg, sig = RFC_VECTORS[2]
        self.assertFalse(ev.verify(bytes.fromhex(pk), bytes.fromhex("af83"), bytes.fromhex(sig)))
        self.assertFalse(ev.verify(bytes.fromhex(pk), b"", bytes.fromhex(sig)))

    def test_every_signature_bit_matters(self):
        sk, pk, msg, sig = RFC_VECTORS[1]
        sig = bytearray.fromhex(sig)
        for i in range(0, 512, 7):
            bad = bytearray(sig)
            bad[i // 8] ^= 1 << (i % 8)
            self.assertFalse(ev.verify(bytes.fromhex(pk), bytes.fromhex(msg), bytes(bad)), i)

    def test_wrong_key(self):
        _, pk1, _, _ = RFC_VECTORS[0]
        _, _, msg2, sig2 = RFC_VECTORS[1]
        self.assertFalse(ev.verify(bytes.fromhex(pk1), bytes.fromhex(msg2), bytes.fromhex(sig2)))

    def test_malleable_s_rejected(self):   # S + L is the same signature mathematically but must be refused
        _, pk, msg, sig = RFC_VECTORS[0]
        raw = bytes.fromhex(sig)
        s = int.from_bytes(raw[32:], "little") + ev.L
        self.assertLess(s, 2 ** 256)
        self.assertFalse(ev.verify(bytes.fromhex(pk), b"", raw[:32] + s.to_bytes(32, "little")))

    def test_bad_lengths_and_types(self):
        _, pk, msg, sig = RFC_VECTORS[0]
        self.assertFalse(ev.verify(bytes.fromhex(pk)[:31], b"", bytes.fromhex(sig)))
        self.assertFalse(ev.verify(bytes.fromhex(pk), b"", bytes.fromhex(sig)[:63]))
        self.assertFalse(ev.verify(None, b"", bytes.fromhex(sig)))
        self.assertFalse(ev.verify("not bytes", b"", "nope"))

    def test_small_order_and_noncanonical_keys(self):
        _, _, _, sig = RFC_VECTORS[0]
        identity = (1).to_bytes(32, "little")                 # the neutral point: order 1
        self.assertFalse(ev.verify(identity, b"", bytes.fromhex(sig)))
        y_too_big = (ev.P + 1).to_bytes(32, "little")         # y >= p is not canonical
        self.assertFalse(ev.verify(y_too_big, b"", bytes.fromhex(sig)))
        self.assertFalse(ev.verify(b"\xff" * 32, b"", bytes.fromhex(sig)))

    def test_random_roundtrip(self):
        for i in range(8):
            sk = hashlib.sha256(b"unbrick-test-key-%d" % i).digest()
            msg = os.urandom(i * 37)
            sig = signer.sign(sk, msg)
            self.assertTrue(ev.verify(signer.public_key(sk), msg, sig))
            self.assertFalse(ev.verify(signer.public_key(sk), msg + b"x", sig))


if __name__ == "__main__":
    unittest.main()
