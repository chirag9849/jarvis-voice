# Jarvis media helper: Windows' media sessions (what each app is playing or has paused),
# over stdin/stdout, one JSON line per request. Started and stopped by jarvis/media.py.
# Uses the WinRT API Windows already has, so nothing needs installing.
#   {"cmd": "list"}                                   -> {"ok": true, "sessions": [...]}
#   {"cmd": "play|pause|toggle|next|previous", "app": "<id>", "title": "<title>"}
#                                                     -> {"ok": true|false}
$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding $false
[Console]::InputEncoding = $utf8
[Console]::OutputEncoding = $utf8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($op))
    if (-not $task.Wait(3000)) { throw 'timed out' }
    $task.Result
}
[Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType = WindowsRuntime] | Out-Null
$MgrType = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]
$PropsType = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties]
$mgr = Await ($MgrType::RequestAsync()) $MgrType

function Get-Title($s) {
    try { $p = Await ($s.TryGetMediaPropertiesAsync()) $PropsType; return @($p.Title, $p.Artist) }
    catch { return @('', '') }
}

# Seconds into the item and its length (0 = the app doesn't say). Windows keeps the position
# of the last change, so a playing one is moved on by the time since (jarvis.whenends).
function Get-Times($s, $status) {
    try {
        $t = $s.GetTimelineProperties()
        $len = ($t.EndTime - $t.StartTime).TotalSeconds
        if ($len -le 0) { return @(0, 0) }
        $pos = ($t.Position - $t.StartTime).TotalSeconds
        if ($status -eq 'Playing' -and $t.LastUpdatedTime.Year -gt 2000) {
            $pos += ([DateTimeOffset]::Now - $t.LastUpdatedTime).TotalSeconds
        }
        return @([Math]::Round([Math]::Min([Math]::Max($pos, 0), $len), 1), [Math]::Round($len, 1))
    }
    catch { return @(0, 0) }
}

function Find-Session($app, $title) {
    $match = @($mgr.GetSessions() | Where-Object { $_.SourceAppUserModelId -eq $app })
    if ($match.Count -gt 1 -and $title) {
        $exact = @($match | Where-Object { (Get-Title $_)[0] -eq $title })
        if ($exact.Count -ge 1) { return $exact[0] }
    }
    if ($match.Count -ge 1) { return $match[0] }
    return $null
}

while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { break }
    try {
        $req = $line | ConvertFrom-Json
        if ($req.cmd -eq 'list') {
            $list = New-Object System.Collections.ArrayList
            foreach ($s in $mgr.GetSessions()) {
                $t = Get-Title $s
                $status = $s.GetPlaybackInfo().PlaybackStatus.ToString()
                $times = Get-Times $s $status
                [void]$list.Add([ordered]@{ app = $s.SourceAppUserModelId; status = $status;
                    title = [string]$t[0]; artist = [string]$t[1];
                    pos = $times[0]; len = $times[1] })
            }
            $res = @{ ok = $true; sessions = $list }
        } else {
            $s = Find-Session $req.app $req.title
            if ($null -eq $s) { $res = @{ ok = $false; error = 'no such session' } }
            else {
                $op = switch ($req.cmd) {
                    'play' { $s.TryPlayAsync() }
                    'pause' { $s.TryPauseAsync() }
                    'toggle' { $s.TryTogglePlayPauseAsync() }
                    'next' { $s.TrySkipNextAsync() }
                    'previous' { $s.TrySkipPreviousAsync() }
                    default { throw "unknown command $($req.cmd)" }
                }
                $res = @{ ok = [bool](Await $op ([bool])) }
            }
        }
    } catch {
        $res = @{ ok = $false; error = $_.Exception.Message }
    }
    [Console]::Out.WriteLine(($res | ConvertTo-Json -Compress -Depth 4))
    [Console]::Out.Flush()
}
