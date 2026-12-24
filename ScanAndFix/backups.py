#!/usr/bin/env python3
"""Unbrick backups doctor: do this computer's backups actually work, and get files back from them. Mac, Windows, Linux.

  backups.py            check (MODE=scan explains only; MODE=auto also turns a paused Time Machine/File History back on)
  backups.py restore WORDS [--from FOLDER] [--before YYYY-MM-DD]
                        find files whose name contains all the WORDS in the newest backup (a Time Machine or File
                        History folder on a drive, Timeshift or rsnapshot) and copy them back next to where they lived.
                        People's own folders are searched first; anything found only among the system's own files goes
                        into "Restored from backup" in the home folder, never back into the system.
                        Nothing is ever overwritten: the copy is called "name (restored 2026-12-21).ext".
  backups.py undo       moves the restored copies from the last restore into a trash folder on the stick
                        (run it again for the restore before that).

Steps of the check:
  1 kind      which backup system this computer uses (Time Machine, File History, System Image, OneDrive, Timeshift...)
  2 age       when the last good backup finished, said plainly ("your last backup was 47 days ago")
  3 drive     is the backup drive here, and how full is it?
  4 snapshots local snapshots / restore points that can save you even without the drive
  5 restore   proves a backup is readable by finding one recent file in it
It also works from the rescue system: plug the backup drive in and use restore --from.
"""
import os, sys, re, json, glob, shutil, signal, subprocess, platform, time, datetime, calendar, unicodedata

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
HERE = os.path.dirname(os.path.abspath(__file__))
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
def home(): return os.environ.get("UNBRICK_HOME") or os.path.expanduser("~")     # as administrator "~" is not the person's own folder
def give_back(p):
    """Made as administrator: a new file belongs to whoever owns the folder it is in, or they couldn't change or delete it."""
    try:
        o = os.stat(os.path.dirname(p))
        if os.geteuid() == 0 and o.st_uid: os.lchown(p, o.st_uid, o.st_gid)
    except (OSError, AttributeError): pass
def mkdirs(d):
    if os.path.isdir(d): return
    if os.path.dirname(d) != d: mkdirs(os.path.dirname(d))
    os.mkdir(d); give_back(d)
def _reports():
    for d in (os.path.join(STICK, "Reports"), os.path.join(home(), "Unbrick Reports")):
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
def run(cmd, t=30, enc=None):
    try: r = subprocess.run(cmd, capture_output=True, text=True, timeout=t, encoding=enc, errors="replace"); log(f"{cmd!r} rc={r.returncode}"); return r.stdout + r.stderr
    except Exception as e: log(f"{cmd!r} failed: {e}"); return ""
def ps(script, t=60):      # asked for in UTF-8, or a drive called "Büro" comes back as nonsense
    return run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", "try{[Console]::OutputEncoding=New-Object Text.UTF8Encoding $false}catch{}\n" + script], t, "utf-8")

NEXT = []
def todo(rank, s): NEXT.append((-rank, len(NEXT), s))      # the most important one ends the report

def ago(ts):
    if not ts: return "never (no finished backup found)"
    d = (time.time() - ts) / 86400
    if d < 1: h = int(d * 24); return "today" if h < 1 else f"{h} hour{'s' * (h != 1)} ago"
    d = int(d); return f"{d} day{'s' * (d != 1)} ago"
