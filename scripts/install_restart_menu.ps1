#Requires -Version 5.1
<#
.SYNOPSIS
  Adds "Restart DeepSeek Harness" to the app's "Application" menu, directly above "Quit".

.DESCRIPTION
  Needs administrator rights (app.asar lives under Program Files). Double-click
  install.cmd; the script elevates itself.

  The patch package (app.patched.asar) is NOT shipped as a 200 MB blob. It is
  built on this machine from the installed app.asar by tools\patch_asar.py,
  then byte-verified before it is allowed anywhere near the installation.
  A prebuilt app.patched.asar is used only if one happens to sit next to this
  script (that is what -PatchedAsar is for).

  WHY EARLIER ATTEMPTS "closed the app but never restarted it":
  the installer ran as a child of DeepSeek Harness. Stopping DSH killed the
  installer at the same instant, so stage 2 (backup / swap / relaunch) never ran.
  No amount of detaching helps from inside DSH's own process tree.

  Therefore this script first checks whether it is running inside DSH, and if so
  REFUSES instead of half-installing. Launched by double-clicking from File
  Explorer, the tree is explorer.exe -> cmd.exe -> powershell.exe, which stopping
  DSH does not touch.

.PARAMETER InstallDir
  Folder holding "DeepSeek Harness.exe". Omit to auto-detect (registry, then the
  usual install locations).

.PARAMETER PatchedAsar
  Use a specific prebuilt app.asar. Omit to build one from the installed asar.

.PARAMETER Rollback
  Restore the newest app.asar.bak-* backup (the pristine archive).

.PARAMETER Rebuild
  Re-patch the currently installed app.asar (run this after an app update).

.PARAMETER NoRelaunch
  Leave the app closed instead of reopening it.

.PARAMETER Force
  Skip the inside-DSH check. Only useful for deliberate experimentation; the
  install will almost certainly die at the stop-the-app step.
#>
[CmdletBinding()]
param(
  [string]$InstallDir,
  [string]$PatchedAsar,
  [switch]$Rollback,
  [switch]$Rebuild,
  [switch]$NoRelaunch,
  [switch]$Force,
  [string]$LogPath
)

$ErrorActionPreference = 'Stop'
$script:LogFile = if ($LogPath) { $LogPath } else { Join-Path $PSScriptRoot 'install.log' }
$script:ToolDir = Join-Path (Split-Path -Parent $PSScriptRoot) 'tools'

function Write-Log {
  param([string]$Message, [string]$Level = 'INFO')
  $line = '[{0}] {1,-5} {2}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Level, $Message
  Write-Host $line
  try { Add-Content -LiteralPath $script:LogFile -Value $line -Encoding UTF8 } catch {}
}

# Quote one argument for a Windows command line. Install paths contain a space
# ("D:\Program Files\deepseek") and would otherwise split into two arguments.
function Quote-Arg {
  param([string]$Value)
  if ($Value.Length -gt 0 -and $Value -notmatch '[\s"]') { return $Value }
  return '"' + ($Value -replace '(\\*)"', '$1$1\"') + '"'
}
function Join-Args {
  param([string[]]$Parts)
  ($Parts | ForEach-Object { Quote-Arg $_ }) -join ' '
}

