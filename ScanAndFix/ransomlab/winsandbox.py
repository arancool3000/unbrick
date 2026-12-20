#!/usr/bin/env python3
"""Build a Windows Sandbox configuration that detonates a ransomware sample safely against honeypots.

Windows Sandbox is a throwaway, disposable Windows that Microsoft ships with Windows 10/11 Pro and
Enterprise (NOT Home). This writes a .wsb file plus a small start-up script that, inside the sandbox:
  * blocks ALL outbound network traffic except to the fake internet (so nothing the sample sends can
    leave the sandbox, let alone the computer),
  * starts fakenet.py on the loopback address and points the sandbox's DNS at it, so every name the
    sample looks up resolves to the fake server,
  * copies the honeypot files into a work folder and runs a COPY of the sample against them, with
    memcatch watching, under a time limit.
The sample folder and the lab scripts are mapped READ-ONLY; the sample is copied before it runs.

  python3 winsandbox.py --sample S --out DIR [--seconds 90]

On a computer where Windows Sandbox is not available (Home edition, or the feature is switched off) it
says so in plain English and explains the alternative (static analysis, and memory capture with
memcatch if the ransomware is caught while running). This generator itself is cross-platform (it only
writes files); it is meant to be run on the stick. Standard library only.
"""
import argparse
import os
import shutil
import sys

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


# The in-sandbox bootstrap. Blocks egress, starts the fake internet, runs the sample against honeypots.
BOOTSTRAP_PS1 = r"""
$ErrorActionPreference = 'SilentlyContinue'
$lab  = 'C:\lab'            # the mapped (read-only) ransomlab scripts
$work = 'C:\Users\WDAGUtilityAccount\Desktop\work'
New-Item -ItemType Directory -Force -Path $work | Out-Null
Copy-Item "$lab\sample\*" "$work\" -Recurse -Force
$py = (Get-Command py -ErrorAction SilentlyContinue); if (-not $py) { $py = (Get-Command python -ErrorAction SilentlyContinue) }

# 1. Block ALL outbound traffic except to the loopback fake server. Nothing the sample sends leaves.
New-NetFirewallRule -DisplayName 'rlab-block-out' -Direction Outbound -Action Block -RemoteAddress Internet | Out-Null
netsh interface ip set dns name="Ethernet" static 127.0.0.1 | Out-Null

# 2. Start the fake internet on loopback (and the sandbox's own address), logging to the work folder.
Start-Process -WindowStyle Hidden $py.Source -ArgumentList @("$lab\fakenet.py","--logdir","$work\fakenet","--ip","127.0.0.1","--bind","0.0.0.0")
Start-Sleep -Seconds 2

# 3. Plant honeypots, then run a COPY of the sample against them under a time limit, memcatch watching.
& $py.Source "$lab\honeypot.py" plant "$work\docs"
$sample = Get-ChildItem "$work" -File | Where-Object { $_.Name -like 'sample*' } | Select-Object -First 1
Start-Process -WindowStyle Hidden $py.Source -ArgumentList @("$lab\memcatch.py","$work","$work\docs")
$p = Start-Process -PassThru $py.Source -ArgumentList @($sample.FullName, "$work\docs")
if (-not $p.WaitForExit(__SECONDS__ * 1000)) { Stop-Process -Id $p.Id -Force }

# 4. Leave the findings on the Desktop so the person can see them (the sandbox is thrown away on close).
& $py.Source "$lab\honeypot.py" pairs "$work\docs" | Out-File "$work\result.txt"
Write-Output "Lab finished. See $work for the log, caught keys and restored honeypots." | Out-File -Append "$work\result.txt"
"""


def generate(sample, out_dir, seconds=90):
    """Assemble a self-contained lab folder in out_dir and write the .wsb that maps it read-only.
    Returns the path to the .wsb file."""
    os.makedirs(out_dir, exist_ok=True)
    lab_dir = os.path.join(out_dir, "lab")
    sample_dir = os.path.join(lab_dir, "sample")
    os.makedirs(sample_dir, exist_ok=True)

    # Copy the scripts the bootstrap needs, so the mapped folder is self-contained (the stick stays
    # read-only; nothing is written back to it).
    scan = os.path.dirname(HERE)
    for name in ("fakenet.py", "honeypot.py", "keycheck.py"):
        shutil.copyfile(os.path.join(HERE, name), os.path.join(lab_dir, name))
    mem = os.path.join(scan, "memcatch.py")
    if os.path.isfile(mem):
        shutil.copyfile(mem, os.path.join(lab_dir, "memcatch.py"))
    shutil.copyfile(sample, os.path.join(sample_dir, "sample" + os.path.splitext(sample)[1]))

    with open(os.path.join(lab_dir, "winsandbox-bootstrap.ps1"), "w", newline="\r\n") as f:
        f.write(BOOTSTRAP_PS1.replace("__SECONDS__", str(int(seconds))))

    wsb = os.path.join(out_dir, "ransomlab.wsb")
    content = """<Configuration>
  <Networking>Default</Networking>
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
""".format(lab=lab_dir)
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
    wsb = generate(o.sample, o.out, seconds=o.seconds)
    print("FIXED Windows Sandbox config written: %s" % wsb)
    print("Open it (double-click) on a Pro/Enterprise PC to run the sample safely against honeypots.")
    if avail is None:
        print("(" + reason + ")")
    return 0


if __name__ == "__main__":
    sys.exit(main())
