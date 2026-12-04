# Jarvis OCR helper: Windows' own text recognition (Windows.Media.Ocr, local, CPU, free),
# started and stopped by jarvis/labels.py. It stays open and answers one request at a
# time over stdin / stdout:
#   request:  one UTF-8 JSON line {"cmd": "ocr", "w": <width>, "h": <height>, "n": <bytes>}
#             followed by exactly n raw bytes: the picture, one byte per pixel (Gray8),
#             rows top to bottom. Nothing is saved to disk.
#             {"cmd": "ping"} (no bytes after it) answers {"ok": true, "lang": "en-GB"}.
#   answer:   one JSON line {"ok": true, "ms": 41, "lines": [{"t": "text",
#             "w": [[text, x, y, w, h], ...]}, ...]} (pixels of the picture sent).
$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding $false
[Console]::OutputEncoding = $utf8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($op))
    if (-not $task.Wait(8000)) { throw 'timed out' }
    $task.Result
}
[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.SoftwareBitmap, Windows.Foundation, ContentType = WindowsRuntime] | Out-Null
$OcrResultType = [Windows.Media.Ocr.OcrResult]
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) {
    $lang = New-Object Windows.Globalization.Language 'en-US'
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
}
$stdin = [Console]::OpenStandardInput()

function Read-Line {
    $bytes = New-Object System.Collections.Generic.List[byte]
    while ($true) {
        $b = $stdin.ReadByte()
        if ($b -lt 0) { if ($bytes.Count -eq 0) { return $null } else { break } }
        if ($b -eq 10) { break }
        if ($b -ne 13) { $bytes.Add([byte]$b) }
    }
    return $utf8.GetString($bytes.ToArray())
}

function Read-Bytes([int]$n) {
    $buf = New-Object byte[] $n
    $got = 0
    while ($got -lt $n) {
        $k = $stdin.Read($buf, $got, $n - $got)
        if ($k -le 0) { throw 'input ended early' }
        $got += $k
    }
    return $buf
}

while ($true) {
    $line = Read-Line
    if ($null -eq $line) { break }
    if ($line.Trim().Length -eq 0) { continue }
    try {
        $req = $line | ConvertFrom-Json
        if ($req.cmd -eq 'ping') {
            $res = @{ ok = ($null -ne $engine); lang = [string]$engine.RecognizerLanguage.LanguageTag }
        } elseif ($req.cmd -eq 'ocr') {
            $w = [int]$req.w; $h = [int]$req.h; $n = [int]$req.n
            $data = Read-Bytes $n
            if ($null -eq $engine) { throw 'no OCR language on this PC' }
            $sw = [System.Diagnostics.Stopwatch]::StartNew()
            $buffer = [System.Runtime.InteropServices.WindowsRuntime.WindowsRuntimeBufferExtensions]::AsBuffer($data)
            $bmp = [Windows.Graphics.Imaging.SoftwareBitmap]::CreateCopyFromBuffer(
                $buffer, [Windows.Graphics.Imaging.BitmapPixelFormat]::Gray8, $w, $h)
            $result = Await ($engine.RecognizeAsync($bmp)) $OcrResultType
            $lines = New-Object System.Collections.ArrayList
            foreach ($l in $result.Lines) {
                $words = New-Object System.Collections.ArrayList
                foreach ($wd in $l.Words) {
                    $r = $wd.BoundingRect
                    [void]$words.Add(@([string]$wd.Text, [int]$r.X, [int]$r.Y,
                                       [int]$r.Width, [int]$r.Height))
                }
                [void]$lines.Add(@{ t = [string]$l.Text; w = $words })
            }
            $bmp.Dispose()
            $res = @{ ok = $true; ms = [int]$sw.ElapsedMilliseconds; lines = $lines }
        } else {
            $res = @{ ok = $false; error = "unknown command $($req.cmd)" }
        }
    } catch {
        $res = @{ ok = $false; error = $_.Exception.Message }
    }
    [Console]::Out.WriteLine(($res | ConvertTo-Json -Compress -Depth 6))
    [Console]::Out.Flush()
}