# ---------------------------------------------------------------------------
# Guard: are we running inside DeepSeek Harness?  (checked BEFORE elevating, so
# a doomed run costs the user no UAC prompt)
# ---------------------------------------------------------------------------
function Test-InsideDsh {
  $why = New-Object System.Collections.Generic.List[string]

  # Signal 1: DSH exports DSH_SESSION_ID / DSH_SHELL into every child process.
  # Explorer-launched shells inherit neither.
  if ($env:DSH_SESSION_ID -or $env:DSH_SHELL) {
    $why.Add(("inherited env (DSH_SESSION_ID={0})" -f $env:DSH_SESSION_ID))
  }

  # Signal 2: walk the real parent chain. WMI may be unavailable; that is fine.
  try {
    $cur = $PID
    $chain = New-Object System.Collections.Generic.List[string]
    for ($d = 0; $d -lt 12; $d++) {
      $p = Get-CimInstance Win32_Process -Filter "ProcessId=$cur" -ErrorAction Stop
      if (-not $p) { break }
      if ($p.Name -eq 'DeepSeek Harness.exe') {
        $why.Add(('process ancestry: ' + ($chain -join ' <- ')))
        break
      }
      $chain.Add($p.Name)
      if (-not $p.ParentProcessId) { break }
      $cur = [int]$p.ParentProcessId
      if ($cur -le 0) { break }
    }
  }
  catch { }   # WMI denied -> rely on the env signal

  return $why
}

# ---------------------------------------------------------------------------
# Locate the installation when -InstallDir was not supplied.
# ---------------------------------------------------------------------------
function Find-InstallDir {
  $exeName = 'DeepSeek Harness.exe'
  $candidates = New-Object System.Collections.Generic.List[string]

  # 1. registry uninstall entries (per-user first, then machine-wide)
  foreach ($root in @('HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall',
                      'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall',
                      'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall')) {
    try {
      foreach ($k in (Get-ChildItem -LiteralPath $root -ErrorAction Stop)) {
        try {
          $props = Get-ItemProperty -LiteralPath $k.PSPath -ErrorAction Stop
          if ($props.DisplayName -and $props.DisplayName -match 'DeepSeek') {
            if ($props.InstallLocation) { $candidates.Add([string]$props.InstallLocation) }
            if ($props.DisplayIcon)    { $candidates.Add([string](Split-Path -Parent ([string]$props.DisplayIcon).Trim('"'))) }
          }
        } catch { }
      }
    } catch { }
  }

  # 2. the usual places
  foreach ($base in @($env:ProgramFiles, ${env:ProgramFiles(x86)}, $env:LOCALAPPDATA)) {
    if (-not $base) { continue }
    $candidates.Add((Join-Path $base 'deepseek'))
    $candidates.Add((Join-Path $base 'DeepSeek Harness'))
    $candidates.Add((Join-Path $base 'DeepSeek\Harness'))
  }
  $candidates.Add('D:\Program Files\deepseek')
  $candidates.Add('C:\Program Files\deepseek')

  foreach ($c in $candidates) {
    if (-not $c) { continue }
    if (Test-Path -LiteralPath (Join-Path $c $exeName)) { return $c }
  }
  return $null
}

if (-not $Force) {
  $why = Test-InsideDsh
  if ($why.Count -gt 0) {
    Write-Log 'refusing to run: this process is inside DeepSeek Harness' 'ERROR'
    foreach ($w in $why) { Write-Log ("  evidence: " + $w) 'ERROR' }
    Write-Log '' 'ERROR'
    Write-Log 'Stopping the app would kill this installer at the same moment, so the' 'ERROR'
    Write-Log 'file swap and relaunch would never happen - that is the "app closed but' 'ERROR'
    Write-Log 'did not reopen" failure.' 'ERROR'
    Write-Log '' 'ERROR'
    Write-Log 'Do this instead: open File Explorer, go to this folder, and' 'ERROR'
    Write-Log 'DOUBLE-CLICK install.cmd.' 'ERROR'
    Write-Log '' 'ERROR'
    Write-Log 'Nothing was changed.' 'ERROR'
    exit 2
  }
  Write-Log 'guard: not running inside DeepSeek Harness - safe to proceed'
}

# ---------------------------------------------------------------------------
# Self-elevate
# ---------------------------------------------------------------------------
$id = [Security.Principal.WindowsIdentity]::GetCurrent()
$isAdmin = (New-Object Security.Principal.WindowsPrincipal($id)).IsInRole(
  [Security.Principal.WindowsBuiltInRole]::Administrator)

