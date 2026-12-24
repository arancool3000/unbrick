#!/usr/bin/env python3
"""Unbrick printer doctor (paper printers): "my printer won't print", traced link by link, then fixed. Mac, Linux, Windows.

Printing is a chain; the doctor tests each link in order for every printer this computer knows:
  1 known     does this computer know the printer (a "print queue"), and is one of them the default?
  2 reach     can the computer reach it? USB, or its network address: answers on 631 (IPP), 9100 (raw), 80 (web page)?
              Network printers are also looked for by name (Bonjour/mDNS) to spot "the printer changed its address"
  3 printer   what does the printer itself say? asked over IPP: paper out, jam, door open, ink/toner levels
  4 queue     is the queue paused, refusing jobs, stuck on an old job, or is the print service stopped?
  5 driver    driverless (IPP Everywhere / AirPrint, recommended) or an old maker's driver?
  6 test      MODE=auto only: prints a one-page Unbrick test page and checks it left the queue
MODE=scan explains only; MODE=auto also applies the safe fixes (resume the queue, clear stuck jobs after saving
their names, restart the print service, set a default, re-add the printer driverless after backing the old one up)
and tests the chain again. "paperprinter.py undo" puts back the queue saved before the last re-add.
"""
import os, sys, re, json, time, socket, struct, platform, subprocess, shutil, ipaddress, urllib.parse, http.client

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
HERE = os.path.dirname(os.path.abspath(__file__))
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
SAVE = os.path.join(STICK, "Reports", "paperprinter")
STUCK_MIN = 10

def say(s=""): print(s, flush=True)
def how(s, seen=set()):        # once per run is enough: the chain is walked again after a fix
    if s not in seen: seen.add(s); say(f"  (How it works: {s})")
def fixed(s): say(f"  {time.strftime('%H:%M:%S')} FIXED {s}"); keep_log("FIXED " + s)
def run(cmd, t=15, env=None):
    # lpstat answers in the computer's own language; we read its English. (Macs only listen to LANG when SOFTWARE is set.)
    u = "en_US.UTF-8" if OS == "Darwin" else "C.UTF-8"; env = env or dict(os.environ, LC_ALL=u, LANG=u, LANGUAGE="", SOFTWARE="CUPS")
    try: return subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace", env=env).stdout
    except subprocess.TimeoutExpired as e:   # dns-sd / avahi browse forever: keep what they printed
        o = e.stdout or b""; return o.decode("utf-8", "replace") if isinstance(o, bytes) else o
    except Exception: return ""
def ok_run(cmd, t=30):
    try: return subprocess.run(cmd, capture_output=True, timeout=t).returncode == 0
    except Exception: return False
def keep_log(s):
    try:
        os.makedirs(SAVE, exist_ok=True)
        with open(os.path.join(SAVE, "paperprinter.log"), "a", encoding="utf-8") as f: f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + s + "\n")
    except OSError: pass
FOUND = []   # (urgency, what was found, what to do): the most urgent one ends the run
def worst(rank, what, todo): FOUND.append((rank, what, todo))
def all_at_once(fn, items):
    """[fn(x) for x in items], all at the same time: most of them only wait for something that never answers."""
    import threading
    out = [None] * len(items)
    def go(i, x):
        try: out[i] = fn(x)
        except Exception: pass
    ts = [threading.Thread(target=go, args=(i, x), daemon=True) for i, x in enumerate(items)]
    for t in ts: t.start()
    for t in ts: t.join()
    return out
def tcp(host, port, t=2.5):
    try: socket.create_connection((host, port), t).close(); return True
    except OSError: return False

# ------------------------------------------------------------------ IPP (the printer's own language, over http)
TAG_NAMES = {0x21: "integer", 0x22: "boolean", 0x23: "enum"}
def ipp_request(uri, op=0x000B, attrs=("printer-state", "printer-state-reasons", "printer-state-message", "printer-make-and-model",
                                      "printer-name", "marker-names", "marker-levels", "marker-colors", "marker-types",
                                      "printer-uuid", "printer-is-accepting-jobs", "queued-job-count", "document-format-supported"), req_id=1):
    def a(tag, name, val):
        v = val.encode(); n = name.encode()
        return bytes([tag]) + struct.pack(">H", len(n)) + n + struct.pack(">H", len(v)) + v
    b = struct.pack(">BBHI", 1, 1, op, req_id) + b"\x01"
    b += a(0x47, "attributes-charset", "utf-8") + a(0x48, "attributes-natural-language", "en") + a(0x45, "printer-uri", uri)
    for i, x in enumerate(attrs): b += a(0x44, "requested-attributes" if i == 0 else "", x)
    return b + b"\x03"

def ipp_parse(data):
    """IPP response -> (status code, {name: [values]}) for the printer attributes group (and others, merged)."""
    if len(data) < 9: raise ValueError("short IPP reply")
    _maj, _min, status, _rid = struct.unpack(">BBHI", data[:8]); i = 8; out = {}; last = None
    while i < len(data):
        tag = data[i]; i += 1
        if tag == 0x03: break
        if tag < 0x10: last = None; continue                     # a new attribute group starts
        nl = struct.unpack(">H", data[i:i + 2])[0]; i += 2; name = data[i:i + nl].decode("utf-8", "replace"); i += nl
        vl = struct.unpack(">H", data[i:i + 2])[0]; i += 2; raw = data[i:i + vl]; i += vl
        if tag in (0x21, 0x23): val = struct.unpack(">i", raw)[0] if vl == 4 else None
        elif tag == 0x22: val = bool(raw[0]) if raw else False
        elif tag in (0x10, 0x12, 0x13): val = None              # unsupported / unknown / no-value
        else: val = raw.decode("utf-8", "replace")
        if name: last = name; out.setdefault(name, []).append(val)
        elif last: out[last].append(val)                          # extra value of a 1setOf attribute
    return status, out

def ipp_get(host, port=631, path="/ipp/print", t=5, tls=False):
    uri = f"{'ipps' if tls else 'ipp'}://{host}:{port}{path}"
    conn = (http.client.HTTPSConnection(host, port, timeout=t, context=__import__("ssl")._create_unverified_context())
            if tls else http.client.HTTPConnection(host, port, timeout=t))
    try:
        conn.request("POST", path, ipp_request(uri), {"Content-Type": "application/ipp"})
        r = conn.getresponse(); body = r.read()
        if r.status != 200: raise OSError(f"http {r.status}")
        return ipp_parse(body)
    finally: conn.close()