def verdict(ts, what):
    if ts: say(f"      Your last {what + ' ' if what else ''}backup was {ago(ts)}.")
    if not ts: say(f"      There is no finished {what + ' ' if what else ''}backup at all."); say("      PROBLEM: nothing is protecting your files right now."); todo(2, "plug in the backup drive and leave it until the first backup has finished."); return 2
    d = (time.time() - ts) / 86400
    if d > 7: todo(2, "plug in the backup drive and leave it until a new backup has finished.")
    if d > 30: say("      PROBLEM: that is old. Anything since then would be lost if the disk died today."); return 2
    if d > 7: say("      WORTH FIXING: more than a week old."); return 1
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
        say("      Could not ask Time Machine for its settings, so this check says nothing about your backups."); worst = 3; todo(3, "look in System Settings > General > Time Machine to see when the last backup finished.")
    elif "No destinations configured" in dest:
        say("      Time Machine has no backup drive set up. PROBLEM: this Mac is not being backed up.")
        worst = 2; todo(3, "plug in an empty drive, then open System Settings > General > Time Machine and choose Add Backup Disk.")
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
        elif worst < 2: worst = 1; todo(1, "turn automatic backups on in System Settings > General > Time Machine.")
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
            say("      Could not see when the last backup finished (macOS needs Full Disk Access for that)."); worst = 3; todo(3, "look in System Settings > General > Time Machine to see when the last backup finished.")
    if ts or worst < 2: worst = max(worst, verdict(ts, "Time Machine"))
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
    new = latest if os.path.isdir(latest) else _tm_mounted(mp)
    if new:
        ok = _readable(new)
        say("      OK: the newest backup opens and a file in it can be read." if ok else "      Could not read inside the backup (give Terminal Full Disk Access, or the drive may be failing).")
        if not ok: worst = max(worst, 1); todo(1, "open Time Machine from the menu bar and check that you can see your files in it.")
    else: say("      Skipped: macOS did not let Unbrick open the backup from here." if mp else "      Skipped: the backup drive is not connected.")
    return worst

def _tm_mounted(mounts=None):
    """Newer Macs keep each backup as a hidden snapshot; tmutil opens the newest one for reading and says where it is."""
    if mounts is None: mounts = re.findall(r"Mount Point\s*:\s*(.+)", run(["tmutil", "destinationinfo"]))
    for m in mounts:
        for l in run(["tmutil", "latestbackup", "-d", m.strip(), "-m"], 60).splitlines():
            if tm_date(l) and os.path.isdir(l.strip()): return l.strip()
    return ""

