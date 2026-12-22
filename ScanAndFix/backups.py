#!/usr/bin/env python3
"""Unbrick backups doctor: do this computer's backups actually work, and get files back from them. Mac, Windows, Linux.

  backups.py            check (MODE=scan explains only; MODE=auto also turns a paused Time Machine/File History back on)
  backups.py restore WORDS [--from FOLDER] [--before YYYY-MM-DD]
                        find files whose name contains WORDS in the newest backup (a Time Machine or File History
                        folder on a drive, Timeshift or rsnapshot) and copy them back next to where they lived.
                        Nothing is ever overwritten: the copy is called "name (restored 2026-12-21).ext".
  backups.py undo       moves the restored copies from the last restore into a trash folder on the stick.

Steps of the check:
  1 kind      which backup system this computer uses (Time Machine, File History, System Image, OneDrive, Timeshift...)
  2 age       when the last good backup finished, said plainly ("your last backup was 47 days ago")
  3 drive     is the backup drive here, and how full is it?
  4 snapshots local snapshots / restore points that can save you even without the drive
  5 restore   proves a backup is readable by finding one recent file in it
It also works from the rescue system: plug the backup drive in and use restore --from.
"""
import os, sys, re, json, glob, shutil, subprocess, platform, time, datetime, calendar

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
HERE = os.path.dirname(os.path.abspath(__file__))
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
def _reports():
    for d in (os.path.join(STICK, "Reports"), os.path.join(os.path.expanduser("~"), "Unbrick Reports")):
        try: os.makedirs(d, exist_ok=True); return d
        except OSError: continue
    return HERE
REPORTS = _reports(); LOG = os.path.join(REPORTS, "backups.log"); MANIFEST = os.path.join(REPORTS, "backups-last-restore.json")
for _s in (sys.stdout, sys.stderr):   # a name the console can't show must not stop the job half-way
    try: _s.reconfigure(errors="replace")
    except Exception: pass
def say(s=""): print(s, flush=True)
def how(s): say("      How it works: " + s)
def log(s):
    try:
        with open(LOG, "a", encoding="utf-8", errors="replace") as f: f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + s + "\n")
    except OSError: pass
def run(cmd, t=30):
    try: r = subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace"); log(f"{cmd!r} rc={r.returncode}"); return r.stdout + r.stderr
    except Exception as e: log(f"{cmd!r} failed: {e}"); return ""
def ps(script, t=60): return run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script], t)

def ago(ts):
    if not ts: return "never (no finished backup found)"
    d = (time.time() - ts) / 86400
    if d < 1: h = int(d * 24); return "today" if h < 1 else f"{h} hour{'s' * (h != 1)} ago"
    d = int(d); return f"{d} day{'s' * (d != 1)} ago"
def verdict(ts, what):
    if ts: say(f"      Your last {what + ' ' if what else ''}backup was {ago(ts)}.")
    if not ts: say(f"      There is no finished {what + ' ' if what else ''}backup at all."); say("      PROBLEM: nothing is protecting your files right now."); return 2
    d = (time.time() - ts) / 86400
    if d > 30: say("      PROBLEM: that is old. Anything since then would be lost if the disk died today."); return 2
    if d > 7: say("      WORTH FIXING: more than a week old. Plug in the backup drive and let it run."); return 1
    say("      OK: recent enough."); return 0
def free(path):
    try: u = shutil.disk_usage(path); return f"{u.free/1e9:.0f} GB free of {u.total/1e9:.0f} GB"
    except OSError: return "size unknown"

# ---------------------------------------------------------------- Mac: Time Machine
def tm_date(s):
    m = re.search(r"(\d{4})-(\d\d)-(\d\d)-(\d\d)(\d\d)(\d\d)", s or "")
    return time.mktime(time.strptime("".join(m.groups()), "%Y%m%d%H%M%S")) if m else None