def ask_printer(host, port=631, path=None):
    """Try the usual IPP addresses; only reads, never changes the printer."""
    if not tcp(host, port): return None      # nothing there: don't wait for every address in turn
    end = time.time() + 15
    for p in ([path] if path else []) + ["/ipp/print", "/ipp", "/", "/ipp/printer", "/printer"]:
        for tls in (False, True):
            if time.time() > end: return None                   # it takes the call but never answers
            try:
                st, at = ipp_get(host, port, p, tls=tls)
                if st < 0x0400 and at.get("printer-state"): return at
            except Exception: continue
    return None

STATES = {3: "ready (idle)", 4: "printing", 5: "stopped"}
REASONS = {   # what the printer says -> plain English. Suffixes -report / -warning / -error only say how serious.
    "none": "", "media-empty": "out of paper: load paper in the tray it uses",
    "media-needed": "wants paper (maybe a different size than is loaded)", "media-low": "paper is running low",
    "media-jam": "paper jam: open the doors the screen shows and pull the sheet out gently, in the direction it travels",
    "door-open": "a door or cover is open: close it until it clicks", "cover-open": "a cover is open: close it until it clicks",
    "input-tray-missing": "a paper tray is pulled out: push it all the way in", "output-tray-missing": "the output tray is missing",
    "output-area-full": "the output tray is full: take the printed pages away",
    "toner-low": "toner is low: prints may get faint; order a cartridge", "toner-empty": "toner is empty: replace the cartridge",
    "marker-supply-low": "ink or toner is low", "marker-supply-empty": "an ink or toner cartridge is empty: replace it",
    "marker-waste-almost-full": "the waste ink/toner box is nearly full", "marker-waste-full": "the waste ink/toner box is full: replace it (or the printer refuses to print)",
    "developer-low": "the developer unit is low", "opc-near-eol": "the drum is near the end of its life", "opc-life-over": "the drum is worn out: replace it",
    "fuser-over-temp": "the fuser is too hot: switch off for 30 minutes", "fuser-under-temp": "the fuser isn't heating: switch off and on; if it stays, it needs service",
    "offline": "the printer is offline: check its screen, switch it off and on", "paused": "the printer itself is paused (resume it on its screen)",
    "shutdown": "the printer is shutting down", "connecting-to-device": "the computer is still trying to reach it",
    "spool-area-full": "the printer's memory is full: cancel jobs and switch it off and on",
    "interpreter-resource-unavailable": "the printer can't read the job (wrong driver?)", "moving-to-paused": "the printer is pausing",
    "cups-missing-filter": "this computer lacks the program its driver needs: re-add the printer driverless",
    "cups-insecure-filter": "the driver's program failed a security check: re-add the printer driverless",
    "cups-waiting-for-job-completed": "", "other": "the printer reports a problem (look at its screen)",
}
def explain_reason(r):
    base = re.sub(r"-(report|warning|error)$", "", r or "")
    sev = "error" if r.endswith("-error") or r == base and base in ("media-empty", "media-jam", "door-open", "cover-open", "toner-empty", "marker-supply-empty", "marker-waste-full", "offline") else "warning"
    txt = REASONS.get(base)
    if txt is None: txt = f"the printer says '{base}'"
    return base, sev, txt

def describe_printer(at):
    """Turns IPP attributes into lines + 'blocking' flag."""
    lines = []; blocking = False
    st = (at.get("printer-state") or [None])[0]
    lines.append(f"printer says it is {STATES.get(st, 'in an unknown state')}"
                 + (f": {at['printer-state-message'][0]}" if (at.get("printer-state-message") or [''])[0] else ""))
    for r in at.get("printer-state-reasons") or []:
        base, sev, txt = explain_reason(r or "none")
        if not txt: continue
        if sev == "error": blocking = True
        lines.append(("PROBLEM " if sev == "error" else "NOTE ") + txt)
    names = at.get("marker-names") or []; levels = at.get("marker-levels") or []; types = at.get("marker-types") or []
    for i, (n, lv) in enumerate(zip(names, levels)):
        if "waste" in f"{n} {types[i] if i < len(types) else ''}".lower() and lv is not None and lv >= 0: lines.append(f"{n}: {lv}%"); continue   # a waste box: 0% isn't "empty, replace"
        if lv is None or lv < 0: lines.append(f"{n}: level unknown" if lv in (-2, None) else f"{n}: ok (not measured)")
        elif lv <= 5: lines.append(f"NOTE {n}: {lv}% (empty or nearly, replace it when prints fade)")
        elif lv <= 15: lines.append(f"NOTE {n}: {lv}% (low, order a spare)")
        else: lines.append(f"{n}: {lv}%")
    if st == 5: blocking = True
    return lines, blocking

# ------------------------------------------------------------------ finding printers (step 1 / 2)
def uri_host(uri):
    """(kind, host, port, path) from a queue's device address."""
    u = urllib.parse.urlparse(uri or "")
    s = u.scheme.lower()
    if s == "ippusb" or s in ("usb", "parallel", "serial", "hp"): return "usb", None, None, None
    if s in ("dnssd", "mdns") or "._tcp" in (u.netloc or ""): return "bonjour", urllib.parse.unquote(u.netloc), None, None
    if not u.hostname: return "other", None, None, None
    port = u.port or {"ipp": 631, "ipps": 631, "socket": 9100, "lpd": 515, "http": 80, "https": 443}.get(s)
    return "network", u.hostname, port, (u.path or "/ipp/print") if s in ("ipp", "ipps", "http", "https") else None

def is_ip(h):
    try: ipaddress.ip_address(h); return True
    except Exception: return False

