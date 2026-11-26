#Requires -Version 5.1
<#
.SYNOPSIS
  Stage 2: stop the app -> back up -> swap app.asar -> verify -> relaunch.

.DESCRIPTION
  Invoked by install_restart_menu.ps1. Runs elevated and - normally - outside
  DSH's process tree, so stopping the app does not kill the installer.

  Safety:
    * only processes whose executable path equals "$InstallDir\DeepSeek Harness.exe"
      are touched; matching by name would kill the real installation during a drill
    * a failed verification restores the backup automatically
    * the app is relaunched on every exit path, success or not
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)][string]$InstallDir,
  [Parameter(Mandatory = $true)][string]$PatchedAsar,
  [string]$LogPath,
  [int]$WaitSeconds = 1,
  [int]$StopTimeoutSec = 30,
  [switch]$NoRelaunch,
  [switch]$ExpectPristine
)

$ErrorActionPreference = 'Stop'
$logFile = if ($LogPath) { $LogPath } else { Join-Path $env:TEMP 'dsh-restart-menu-apply.log' }

function Write-Log {
  param([string]$Message, [string]$Level = 'INFO')
  $line = '[{0}] {1,-5} {2}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Level, $Message
  try { Add-Content -LiteralPath $logFile -Value $line -Encoding UTF8 } catch {}
}

$exe = Join-Path $InstallDir 'DeepSeek Harness.exe'
$resources = Join-Path $InstallDir 'resources'
$target = Join-Path $resources 'app.asar'

function Get-TargetProcesses {
  $found = @{}

  # Primary: Get-Process by path (works elevated; Path is null for other users' procs)
  foreach ($p in (Get-Process -ErrorAction SilentlyContinue)) {
    try {
      if ($p.Path -and ($p.Path -eq $exe)) { $found[$p.Id] = $p }
    } catch { }
  }

  # Secondary: CIM (catches anything Get-Process missed)
  try {
    foreach ($c in (Get-CimInstance Win32_Process -Filter "Name='DeepSeek Harness.exe'" -ErrorAction SilentlyContinue)) {
      if ($c.ExecutablePath -and ($c.ExecutablePath -eq $exe) -and -not $found.ContainsKey([int]$c.ProcessId)) {
        $found[[int]$c.ProcessId] = [pscustomobject]@{ Id = [int]$c.ProcessId; HasExited = $false }
      }
    }
  } catch { }

  @($found.Values)
}

function Wait-ProcessesGone {
  param([int]$TimeoutSec)
  $deadline = (Get-Date).AddSeconds($TimeoutSec)
  while ((Get-Date) -lt $deadline) {
    if ((Get-TargetProcesses).Count -eq 0) { return $true }
    Start-Sleep -Milliseconds 250
  }
  return ((Get-TargetProcesses).Count -eq 0)
}

function Test-AsarMarker {
  param([string]$Path, [string]$Marker = 'restartAppMenu')
  $needleLen = [System.Text.Encoding]::UTF8.GetByteCount($Marker)
  $fs = [System.IO.File]::Open($Path, 'Open', 'Read', 'ReadWrite')
  try {
    $buf = New-Object byte[] (4MB)
    $carry = New-Object byte[] 0
    while (($read = $fs.Read($buf, 0, $buf.Length)) -gt 0) {
      $chunk = New-Object byte[] ($carry.Length + $read)
      if ($carry.Length -gt 0) { [Array]::Copy($carry, 0, $chunk, 0, $carry.Length) }
      [Array]::Copy($buf, 0, $chunk, $carry.Length, $read)
      if ([System.Text.Encoding]::ASCII.GetString($chunk).Contains($Marker)) { return $true }
      $keep = [Math]::Min($needleLen - 1, $chunk.Length)
      $carry = New-Object byte[] $keep
      [Array]::Copy($chunk, $chunk.Length - $keep, $carry, 0, $keep)
    }
    return $false
  }
  finally { $fs.Dispose() }
}

function Copy-WithRetry {
  param([string]$From, [string]$To, [int]$TimeoutSec = 20)
  $deadline = (Get-Date).AddSeconds($TimeoutSec)
  while ($true) {
    try {
      Copy-Item -LiteralPath $From -Destination $To -Force -ErrorAction Stop
      return
    }
    catch {
      if ((Get-Date) -ge $deadline) { throw }
      Start-Sleep -Milliseconds 300
    }
  }
}