def check_mac():
    worst = 0
    say("[1/5] Kind: Time Machine")
    how("macOS copies everything changed every hour to a Time Machine drive; tmutil tells us where and when.")
    dest = run(["tmutil", "destinationinfo"])
    if not dest.strip():
        say("      Could not ask Time Machine for its settings, so this check says nothing about your backups."); worst = 3
    elif "No destinations configured" in dest:
        say("      Time Machine has no backup drive set up. PROBLEM: this Mac is not being backed up.")
        say("      Fix: plug in an empty drive, then System Settings > General > Time Machine > Add Backup Disk.")
        worst = 2
    else:
        names = re.findall(r"Name\s*:\s*(.+)", dest); say("      Backup drive(s): " + (", ".join(names) or "set up"))
    auto = run(["defaults", "read", "/Library/Preferences/com.apple.TimeMachine", "AutoBackup"]).strip()
    if auto == "0":
        say("      Automatic backups are switched OFF.")
        if MODE == "auto" and worst < 2:
            run(["tmutil", "enable"])
            if run(["defaults", "read", "/Library/Preferences/com.apple.TimeMachine", "AutoBackup"]).strip() == "1":
                say("      FIXED: turned automatic backups back on (undo: sudo tmutil disable)."); log("tmutil enable")
            else: say("      WARNING: could not turn them back on. Do it in System Settings > General > Time Machine."); worst = max(worst, 1)
        else: say("      Fix turns them back on."); worst = max(worst, 1)
    say("[2/5] Age")
    how("we ask for the newest finished backup and compare its date with today.")
    latest = run(["tmutil", "latestbackup"]).strip()
    ts = tm_date(latest)
    if not ts:
        pl = run(["defaults", "read", "/Library/Preferences/com.apple.TimeMachine"])  # remembered even when the drive is away
        # only finished backups count: the same file also lists attempts and local snapshots
        ds = re.findall(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) \+0000", " ".join(re.findall(r"SnapshotDates\"?\s*=\s*\((.*?)\)", pl, re.S)))
        if ds: ts = max(calendar.timegm(time.strptime(d, "%Y-%m-%d %H:%M:%S")) for d in ds)
        elif worst < 2 and "Destinations" not in pl:   # macOS hides both without Full Disk Access: not the same as "no backup"
            say("      Could not see when the last backup finished (macOS needs Full Disk Access for that)."); say("      Look in System Settings > General > Time Machine."); worst = 3
    if ts or worst < 3: worst = max(worst, verdict(ts, "Time Machine"))
    st = run(["tmutil", "status"])
    if "Running = 1" in st: say("      A backup is running right now.")
    say("[3/5] Drive")
    how("a backup only counts if its drive can be reached; we look for it among the connected disks.")
    mp = re.findall(r"Mount Point\s*:\s*(.+)", dest)
    if mp: say(f"      The drive is plugged in at {mp[0].strip()} ({free(mp[0].strip())}).")
    elif dest.strip() and "No destinations" not in dest: say("      The backup drive is not plugged in right now. Plug it in so a backup can run.")
    say("[4/5] Local snapshots")
    how("between drive backups macOS keeps hourly snapshots on the Mac's own disk for about a day.")
    snaps = re.findall(r"com\.apple\.TimeMachine\.(\S+)\.local", run(["tmutil", "listlocalsnapshots", "/"]))
    say(f"      {len(snaps)} local snapshot(s)" + (f", newest {snaps[-1]}." if snaps else "."))
    say("[5/5] Restore test")
    how("we open the newest backup and read one file from it; unreadable means the backup is useless.")
    if latest and os.path.isdir(latest):
        ok = _readable(latest)
        say("      OK: the newest backup opens and a file in it can be read." if ok else "      Could not read inside the backup (give Terminal Full Disk Access, or the drive may be failing).")
        if not ok: worst = max(worst, 1)
    else: say("      Skipped: the backup drive is not connected.")
    return worst

