# Installs the built Lockin program for this Windows user and adds shortcuts.
$ErrorActionPreference = "Stop"
$src = Join-Path $PSScriptRoot "dist\Lockin"
$dst = Join-Path $env:LOCALAPPDATA "Programs\Lockin"
if (-not (Test-Path (Join-Path $src "Lockin.exe"))) { throw "Build it first: build_exe.bat" }
Get-Process Lockin -ErrorAction SilentlyContinue | Stop-Process -Force   # replace a running copy
New-Item -ItemType Directory -Force $dst | Out-Null
robocopy $src $dst /MIR /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "Copy failed (robocopy $LASTEXITCODE)" }
$exe = Join-Path $dst "Lockin.exe"
$shell = New-Object -ComObject WScript.Shell
foreach ($lnk in @((Join-Path ([Environment]::GetFolderPath("Desktop")) "Lockin.lnk"),
                   (Join-Path ([Environment]::GetFolderPath("Programs")) "Lockin.lnk"))) {
  $s = $shell.CreateShortcut($lnk); $s.TargetPath = $exe; $s.WorkingDirectory = $dst; $s.IconLocation = "$exe,0"
  $s.Description = "Lockin - League of Legends companion"; $s.Save()
}
Write-Host "Lockin installed: $exe"
Write-Host "Shortcuts: Desktop and Start menu."