SERVICES = ("_ipp._tcp", "_ipps._tcp", "_pdl-datastream._tcp", "_printer._tcp")   # IPP, secure IPP, raw 9100, LPD
def browse_mdns(secs=4):
    """Printers announcing themselves on the network: [{name, host, ip, port, rp, ty, uuid}]. Read-only."""
    found = []
    if OS == "Linux" and shutil.which("avahi-browse"):
        for svc, o in zip(SERVICES, all_at_once(lambda v: run(["avahi-browse", "-rtp", v], secs + 6), SERVICES)):
            for ln in (o or "").splitlines():
                p = ln.split(";")
                if len(p) >= 10 and p[0] == "=" and p[2] == "IPv4": found.append(parse_txt(p[3], p[6], p[7], p[8] if svc == "_ipp._tcp" else 631, p[9]))
    elif OS == "Darwin" and shutil.which("dns-sd"):
        names = {}
        for o in all_at_once(lambda v: run(["dns-sd", "-B", v, "local."], secs), SERVICES):
            for ln in (o or "").splitlines():
                m = re.search(r"\s(Add)\s+\d+\s+\d+\s+\S+\s+(_[a-z-]+\._tcp)\.\s+(.+)$", ln)
                if m: names.setdefault(m.group(3).strip(), m.group(2))      # one look per printer, by its best service
        def look(it):
            name, svc = it; out = run(["dns-sd", "-L", name, svc, "local."], 3)
            m = re.search(r"can be reached at (\S+?)\.?:(\d+)", out)
            if not m: return None
            host = m.group(1); kv = re.findall(r"(\w+)=((?:\\.|[^\s\\])*)", out.split("reached at", 1)[1])      # dns-sd writes a space inside a value as "\ "
            txt = " ".join('"%s=%s"' % (k, re.sub(r"\\(.)", r"\1", v).replace('"', "")) for k, v in kv)
            try: ip = socket.gethostbyname(host)
            except OSError: ip = ""
            return parse_txt(name, host, ip, m.group(2) if svc == "_ipp._tcp" else 631, txt)
        found = [f for f in all_at_once(look, sorted(names.items())) if f]
    elif OS == "Windows":
        for p in ps_json(PS_PORTS) or []:
            if p.get("Host"): found.append({"name": p.get("Name", ""), "host": p["Host"], "ip": p["Host"], "port": 631, "rp": "ipp/print", "ty": "", "uuid": ""})
    seen = {}; [seen.setdefault((f["name"], f["ip"]), f) for f in found]
    return list(seen.values())

def parse_txt(name, host, ip, port, txt):
    kv = dict(re.findall(r'"?(\w+)=([^"]*)"?', txt))
    return {"name": re.sub(r"\\032", " ", name), "host": host, "ip": ip, "port": int(port or 631), "rp": kv.get("rp", "ipp/print"),
            "ty": kv.get("ty", ""), "uuid": kv.get("UUID", kv.get("uuid", "")).lower()}

def norm(s): return re.sub(r"[^a-z0-9]", "", (s or "").lower())
def match_discovered(q, found):
    """The announced printer that is this queue (same uuid, or same model/name)."""
    for f in found:
        if q.get("uuid") and f["uuid"] and f["uuid"] in q["uuid"]: return f
    keys = [norm(q["name"]), norm(q.get("model", "")), norm(q.get("bonjour", ""))]
    for f in found:
        fk = [norm(f["name"]), norm(f["ty"])]
        if any(k and len(k) > 4 and any(k in x or (x and x in k and len(x) > 4) for x in fk) for k in keys): return f
    return None

# ---- Mac / Linux (CUPS)
def cups_queues():
    p = run(["lpstat", "-p"]); v = run(["lpstat", "-v"]); a = run(["lpstat", "-a"]); d = run(["lpstat", "-d"])
    qs = {}
    for blk in re.split(r"\n(?=printer )", p):
        m = re.match(r"printer (\S+) (.*)", blk, re.S)
        if not m: continue
        nm, rest = m.group(1), m.group(2)
        qs[nm] = {"name": nm, "enabled": "disabled" not in rest.split("\n")[0], "printing": "now printing" in rest.split("\n")[0], "why": rest.split("\n", 1)[1].strip() if "\n" in rest else ""}
    for m in re.finditer(r"device for (\S+): (\S+)", v):
        if m.group(1) in qs: qs[m.group(1)]["uri"] = m.group(2)
    for m in re.finditer(r"^(\S+) (not )?accepting", a, re.M):
        if m.group(1) in qs: qs[m.group(1)]["accepting"] = not m.group(2)
    dm = re.search(r"destination: (\S+)", d); default = dm.group(1) if dm else None
    for q in qs.values():
        q.setdefault("accepting", True); q.setdefault("uri", "")
        opts = run(["lpoptions", "-p", q["name"]])
        mm = re.search(r"printer-make-and-model='([^']*)'|printer-make-and-model=(\S+)", opts)
        q["model"] = (mm.group(1) or mm.group(2)) if mm else ""
        mu = re.search(r"uuid=([0-9a-f-]{36})", q["uri"] + opts, re.I); q["uuid"] = mu.group(1).lower() if mu else ""
        q["default"] = q["name"] == default; q["virtual"] = q["uri"].startswith("cups-pdf")
    return list(qs.values()), default

def cups_jobs():
    """[(job-id, queue, seconds old)] waiting jobs."""
    out = []
    for ln in run(["lpstat", "-o"]).splitlines():
        m = re.match(r"(\S+)-(\d+)\s+\S+\s+\d+\s+(.+)$", ln)
        if not m: continue
        age = 0
        for fmt in ("%a %d %b %H:%M:%S %Y", "%a %b %d %H:%M:%S %Y", "%a %d %b %Y %I:%M:%S %p %Z", "%a %d %b %Y %H:%M:%S %Z", "%a %d %b %Y %H:%M:%S"):
            try: age = time.time() - time.mktime(time.strptime(m.group(3).strip(), fmt)); break
            except ValueError: continue
        out.append((m.group(2), m.group(1), age, ln.strip()))
    return out

def cups_running():
    return bool(re.search(r"scheduler is running", run(["lpstat", "-r"])))

def is_driverless(q):
    t = (q.get("model", "") + " " + q.get("uri", "")).lower()
    return any(w in t for w in ("ipp everywhere", "airprint", "driverless", "ippusb", "everywhere"))