# ---------------------------------------------------------------- Windows: File History, System Image, OneDrive
WIN = r"""
$o=[ordered]@{}
$cfg=Get-ChildItem "$env:LOCALAPPDATA\Microsoft\Windows\FileHistory\Configuration\Config*.xml" -ErrorAction SilentlyContinue | Select-Object -First 1
if($cfg){ [xml]$x=Get-Content $cfg.FullName; $o.fh_on=$x.DataProtectionUserConfig.UserData.Enabled; $o.fh_target=$x.DataProtectionUserConfig.Target.TargetUrl;
  $o.fh_name=$x.DataProtectionUserConfig.Target.TargetName }
$svc=Get-Service fhsvc -ErrorAction SilentlyContinue; if($svc){$o.fh_svc=[string]$svc.Status}
$ev=Get-WinEvent -LogName 'Microsoft-Windows-FileHistory-Engine/BackupLog' -MaxEvents 200 -ErrorAction SilentlyContinue | Where-Object {$_.Id -eq 201} | Select-Object -First 1
if($ev){$o.fh_last=$ev.TimeCreated.ToString('o')}
$img=Get-PSDrive -PSProvider FileSystem | ForEach-Object { Join-Path $_.Root 'WindowsImageBackup' } | Where-Object { Test-Path $_ }
$o.images=@($img | ForEach-Object { $d=Get-ChildItem $_ -Recurse -Filter 'MediaId' -ErrorAction SilentlyContinue | Select-Object -First 1; "$_|" + $(if($d){$d.LastWriteTime.ToString('o')}else{''}) })
$kfm=Get-ItemProperty 'HKCU:\Software\Microsoft\OneDrive\Accounts\Business1','HKCU:\Software\Microsoft\OneDrive\Accounts\Personal' -ErrorAction SilentlyContinue | Select-Object -First 1
$o.onedrive=[bool]$kfm; $o.od_folder=$kfm.UserFolder
$sf=Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders'
$o.desk=$sf.Desktop; $o.docs=$sf.Personal; $o.pics=$sf.'My Pictures'
$rp=Get-ComputerRestorePoint -ErrorAction SilentlyContinue | Select-Object -Last 1; if($rp){$o.rp=$rp.ConvertToDateTime($rp.CreationTime).ToString('o')}
$o | ConvertTo-Json -Compress
"""
def iso(s):
    try: return datetime.datetime.fromisoformat(re.sub(r"(\.\d{6})\d*", r"\1", s)).timestamp()
    except Exception: return None
def check_win():
    worst = 0
    say("[1/5] Kind: File History, System Image, OneDrive")
    how("Windows has three: File History copies your folders to a drive, a System Image copies the whole disk, OneDrive keeps Desktop/Documents/Pictures in the cloud.")
    try: o = json.loads(ps(WIN).strip().splitlines()[-1])
    except Exception: say("      Could not read the backup settings, so this check says nothing about your backups (details in Reports/backups.log)."); return 3
    fh_on = str(o.get("fh_on")) == "1" or str(o.get("fh_on")).lower() == "true"
    say(f"      File History: {'ON, to ' + str(o.get('fh_name') or o.get('fh_target')) if fh_on else 'off'}")
    od = [k for k in ("desk", "docs", "pics") if "onedrive" in str(o.get(k) or "").lower()]
    say(f"      OneDrive folder backup: {', '.join({'desk':'Desktop','docs':'Documents','pics':'Pictures'}[k] for k in od) if od else 'not protecting Desktop/Documents/Pictures'}")
    imgs = [i.split("|") for i in (o.get("images") or [])]
    say(f"      System Image: {'found at ' + imgs[0][0] if imgs else 'none found on the connected drives'}")
    say("[2/5] Age")
    how("Windows writes a line in its File History log each time a backup finishes; we read the newest one.")
    stamps = [iso(o["fh_last"])] if o.get("fh_last") else []
    if fh_on or stamps: worst = max(worst, verdict(stamps[0] if stamps else None, "File History"))
    if imgs: say(f"      Your last System Image was {ago(iso(imgs[0][1]) if imgs[0][1] else None)}.")
    if not fh_on and not od and not imgs:
        say("      PROBLEM: nothing backs this computer's files up.")
        say("      Fix: Settings > Accounts > Windows Backup (OneDrive), or Control Panel > File History with an external drive."); worst = 2
    if fh_on and str(o.get("fh_svc")) != "Running":
        if MODE == "auto": ps("Set-Service fhsvc -StartupType Manual; Start-Service fhsvc")
        if MODE == "auto" and "Running" in ps("(Get-Service fhsvc).Status"): say("      FIXED: started the File History service (undo: Stop-Service fhsvc).")
        elif MODE == "auto": say("      WARNING: the File History service would not start (try as administrator)."); worst = max(worst, 1)
        else: say("      The File History service is stopped; Fix starts it."); worst = max(worst, 1)
    say("[3/5] Drive")
    how("File History remembers its drive; we check that path can be opened now.")
    t = o.get("fh_target")
    if t: say(f"      {'The drive is here (' + free(t) + ').' if os.path.isdir(t) else 'The File History drive is not plugged in. Plug it in so it can catch up.'}")
    else: say("      No File History drive set.")
    say("[4/5] Restore points")
    how("restore points undo system changes (not your files) and are a safety net for broken updates.")
    say(f"      Last restore point: {ago(iso(o['rp'])) if o.get('rp') else 'none'}.")
    say("[5/5] Restore test")
    how("we look inside the backup drive for the FileHistory folder and read one saved file.")
    fh = _find_backups([t] if t else [])
    fh = [p for k, _, p in fh if k == "File History"]
    if fh and not _readable(fh[0]): say("      Could not read any file in the File History backup; the drive may be failing."); return max(worst, 1)
    say("      OK: the File History backup opens and a file in it can be read." if fh else "      Skipped: no File History folder reachable.")
    return worst