if (-not $isAdmin) {
  $fwd = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $PSCommandPath)
  if ($InstallDir)  { $fwd += @('-InstallDir', $InstallDir) }
  if ($LogPath)     { $fwd += @('-LogPath', $LogPath) }
  if ($PatchedAsar) { $fwd += @('-PatchedAsar', $PatchedAsar) }
  if ($Rollback)    { $fwd += '-Rollback' }
  if ($Rebuild)     { $fwd += '-Rebuild' }
  if ($NoRelaunch)  { $fwd += '-NoRelaunch' }
  if ($Force)       { $fwd += '-Force' }

  Write-Host ''
  Write-Host '  Requesting administrator rights - click "Yes" on the UAC prompt...' -ForegroundColor Yellow
  Write-Host ''
  try {
    # -Wait keeps this window open until the elevated half has finished
    $proc = Start-Process -FilePath 'powershell.exe' -Verb RunAs -PassThru -Wait `
              -ArgumentList (Join-Args $fwd)
    exit $proc.ExitCode
  }
  catch {
    Write-Host ''
    Write-Host ('  [ERROR] Elevation failed: ' + $_.Exception.Message) -ForegroundColor Red
    Write-Host '  Nothing was changed.'
    Write-Host '  Right-click PowerShell -> Run as administrator, then run:'
    Write-Host ('    powershell -ExecutionPolicy Bypass -File "' + $PSCommandPath + '"')
    Write-Host ''
    exit 1
  }
}

# ---------------------------------------------------------------------------
# Elevated
# ---------------------------------------------------------------------------
Write-Log '===== install_restart_menu.ps1 ====='
Write-Log ("elevated as {0}" -f $id.Name)
Write-Log ("PSVersion  = {0}" -f $PSVersionTable.PSVersion)

function Resolve-Python {
  if ($env:DSH_PYTHON) { return $env:DSH_PYTHON }
  foreach ($p in @('python', 'python3', 'py')) {
    $cmd = Get-Command $p -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
  }
  return $null
}

try {
  if (-not $InstallDir) {
    $InstallDir = Find-InstallDir
    if (-not $InstallDir) {
      throw 'could not locate "DeepSeek Harness.exe". Pass -InstallDir "D:\Program Files\deepseek".'
    }
    Write-Log "auto-detected install folder: $InstallDir"
  }

  $resources = Join-Path $InstallDir 'resources'
  $target = Join-Path $resources 'app.asar'
  if (-not (Test-Path -LiteralPath $target)) {
    throw "app.asar not found: $target (use -InstallDir to point at the install folder)"
  }
  $curItem = Get-Item -LiteralPath $target
  Write-Log ("installed app.asar: {0:N0} bytes, {1}" -f $curItem.Length, $curItem.LastWriteTime)

  $expectPristine = $false

  if ($Rollback) {
    $bak = Get-ChildItem -LiteralPath $resources -Filter 'app.asar.bak-*' -File -ErrorAction SilentlyContinue |
             Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $bak) { throw "no app.asar.bak-* backup in $resources" }
    Write-Log ("rollback source: {0} ({1:N0} bytes)" -f $bak.Name, $bak.Length)
    $PatchedAsar = $bak.FullName
    $expectPristine = $true
  }
  else {
    $prebuilt = if ($PatchedAsar) { $PatchedAsar } else { Join-Path (Split-Path -Parent $PSScriptRoot) 'app.patched.asar' }
    $needBuild = $Rebuild -or -not (Test-Path -LiteralPath $prebuilt)
    if ($needBuild) {
      $python = Resolve-Python
      if (-not $python) { throw 'python not found; install Python 3 or set $env:DSH_PYTHON' }
      $tmp = Join-Path $env:TEMP ("app.rebuilt-{0}.asar" -f (Get-Date -Format 'yyyyMMdd-HHmmss'))
      if ($Rebuild) {
        Write-Log "re-patching installed app.asar -> $tmp"
      }
      else {
        Write-Log 'no prebuilt app.patched.asar next to this package - building one from the installed app.asar'
        Write-Log "patching installed app.asar -> $tmp"
      }
      & $python (Join-Path $script:ToolDir 'patch_asar.py') $target $tmp
      if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $tmp)) { throw 'patch_asar.py failed' }
      $PatchedAsar = $tmp
    }
  }

  if (-not (Test-Path -LiteralPath $PatchedAsar)) { throw "patch package not found: $PatchedAsar" }
  $pkg = Get-Item -LiteralPath $PatchedAsar
  Write-Log ("patch package: {0:N0} bytes, sha256 {1}" -f $pkg.Length,
    (Get-FileHash -LiteralPath $PatchedAsar -Algorithm SHA256).Hash)

  # ---------- verify the package before it goes anywhere near the install ----------
  $python = Resolve-Python
  if ($python) {
    $expect = if ($expectPristine) { 'pristine' } else { 'patched' }
    Write-Log "verifying package (expect $expect) ..."
    & $python (Join-Path $script:ToolDir 'verify_patch.py') $PatchedAsar --expect $expect
    if ($LASTEXITCODE -ne 0) { throw "verify_patch.py rejected $PatchedAsar" }
    Write-Log 'package verified'
  }
  else {
    Write-Log 'python not available here - skipping the pre-swap verification' 'WARN'
  }

  # ---------- stage outside the Chinese path ----------
  $work = Join-Path $env:ProgramData 'dsh-restart-menu'
  New-Item -ItemType Directory -Force -Path $work | Out-Null
  $staged  = Join-Path $work 'app.patched.asar'
  $worker  = Join-Path $work 'apply_patch.ps1'
  $workLog = Join-Path $work 'apply.log'
  Copy-Item -LiteralPath $PatchedAsar -Destination $staged -Force
  Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'apply_patch.ps1') -Destination $worker -Force
  Write-Log "staged in $work"

  # ---------- stage 2 ----------
  $workerArgs = @(
    '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $worker,
    '-InstallDir', $InstallDir,
    '-PatchedAsar', $staged,
    '-LogPath', $workLog
  )
  if ($NoRelaunch)   { $workerArgs += '-NoRelaunch' }
  if ($expectPristine) { $workerArgs += '-ExpectPristine' }

  Write-Log 'running apply_patch.ps1 (stop -> backup -> swap -> verify -> relaunch)'
  $p = Start-Process -FilePath 'powershell.exe' -ArgumentList (Join-Args $workerArgs) `
         -Wait -PassThru -NoNewWindow
  Write-Log ("apply_patch.ps1 exit code = {0}" -f $p.ExitCode)

  if (Test-Path -LiteralPath $workLog) {
    Write-Log '---------- apply.log ----------'
    Get-Content -LiteralPath $workLog -Tail 40 -Encoding UTF8 | ForEach-Object {
      Write-Log ('  ' + $_)
    }
  }

  if ($p.ExitCode -ne 0) {
    Write-Log 'patch was NOT applied - see apply.log above' 'ERROR'
    exit 1
  }

  $now = Get-Item -LiteralPath $target
  Write-Log ("SUCCESS. app.asar is now {0:N0} bytes ({1})" -f $now.Length, $now.LastWriteTime)
  if ($expectPristine) {
    Write-Log 'Rolled back: the stock app.asar is back in place.'
  }
  else {
    Write-Log 'Open the "Application" menu: "Restart DeepSeek Harness" sits right above "Quit".'
  }
  exit 0
}
catch {
  Write-Log ("ABORTED: {0}" -f $_.Exception.Message) 'ERROR'
  Write-Log ($_.ScriptStackTrace) 'ERROR'
  exit 1
}
finally {
  Write-Log '===== end ====='
}