# ---------------------------------------------------------------- Windows: File History, System Image, OneDrive
WIN = r"""
$o=[ordered]@{}
$cfg=Get-ChildItem "$env:LOCALAPPDATA\Microsoft\Windows\FileHistory\Configuration\Config*.xml" -ErrorAction SilentlyContinue | Select-Object -First 1
if($cfg){ [xml]$x=Get-Content $cfg.FullName -Encoding UTF8; $st=$x.SelectSingleNode("//*[local-name()='DPStatus']")
  $o.fh_on=if($st){$st.InnerText}else{$x.DataProtectionUserConfig.UserData.Enabled}; $o.fh_target=$x.DataProtectionUserConfig.Target.TargetUrl;
  $o.fh_name=$x.DataProtectionUserConfig.Target.TargetName }
$svc=Get-Service fhsvc -ErrorAction SilentlyContinue; if($svc){$o.fh_svc=[string]$svc.Status}
$up=(Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\FileHistory' -ErrorAction SilentlyContinue).ProtectedUpToTime
if($up -is [byte[]] -and $up.Length -eq 8){$up=[BitConverter]::ToInt64($up,0)}
try{ if([int64]$up -gt 0){$o.fh_last=[DateTime]::FromFileTime([int64]$up).ToString('o')} }catch{}
$ev=Get-WinEvent -LogName 'Microsoft-Windows-FileHistory-Engine/BackupLog' -MaxEvents 200 -ErrorAction SilentlyContinue | Where-Object {200,201,203 -contains $_.Id} | Select-Object -First 1
if($ev){$o.fh_fail=$ev.TimeCreated.ToString('o')}
$img=Get-PSDrive -PSProvider FileSystem | ForEach-Object { Join-Path $_.Root 'WindowsImageBackup' } | Where-Object { Test-Path $_ }
$o.images=@($img | ForEach-Object { $d=Get-ChildItem (Join-Path $_ '*\Backup *') -ErrorAction SilentlyContinue | Sort-Object LastWriteTime | Select-Object -Last 1; "$_|" + $(if($d){$d.LastWriteTime.ToString('o')}else{''}) })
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
    except Exception: say("      Could not read the backup settings, so this check says nothing about your backups (details in Reports/backups.log)."); todo(3, "open Control Panel > File History to see when the last backup finished."); return 3
    last = iso(o["fh_last"]) if o.get("fh_last") else None
    if last and last > time.time() + 86400: last = None       # a broken File History writes a date years ahead
    on = str(o.get("fh_on") or "").lower(); t = o.get("fh_target")
    fh_on = on in ("1", "true", "enabled") or (not on and bool(t and last))
    say(f"      File History: {'ON, to ' + str(o.get('fh_name') or o.get('fh_target')) if fh_on else 'off'}")
    od = [k for k in ("desk", "docs", "pics") if "onedrive" in str(o.get(k) or "").lower()]
    say(f"      OneDrive folder backup: {', '.join({'desk':'Desktop','docs':'Documents','pics':'Pictures'}[k] for k in od) if od else 'not protecting Desktop/Documents/Pictures'}")
    imgs = [i.split("|") for i in (o.get("images") or [])]
    say(f"      System Image: {'found at ' + imgs[0][0] if imgs else 'none found on the connected drives'}")
    say("[2/5] Age")
    how("Windows notes the time up to which File History has saved your files; we compare it with now.")
    if fh_on or last: worst = max(worst, verdict(last, "File History"))
    if last and not fh_on: say("      It is switched off now, so nothing newer is being saved."); worst = max(worst, 1); todo(2, "turn File History back on in Control Panel > File History.")
    fail = iso(o["fh_fail"]) if o.get("fh_fail") else None
    if fh_on and fail and (not last or fail > last + 3600): say(f"      WARNING: Windows could not save some files when it last tried, {ago(fail)}."); worst = max(worst, 1); todo(1, "open Control Panel > File History and press Run now.")
    if imgs:
        it = [x for x in (iso(i[1]) for i in imgs if i[1]) if x]
        if not it: say("      The System Image's date can't be read without administrator rights.")
        elif fh_on or len(od) == 3: say(f"      Your last System Image was {ago(max(it))}.")
        else:
            w = verdict(max(it), "System Image"); worst = max(worst, w)
            if w: todo(3, "open Settings > Accounts > Windows Backup and turn your folders on, so they are saved by themselves from now on.")
    if not fh_on and not last and not od and not imgs:
        say("      PROBLEM: nothing backs this computer's files up."); worst = 2
        todo(3, "open Settings > Accounts > Windows Backup to use OneDrive, or Control Panel > File History with an external drive.")
    elif od and len(od) < 3 and not fh_on and not imgs:
        say("      WORTH FIXING: the other folders are not backed up."); worst = max(worst, 1); todo(1, "turn on the other folders in Settings > Accounts > Windows Backup.")
    if fh_on and str(o.get("fh_svc")) != "Running" and not (last and time.time() - last < 86400):
        if MODE == "auto": ps("Set-Service fhsvc -StartupType Manual; Start-Service fhsvc")
        if MODE == "auto" and "Running" in ps("(Get-Service fhsvc).Status"): say("      FIXED: started the File History service (undo: Stop-Service fhsvc).")
        elif MODE == "auto": say("      WARNING: the File History service would not start (try as administrator)."); worst = max(worst, 1)
        else: say("      The File History service is not running."); worst = max(worst, 1); todo(1, "open Control Panel > File History and press Run now.")
    say("[3/5] Drive")
    how("File History remembers its drive; we check that path can be opened now.")
    fh = [p for k, _, p in _find_backups([t] if t else []) if k == "File History"]
    if t: say(f"      {'The drive is here (' + free(fh[0] if fh else t) + ').' if fh or os.path.isdir(t) else 'The File History drive is not plugged in.'}")
    else: say("      No File History drive set.")
    say("[4/5] Restore points")
    how("restore points undo system changes (not your files) and are a safety net for broken updates.")
    say(f"      Last restore point: {ago(iso(o['rp'])) if o.get('rp') else 'none'}.")
    say("[5/5] Restore test")
    how("we look inside the backup drive for the FileHistory folder and read one saved file.")
    if fh and not _readable(fh[0]): say("      Could not read any file in the File History backup; the drive may be failing."); todo(2, "set up File History on another drive in Control Panel > File History."); return max(worst, 1)
    say("      OK: the File History backup opens and a file in it can be read." if fh else "      Skipped: no File History folder reachable.")
    return worst

# ---------------------------------------------------------------- Linux: Timeshift, Deja Dup, rsnapshot
def _person(cmd):
    """The backup settings are the person's own: as administrator, ask as them."""
    try:
        import pwd
        o = os.stat(home())
        if os.geteuid() == 0 and o.st_uid: return ["runuser", "-u", pwd.getpwuid(o.st_uid).pw_name, "--", "env", "HOME=" + home(), "XDG_RUNTIME_DIR=/run/user/%d" % o.st_uid,
                                                   "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/%d/bus" % o.st_uid] + cmd
    except (ImportError, OSError, KeyError): pass
    return cmd
