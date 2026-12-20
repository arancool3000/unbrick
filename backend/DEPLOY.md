# Unbrick community server: setting it up

The community server is optional. It lets sticks whose owners turned on **Share** send what they caught, and it gives every stick a signed list of files that several sticks caught. It runs on Cloudflare Workers with a D1 database. The free plan is enough to start.

Nothing in this folder has been deployed, and no Cloudflare resources exist yet. Do these steps once, from this `backend/` folder.

## What you need

- A Cloudflare account.
- Node.js 20 or newer (`node --version`). Wrangler runs through `npx`, so you don't need to install anything else.
- A domain on Cloudflare (for example `community.yourdomain`). Rate limits use the Workers Cache API, and that API **does nothing on `*.workers.dev`**. Without a custom domain the server still works, but it has no rate limits.

## 1. Sign in

```bash
cd backend
npx wrangler@4 login
```

## 2. Create the database

```bash
npx wrangler@4 d1 create unbrick-community
```

Copy the `database_id` it prints into `wrangler.toml`, in place of `00000000-0000-0000-0000-000000000000`. Then create the tables:

```bash
npx wrangler@4 d1 execute unbrick-community --remote --file=schema.sql
```

## 3. Make the signing key

```bash
node keygen.mjs
```

This prints two lines and sends nothing anywhere:

- `SIGNING_KEY=...` is the private key. Store it as a Worker secret, keep one offline copy (for example in a password manager) and don't put it anywhere else:
  ```bash
  npx wrangler@4 secret put SIGNING_KEY      # paste the part after SIGNING_KEY=
  ```
- `PUBLIC_KEY=...` is 64 hex characters. Paste it into `ScanAndFix/community.py`:
  ```python
  PUBLIC_KEYS = [
      "the 64 hex characters",
  ]
  ```
  Commit that change. Sticks only accept a list signed by a key in `PUBLIC_KEYS`.

## 4. Set the salt

The salt makes the stored network and stick hashes useless to anyone without it. Make a random value and store it:

```bash
openssl rand -hex 32 | npx wrangler@4 secret put NET_SALT
```

Don't change it later. A new salt makes every past report look like it came from a new stick on a new network.

## 5. (Optional) Turn on the MalwareBazaar cross-check

Get a free Auth-Key at https://auth.abuse.ch/, then:

```bash
npx wrangler@4 secret put MB_API_KEY
```

With this key set, a hash that passes the community rule goes on the list only if abuse.ch MalwareBazaar also knows it as malware (at most 25 look-ups per run, and each hash is checked at most once a day).

Without it, nothing goes on the list by community votes alone: candidates wait for you (see "Reviewing waiting hashes" below). Stick numbers are free to make up and two networks are easy to get (home line plus phone), so one person could otherwise list any file, and honest "behaviour" false alarms on a popular program (a backup tool, a game) would be copied to every stick. `AUTO_LIST = "1"` in `wrangler.toml` turns the old community-only rule back on; don't, unless the list is only ever used in ask-first mode.

## 6. Deploy and add the domain

Add your domain to `wrangler.toml`, below `workers_dev`:

```toml
routes = [ { pattern = "community.yourdomain", custom_domain = true } ]
```

Then deploy:

```bash
npx wrangler@4 deploy
```

Check that it answers:

```bash
curl -s https://community.yourdomain/
curl -s https://community.yourdomain/v1/blocklist   # "hasn't been published yet" until the first cron run
```

## 7. Point the sticks at it

In `ScanAndFix/community.py`, set:

```python
DEFAULT_SERVER = "https://community.yourdomain"
```

A single stick can use a different server with `"community_url"` in its `settings.json`.

## 8. First list and the GitHub mirror

The cron (`17 */6 * * *`) decides what goes on the list and signs a new copy every 6 hours, so the first list appears within 6 hours. To watch it run: `npx wrangler@4 tail`.

Sticks also try a copy attached to the latest GitHub release, so they still get updates if the Worker is down. The signature protects the copy, wherever it's stored. After a run, upload it:

```bash
curl -fsS https://community.yourdomain/v1/blocklist -o unbrick-blocklist.json
gh release upload <latest-tag> unbrick-blocklist.json --clobber
```

`ScanAndFix/community.py` (`DEFAULT_MIRRORS`) expects it at `releases/latest/download/unbrick-blocklist.json`.

## How a file gets on the list

A hash is listed only when **all** of these are true:

- at least `MIN_STICKS` (3) different sticks reported it,
- from at least `MIN_NETS` (2) different /16 networks (IPv6: /32),
- the first report is at least `MIN_AGE_HOURS` (12) old,
- MalwareBazaar knows it (`MB_API_KEY`), or you marked it `block`, or `AUTO_LIST` is `"1"`,
- you haven't marked it `allow`.

Reports of the list's own detections (`Unbrick.Community.*`) never count, so the list can't feed itself. Learned fixes need the same quorum (3 sticks, 2 networks) before `/v1/fixes` shows them, and a fix step that downloads and runs code, hides a command (base64, `-enc`) or erases or opens up the system is refused outright, by the server and again by the stick.

On the stick the list is written to `Tools/community-db/`, not `Tools/clamav-db/`. The scans and Live protection load everything in `Tools/clamav-db/`, and Live protection removes what it finds without asking. Use the community list only in a separate, ask-first pass:
`clamscan --database=<stick>/Tools/community-db ...`, then `quarantine.sh` with `MODE=ask`, never `MODE=auto`.

## Reviewing waiting hashes

```bash
npx wrangler@4 d1 execute unbrick-community --remote --command \
  "SELECT sha256, size, COUNT(*) AS sticks, COUNT(DISTINCT net) AS nets, GROUP_CONCAT(DISTINCT label) AS labels
     FROM file_reports WHERE sha256 NOT IN (SELECT sha256 FROM blocklist) AND sha256 NOT IN (SELECT sha256 FROM overrides)
    GROUP BY sha256, size HAVING sticks >= 3 AND nets >= 2 ORDER BY sticks DESC LIMIT 50"
```

Look each one up (for example on VirusTotal) before marking it `block`. Labels that are only `behaviour` or `quarantined` are the likeliest false alarms.

## Fixing a mistake (false positive)

Pull a hash off the list. The next run publishes without it, and it stays off:

```bash
npx wrangler@4 d1 execute unbrick-community --remote --command \
  "INSERT OR REPLACE INTO overrides (sha256, action, note, added) VALUES ('<sha256>', 'allow', 'false positive', strftime('%s','now')*1000)"
```

To add a hash yourself, use `'block'` and also give the file's size in bytes (`size` column).

## Changing the key

Run `node keygen.mjs` again. Add the new public key to `PUBLIC_KEYS` **next to** the old one, ship that stick update, then replace `SIGNING_KEY`. Remove the old public key a few months later.

## What is stored

| Stored | Never stored |
|---|---|
| file SHA-256, size, virus name or reason | IP addresses (only a salted hash of the /16 or /32 prefix) |
| salted hash of the stick's random number | names, computer names, paths, file names, file contents |
| platform, e.g. `linux-aarch64` | anything per person; there are no accounts |
| redacted fix steps and their problem words, one result per stick | the reports themselves (only daily totals per platform) |

Reports older than `RETENTION_DAYS` (180) are deleted on every run. The server refuses any report containing something that looks like an email or IP address, a MAC address, a home-folder, removable-drive or network-share path, a long ID, a token, key or password, a Wi-Fi network name or computer name command, a phone number, a serial number, or non-text data. The stick goes further: it only sends problem words and fix steps made of technical words (a built-in list plus program, package and service names installed on that computer), options and system paths.

Rate limits count an IPv6 sender's whole /64, since one home usually holds a /64.

## Testing locally (no Cloudflare)

From the repository root:

```bash
python3 -m unittest discover -s tests-community -p 'test_*.py' -v   # verifier (RFC 8032 vectors) + client + adversarial
node --test tests-community/worker_harness.test.mjs                # Worker logic with a fake D1 and cache
node --test tests-community/adversarial.test.mjs                   # poisoning, fix poisoning, limits, rate-limit evasion
```