# ---- Windows (PowerShell 5.1; names travel in environment variables, never inside the script text)
PS_STATE = r"""
$ErrorActionPreference = 'SilentlyContinue'
$def = (Get-CimInstance Win32_Printer -Filter 'Default=True').Name
$ports = @{}; Get-PrinterPort | ForEach-Object { $ports[$_.Name] = $_ }
$pr = @(Get-Printer | ForEach-Object {
  $p = $ports[$_.PortName]
  [pscustomobject]@{ Name = $_.Name; Driver = $_.DriverName; Port = $_.PortName; Status = [string]$_.PrinterStatus;
    Host = if ($p) { [string]$p.PrinterHostAddress } else { '' }; PortDesc = if ($p) { [string]$p.Description } else { '' };
    Shared = [bool]$_.Shared; Default = ($_.Name -eq $def); Type = [string]$_.Type;
    Jobs = @(Get-PrintJob -PrinterName $_.Name | ForEach-Object { [pscustomobject]@{ Id = $_.Id; Doc = [string]$_.DocumentName; Status = [string]$_.JobStatus; Submitted = $_.SubmittedTime.ToString('o') } }) }
})
$sp = Get-Service Spooler
$files = @(Get-ChildItem "$env:windir\System32\spool\PRINTERS" -File)
[pscustomobject]@{ Printers = $pr; Default = $def; Spooler = [string]$sp.Status; SpoolFiles = $files.Count;
  OldSpoolFiles = @($files | Where-Object { $_.LastWriteTime -lt (Get-Date).AddMinutes(-10) }).Count } | ConvertTo-Json -Depth 5
"""
PS_PORTS = r"""
$ErrorActionPreference = 'SilentlyContinue'
@(Get-PrinterPort | Where-Object { $_.PrinterHostAddress -or $_.Description -match 'WSD' } | ForEach-Object {
  [pscustomobject]@{ Name = $_.Name; Host = [string]$_.PrinterHostAddress; Desc = [string]$_.Description } }) | ConvertTo-Json -Depth 3
"""
PS_FIX = {
    "resume": r"$ErrorActionPreference='Stop'; $n=$env:UNB_PRINTER; Get-CimInstance Win32_Printer | Where-Object { $_.Name -eq $n } | Invoke-CimMethod -MethodName Resume | Out-Null",
    "default": r"$ErrorActionPreference='Stop'; $n=$env:UNB_PRINTER; Get-CimInstance Win32_Printer | Where-Object { $_.Name -eq $n } | Invoke-CimMethod -MethodName SetDefaultPrinter | Out-Null",
    "clear": r"""$ErrorActionPreference='Stop'; $n=$env:UNB_PRINTER; $ids=@($env:UNB_JOBS -split ',')
Get-PrintJob -PrinterName $n | Where-Object { $ids -contains [string]$_.Id } | ForEach-Object { Remove-PrintJob -InputObject $_ }""",
    "start": "$ErrorActionPreference='Stop'; Start-Service Spooler",
    "spooler": r"""$ErrorActionPreference='Stop'
Stop-Service Spooler -Force
Get-ChildItem "$env:windir\System32\spool\PRINTERS" -File | Where-Object { $_.LastWriteTime -lt (Get-Date).AddMinutes(-10) } | Remove-Item -Force
Start-Service Spooler""",
    "backup": r"""$ErrorActionPreference='Stop'; $n=$env:UNB_PRINTER
$p = Get-Printer -Name $n; $port = Get-PrinterPort -Name $p.PortName
[pscustomobject]@{ Name = $p.Name; Driver = $p.DriverName; Port = $p.PortName; Host = [string]$port.PrinterHostAddress;
  PortNumber = [int]$port.PortNumber; Shared = [bool]$p.Shared; Location = [string]$p.Location; Comment = [string]$p.Comment } | ConvertTo-Json""",
    "readd": r"""$ErrorActionPreference='Stop'; $n=$env:UNB_PRINTER; $url=$env:UNB_URL
$tmp = "$n (Unbrick)"
if (-not (Get-PrinterPort -Name $url -ErrorAction SilentlyContinue)) { try { Add-PrinterPort -Name $url } catch { } }
Add-Printer -Name $tmp -DriverName 'Microsoft IPP Class Driver' -PortName $url
Remove-Printer -Name $n
Rename-Printer -Name $tmp -NewName $n""",
    "restore": r"""$ErrorActionPreference='Stop'; $b = $env:UNB_BACKUP | ConvertFrom-Json
Get-PrinterDriver -Name $b.Driver | Out-Null
if (-not (Get-PrinterPort -Name $b.Port -ErrorAction SilentlyContinue)) {
  if ($b.Host) { Add-PrinterPort -Name $b.Port -PrinterHostAddress $b.Host -PortNumber $b.PortNumber } }
$tmp = "$($b.Name) (Unbrick)"
Add-Printer -Name $tmp -DriverName $b.Driver -PortName $b.Port
if (Get-Printer -Name $b.Name -ErrorAction SilentlyContinue) { Remove-Printer -Name $b.Name }
Rename-Printer -Name $tmp -NewName $b.Name
if ($b.Location) { Set-Printer -Name $b.Name -Location $b.Location }
if ($b.Comment) { Set-Printer -Name $b.Name -Comment $b.Comment }
if ($b.Shared) { Set-Printer -Name $b.Name -Shared $true }""",
    "testpage": r"""$ErrorActionPreference='Stop'; $n=$env:UNB_PRINTER
Get-CimInstance Win32_Printer | Where-Object { $_.Name -eq $n } | Invoke-CimMethod -MethodName PrintTestPage | Out-Null""",
}
def ps_run(script, env_add=None, t=60):
    env = dict(os.environ, **(env_add or {}))
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script], capture_output=True, text=True, timeout=t, env=env, errors="replace")
        return r.returncode == 0, r.stdout
    except Exception: return False, ""
def ps_json(script, env_add=None):
    okk, out = ps_run(script, env_add)
    try: j = json.loads(out) if out.strip() else None
    except ValueError: return None
    return j

def win_state():
    j = ps_json(PS_STATE) or {}
    prs = j.get("Printers") or []
    if isinstance(prs, dict): prs = [prs]
    qs = []
    for p in prs:
        host = p.get("Host") or ""; port = p.get("Port") or ""
        if re.match(r"https?://", port): kind, h, pt, path = uri_host(port)       # IPP port named by its URL
        elif host: kind, h, pt, path = "network", host, 9100, None
        elif port.upper().startswith("USB") or "usb" in (p.get("PortDesc") or "").lower(): kind, h, pt, path = "usb", None, None, None
        elif port.upper().startswith("WSD") or "wsd" in (p.get("PortDesc") or "").lower(): kind, h, pt, path = "wsd", None, None, None
        else: kind, h, pt, path = "other", None, None, None
        jobs = p.get("Jobs") or []
        if isinstance(jobs, dict): jobs = [jobs]
        qs.append({"name": p.get("Name"), "model": p.get("Driver") or "", "uri": port, "kind": kind, "host": h, "port": pt, "path": path,
                   "enabled": not re.search(r"paused|offline|error", p.get("Status") or "", re.I), "status": p.get("Status") or "",
                   "accepting": True, "default": bool(p.get("Default")), "jobs": jobs, "uuid": "", "shared": p.get("Type") == "Connection", "virtual":
                   bool(re.search(r"PDF|XPS|OneNote|Fax|Send To", (p.get("Name") or "") + (p.get("Driver") or ""), re.I))})
    return qs, j