Write-Log '===== apply_patch.ps1 ====='
Write-Log "pid=$PID  elevated=$([bool]((New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)))"
Write-Log "InstallDir  = $InstallDir"
Write-Log "PatchedAsar = $PatchedAsar"
Write-Log ("expect      = {0}" -f $(if ($ExpectPristine) { 'pristine (rollback)' } else { 'patched' }))

if (-not (Test-Path -LiteralPath $exe))      { Write-Log "missing exe: $exe" 'ERROR'; exit 1 }
if (-not (Test-Path -LiteralPath $target))   { Write-Log "missing target: $target" 'ERROR'; exit 1 }
if (-not (Test-Path -LiteralPath $PatchedAsar)) { Write-Log "missing patch: $PatchedAsar" 'ERROR'; exit 1 }

if ($WaitSeconds -gt 0) { Start-Sleep -Seconds $WaitSeconds }

# ---------- 1. stop the app ----------
$procs = Get-TargetProcesses
Write-Log ("stopping {0} process(es) of {1}" -f $procs.Count, $exe)
foreach ($p in $procs) {
  try { $null = $p.CloseMainWindow() } catch {}
}
if (-not (Wait-ProcessesGone -TimeoutSec 12)) {
  foreach ($p in (Get-TargetProcesses)) {
    try { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue } catch {}
  }
}

if (-not (Wait-ProcessesGone -TimeoutSec $StopTimeoutSec)) {
  Write-Log 'app still running after timeout - aborting WITHOUT touching any file' 'ERROR'
  exit 1
}
Write-Log 'app stopped'

# ---------- 2. backup -> swap -> verify ----------
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$backup = Join-Path $resources "app.asar.bak-$stamp"
$ok = $false
try {
  Copy-WithRetry -From $target -To $backup
  Write-Log ("backed up -> {0} ({1:N0} bytes)" -f $backup, (Get-Item -LiteralPath $backup).Length)

  $before = (Get-Item -LiteralPath $target).Length
  Copy-WithRetry -From $PatchedAsar -To $target
  $after = (Get-Item -LiteralPath $target).Length
  Write-Log ("app.asar replaced: {0:N0} -> {1:N0} bytes" -f $before, $after)

  if ($ExpectPristine) {
    if (Test-AsarMarker -Path $target) {
      throw 'verification failed: rolled-back app.asar still contains the restartAppMenu marker'
    }
    Write-Log 'verified: restartAppMenu marker absent (stock archive restored)'
  }
  else {
    if (-not (Test-AsarMarker -Path $target)) {
      throw 'verification failed: installed app.asar has no restartAppMenu marker'
    }
    Write-Log 'verified: restartAppMenu marker present'
  }
  $ok = $true
}
catch {
  Write-Log ("FAILED: {0}" -f $_.Exception.Message) 'ERROR'
  if (Test-Path -LiteralPath $backup) {
    try {
      Write-Log 'restoring backup'
      Copy-WithRetry -From $backup -To $target
      Write-Log 'backup restored'
    }
    catch { Write-Log ("restore also failed: {0}" -f $_.Exception.Message) 'ERROR' }
  }
}
finally {
  # ---------- 3. always bring the app back ----------
  if ($NoRelaunch) {
    Write-Log 'NoRelaunch: leaving the app closed'
  }
  else {
    $launched = $false
    for ($i = 1; $i -le 5 -and -not $launched; $i++) {
      try {
        Start-Process -FilePath $exe -WorkingDirectory $InstallDir -ErrorAction Stop
        $launched = $true
        Write-Log ("relaunched: {0}" -f $exe)
      }
      catch {
        Write-Log ("relaunch attempt {0} failed: {1}" -f $i, $_.Exception.Message) 'WARN'
        Start-Sleep -Seconds 1
      }
    }
    if (-not $launched) { Write-Log 'COULD NOT RELAUNCH - please start the app manually' 'ERROR' }
  }
  Write-Log ("===== done ok={0} =====" -f $ok)
}

exit $(if ($ok) { 0 } else { 1 })