# ---------------------------------------------------------------- Linux: Timeshift, Deja Dup, rsnapshot
def check_linux():
    worst = 0; found = False
    say("[1/5] Kind: Timeshift, Deja Dup, rsnapshot")
    how("each tool leaves a settings file; we read them to see which one is set up.")
    newest = None
    ts_cfg = "/etc/timeshift/timeshift.json" if os.path.exists("/etc/timeshift/timeshift.json") else "/etc/timeshift.json"
    if os.path.exists(ts_cfg):
        found = True; say("      Timeshift is set up (it saves the system, not usually your home folder).")
        snaps = run(["timeshift", "--list"])
        ds = re.findall(r"(\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d)", snaps)
        if ds: newest = max(time.mktime(time.strptime(d, "%Y-%m-%d_%H-%M-%S")) for d in ds); say(f"      {len(set(ds))} Timeshift snapshot(s).")
    home = os.path.expanduser("~")
    dd = run(["gsettings", "get", "org.gnome.DejaDup", "last-backup"]).strip().strip("'")
    if dd and re.match(r"\d{4}-", dd):
        found = True; say("      Deja Dup (Backups) is set up for your files.")
        t = iso(dd.replace("Z", "+00:00")); newest = max(filter(None, [newest, t]), default=None)
        if "false" in run(["gsettings", "get", "org.gnome.DejaDup", "periodic"]):
            if MODE == "auto":
                run(["gsettings", "set", "org.gnome.DejaDup", "periodic", "true"])
                if "true" in run(["gsettings", "get", "org.gnome.DejaDup", "periodic"]): say("      FIXED: turned automatic backups back on (undo: gsettings set org.gnome.DejaDup periodic false).")
                else: say("      WARNING: could not turn automatic backups back on; do it in the Backups app."); worst = 1
            else: say("      Automatic backups are off; Fix turns them on."); worst = 1
    if os.path.exists("/etc/rsnapshot.conf"):
        found = True
        root = re.search(r"^snapshot_root\s+(\S+)", open("/etc/rsnapshot.conf", errors="replace").read(), re.M)
        root = root.group(1) if root else "/.snapshots/"
        snaps = glob.glob(os.path.join(root, "*.[0-9]"))
        say(f"      rsnapshot is set up, saving to {root} ({len(snaps)} snapshot(s)).")
        if snaps: newest = max(filter(None, [newest, max(os.path.getmtime(s) for s in snaps)]))
    say("[2/5] Age")
    how("we take the newest finished snapshot date of whichever tools are set up.")
    if not found: say("      PROBLEM: no backup tool is set up. Install 'Deja Dup' (Backups) from your software centre."); worst = 2
    else: worst = max(worst, verdict(newest, ""))
    say("[3/5] Drive"); how("a snapshot on the same disk dies with that disk, so we say where they live.")
    say("      " + ("Check the backups above are on a different disk from this one." if found else "No backup drive in use."))
    say("[4/5] Snapshots"); how("listed above where present."); say("      See step 1.")
    say("[5/5] Restore test"); how("we open the newest snapshot folder and read one file.")
    b = _find_backups([])
    if b and not _readable(b[0][2]): say("      Could not read any file in the newest snapshot (try as administrator; the drive may be failing)."); return max(worst, 1)
    say("      OK: a snapshot folder opens and a file in it can be read." if b else "      Skipped: no snapshot folder reachable from here.")
    return worst