def usb_devices():
    if OS == "Darwin": return run(["system_profiler", "SPUSBDataType"], 30) + run(["system_profiler", "SPUSBHostDataType"], 30)   # macOS 26 renamed it
    if OS == "Linux": return run(["lsusb"])
    return ps_run("Get-PnpDevice -Class Printer,USB -PresentOnly | ForEach-Object { $_.FriendlyName }")[1]

# ------------------------------------------------------------------ fixes
RUN = []   # backups made in this run, oldest first
def backup_queue(q):
    """Saves everything needed to put the queue back exactly. Returns the backup path."""
    os.makedirs(SAVE, exist_ok=True)
    b = {"name": q["name"], "uri": q.get("uri", ""), "model": q.get("model", ""), "default": q.get("default", False), "os": OS, "time": time.time()}
    if OS == "Windows":
        okk, out = ps_run(PS_FIX["backup"], {"UNB_PRINTER": q["name"]})
        if not okk: return None
        b["windows"] = json.loads(out)
    else:
        for old in RUN:      # already changed once in this run: the first copy is the one worth putting back
            with open(old, encoding="utf-8") as f:
                if json.load(f)["name"] == q["name"]: return old
        ppd = f"/etc/cups/ppd/{q['name']}.ppd"
        if os.path.isfile(ppd):
            dst = os.path.join(SAVE, f"{q['name']}-{int(time.time())}.ppd")
            try: shutil.copyfile(ppd, dst); b["ppd"] = dst
            except OSError: return None
        elif not is_driverless(q): b["raw"] = True
        b["options"] = run(["lpoptions", "-p", q["name"], "-l"])
    path = os.path.join(SAVE, f"queue-{re.sub(r'[^A-Za-z0-9_.-]', '_', q['name'])}-{int(time.time())}.json")
    with open(path, "w", encoding="utf-8") as f: json.dump(b, f, indent=1)
    RUN.append(path)
    with open(os.path.join(SAVE, "last-readd.json"), "w", encoding="utf-8") as f: json.dump({"backup": path, "all": RUN}, f)
    return path

def readd_driverless(q, ipp_url):
    try: bk = backup_queue(q)
    except (OSError, ValueError): bk = None        # full or read-only stick: no backup, no change
    if not bk: say("  couldn't save the old printer settings, so it was NOT re-added."); return False
    say(f"  old printer settings saved to {bk} (Undo puts them back)")
    if OS == "Windows":
        okk = ps_run(PS_FIX["readd"], {"UNB_PRINTER": q["name"], "UNB_URL": ipp_url.replace("ipp://", "http://", 1)}, 120)[0]
        if okk and q.get("default"): ps_run(PS_FIX["default"], {"UNB_PRINTER": q["name"]})
    else:
        okk = ok_run(["lpadmin", "-p", q["name"], "-E", "-v", ipp_url, "-m", "everywhere"], 90)
        if okk and q.get("default"): ok_run(["lpadmin", "-d", q["name"]])
    if okk: fixed(f"re-added '{q['name']}' driverless at {ipp_url}")
    else: say("  re-adding failed (it needs administrator rights). The old printer was left in place.")
    return okk

def undo():
    try:
        with open(os.path.join(SAVE, "last-readd.json"), encoding="utf-8") as f: j = json.load(f)
        bks = []
        for p in j.get("all") or [j["backup"]]:
            with open(p, encoding="utf-8") as f: bks.append((p, json.load(f)))
    except Exception: say("Nothing to undo: the printer doctor hasn't re-added a printer from this stick."); return 1
    bad = [bk for bk, b in reversed(bks) if undo_one(bk, b)]
    if not bad: os.remove(os.path.join(SAVE, "last-readd.json"))
    return 1 if bad else 0

def undo_one(bk, b):
    if b.get("os", OS) != OS: say(f"Printer '{b['name']}' was changed on another computer. Run Undo there."); return 1
    say(f"Putting back printer '{b['name']}' as it was ({time.ctime(b['time'])}).")
    if OS == "Windows":
        okk = ps_run(PS_FIX["restore"], {"UNB_BACKUP": json.dumps(b["windows"])}, 120)[0]
        if okk and b.get("default"): ps_run(PS_FIX["default"], {"UNB_PRINTER": b["name"]})
    elif b.get("ppd") and not os.path.isfile(b["ppd"]): okk = False      # its saved driver file is gone
    else:
        cmd = ["lpadmin", "-p", b["name"], "-E", "-v", b["uri"]]
        cmd += ["-P", b["ppd"]] if b.get("ppd") else ["-m", "raw"] if b.get("raw") else ["-m", "everywhere"]
        okk = ok_run(cmd, 90)
        if okk and b.get("default"): ok_run(["lpadmin", "-d", b["name"]])
    say("Done: the old printer is back." if okk else "Couldn't put it back (needs administrator rights). The saved settings are in " + bk)
    if okk: keep_log("UNDO restored " + b["name"])
    return 0 if okk else 1

def test_pdf():
    """A one-page PDF with a few lines of text, made by hand so nothing extra is needed."""
    lines = ["Unbrick printer doctor - test page", time.strftime("%Y-%m-%d %H:%M"), "",
             "If you can read this, the computer, the queue, the driver and the printer all work.",
             "Black bar below should be solid; gaps mean a clogged nozzle or worn drum:"]
    txt = "BT /F1 16 Tf 60 760 Td 20 TL " + " ".join(f"({l.replace('(', '[').replace(')', ']')}) '" for l in lines) + " ET 60 600 480 30 re f"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(txt)} >>\nstream\n{txt}\nendstream", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out = b"%PDF-1.4\n"; offs = []
    for i, o in enumerate(objs, 1): offs.append(len(out)); out += f"{i} 0 obj\n{o}\nendobj\n".encode("latin-1")
    x = len(out); out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offs)
    return out + f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n".encode()

