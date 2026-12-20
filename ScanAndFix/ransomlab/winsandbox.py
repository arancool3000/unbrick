#!/usr/bin/env python3
"""Build a Windows Sandbox configuration that detonates a ransomware sample safely against honeypots.

Windows Sandbox is a throwaway, disposable Windows that Microsoft ships with Windows 10/11 Pro and
Enterprise (NOT Home). This writes a .wsb file plus a small start-up script that, inside the sandbox:
  * has NO network adapter at all (<Networking>Disable</Networking>): the sample runs as administrator
    inside the sandbox, so a firewall rule alone could simply be deleted by it - with no adapter there is
    nothing to escape through, to the internet or to the person's home network,
  * starts fakenet.py on the sandbox's own loopback address, and points every web address found inside
    the sample at it (hosts file), so the sample's "have they paid?" check reaches the fake server,
  * plants the honeypot files in a work folder and runs a COPY of the sample against them, under a
    time limit, and pairs locked honeypots with their originals afterwards.
The lab scripts, the stick's portable Python and the sample are mapped READ-ONLY; the sample is copied
before it runs. Limits: a sample that only talks to raw IP addresses can't reach the fake server here
(Linux/Pi detonation catches those), and memory key capture is Linux-only.

  python3 winsandbox.py --sample S --out DIR [--seconds 90]

On a computer where Windows Sandbox is not available (Home edition, or the feature is switched off) it
says so in plain English and explains the alternative (static analysis, and memory capture with
memcatch if the ransomware is caught while running). This generator itself is cross-platform (it only
writes files); it is meant to be run on the stick. Standard library only.
"""
import argparse
import os
import re
import shutil
import sys
from xml.sax.saxutils import escape

HERE = os.path.dirname(os.path.abspath(__file__))


def availability():
    """Return (available, reason). Only meaningful on Windows; elsewhere returns (None, ...)."""
    if sys.platform != "win32":
        return None, "this check only runs on Windows; the .wsb file can still be generated here"
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                           r"SOFTWARE\Microsoft\Windows NT\CurrentVersion")
        name = winreg.QueryValueEx(k, "EditionID")[0]
        if "Home" in name or name.lower() in ("core", "corecountryspecific", "coresinglelanguage"):
            return False, ("Windows Sandbox is not available on Windows Home. "
                           "The lab will instead analyse the sample without running it, and - if the "
                           "ransomware is caught while it is still running - catch its keys from memory.")
    except Exception:
        pass
    exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsSandbox.exe")
    if os.path.isfile(exe):
        return True, "Windows Sandbox is installed"
    return False, ("Windows Sandbox is not switched on. Turn it on with: Windows Features > "
                   "'Windows Sandbox' (needs Windows Pro or Enterprise), then restart. "
                   "Until then the lab analyses the sample without running it.")


# The in-sandbox bootstrap. No network adapter; fake internet on loopback; runs the sample on honeypots.
BOOTSTRAP_PS1 = r"""
$ErrorActionPreference = 'Stop'
$lab  = 'C:\lab'            # the mapped (read-only) ransomlab scripts
$py   = 'C:\lab\python\python.exe'
$work = 'C:\Users\WDAGUtilityAccount\Desktop\work'
New-Item -ItemType Directory -Force -Path $work | Out-Null
$result = "$work\result.txt"
function Stop-Lab($why) { "LAB NOT RUN: $why" | Out-File $result; exit 1 }

# 0. FAIL CLOSED: if this sandbox has any working network adapter, do not run the sample at all.
$up = @(Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object { $_.Status -eq 'Up' })
if ($up.Count -gt 0) { Stop-Lab 'the sandbox has a network connection (it must be started from ransomlab.wsb)' }
if (-not (Test-Path $py)) { Stop-Lab "the stick's portable Python was not found" }

# 1. Every web address found in the sample -> this sandbox's own fake internet (127.0.0.1).
$hosts = "$env:SystemRoot\System32\drivers\etc\hosts"
if (Test-Path "$lab\hosts-extra.txt") { Get-Content "$lab\hosts-extra.txt" | Add-Content $hosts }

# 2. Start the fake internet on loopback only, logging to the work folder.
Start-Process -WindowStyle Hidden $py -ArgumentList @("$lab\fakenet.py","--logdir","$work\fakenet","--ip","127.0.0.1","--bind","127.0.0.1")
Start-Sleep -Seconds 3

# 3. Plant honeypots, then run a COPY of the sample against them under a time limit.
& $py "$lab\honeypot.py" plant "$work\docs"
Copy-Item "$lab\sample\*" "$work\" -Force
$sample = Get-ChildItem "$work" -File | Where-Object { $_.Name -like 'sample*' } | Select-Object -First 1
if (-not $sample) { Stop-Lab 'no sample' }
$ext = $sample.Extension.ToLower()
switch ($ext) {
  '.ps1'  { $exe = 'powershell.exe'; $sargs = @('-ExecutionPolicy','Bypass','-File',$sample.FullName,"$work\docs") }
  '.py'   { $exe = $py; $sargs = @($sample.FullName,"$work\docs") }
  '.bat'  { $exe = 'cmd.exe'; $sargs = @('/c',$sample.FullName,"$work\docs") }
  '.cmd'  { $exe = 'cmd.exe'; $sargs = @('/c',$sample.FullName,"$work\docs") }
  '.js'   { $exe = 'cscript.exe'; $sargs = @('//nologo',$sample.FullName,"$work\docs") }
  '.vbs'  { $exe = 'cscript.exe'; $sargs = @('//nologo',$sample.FullName,"$work\docs") }
  default { $exe = $sample.FullName; $sargs = @("$work\docs") }
}
$p = Start-Process -PassThru -WorkingDirectory "$work\docs" $exe -ArgumentList $sargs
if (-not $p.WaitForExit(__SECONDS__ * 1000)) { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue }

# 4. Leave the findings on the Desktop so the person can see them (the sandbox is thrown away on close).
& $py "$lab\honeypot.py" pairs "$work\docs" | Out-File $result
"Lab finished. See $work for the fake-internet log, leaked keys and the honeypots." | Out-File -Append $result
"""

