# Persistent SMTC (Windows media session) worker. ASCII only (PS 5.1 safe).
# Polls a command file (default: <scriptdir>\runtime\smtc_cmd.txt) for one-shot commands:
#   toggle | play | pause | next | prev
# Emits one JSON line on state change (and a heartbeat each ~1s while a session exists, every 3s when none).
# {"ok":true,"ts":<unix ms>,"media":null | {title,artist,playing,pos,dur,source,app}}
# {"ok":true,"ts":...,"cmd":"toggle","cmdResult":true}
$ErrorActionPreference = 'Stop'
$dbg = $env:SMTC_WORKER_DEBUG
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$cmdFile = Join-Path $scriptDir 'runtime\smtc_cmd.txt'
if ($args.Count -ge 1 -and $args[0]) { $cmdFile = $args[0] }
function Dbg([string]$m) {
  if ($dbg) { try { [System.IO.File]::AppendAllText($dbg, ((Get-Date -Format 'HH:mm:ss.fff') + ' ' + $m + "`n")) } catch {} }
}
try {
  $enc = New-Object System.Text.UTF8Encoding($false)
  $outWriter = New-Object System.IO.StreamWriter([Console]::OpenStandardOutput(), $enc)
  $outWriter.AutoFlush = $true
  Dbg 'start'
  Add-Type -AssemblyName System.Runtime.WindowsRuntime
  Dbg 'runtime loaded'
  $null = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType = WindowsRuntime]
  $null = [Windows.Media.Control.GlobalSystemMediaTransportControlsSession, Windows.Media.Control, ContentType = WindowsRuntime]
  $null = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionPlaybackStatus, Windows.Media.Control, ContentType = WindowsRuntime]
  Dbg 'types loaded'

  $asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
  })[0]
  function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    if (-not $netTask.Wait(12000)) { throw 'winrt async timeout' }
    if ($netTask.IsFaulted) { throw $netTask.Exception.GetBaseException().Message }
    return $netTask.Result
  }

  $emit = {
    param($obj)
    try { $outWriter.WriteLine(($obj | ConvertTo-Json -Compress -Depth 5)) } catch { Dbg ("emit fail: " + $_.Exception.Message) }
  }

  Dbg 'requesting smtc manager'
  try {
    $mgr = Await ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager])
    Dbg 'smtc manager ok'
  } catch {
    Dbg ("smtc init failed: " + $_.Exception.Message)
    & $emit ([ordered]@{ ok = $false; error = "smtc init: $($_.Exception.Message)"; ts = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds(); media = $null })
    exit 0
  }

  $lastSig = ''
  $lastEmit = [DateTime]::MinValue
  $propsAt = [DateTime]::MinValue
  $props = @{ key = ''; title = ''; artist = ''; app = ''; source = '' }
  $pendingCmd = ''
  $iter = 0

  while ($true) {
    $iter++
    if (Test-Path -LiteralPath $cmdFile) {
      $line = ''
      try {
        $line = (Get-Content -LiteralPath $cmdFile -Raw -Encoding UTF8).Trim()
        Remove-Item -LiteralPath $cmdFile -Force -ErrorAction SilentlyContinue
      } catch {}
      $line = $line.Trim()
      if ($line) {
        Dbg ("cmd: " + $line)
        try {
          $s = $mgr.GetCurrentSession()
          if ($s) {
            $r = $false
            switch ($line) {
              'toggle' { $r = Await ($s.TryTogglePlayPauseAsync()) ([bool]) }
              'play'   { $r = Await ($s.TryPlayAsync()) ([bool]) }
              'pause'  { $r = Await ($s.TryPauseAsync()) ([bool]) }
              'next'   { $r = Await ($s.TrySkipNextAsync()) ([bool]) }
              'prev'   { $r = Await ($s.TrySkipPreviousAsync()) ([bool]) }
            }
            & $emit ([ordered]@{ ok = $true; ts = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds(); cmd = $line; cmdResult = $r })
          } else {
            & $emit ([ordered]@{ ok = $false; ts = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds(); cmd = $line; error = 'no active media session' })
          }
        } catch {
          & $emit ([ordered]@{ ok = $false; ts = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds(); cmd = $line; error = $_.Exception.Message })
        }
        $lastSig = '__force__'
      }
    }

    try {
      # Enumerate all media sessions and pick the best one: playing first, known
      # music apps next, and avoid stale sound-effect sessions (e.g. terminal
      # radio tape_fx_* / python pygame sessions).
      $s = $null
      $bestScore = -999
      $sessionList = @()
      try { $sessionList = @($mgr.GetSessions()) } catch { $sessionList = @() }
      foreach ($cand in $sessionList) {
        try {
          $ci = $cand.GetPlaybackInfo()
          $cplay = ([int]$ci.PlaybackStatus -eq 4)
          $csid = ''
          try { $csid = [string]$cand.SourceAppUserModelId } catch { $csid = '' }
          $cl = $csid.ToLowerInvariant()
          $score = 0
          if ($cplay) { $score += 100 }
          if ($cl -match 'cloudmusic|qqmusic|spotify|mineradio|netease|foobar|music') { $score += 30 }
          if ($cl -match 'terminal|python|pygame') { $score -= 60 }
          if ($score -gt $bestScore) { $bestScore = $score; $s = $cand }
        } catch {}
      }
      if (-not $s) { $s = $mgr.GetCurrentSession() }
      $now = [DateTime]::UtcNow
      $now = [DateTime]::UtcNow
      if ($null -eq $s) {
        if ($lastSig -ne 'none' -or ($now - $lastEmit).TotalMilliseconds -ge 3000) {
          $lastSig = 'none'; $lastEmit = $now
          & $emit ([ordered]@{ ok = $true; ts = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds(); media = $null })
        }
      } else {
        $info = $s.GetPlaybackInfo()
        $status = [int]$info.PlaybackStatus   # 4=Playing 5=Paused
        $playing = ($status -eq 4)
        $tl = $s.GetTimelineProperties()
        $pos = 0.0; $dur = 0.0
        try { $pos = [math]::Max(0.0, $tl.Position.TotalSeconds) } catch {}
        try { $dur = [math]::Max(0.0, $tl.EndTime.TotalSeconds) } catch {}
        $app = ''
        try { $app = [string]$info.AppUserModelId } catch {}
        $sessId = ''
        try { $sessId = [string]$s.SourceAppUserModelId } catch { $sessId = $app }
        $pkey = $sessId + '|' + $app
        if ($props.key -ne $pkey -or -not $props.title -or ($now - $propsAt).TotalMilliseconds -ge 800) {
          try {
            $mp = Await ($s.TryGetMediaPropertiesAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties])
            $props = @{
              key = $pkey
              title = [string]$mp.Title
              artist = [string]$mp.Artist
              app = $app
              source = $sessId
            }
            $propsAt = [DateTime]::UtcNow
          } catch { Dbg ("props fail: " + $_.Exception.Message) }
        }
        if (-not $app) { $app = [string]$props.app }
        if (-not $sessId) { $sessId = [string]$props.source }
        $sig = "$sessId|$($props.title)|$($props.artist)|$playing"
        if ($sig -ne $lastSig -or ($now - $lastEmit).TotalMilliseconds -ge 1000) {
          $lastSig = $sig; $lastEmit = $now
          $m = [ordered]@{
            title = [string]$props.title
            artist = [string]$props.artist
            playing = [bool]$playing
            pos = [math]::Round($pos, 2)
            dur = [math]::Round($dur, 2)
            source = [string]$sessId
            app = [string]$app
          }
          & $emit ([ordered]@{ ok = $true; ts = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds(); media = $m })
        }
      }
    } catch {
      $now = [DateTime]::UtcNow
      if (($now - $lastEmit).TotalSeconds -ge 2) {
        $lastEmit = $now
        & $emit ([ordered]@{ ok = $false; ts = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds(); media = $null; error = $_.Exception.Message })
      }
    }
    Start-Sleep -Milliseconds 250
  }
} catch {
  $m = $_.Exception.Message -replace '[\r\n"]', ' '
  Dbg ("fatal: " + $m)
  try { $outWriter.WriteLine(([ordered]@{ ok = $false; error = $m; media = $null } | ConvertTo-Json -Compress)) } catch {}
}
Dbg 'exit'
