# Quick location via Windows WinRT Geolocator; prints one JSON line.
$ErrorActionPreference = 'Stop'
try {
  [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
  Add-Type -AssemblyName System.Runtime.WindowsRuntime
  $null = [Windows.Devices.Geolocation.Geolocator, Windows.Devices.Geolocation, ContentType = WindowsRuntime]
  $null = [Windows.Devices.Geolocation.GeolocationAccessStatus, Windows.Devices.Geolocation, ContentType = WindowsRuntime]

  $asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
  })[0]
  function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    if (-not $netTask.Wait(12000)) { throw 'geolocation async timeout' }
    return $netTask.Result
  }

  $access = Await ([Windows.Devices.Geolocation.Geolocator]::RequestAccessAsync()) ([Windows.Devices.Geolocation.GeolocationAccessStatus])
  if ([string]$access -ne 'Allowed') { throw "location access: $access" }

  $loc = New-Object Windows.Devices.Geolocation.Geolocator
  $loc.DesiredAccuracy = [Windows.Devices.Geolocation.PositionAccuracy]::High
  try { $loc.ReportInterval = 0 } catch {}
  $pos = Await ($loc.GetGeopositionAsync()) ([Windows.Devices.Geolocation.Geoposition])
  $c = $pos.Coordinate.Point.Position
  $acc = $pos.Coordinate.Accuracy
  $src = 0
  try { $src = [int]$pos.Coordinate.PositionSource } catch {}
  $srcName = 'unknown'
  if ($src -eq 1) { $srcName = 'GPS' } elseif ($src -eq 2) { $srcName = 'WiFi' } elseif ($src -eq 3) { $srcName = 'Cell' }
  $obj = [ordered]@{ ok = $true; lat = [double]$c.Latitude; lon = [double]$c.Longitude; acc = [double]$acc; source = $srcName }
  $obj | ConvertTo-Json -Compress
} catch {
  $msg = $_.Exception.Message -replace '[\r\n"]', ' '
  [ordered]@{ ok = $false; error = $msg } | ConvertTo-Json -Compress
}