# ---------------------------------------------------------------- finding and restoring files
def _walk(top, limit):
    n = 0
    for dp, dn, fn in os.walk(top):
        for f in fn:
            yield os.path.join(dp, f); n += 1
            if n >= limit: return

def _readable(top):
    """Really read one file from a backup (its names alone prove nothing on a failing drive)."""
    for p in _walk(top, 200):
        try:
            if os.path.isfile(p) and not os.path.islink(p) and os.path.getsize(p):
                with open(p, "rb") as f: f.read(65536)
                return True
        except OSError as e: log(f"read {p}: {e}")
    return False

def _mounts():
    c = ["/Volumes/" + v for v in (os.listdir("/Volumes") if os.path.isdir("/Volumes") else [])]
    for base in ("/media", "/mnt", "/run/media"):
        c += glob.glob(base + "/*") + glob.glob(base + "/*/*")
    if OS == "Windows": c += [f"{d}:\\" for d in "DEFGHIJKLMNOPQRSTUVWXYZ" if os.path.exists(f"{d}:\\")]
    return c + ["/"]

def _find_backups(extra):
    """Every backup snapshot we can see, as (kind, time, root-of-snapshot) newest first."""
    out = []
    for m in list(extra) + _mounts():
        if not m or not os.path.isdir(m): continue
        for p in glob.glob(os.path.join(m, "Backups.backupdb", "*", "*-*-*-*")):              # Time Machine (HFS)
            t = tm_date(os.path.basename(p)); t and out.append(("Time Machine", t, p))
        for p in glob.glob(os.path.join(m, "*.backup")) + glob.glob(os.path.join(m, "*.previous")):   # Time Machine (APFS)
            inner = os.path.join(p, os.path.basename(p)) if os.path.isdir(os.path.join(p, os.path.basename(p))) else p
            t = tm_date(os.path.basename(p)); t and out.append(("Time Machine", t, inner))
        for p in glob.glob(os.path.join(m, "FileHistory", "*", "*", "Data")):                 # File History
            out.append(("File History", os.path.getmtime(p), p))
        for p in glob.glob(os.path.join(m, "timeshift", "snapshots", "*", "localhost")):       # Timeshift
            m2 = re.match(r"(\d{4}-\d\d-\d\d)_(\d\d-\d\d-\d\d)$", os.path.basename(os.path.dirname(p)))   # the folder is named after the time; its own date is not
            t = time.mktime(time.strptime(" ".join(m2.groups()), "%Y-%m-%d %H-%M-%S")) if m2 else os.path.getmtime(os.path.dirname(p)); out.append(("Timeshift", t, p))
        for p in glob.glob(os.path.join(m, "*.[0-9]", "localhost")) + glob.glob(os.path.join(m, ".snapshots", "*.[0-9]", "localhost")):
            out.append(("rsnapshot", os.path.getmtime(os.path.dirname(p)), p))
    seen, res = set(), []
    for k, t, p in sorted(out, key=lambda x: -x[1]):
        if p not in seen: seen.add(p); res.append((k, t, p))
    return res

FH_STAMP = re.compile(r" \((\d{4})_(\d\d)_(\d\d) (\d\d)_(\d\d)_(\d\d) UTC\)(?=\.[^.]*$|$)")
def _orig_name(name):   # File History keeps "report (2024_05_01 10_00_00 UTC).docx"
    return FH_STAMP.sub("", name)