# ------------------------------------------------------------------ the chain
def chain(fix):
    problems = 0; changed = False; FOUND.clear(); press = "" if fix else "press Fix to "
    say("[1/6] Does this computer know the printer?")
    if OS == "Windows":
        qs, wst = win_state(); default = wst.get("Default")
        if not wst: say("  Windows didn't answer (PowerShell is blocked or too slow), so the printers could NOT be checked."); worst(0, "Windows didn't answer, so nothing was checked", "restart the PC and try again"); return False
        if wst.get("Spooler") and wst["Spooler"].lower() != "running":      # with it stopped Windows lists no printers at all
            say(f"  BROKEN: the Windows print service (Spooler) is {wst['Spooler'].lower()}, so nothing can print.")
            if fix:
                ps_run(PS_FIX["start"], t=90)
                if (win_state()[1].get("Spooler") or "").lower() == "running": fixed("started the print service"); return None
                worst(0, "the Windows print service won't start, so nothing can print", "run Unbrick as administrator and try again, or ask whoever looks after this PC")
                say("  It wouldn't start. If someone switched it off on purpose (some companies do, for security), ask them; otherwise run Unbrick as administrator.")
            else: worst(0, "the Windows print service is stopped, so nothing can print", "press Fix to start it")
            return False
    else:
        if not shutil.which("lpstat"):
            say("  BROKEN: no printing system (CUPS) is installed here."); worst(0, "this computer has no printing system", "install the package called cups, then add your printer"); return False
        if not cups_running():
            say("  BROKEN: the print service (CUPS) isn't running, so nothing can print.")
            how("every print goes to the print service first, which hands it to the printer.")
            if fix:
                if OS == "Darwin": ok_run(["launchctl", "kickstart", "-k", "system/org.cups.cupsd"])
                else: ok_run(["systemctl", "restart", "cups"])
                time.sleep(3)
                if cups_running(): fixed("restarted the print service"); return None
            worst(0, "the print service isn't running, so nothing can print", "restart the computer and try again" if fix else "press Fix to restart it"); return False
        qs, default = cups_queues()
    real = [q for q in qs if not q.get("virtual")]
    if not real:
        say("  BROKEN: no printer is set up on this computer.")
        say("  Looking for printers on the network; up to 10 seconds ...")
        near = browse_mdns()
        for f in near[:10]: say(f"    on the network: {f['name']} at {f['ip'] or f['host']}")
        worst(0, "no printer is set up on this computer", ("switch the printer on and add it" if not near else f"add '{near[0]['name']}'" if len(near) == 1 else "add your printer from the list above")
              + (" in System Settings > Printers & Scanners" if OS == "Darwin" else " in Settings > Bluetooth & devices > Printers & scanners" if OS == "Windows" else " in the Printers settings")); return False
    for q in real: say(f"  - {q['name']}{'  (default)' if q.get('default') else ''}")
    if not default:
        say("  NOTE no default printer is set, so apps may ask which printer to use.")
        how("apps send to the 'default' printer unless you pick one in the print window.")
        if fix and len(real) > 1: say("  There is more than one printer, so Unbrick doesn't guess: choose the default in the printer settings.")
        elif fix:
            pick = real[0]["name"]
            okk = ps_run(PS_FIX["default"], {"UNB_PRINTER": pick})[0] if OS == "Windows" else ok_run(["lpadmin", "-d", pick])
            if okk: fixed(f"made '{pick}' the default printer"); changed = True
    elif any(q["name"] == default and q.get("virtual") for q in qs):
        say(f"  NOTE the default printer is '{default}', which saves a file and never prints on paper.")
        worst(20, f"nothing is broken here, but apps send to '{default}', which only saves files", f"choose '{real[0]['name']}' in the print window, or make it the default in the printer settings")
    else: say(f"  ok: default printer is '{default}'")

    found = None; usb = None
    for q in sorted(real, key=lambda x: not x.get("default")):          # the one people print to comes first
        at_ = 1 if q.get("default") or len(real) == 1 else 10; nm = q["name"]
        say(""); say(f"=== {q['name']} ===")
        if OS != "Windows": q["kind"], q["host"], q["port"], q["path"] = uri_host(q["uri"])
        if q["kind"] == "bonjour": q["bonjour"] = q["host"]

        say("[2/6] Can the computer reach it?")
        at = None; addr = None
        if q["kind"] == "usb":
            usb = usb_devices() if usb is None else usb; words = [w for w in re.findall(r"[A-Za-z]{2,}", q["model"] + " " + urllib.parse.unquote(q.get("uri", ""))) if w.lower() not in ("usb", "series", "serial", "printer", "ippusb", "local", "tcp", "uuid", "ipp", "driverless", "everywhere", "cups", "foomatic", "ppd", "pcl", "ps", "for", "of", "the")]
            if not usb.strip(): words = []; say("  (couldn't read the list of USB devices, so this isn't proof it's plugged in)")
            if words and not any(w.lower() in usb.lower() for w in words[:5]):
                say("  PROBLEM it's a USB printer and it doesn't seem to be plugged in or switched on (not in the list of USB devices)."); problems += 1
                say("  Switch it on, check both ends of the cable, try another USB port (not a hub).")
                worst(at_, f"'{nm}' isn't plugged in or switched on", "switch it on and check both ends of its USB cable"); continue
            say("  ok: connected by USB" + (" (seen on the USB bus)" if words else ""))
        elif q["kind"] in ("bonjour", "wsd"):
            if found is None: say("  Looking for it on the network; up to 10 seconds ..."); found = browse_mdns()
            f = match_discovered(q, found)
            if f: addr = f["ip"] or f["host"]; say(f"  ok: it announces itself on the network at {addr}"); q["disc"] = f
            elif q["kind"] == "wsd": say("  network printer found by Windows (WSD); its address isn't shown, so it's checked through Windows only")
            else:
                say("  PROBLEM it's found by name on the network, and nothing with that name answers right now."); problems += 1
                how("the printer announces its name (Bonjour/mDNS); silence means it's off, asleep, or on another Wi-Fi network.")
                say("  Switch it on, wake it, and check it's on the same Wi-Fi as this computer (its screen shows the network name).")
                if OS == "Darwin": say("  On a newer Mac, also allow Unbrick in System Settings > Privacy & Security > Local Network.")
                worst(at_, f"'{nm}' isn't answering on the network", "switch it on, wake it, and check it's on the same Wi-Fi as this computer"); continue
        elif q["kind"] == "network":
            addr = q["host"]; ports = [p for p in dict.fromkeys((q["port"], 631, 9100, 80)) if p]; opened = [p for p, up in zip(ports, all_at_once(lambda p: tcp(addr, p), ports)) if up]
            if opened: say(f"  ok: the printer at {addr} answers")
            else:
                say(f"  PROBLEM nothing answers at {addr}."); problems += 1
                how("the computer remembers a number (IP address) for the printer; routers hand out new numbers after a restart, so the printer may now live elsewhere.")
                if found is None: say("  Looking for it on the network; up to 10 seconds ..."); found = browse_mdns()
                f = match_discovered(q, found)
                same = {x["ip"] or x["host"] for x in found if match_discovered(q, [x])}
                sure = bool(f and q.get("uuid") and f["uuid"] and f["uuid"] in q["uuid"])
                if f and not sure and len(same) > 1:
                    say(f"  {len(same)} printers like this one answer on the network ({', '.join(sorted(same)[:10])}), so Unbrick won't guess which is yours. Check the address on the printer's screen and add it by hand.")
                    worst(at_, f"'{nm}' no longer answers at {addr}, and more than one printer like it is on the network", "read the address on your printer's own screen and add the printer again with it")
                elif f and (f["ip"] or f["host"]) != addr:
                    new = f["ip"] or f["host"]; url = f"ipp://{new}:{f['port']}/{f['rp'] or 'ipp/print'}"
                    say(f"  FOUND it: the printer changed its address, it's now at {new} (the classic cause).")
                    if not sure: say("  (Matched by its name. If someone near you has the same model, check the address on your printer's own screen first.)")
                    say("  Lasting fix: reserve its address in the router (\"DHCP reservation\"), so it can't move again.")
                    if fix and readd_driverless(q, url): changed = True
                    elif not fix: say("  Fix re-adds it at the new address, saving the old settings first.")
                    if not changed: worst(at_, f"'{nm}' has moved to a new network address ({new})", "press Fix to connect it again" if not fix else "run Unbrick as administrator and press Fix again")
                else:
                    worst(at_, f"'{nm}' isn't answering on the network", "switch it on and check on its screen that it's joined to the same Wi-Fi as this computer")
                    say("  Switch it on and check its screen for its network address; if it's on Wi-Fi, check it's joined.")
                    if found: say("  Printers that answered on the network: " + ", ".join(f"{x['name']} ({x['ip'] or x['host']})" for x in found[:10]) + (f" and {len(found) - 10} more" if len(found) > 10 else ""))
                continue
        else: say(f"  connected through '{q.get('uri', '?')}', which this check can't test directly")

        say("[3/6] What does the printer say?"); blocking = False
        if addr:
            d = q.get("disc") or {}
            at = ask_printer(addr, d.get("port") or (q["port"] if q.get("path") else 631), ("/" + d["rp"]) if d.get("rp") else q.get("path"))
        if at:
            lines, blocking = describe_printer(at)
            for ln in lines: say("  " + ln)
            if blocking:
                problems += 1; say("  That has to be fixed at the printer itself; the computer can't do it.")
                msg = (at.get("printer-state-message") or [""])[0]
                why = next((l[8:] for l in lines if l.startswith("PROBLEM ")), f"it says '{msg}'" if msg else "it has stopped: look at its own screen for the reason"); why, _, act = why.partition(": ")
                worst(at_ + 1, f"'{nm}' needs a hand: {why}", (act or "sort that out at the printer") + ", then print again")
        else: say("  the printer doesn't answer status questions here (USB, or an older model); check its own screen for messages")

        say("[4/6] The print queue")
        if OS == "Windows":
            jobs = q.get("jobs") or []
            stuck = [j for j in jobs if re.search(r"error|blocked|deleting", j.get("Status") or "", re.I)
                     or age_s(j.get("Submitted")) > STUCK_MIN * 60 and not re.search(r"paused|printing", j.get("Status") or "", re.I)]    # paused = someone holds it on purpose
            paused = "paused" in q["status"].lower()
            if not q["enabled"] and not paused: say(f"  PROBLEM Windows marks this printer '{q['status']}': check that it's on, connected and shows no error."); problems += 1; worst(at_ + 1, f"Windows says '{nm}' is {q['status'].lower()}", "check it's switched on and connected, and look at its screen for an error")
            spool_bad = (wst.get("OldSpoolFiles") or 0) > 0 and not any(x.get("jobs") for x in qs)    # never while any printer still has jobs: those files are the jobs
            jl = [(j.get("Id"), j.get("Doc")) for j in stuck]
        else:
            jobs = [j for j in cups_jobs() if j[1] == q["name"]]
            stuck = [j for j in jobs if j[2] > STUCK_MIN * 60]; paused = not q["enabled"] or not q["accepting"]; spool_bad = False
            jl = [(j[0], j[3]) for j in stuck]
        if stuck and ((at or {}).get("printer-state") or [0])[0] == 4 and not paused and not (OS == "Windows" and any(re.search("error|blocked", j.get("Status") or "", re.I) for j in stuck)):
            say(f"  ok: the printer is printing right now, so its {len(stuck)} older job(s) are left alone"); stuck = []; jl = []
        if stuck and blocking:        # out of paper or jammed: the documents aren't the fault, and cancelling them would lose them
            say(f"  {len(stuck)} older job(s) are waiting for that; they are left alone and should print once the printer is ready"); stuck = []; jl = []
        if paused:
            say(f"  PROBLEM the queue is {'paused' if not q['enabled'] else 'refusing new jobs'}" + (f": {q.get('why') or q.get('status')}" if q.get("why") or q.get("status") else "")); problems += 1
            worst(at_ + 2, f"printing to '{nm}' is paused", (press + "start it again") if not fix else "sort out what the printer's own screen says, then press Fix again")
        if stuck:
            say(f"  PROBLEM {len(stuck)} job(s) stuck for more than {STUCK_MIN} minutes block everything behind them:"); problems += 1; worst(at_ + 3, f"{len(stuck)} old print job{'s are' if len(stuck) > 1 else ' is'} stuck and blocking '{nm}'", "press Fix to clear them (their names are saved)" if not fix else "run Unbrick as administrator and press Fix again")
            for jid, desc in jl[:10]: say(f"    job {jid}: {desc}")
            if len(jl) > 10: say(f"    and {len(jl) - 10} more")
        if spool_bad:
            say(f"  PROBLEM the print service (Spooler) is {wst.get('Spooler') or 'not running'}" + (" with leftover files stuck in its folder" if wst.get("OldSpoolFiles") else "")); problems += 1; worst(at_ + 3, "old print files are stuck in the Windows print service", "press Fix to clear them" if not fix else "run Unbrick as administrator and press Fix again")
        if not (paused or stuck or spool_bad) and (OS != "Windows" or q["enabled"]): say(f"  ok: queue running, {len(jobs)} job(s) waiting")
        if fix and q.get("shared") and (paused or stuck or spool_bad): say("  This printer is shared by another computer, so its queue has to be fixed there.")
        elif fix and (paused or stuck or spool_bad):
            if stuck:
                rec = os.path.join(SAVE, "cleared-jobs.txt"); os.makedirs(SAVE, exist_ok=True)
                with open(rec, "a", encoding="utf-8") as f:
                    for jid, desc in jl: f.write(f"{time.strftime('%Y-%m-%d %H:%M')}  {q['name']}  job {jid}: {desc}\n")
                say(f"  names of the cleared jobs saved in {rec} (print them again from the app)")
                okk = ps_run(PS_FIX["clear"], {"UNB_PRINTER": q["name"], "UNB_JOBS": ",".join(str(j) for j, _ in jl)})[0] if OS == "Windows" else all(ok_run(["cancel", f"{q['name']}-{j}"]) for j, _ in jl)
                if okk: fixed(f"cleared {len(stuck)} stuck job(s)"); changed = True
                else: say("  couldn't clear them all (jobs of other people need administrator rights)")
            if spool_bad and OS == "Windows":
                if ps_run(PS_FIX["spooler"], t=90)[0]: fixed("restarted the print service and removed its stuck files"); changed = True
            if paused:
                okk = ps_run(PS_FIX["resume"], {"UNB_PRINTER": q["name"]})[0] if OS == "Windows" else (ok_run(["cupsenable", q["name"]]) and ok_run(["cupsaccept", q["name"]]))
                if okk:   # some printers pause again at once: look before saying it's fixed
                    now = next((x for x in (win_state()[0] if OS == "Windows" else cups_queues()[0]) if x["name"] == q["name"]), None)
                    okk = bool(now and (now["enabled"] and now["accepting"] if OS != "Windows" else "paused" not in now["status"].lower()))
                    if not okk: say("  resumed it, but it paused again straight away: the cause is still there (see step 3 and the printer's screen)")
                    else: fixed(f"resumed the queue '{q['name']}'"); changed = True
                else: say("  couldn't resume it (needs administrator rights)")

        say("[5/6] The driver")
        dl = is_driverless(q) or (OS == "Windows" and "ipp class" in q["model"].lower())
        if dl: say("  ok: it uses the printer's own standard language (driverless), so there is no driver to break")
        else: say(f"  ok: maker's driver: {q['model'] or 'unknown'}")
        can_ipp = bool(at) and addr
        reasons = " ".join(r or "" for r in (at or {}).get("printer-state-reasons", [])) + " " + (q.get("why") or q.get("status") or "")
        needs = not dl and can_ipp and bool(re.search(r"filter|interpreter", reasons, re.I))
        if needs:
            url = f"ipp://{addr}:631" + ((("/" + q["disc"]["rp"]) if q.get("disc") else q.get("path")) or "/ipp/print")
            say("  PROBLEM the maker's driver is what's failing; the printer understands driverless printing."); problems += 1; worst(at_ + 4, f"the driver for '{nm}' is failing", "press Fix to switch it to driverless printing (Undo puts the old one back)" if not fix else "run Unbrick as administrator and press Fix again")
            if fix and readd_driverless(q, url): changed = True
            elif not fix: say("  Fix re-adds it driverless (the old settings are saved first; Undo puts them back).")
        elif not dl and can_ipp: say("  It also works without that driver. If printing keeps failing, remove the printer and add it again as AirPrint or IPP.")

        if fix and (q.get("default") or len(real) == 1):
            say("[6/6] Test page")
            if changed or problems: say("  skipped until the problems above are fixed"); continue
            if OS == "Windows": okk = ps_run(PS_FIX["testpage"], {"UNB_PRINTER": q["name"]})[0]
            else:
                os.makedirs(SAVE, exist_ok=True); pdf = os.path.join(SAVE, "unbrick-test-page.pdf")
                with open(pdf, "wb") as f: f.write(test_pdf())
                o = run(["lp", "-d", q["name"], "-t", "Unbrick test page", pdf]); okk = "request id" in o
            if not okk: say("  BROKEN: the computer wouldn't accept the test page."); problems += 1; worst(at_ + 5, "the computer wouldn't accept a test page", "restart the computer and press Fix again"); continue
            say("  sent one test page; waiting up to 60 seconds for it to leave the queue...")
            gone = False
            for _ in range(12):
                time.sleep(5)
                left = (len([j for j in (win_state()[0] or [dict(q, jobs=[1])]) if j["name"] == q["name"] and j.get("jobs")]) if OS == "Windows"
                        else len([j for j in cups_jobs() if j[1] == q["name"]]))
                if not left: gone = True; break
            say("  ok: the page went to the printer. Check that it came out." if gone else
                "  PROBLEM the page is still waiting in the queue: the printer isn't taking it (see step 3 and its screen).")
            if gone: TESTED.append(q["name"])
            else: problems += 1; worst(at_ + 5, "the test page is still waiting: the printer isn't taking it", "look at the printer's own screen for a message, then switch it off and on")
    if changed: return None
    return problems == 0

