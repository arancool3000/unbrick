# Self-hosted servers (Pis, home labs, small VPSs)

When a website or home service you run yourself goes down, it is usually the local version of a bad deploy: a config
typo, an expired certificate, a container that crashes after an update, a full disk. The self-hosted fixer finds these
and repairs them by itself, with a way back for every change.

```bash
sudo python3 ScanAndFix/fixers/selfhosted/selfhosted.py            # find and fix (automatic)
sudo MODE=scan python3 ScanAndFix/fixers/selfhosted/selfhosted.py  # only look, change nothing
sudo python3 ScanAndFix/fixers/selfhosted/selfhosted.py undo       # put back everything the last run changed
sudo python3 ScanAndFix/fixers/selfhosted/selfhosted.py undo RUN   # an earlier run, by the name undo --list shows
sudo python3 ScanAndFix/fixers/selfhosted/selfhosted.py undo --list
```

| Problem | What it does |
|---|---|
| nginx / Apache / Caddy config error (`nginx -t`, `apachectl configtest`, `caddy validate`) | Finds the one broken file, puts back its last working copy (Unbrick's own snapshot taken whenever the config passed, etckeeper, `.bak`/`~`/`.dpkg-old` copies), tests, reloads. A brand-new site with no earlier copy is switched off so the other sites come back |
| Certificate expired or expiring within 2 weeks | Renews with certbot or acme.sh (needs the internet) and reloads the web server; explains a failed renewal in plain words (port 80 not reachable, DNS moved, rate limit) |
| Renewal not scheduled | Switches `certbot.timer` (or acme.sh's cron job) back on, or adds a twice-daily timer |
| Docker / Podman container in a restart loop | Shows its last message and what it means, restarts it with pauses, and if it still crashes goes back to the previous image when that image is still on the computer (compose stacks). The new image is kept under the name `…:unbrick-crashing-<date>` |
| Compose stack half up | `docker compose up -d` for that stack, then checks again |
| Disk full | Moves old system logs (journal) and huge log files into Quarantine **compressed**, keeping live logs going; shows deleted files a program still holds open, and big files that are still growing. Never touches databases |
| SQLite file damaged | Checks a copy (never the live file), rescues what is readable into a new file next to it. Switch with `selfhosted.py sqlite-swap <file>` once the app is stopped |
| MySQL / MariaDB / PostgreSQL won't start | Reads its log: moves stale lock/socket files away, gives the data folder back to the database's account, makes PostgreSQL's folder private, points at a full disk or a taken port. For crash damage it prints the safe recovery steps, starting with `selfhosted.py db-copy <data folder>` |
| App broke right after `git pull` | If a service or compose stack that runs from that repo fails and the repo moved in the last 2 days: saves local edits with `git stash`, keeps the new version as `refs/unbrick/before-rollback-…`, goes back one version, restarts it. If that doesn't help it goes forward again |
| Clock wrong | Turns on NTP, nudges chrony/timesyncd, or sets the time from a web server's clock |
| DNS broken | Starts a stopped `systemd-resolved`, or points the resolver at DNS servers that answer; adds a missing own hostname to `/etc/hosts` |
| Cron job fails every time | Windows line endings, script not runnable, missing last newline (fixed); missing script, unknown command, ignored `cron.d` file names (shown) |
| Reverse proxy or Cloudflare tunnel down | Finds the app nginx/Apache/Caddy forwards to; starts the stopped service or container that should answer there. Restarts `cloudflared`, or says when its login is no longer valid |

## Safety net

- Every changed file is copied first into `/var/lib/unbrick-selfhosted/backups/` (on the server, so undo works after
  the stick is unplugged); every change is a line in `undo.jsonl`.
- Nothing is deleted: files are moved into the stick's `Quarantine/server-<date>-selfhosted/` (or the server's own
  `/var/lib/unbrick-selfhosted/Quarantine/` when the stick is full or absent) with a `RESTORE.txt` saying where each came from.
- Every change is written into the undo log *before* it is made, so a power cut or Ctrl-C in the middle can still
  be undone. Running `undo` twice never reaches back into an older run by itself; an older run has to be named.
- If something can't be put back yet (for example a log won't fit on a disk that is full again), undo says so,
  changes nothing for that item, and running the same undo again later does only what is left.
- Stale lock and socket files a database makes afresh are never put back over the new ones (that would stop it).
- Unbrick's own git moves are labelled in git's reflog (`unbrick-rollback`, `unbrick-undo`), so a later run never
  "rolls back" to the version it just rejected. Undo only ever pops the stash Unbrick made, never your own.
- If the system disk is read-only (a failing SD card or disk), it says so and only looks, changing nothing.
- A mistyped option is refused instead of running the automatic fixes.
- Database files are never modified. Only lock files, folder owners and permissions are changed, and those are recorded.
- The tool needs no downloads and works offline, except certificate renewal and setting the clock.

## Limits

- Linux with systemd; tested on Ubuntu 24.04 (Debian and Raspberry Pi OS use the same paths). Fedora/RHEL paths (httpd, pgsql, crond) are included but untested. On a Mac only the container, SQLite and git checks run.
- Image rollback needs a compose stack; for a plain `docker run` container it shows which earlier image to use.
- Podman is detected but was only tested with Docker.
- A damaged SQLite file is rescued into a new file but not swapped in automatically, because rows can be missing.
- Disk space: in `/opt`, `/srv` and `/var/www` only files named like logs (or text files in a `logs` folder) are
  moved; a video or archive that happens to sit in a folder called `logs` is never touched.
- Image rollback without a record of a healthy image only uses the untagged image the same tag pointed to before;
  it never jumps to another version line (myapp:1 when myapp:2 crashes, or an older database major version).
- A file name with a line break in it is shown over two lines.
- Cron only logs failed jobs on some systems, so most cron checks look at the job and its script, not the log.