def _timeshift_homes(cfg):
    """Timeshift leaves people's own files out unless asked to keep them."""
    try:
        with open(cfg, encoding="utf-8", errors="replace") as f: c = json.load(f)
        return str(c.get("include_btrfs_home_for_backup")).lower() == "true" or any(re.match(r"\+ */home/.*[^.]\*\*$", str(x)) and "/.**" not in str(x) for x in c.get("exclude") or [])
    except (OSError, ValueError, AttributeError): return False
def check_linux():
    worst = 0; mine = []; system = []; found = []      # mine/system: when the person's own files, or only the system, were last saved
    say("[1/5] Kind: Timeshift, Deja Dup, rsnapshot")
    how("each tool leaves a settings file; we read them to see which one is set up.")
    seen = _find_backups([])
    ts_cfg = "/etc/timeshift/timeshift.json" if os.path.exists("/etc/timeshift/timeshift.json") else "/etc/timeshift.json"
    if os.path.exists(ts_cfg):
        homes = _timeshift_homes(ts_cfg); found.append("Timeshift")
        say("      Timeshift is set up" + (", and it keeps your home folder too." if homes else ". It saves the system, not your own files."))
        ds = {time.mktime(time.strptime(d, "%Y-%m-%d_%H-%M-%S")) for d in re.findall(r"(\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d)", run(["timeshift", "--list"], 60))} | {t for k, t, _ in seen if k == "Timeshift"}
        say(f"      {len(ds)} Timeshift snapshot(s).")
        if ds: (mine if homes else system).append(max(ds))
    dd = run(_person(["gsettings", "get", "org.gnome.DejaDup", "last-backup"])).strip().strip("'")
    if dd and re.match(r"\d{4}-", dd):
        found.append("Deja Dup"); say("      Deja Dup (the Backups app) is set up for your files.")
        t = iso(dd.replace("Z", "+00:00"))
        if t: mine.append(t)
        if "false" in run(_person(["gsettings", "get", "org.gnome.DejaDup", "periodic"])):
            if MODE == "auto":
                run(_person(["gsettings", "set", "org.gnome.DejaDup", "periodic", "true"]))
                if "true" in run(_person(["gsettings", "get", "org.gnome.DejaDup", "periodic"])): say("      FIXED: turned automatic backups back on (undo: gsettings set org.gnome.DejaDup periodic false).")
                else: say("      WARNING: could not turn automatic backups back on; do it in the Backups app."); worst = 1
            else: say("      Automatic backups are switched off."); worst = 1; todo(1, "open the Backups app and turn on automatic backups.")
    if os.path.exists("/etc/rsnapshot.conf"):
        found.append("rsnapshot")
        with open("/etc/rsnapshot.conf", errors="replace") as f: root = re.search(r"^snapshot_root\s+(\S+)", f.read(), re.M)
        root = root.group(1) if root else "/.snapshots/"
        snaps = glob.glob(os.path.join(root, "*.[0-9]*"))
        say(f"      rsnapshot is set up, saving to {root} ({len(snaps)} snapshot(s)).")
        if snaps: mine.append(max(os.path.getmtime(s) for s in snaps))
    say("[2/5] Age")
    how("we take the newest finished backup of your own files.")
    if not found:
        say("      PROBLEM: none of the backup programs Unbrick knows is set up here. If you use another one, check it yourself."); worst = 2
        todo(3, "install Deja Dup (called Backups) from your software centre and let it save to another drive.")
    elif found == ["Timeshift"] and not (mine or homes):
        say(f"      The last system snapshot was {ago(max(system, default=None))}." if system else "      No snapshot has been made yet, or only an administrator can see them.")
        say("      PROBLEM: your own files (documents, photos) are not in it."); worst = 2
        todo(3, "install Deja Dup (called Backups) from your software centre for your own files, and let it save to another drive.")
    else: worst = max(worst, verdict(max(mine, default=None), ""))
    say("[3/5] Drive"); how("a backup on the same disk dies with that disk, so we look where the newest one is kept.")
    here = seen[0][2] if seen else ""
    try: same = bool(here) and os.stat(here).st_dev == os.stat(home()).st_dev
    except OSError: same = False
    if same: say("      WARNING: the newest one is on the same disk as your files, so both would be lost together."); worst = max(worst, 1); todo(1, "keep a backup on another drive as well.")
    else: say(f"      The newest one is kept in {here}." if here else "      No backup folder can be seen from here. Check that yours is on another drive.")
    say("[4/5] Snapshots"); how("snapshots let you go back to an earlier day."); say(f"      {len(seen)} can be opened from here.")
    say("[5/5] Restore test"); how("we open the newest one and read one file from it.")
    if here and not _readable(here): say("      Could not read any file in it (try as administrator; the drive may be failing)."); return max(worst, 1)
    say("      OK: it opens and a file in it can be read." if here else "      Skipped: nothing to open.")
    return worst