TESTED = []   # queues whose test page left this computer
def age_s(iso):
    try:
        from datetime import datetime
        return time.time() - datetime.fromisoformat(re.sub(r"(\.\d{6})\d*", r"\1", iso).replace("Z", "+00:00")).timestamp()
    except Exception: return 0

def main():
    if len(sys.argv) > 1 and sys.argv[1] == "undo": return undo()
    say("Printer doctor: testing the chain from this computer to the paper, link by link.")
    def end(ok):
        f = min(FOUND, key=lambda x: x[0]) if FOUND else None; n = len(FOUND) - 1
        say(""); say(f"Result: {f[1]}." + (f" {n} more thing{'s' if n > 1 else ''} above." if n > 0 else "") + f" Next: {f[2]}." if f else f"Result: {ok}")
    for attempt in range(3):
        r = chain(fix=(MODE == "auto"))
        if r is True:
            end(("the test page left this computer. Next: check that it came out on paper." if MODE == "auto" and TESTED else
                 "no broken link found from this computer. Next: print something small; only paper proves it.") + (" (Fixed on the way.)" if attempt else "")); return 0
        if r is False: end("not checked."); return 1
        say(""); say("Checking again after that fix ...")
    end("still not right after the safe fixes. Next: look at the printer's own screen."); return 1

if __name__ == "__main__":
    try: sys.exit(main())
    except KeyboardInterrupt: sys.exit(130)
    except Exception as e: say(f"The printer doctor hit something unexpected and stopped ({type(e).__name__})."); sys.exit(2)
