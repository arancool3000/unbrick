<#
  Unbrick: repair broken files on Windows (PowerShell 5.1).

    powershell -ExecutionPolicy Bypass -File fixfile.ps1 "C:\Users\me\Documents\report.docx"
    powershell -ExecutionPolicy Bypass -File fixfile.ps1 -Scan            (automatic scan of the usual folders)
    powershell -ExecutionPolicy Bypass -File fixfile.ps1 -Undo            (take the last repaired copies away again)

  Everything else is passed to fixfile.py unchanged (--ref, --out, --check, --json, --restore ...).
  Uses the stick's own Python (Tools\Windows\python), or Python installed on the computer.
  The original files are never changed.
#>
param(
    [switch]$Scan,
    [switch]$Undo,
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest
)
$ErrorActionPreference = 'Stop'
try {
    $here = Split-Path -Parent $MyInvocation.MyCommand.Path
    $stick = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $here))
    $py = $null
    foreach ($c in @((Join-Path $stick 'Tools\Windows\python\python.exe'))) {
        if (Test-Path -LiteralPath $c) { $py = $c; break }
    }
    if (-not $py) {
        foreach ($name in @('python', 'py', 'python3')) {
            $cmd = Get-Command $name -ErrorAction SilentlyContinue
            if ($cmd -and $cmd.Source -notlike '*WindowsApps*') { $py = $cmd.Source; break }
        }
    }
    if (-not $py) {
        Write-Output 'Python is not on this stick or computer, so files cannot be repaired here. Rebuild the stick with build.sh (it adds Python for Windows).'
        exit 2
    }
    $argsList = @('-I', (Join-Path $here 'fixfile.py'))
    if ($Scan) { $argsList += '--scan' }
    if ($Undo) { $argsList += '--undo' }
    if ($Rest) { $argsList += $Rest }
    $env:PYTHONIOENCODING = 'utf-8'
    & $py @argsList
    exit $LASTEXITCODE
}
catch {
    Write-Output 'The file repair could not start on this computer. No file was changed.'
    exit 1
}