def _target_for(kind, root, path):
    rel = os.path.relpath(path, root)
    parts = rel.replace("\\", "/").split("/")
    if kind == "Time Machine" and len(parts) > 1: parts = parts[1:]                 # drop the volume name ("Macintosh HD - Data")
    if kind == "File History" and parts and len(parts[0]) == 1 and OS == "Windows": parts[0] = parts[0] + ":"   # "C" -> "C:"
    parts[-1] = _orig_name(parts[-1])
    dest = ("" if OS == "Windows" else "/") + os.sep.join(parts)
    if kind == "folder" or not os.path.isdir(os.path.dirname(dest)):       # e.g. running from the rescue system: put it in a safe folder instead
        dest = os.path.join(os.path.expanduser("~"), "Restored from backup", *parts)
    return dest

def _free_name(dest):
    base, ext = os.path.splitext(dest); stamp = time.strftime("%Y-%m-%d")
    cand = f"{base} (restored {stamp}){ext}"; n = 2
    while os.path.exists(cand): cand = f"{base} (restored {stamp} {n}){ext}"; n += 1
    return cand

def _fh_time(p):
    m = FH_STAMP.search(os.path.basename(p))
    return calendar.timegm(tuple(int(x) for x in m.groups())) if m else os.path.getmtime(p)

def _manifest(files):
    """Written after every file, so a restore that is cut off can still be undone."""
    tmp = MANIFEST + ".tmp"
    try:
        with open(tmp, "w") as f: json.dump({"when": time.time(), "files": [x[0] for x in files], "stat": {x[0]: x[1:] for x in files}}, f)
        os.replace(tmp, MANIFEST); return True
    except OSError as e:
        log(f"manifest: {e}")
        try: os.remove(tmp)
        except OSError: pass
        return False

def restore(words, src, before):
    say("Restore from backup")
    how("we look in the newest backup for files whose name contains your words, and copy them back beside where they were, with '(restored date)' in the name, so nothing you have now is ever replaced.")
    snaps = _find_backups([src] if src else [])
    if src and not snaps and os.path.isdir(src): snaps = [("folder", os.path.getmtime(src), src)]
    if before:
        try: lim = time.mktime(time.strptime(before, "%Y-%m-%d")) + 86400; snaps = [s for s in snaps if s[1] < lim or s[0] == "File History"]   # File History dates each file, not the folder
        except ValueError: say("Dates look like 2026-03-31."); return 1
    if not snaps:
        say("No backup found. Plug in the backup drive (or give its folder with --from) and try again."); return 1
    words = words.lower().strip()
    for kind, t, root in snaps:
        best = {}; n = 0; more = False
        for p in _walk(root, 400000):
            n += 1
            if words not in os.path.basename(p).lower(): continue
            k = p
            if kind == "File History":   # keep only the newest saved version of each file (from before the date asked for)
                k = os.path.join(os.path.dirname(p), _orig_name(os.path.basename(p)))
                if before and _fh_time(p) >= lim: continue
                if k in best and _fh_time(p) <= _fh_time(best[k]): continue
            if k not in best and len(best) >= 200: more = True; continue
            best[k] = p
        hits = list(best.values())
        if n >= 400000: say(f"  (this backup is very big: only its first {n:,} files were searched; a narrower --from folder searches the rest)")
        if not hits: continue
        if kind == "File History": t = max(_fh_time(h) for h in hits)
        say(f"Found {'more than ' if more else ''}{len(hits)} file(s) in the {kind} backup from {time.strftime('%Y-%m-%d %H:%M', time.localtime(t))} ({ago(t)}).")
        done = []; bad = 0; saved = True
        for h in hits[:100]:
            dest = _free_name(_target_for(kind, root, h))
            try:
                os.makedirs(os.path.dirname(dest), exist_ok=True); part = dest + ".unbrick-part"
                try:
                    shutil.copy2(h, part)
                    if os.path.getsize(part) != os.path.getsize(h): raise OSError("the copy is not complete")
                    os.rename(part, dest)
                finally:
                    if os.path.exists(part): os.remove(part)     # our own unfinished copy
                st = os.stat(dest); done.append((dest, st.st_size, st.st_mtime)); saved = _manifest(done)
                if len(done) <= 10: say(f"  restored: {dest}")
            except OSError as e:
                bad += 1; log(f"copy {h}: {e}")
                if bad <= 10: say(f"  could not copy {os.path.basename(h)} (details in the log)")
        if len(done) > 10: say(f"  and {len(done) - 10} more")
        if len(hits) > 100: say("  (only the first 100; use more words to narrow it down)")
        if bad: say(f"  WARNING: {bad} file(s) could NOT be restored. The disk may be full, or the backup drive failing.")
        if done: say(f"Done: {len(done)} file(s) restored. " + ("Undo moves these copies into a trash folder on the stick." if saved else "The list for Undo could not be saved (is the stick full?), so delete the copies yourself if you don't want them."))
        return 1 if bad else 0
    say(f"Nothing called '{words}' in {len(snaps)} backup(s) checked. Try fewer or different words."); return 1