# ---------------------------------------------------------------- finding and restoring files
def _walk(top, limit):
    n = 0
    for dp, dn, fn in os.walk(top):
        for f in fn:
            yield os.path.join(dp, f); n += 1
            if n >= limit: return

NOREAD = []      # folders in a backup that would not open: then "not found" proves nothing
def _shut(e): NOREAD.append(1); log(f"open {getattr(e, 'filename', '')}: {e}")
SYS = {"library", "appdata", "snap"}      # programs' own files inside a person's folder
def _people(kind, root):
    """The people's folders in a backup. A lost file is nearly always there, and not among a million system files."""
    if kind in ("File History", "folder"): return [root]        # only ever holds people's own files
    return [p for up in ("", "*", os.path.join("*", "*")) for n in ("Users", "home") for p in glob.glob(os.path.join(glob.escape(root), up, n, "*"))
            if os.path.isdir(p) and not os.path.islink(p)]
def _own(kind, root, people):
    for top in people:
        for dp, dn, fn in os.walk(top, onerror=_shut):
            if kind not in ("File History", "folder"): dn[:] = [d for d in dn if dp != top or not (d.lower() in SYS or d.startswith("."))]
            for f in fn: yield os.path.join(dp, f)
def _rest(root, people):
    """Everything _own left out."""
    tops = set(people)
    for dp, dn, fn in os.walk(root, onerror=_shut):
        if dp in tops: dn[:] = [d for d in dn if d.lower() in SYS or d.startswith(".")]; continue
        for f in fn: yield os.path.join(dp, f)

def _plain(s): return unicodedata.normalize("NFC", s).casefold()      # a Mac writes "é" in two pieces, a keyboard in one
class Tick:
    """A line now and then, so a long search is not silent."""
    def __init__(self): self.n = 0; self.next = time.time() + 10
    def __call__(self, what):
        self.n += 1
        if not self.n % 500 and time.time() > self.next: say(f"  still looking: {self.n:,} files so far{what}"); self.next = time.time() + 30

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
    if OS == "Darwin": c += glob.glob("/Volumes/.timemachine/*")              # where newer Macs open a backup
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

def _target_for(kind, root, path, beside=True):
    rel = os.path.relpath(path, root)
    parts = rel.replace("\\", "/").split("/")
    if kind == "Time Machine" and len(parts) > 1: parts = parts[1:]                 # drop the volume name ("Macintosh HD - Data")
    if kind == "File History" and parts and len(parts[0]) == 1 and OS == "Windows": parts[0] = parts[0] + ":"   # "C" -> "C:"
    parts[-1] = _orig_name(parts[-1])
    dest = ("" if OS == "Windows" else "/") + os.sep.join(parts)
    if kind == "folder" or not beside or not os.path.isdir(os.path.dirname(dest)):   # a system file, or running from the rescue system: a safe folder instead
        dest = os.path.join(home(), "Restored from backup", *[p.rstrip(":") for p in parts])
    return dest