_HOST_RE = re.compile(rb"(?:https?://)?((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:onion|com|net|org|io|ru|cn|xyz|top|info|biz|cc|su|to|pw|me|co|uk|de|in|tk|ml|ga|cf|gq|site|online|club|space|live))\b", re.I)


def hosts_from_sample(sample, limit=200):
    """Web addresses that appear inside the sample (plain or UTF-16 text). Never runs it."""
    try:
        with open(sample, "rb") as f:
            data = f.read(32 * 1024 * 1024)
    except OSError:
        return []
    blobs = [data, data.replace(b"\x00", b"")]
    found = []
    for b in blobs:
        for m in _HOST_RE.finditer(b):
            h = m.group(1).decode("ascii", "ignore").lower()
            if h not in found and not h.endswith(("microsoft.com", "windows.com", "windowsupdate.com")):
                found.append(h)
            if len(found) >= limit:
                return found
    return found


def find_portable_python():
    """The stick's portable Windows Python (Tools/Windows/python), which Windows Sandbox lacks."""
    stick = os.path.dirname(os.path.dirname(HERE))
    d = os.path.join(stick, "Tools", "Windows", "python")
    return d if os.path.isfile(os.path.join(d, "python.exe")) else None


def generate(sample, out_dir, seconds=90, python_dir=None):
    """Assemble a self-contained lab folder in out_dir and write the .wsb that maps it read-only.
    Returns the path to the .wsb file, or raises RuntimeError with a plain-English reason."""
    python_dir = python_dir or find_portable_python()
    if not python_dir:
        raise RuntimeError("the stick's portable Windows Python (Tools\\Windows\\python) is missing, and "
                           "Windows Sandbox has no Python of its own; rebuild the stick to add it")
    os.makedirs(out_dir, exist_ok=True)
    lab_dir = os.path.join(out_dir, "lab")
    sample_dir = os.path.join(lab_dir, "sample")
    os.makedirs(sample_dir, exist_ok=True)

    # Copy the scripts the bootstrap needs, so the mapped folder is self-contained (the stick stays
    # read-only; nothing is written back to it).
    for name in ("fakenet.py", "honeypot.py", "keycheck.py"):
        shutil.copyfile(os.path.join(HERE, name), os.path.join(lab_dir, name))
    dst_py = os.path.join(lab_dir, "python")
    if os.path.abspath(python_dir) != os.path.abspath(dst_py):
        shutil.rmtree(dst_py, ignore_errors=True)
        shutil.copytree(python_dir, dst_py)
    shutil.copyfile(sample, os.path.join(sample_dir, "sample" + os.path.splitext(sample)[1]))
    with open(os.path.join(lab_dir, "hosts-extra.txt"), "w", newline="\r\n") as f:
        for h in hosts_from_sample(sample):
            f.write("127.0.0.1 %s\n" % h)

    with open(os.path.join(lab_dir, "winsandbox-bootstrap.ps1"), "w", newline="\r\n") as f:
        f.write(BOOTSTRAP_PS1.replace("__SECONDS__", str(int(seconds))))

    wsb = os.path.join(out_dir, "ransomlab.wsb")
    content = """<Configuration>
  <Networking>Disable</Networking>
  <ClipboardRedirection>Disable</ClipboardRedirection>
  <AudioInput>Disable</AudioInput>
  <VideoInput>Disable</VideoInput>
  <PrinterRedirection>Disable</PrinterRedirection>
  <MappedFolders>
    <MappedFolder>
      <HostFolder>{lab}</HostFolder>
      <SandboxFolder>C:\\lab</SandboxFolder>
      <ReadOnly>true</ReadOnly>
    </MappedFolder>
  </MappedFolders>
  <LogonCommand>
    <Command>powershell -ExecutionPolicy Bypass -File C:\\lab\\winsandbox-bootstrap.ps1</Command>
  </LogonCommand>
</Configuration>
""".format(lab=escape(os.path.abspath(lab_dir)))
    with open(wsb, "w", newline="\r\n") as f:
        f.write(content)
    return wsb


def main(argv=None):
    a = argparse.ArgumentParser(description="Generate a Windows Sandbox config to detonate a sample.")
    a.add_argument("--sample", required=True)
    a.add_argument("--out", required=True)
    a.add_argument("--seconds", type=int, default=90)
    o = a.parse_args(argv)

    avail, reason = availability()
    if avail is False:
        print("WARNING " + reason)
        return 3
    if not os.path.isfile(o.sample):
        print("WARNING can't find that sample file")
        return 2
    try:
        wsb = generate(o.sample, o.out, seconds=o.seconds)
    except RuntimeError as e:
        print("WARNING " + str(e))
        return 3
    except OSError as e:
        print("WARNING the sandbox files could not be written (%s)" % type(e).__name__)
        return 1
    print("FIXED Windows Sandbox config written: %s" % wsb)
    print("Open it (double-click) on a Pro/Enterprise PC to run the sample safely against honeypots.")
    if avail is None:
        print("(" + reason + ")")
    return 0


if __name__ == "__main__":
    sys.exit(main())