def undo():
    try: m = json.load(open(MANIFEST))
    except Exception: say("Nothing to undo: no restore has been done from this stick."); return 0
    trash = os.path.join(REPORTS, "backups-trash", time.strftime("%Y%m%d-%H%M%S")); n = 0; left = []; edited = []
    for f in m.get("files", []):
        if not os.path.exists(f): continue
        st = os.stat(f); was = m.get("stat", {}).get(f)
        if was and (st.st_size != was[0] or abs(st.st_mtime - was[1]) > 2): edited.append(f); continue   # the person has worked on it since
        to = os.path.join(trash, f"{n}-{os.path.basename(f)}")
        try: os.makedirs(trash, exist_ok=True); shutil.move(f, to); n += 1
        except OSError as e:
            left.append(f); log(f"undo {f}: {e}")
            if os.path.exists(f) and os.path.exists(to):
                try: os.remove(to)                          # half a copy on a full stick; the file itself is untouched
                except OSError: pass
    if edited: say(f"Left {len(edited)} restored copy(ies) where they are, because they were edited since: " + ", ".join(edited[:10]) + (f" and {len(edited) - 10} more" if len(edited) > 10 else ""))
    if left:
        _manifest([(f, *(m.get("stat", {}).get(f) or (os.path.getsize(f), os.path.getmtime(f)))) for f in left])
        say(f"WARNING: {n} moved to {trash}, but {len(left)} restored copy(ies) could not be moved and are still where they were (is the stick full?). Run undo again after making room."); return 1
    os.remove(MANIFEST)
    if edited and not n: return 0
    say(f"Undone: {n} restored copy(ies) moved to {trash}" if n else "Undone: the restored copies were already gone."); return 0

def main(a):
    log(f"start {a} MODE={MODE} OS={OS}")
    if a and a[0] == "undo": return undo()
    if a and a[0] == "restore":
        src = before = None; w = []
        it = iter(a[1:])
        for x in it:
            if x == "--from": src = os.path.expanduser(next(it, ""))
            elif x == "--before": before = next(it, "")
            else: w.append(x)
        if not w: say("Say what to look for, e.g. backups.py restore wedding speech"); return 1
        return restore(" ".join(w), src, before)
    say(f"Unbrick backups doctor ({'checking and fixing' if MODE == 'auto' else 'checking only'})")
    w = check_mac() if OS == "Darwin" else check_win() if OS == "Windows" else check_linux()
    b = _find_backups([])
    if b: say(f"\nBackups visible from here: " + "; ".join(f"{k} {ago(t)}" for k, t, _ in b[:3]))
    say("\nResult: " + ["backups look healthy.", "backups work but need attention (see above).", "your files are NOT safely backed up (see above).", "could not check properly, so don't count on a backup yet (see above)."][w])
    return w

if __name__ == "__main__":
    try: sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt: sys.exit(130)
    except Exception as e:
        import traceback; log(traceback.format_exc())
        say(f"Something went wrong ({type(e).__name__}). Details are in {LOG}"); sys.exit(1)
