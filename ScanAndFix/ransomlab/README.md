# Ransomware lab (`ransomlab/`)

Make a ransomware sample give the files back **by itself**, safely, and catch any key it leaks — without
ever paying, without ever contacting the criminals, and without ever touching the person's real files.
The whole lab is **offline**: nothing it does reaches the real internet.

It builds on the two tools already on the stick:
- `../memcatch.py` — freezes ransomware and finds AES keys in its memory;
- `../unlock.py` — applies recovered keys (and known-plaintext) to the locked files, checking each file
  before it replaces it.

## How it works

1. **Fake internet** (`fakenet.py`) — a stdlib responder. Every DNS name answers as the fake server;
   HTTP and HTTPS (self-signed) on all common ports; raw TCP/IRC/SOCKS/SMTP stubs. It logs every request
   in full, answers payment/status checks with every plausible "paid" variant, and records any key-like
   material the sample sends out (hex/base64 16/24/32-byte blobs, RSA/PEM, JSON `key`/`iv`/`id`/… fields).

2. **Detonation, only in isolation** — a **copy** of the sample runs against throwaway **honeypot** files
   (`honeypot.py`), never the person's real files.
   - **Linux / Raspberry Pi** (`detonate.py`): a private network namespace wired only to the fake
     internet (every destination is funnelled to it; nothing can leave), **and** a disposable filesystem
     sandbox — system folders mounted read-only, the real home and disks not mounted at all, the only
     writable place a throwaway honeypot folder. The sample runs as an unprivileged user under a time
     limit. `memcatch.py` is reused to freeze-and-dump the sample's memory **without killing it**, so it
     can continue (and maybe decrypt itself after the fake "paid" reply).
   - **Windows** (`winsandbox.py`): writes a Windows Sandbox `.wsb` (+ bootstrap) that blocks all egress,
     starts the fake internet on loopback, and runs the sample against honeypots. Says plainly when
     Windows Sandbox is unavailable (Home edition / feature off).

3. **Key checking** (`keycheck.py`) — every caught key (from memory, from traffic, or implied by a
   self-decrypt) is tried against the honeypots first. Because we hold the originals, a correct key is
   proven instantly. Only a key that unlocks a honeypot is then used on the person's real files
   (via `unlock.py`).

4. **Never pay, never contact the criminals** — the lab is fully offline. The "payment" is a fake,
   local reply that triggers the sample's *own* decrypt routine; no money moves and no real server is
   ever contacted.

5. **Interest rating + consent** (`rate.py`, `submit.py`) — the sample is scored (leaked key, weak-crypto
   signs, hard-coded keys, unknown family, ransom-note match). If it is interesting, a consent screen
   shows **exactly** what would be shared (the sample, the ransom note, one or two small locked files the
   person picks, the redacted lab log — never other personal files). Only on a yes is it sealed
   (`openssl` RSA-OAEP + AES, or `age`) into `Reports/submissions/`, ready for upload. **Upload stays
   disabled behind a config flag** until the community backend is live. The screen also points to
   ID Ransomware and No More Ransom.

`lab.py` ties it all together and is the one command the app runs.

## Run it

```bash
# One command (detonate -> catch keys -> prove on honeypots -> unlock real files -> rate -> offer share):
sudo python3 lab.py <stick> --sample SUSPECT --folders /home/you/Documents --seconds 90

# Pieces, for testing:
sudo python3 detonate.py SUSPECT --work /var/tmp/lab --seconds 90 --json   # Linux/Pi
python3 winsandbox.py --sample SUSPECT --out /tmp/wsb                       # Windows .wsb
python3 fakenet.py --logdir /tmp/fn --test                                  # fake internet on high ports
python3 rate.py SUSPECT
python3 submit.py <stick> --sample SUSPECT --note NOTE --locked FILE        # consent screen (no --yes = nothing written)
```

Only honeypot-proven keys are written to `Quarantine/<computer>-memory/keys.json`, which is exactly where
`unlock.py` already looks — so the normal Unlock step applies them to the real files.

## Limits

- Strong, correctly-used encryption (a fresh random key per victim, kept only by the attacker) cannot be
  broken by anyone; the lab says so plainly and sends the person to No More Ransom.
- A sample that generates a fresh key each run will hand the lab a *different* key from the one that
  locked the person's files — the lab then proves the family/technique, and the real key still has to
  come from the live infection (memcatch on the running process) or the captured traffic of that
  infection.
- Linux detonation needs a recent kernel (namespaces + overlay) and admin rights; without them the lab
  does static analysis and memory-only capture and says so.
- Windows detonation needs Windows Sandbox (Pro/Enterprise).
- `fakenet` covers common ports; connections to unusual ports are logged but not answered.
