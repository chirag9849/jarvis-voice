# Jarvis clipboard history helper (jarvis/pccontrol.py starts it once per request).
# Windows' own clipboard history (Win+V), through the WinRT API Windows already has.
#   status        -> {"ok": true, "enabled": true|false, "status": "Success|...", "count": N}
#                    (no contents)
#   get <n>       -> {"ok": true, "kind": "text|picture|files|other", "text64": "<base64 UTF-8>"}
#                    n = 0 is the newest item; text only for text items
#   set <n>       -> {"ok": true|false, "status": "Success|AccessDenied|ItemDeleted"}
#                    puts item n back on the clipboard (types nothing, pastes nothing)
# Nothing here is written to a file or a log. One JSON line on stdout.
param([string]$op = "status", [int]$n = 0)
$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding $false
[Console]::OutputEncoding = $utf8
function Out-Json($o) { [Console]::Out.WriteLine(($o | ConvertTo-Json -Compress)) }
try {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
    function Await($op, [Type]$type) {
        $task = $asTask.MakeGenericMethod($type).Invoke($null, @($op))
        if (-not $task.Wait(4000)) { throw 'timed out' }
        $task.Result
    }
    [Windows.ApplicationModel.DataTransfer.Clipboard, Windows.ApplicationModel.DataTransfer, ContentType = WindowsRuntime] | Out-Null
    $Clip = [Windows.ApplicationModel.DataTransfer.Clipboard]
    $Formats = [Windows.ApplicationModel.DataTransfer.StandardDataFormats]
    $enabled = [bool]$Clip::IsHistoryEnabled()
    if (-not $enabled) { Out-Json @{ ok = $true; enabled = $false; status = "ClipboardHistoryDisabled"; count = 0 }; exit 0 }
    $res = Await ($Clip::GetHistoryItemsAsync()) ([Windows.ApplicationModel.DataTransfer.ClipboardHistoryItemsResult])
    $status = [string]$res.Status
    $items = @($res.Items)
    if ($op -eq "status") { Out-Json @{ ok = $true; enabled = $true; status = $status; count = $items.Count }; exit 0 }
    if ($status -ne "Success") { Out-Json @{ ok = $false; enabled = $true; status = $status }; exit 0 }
    if ($n -lt 0 -or $n -ge $items.Count) { Out-Json @{ ok = $false; status = "NoItem"; count = $items.Count }; exit 0 }
    $item = $items[$n]
    if ($op -eq "get") {
        $view = $item.Content
        $kind = "other"; $text64 = ""
        if ($view.Contains($Formats::Text)) {
            $kind = "text"
            $t = Await ($view.GetTextAsync()) ([string])
            $text64 = [Convert]::ToBase64String($utf8.GetBytes([string]$t))
        } elseif ($view.Contains($Formats::Bitmap)) { $kind = "picture" }
        elseif ($view.Contains($Formats::StorageItems)) { $kind = "files" }
        Out-Json @{ ok = $true; kind = $kind; text64 = $text64; count = $items.Count }; exit 0
    }
    if ($op -eq "set") {
        $st = [string]$Clip::SetHistoryItemAsContent($item)
        Out-Json @{ ok = ($st -eq "Success"); status = $st }; exit 0
    }
    Out-Json @{ ok = $false; status = "BadOp" }
} catch {
    Out-Json @{ ok = $false; status = "Error"; error = [string]$_.Exception.GetType().Name }
}