def _free_name(dest):
    base, ext = os.path.splitext(dest); stamp = time.strftime("%Y-%m-%d")
    cand = f"{base} (restored {stamp}){ext}"; n = 2
    while os.path.exists(cand): cand = f"{base} (restored {stamp} {n}){ext}"; n += 1
    return cand

def _fh_time(p):
    m = FH_STAMP.search(os.path.basename(p))
    return calendar.timegm(tuple(int(x) for x in m.groups())) if m else os.path.getmtime(p)

def _last():
    try:
        with open(MANIFEST) as f: m = json.load(f)
        return m if isinstance(m, dict) and isinstance(m.get("files"), list) else None
    except (OSError, ValueError): return None

def _manifest(files, earlier=(), when=None):
    """Written after every file, so a restore that is cut off can still be undone. earlier: the restores before this one."""
    tmp = MANIFEST + ".tmp"
    try:
        with open(tmp, "w") as f: json.dump({"when": when or time.time(), "files": [x[0] for x in files], "stat": {x[0]: x[1:] for x in files}, "earlier": list(earlier)[-20:]}, f)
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
    new = _tm_mounted() if OS == "Darwin" and not src else ""
    if new and new not in [p for _, _, p in snaps]: snaps = sorted(snaps + [("Time Machine", tm_date(new), new)], key=lambda x: -x[1])
    if before:
        try: lim = time.mktime(time.strptime(before, "%Y-%m-%d")) + 86400; snaps = [s for s in snaps if s[1] < lim or s[0] == "File History"]   # File History dates each file, not the folder
        except ValueError: say("Dates look like 2026-03-31."); return 1
    if not snaps:
        say("No backup found. Plug in the backup drive and try again.")
        if OS == "Linux": say("If you use the Backups app (Deja Dup), open it and press Restore: only that app can open its backups.")
        return 1
    NOREAD.clear(); want = _plain(words).split(); tick = Tick(); m = _last(); earlier = (m.pop("earlier", None) or []) + [m] if m else []
    for i, (kind, t, root) in enumerate(snaps, 1):
        where = f" (backup {i} of {len(snaps)})" if len(snaps) > 1 else ""; people = _people(kind, root)
        for beside in (True, False):       # people's own folders first, then everything else
            if not beside and people == [root]: break
            best = {}; n = 0; more = False
            for p in (_own(kind, root, people) if beside else _rest(root, people)):
                n += 1; tick(where)
                if n >= 2000000: break
                name = _plain(os.path.basename(p))
                if not all(w in name for w in want): continue
                k = p
                if kind == "File History":   # keep only the newest saved version of each file (from before the date asked for)
                    k = os.path.join(os.path.dirname(p), _orig_name(os.path.basename(p)))
                    if not all(w in _plain(os.path.basename(k)) for w in want): continue      # the words are only in the date it was saved
                    if before and _fh_time(p) >= lim: continue
                    if k in best and _fh_time(p) <= _fh_time(best[k]): continue
                if k not in best and len(best) >= 200: more = True; continue
                best[k] = p
            if best: break
        hits = list(best.values())
        if n >= 2000000: say(f"  (this backup is very big: only its first {n:,} files were searched)")
        if not hits: continue
        if kind == "File History": t = max(_fh_time(h) for h in hits)
        say(f"Found {'more than ' if more else ''}{len(hits)} file(s) in the {kind} backup from {time.strftime('%Y-%m-%d %H:%M', time.localtime(t))} ({ago(t)}).")
        if not beside: say("  They are programs' or system files, so the copies go into a separate folder, not back into the system.")
        done = []; bad = 0; saved = True; need = 0
        for h in hits[:100]:
            try: need += os.path.getsize(h)
            except OSError: pass
        p = os.path.dirname(_target_for(kind, root, hits[0], beside))
        while not os.path.isdir(p) and os.path.dirname(p) != p: p = os.path.dirname(p)
        try: room = shutil.disk_usage(p).free
        except OSError: room = None
        if room is not None and need + 200e6 > room:         # never fill the computer's own disk to the brim
            say(f"WARNING: they need {need/1e9:.1f} GB and only {room/1e9:.1f} GB is free, so nothing was copied. Use more words to find fewer files, or make room first."); return 1
        for h in hits[:100]:
            dest = _free_name(_target_for(kind, root, h, beside))
            try:
                mkdirs(os.path.dirname(dest)); part = dest + ".unbrick-part"
                try:
                    shutil.copy2(h, part)
                    if os.path.getsize(part) != os.path.getsize(h): raise OSError("the copy is not complete")
                    if hasattr(os, "chflags"): os.chflags(part, 0)       # a Mac file marked "Locked" could not be renamed
                    give_back(part); os.rename(part, dest)
                finally:
                    if os.path.exists(part): os.remove(part)     # our own unfinished copy
                st = os.stat(dest); done.append((dest, st.st_size, st.st_mtime)); saved = _manifest(done, earlier)
                if len(done) <= 10: say(f"  restored: {dest}")
            except OSError as e:
                bad += 1; log(f"copy {h}: {e}")
                if bad <= 10: say(f"  could not copy {os.path.basename(h)} (details in the log)")
        if len(done) > 10: say(f"  and {len(done) - 10} more")
        if len(hits) > 100: say("  (only the first 100; use more words to narrow it down)")
        if bad: say(f"  WARNING: {bad} file(s) could NOT be restored. The disk may be full, or the backup drive failing.")
        if done: say(f"Done: {len(done)} file(s) restored. " + ("Undo moves these copies into a trash folder on the stick." if saved else "The list for Undo could not be saved (is the stick full?), so delete the copies yourself if you don't want them."))
        return 1 if bad else 0
    if NOREAD:
        say(f"Nothing called '{words.strip()}' was found, but {len(NOREAD):,} folder(s) in the backup could not be opened, so it may still be there. "
            + ("Give Unbrick (or Terminal) Full Disk Access in System Settings > Privacy & Security, then try again." if OS == "Darwin" else "Try again as administrator; if it keeps happening, the backup drive may be failing.")); return 1
    say(f"No file with '{words.strip()}' in its name in the {len(snaps)} backup(s) checked. Try one word of the file's own name (not its folder, and not what is inside it)."); return 1

def undo():
    m = _last()
    if not m: say("Nothing to undo: no restore has been done from this stick."); return 0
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
        _manifest([(f, *(m.get("stat", {}).get(f) or (os.path.getsize(f), os.path.getmtime(f)))) for f in left], m.get("earlier") or [], m.get("when"))
        say(f"WARNING: {n} moved to {trash}, but {len(left)} restored copy(ies) could not be moved and are still where they were (is the stick full?). Run undo again after making room."); return 1
    os.remove(MANIFEST); before = m.get("earlier") or []
    if before:
        b = before[-1]; st = b.get("stat", {})
        _manifest([(f, *(st.get(f) or ())) for f in b.get("files", [])], before[:-1], b.get("when"))
    if n or not edited: say(f"Undone: {n} restored copy(ies) moved to {trash}" if n else "Undone: the restored copies were already gone.")
    if before: say(f"There was an earlier restore too ({ago(before[-1].get('when'))}). Undo again puts that one aside as well; leave it if you want to keep it.")
    return 0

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
    if b: say("\nYou can get files back from: " + "; ".join(f"{k} ({ago(t)})" for k, t, _ in b[:3]) + ".")
    say("\nResult: " + ["your backups look healthy.", "you have a backup, but it needs attention.", "your files are NOT safely backed up.", "could not check properly, so don't count on a backup yet."][w]
        + (" Next step: " + min(NEXT)[2] if w and NEXT else " The lines above say why." if w else ""))
    return w

def _stop(*_): raise KeyboardInterrupt      # Stop in the app: tidy up the file being copied first
if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _stop)
    try: sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt: say("Stopped."); sys.exit(130)
    except Exception as e:
        import traceback; log(traceback.format_exc())
        say(f"Something went wrong ({type(e).__name__}). Details are in {LOG}"); sys.exit(1)
