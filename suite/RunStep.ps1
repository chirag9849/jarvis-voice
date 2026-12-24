# One long step of Nova (the install, a removal), started by the Nova window: with Windows' permission when the step
# needs it (then it may even run as another account). It writes to the log and to the window's answer file before
# Python starts, runs "python -m suite ...", and always leaves a last line that says how it ended.
#   RunStep.ps1 -Job <file>      the file has one "name=value" per line: root, python, answer, log, account, profile, pc,
#                                and one "arg=" line per argument, in order (an empty one too).
# Why a file and not a command line: Windows PowerShell 5.1 leaves an empty argument out when it runs a program itself.
# "--options" then had nothing after it, Python stopped at once, its words went to a hidden window, and the person saw
# "The install stopped without an answer." (a friend's PC, 22 Dec 2026). It also keeps the command line short.
# No key is ever in the job file: keys go to Python on standard input, in the window's own quick calls.
# Keep this file ASCII only: Windows PowerShell 5.1 misreads anything else.
param([string]$Job = "")
$ErrorActionPreference = "Stop"
$code = 1
# the answer file is the job file's own name without ".job", so there is an answer also when the job cannot be read
$answer = ""
if ($Job.EndsWith(".job")) { $answer = $Job.Substring(0, $Job.Length - 4) }

function Last-Answer {
    # The last whole thing in the answer file: @{ line; ended } (ended: the file stops at the end of a line).
    try {
        $fs = New-Object IO.FileStream($answer, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]"ReadWrite, Delete")
        try { $text = (New-Object IO.StreamReader($fs, [Text.Encoding]::UTF8)).ReadToEnd() } finally { $fs.Close() }
    } catch { return @{ line = ""; ended = $true } }
    $lines = @($text.Split("`n") | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    $last = ""
    if ($lines.Count -gt 0) { $last = $lines[-1] }
    return @{ line = $last; ended = (-not $text -or $text.EndsWith("`n")) }
}

function End-Step($endCode, $why, $exit) {
    # The end line of a step that did not write its own.
    $info = End-Info $endCode
    $words = $info.what
    if ($why) { $words += " " + $why }
    Write-Log ($endCode + ": " + $words)
    $line = ConvertTo-Json -Compress @{ event = "end"; ok = $false; code = $endCode; words = (Hide-Private $words); "exit" = [int]$exit }
    if (-not (Last-Answer).ended) { $line = "`n" + $line }
    if (-not (Add-Line $answer $line)) { Write-Log "The answer file could not be written." }
}

try {
    . (Join-Path $PSScriptRoot "InstallLog.ps1")
    $set = @{}
    $argList = @()
    foreach ($line in [IO.File]::ReadAllLines($Job, [Text.Encoding]::UTF8)) {
        $at = $line.IndexOf("=")
        if ($at -lt 1) { continue }
        $name = $line.Substring(0, $at)
        $value = $line.Substring($at + 1)
        if ($name -eq "arg") { $argList += $value } else { $set[$name] = $value }
    }
    if ($set["answer"]) { $answer = $set["answer"] }
    Set-Private $set["profile"] $set["account"] $set["pc"]
    Start-Log $set["log"]
    [void](Add-Line $answer '{"event":"start"}')
    $me = [Security.Principal.WindowsIdentity]::GetCurrent()
    $admin = (New-Object Security.Principal.WindowsPrincipal($me)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    $other = ($set["account"] -and ($me.Name -ne $set["account"]))
    Write-Log ("The step started. With permission: " + $admin + ". Another account: " + $other + ". Windows " +
        [Environment]::OSVersion.Version + ", PowerShell " + $PSVersionTable.PSVersion + ".")
    Write-Log ("Running: " + $set["python"] + " " + ((@($argList) | ForEach-Object { Win-Arg $_ }) -join " "))
    if (-not (Test-Path -LiteralPath $set["python"])) {
        End-Step "NOVA-13" ("It is not where it was: " + $set["python"]) 1
        exit 1
    }
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $set["python"]
    $psi.Arguments = ((@($argList) | ForEach-Object { Win-Arg $_ }) -join " ")
    $psi.WorkingDirectory = $set["root"]          # "python -m suite" finds the package in the working folder only
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = [Text.Encoding]::Default      # Python writes a pipe in the PC's own code page
    $psi.StandardErrorEncoding = [Text.Encoding]::Default
    $proc = $null
    try { $proc = [System.Diagnostics.Process]::Start($psi) }
    catch {
        End-Step "NOVA-13" $_.Exception.GetBaseException().Message 1
        exit 1
    }
    $proc.StandardInput.Close()
    $out = $proc.StandardOutput.ReadToEndAsync()
    $err = $proc.StandardError.ReadToEndAsync()
    $proc.WaitForExit()
    $code = $proc.ExitCode
    # something Python started may still hold its output open: a few seconds, never for ever
    [void]$out.Wait(5000)
    [void]$err.Wait(5000)
    $said = ""
    if ($out.IsCompleted) { $said += [string]$out.Result }
    if ($err.IsCompleted) { $said += [string]$err.Result }
    $lines = @($said.Split("`n") | ForEach-Object { $_.TrimEnd() } | Where-Object { $_ })
    if ($lines.Count -gt 20) { $lines = $lines[($lines.Count - 20)..($lines.Count - 1)] }
    Write-Log ("Python ended with code " + $code + ".")
    if ($lines.Count -gt 0) { Write-Log ("Python said:`n" + ($lines -join "`n")) }
    $last = Last-Answer
    $got = $null
    try { $got = $last.line | ConvertFrom-Json } catch { }
    $why = ""
    if ($lines.Count -gt 0) { $why = "Python said: " + $lines[-1] }
    if (-not $last.line -or ($got -and $got.event -eq "start")) {
        # Python could not find or read one of Nova's own files: the copy is damaged, trying again cannot help
        if ($said -match "No module named|ImportError|SyntaxError") { End-Step "NOVA-19" $why $code }
        else { End-Step "NOVA-14" $why $code }
    } elseif ((@($argList) -contains "install") -and -not ($got -and $got.event -eq "done")) {
        End-Step "NOVA-15" $why $code
    } elseif ($got -and $got.event -eq "done") {
        Write-Log ("The install's last words: " + $got.words + " " + $got.code)
    }
} catch {
    $why = $_.Exception.Message + " (RunStep.ps1 line " + $_.InvocationInfo.ScriptLineNumber + ")"
    try { if ($answer) { End-Step "NOVA-15" $why 1 } } catch {
        # not even InstallLog.ps1 could be read (an antivirus took it): one plain line, with what this file has itself
        try {
            $bare = ConvertTo-Json -Compress @{ event = "end"; ok = $false; code = "NOVA-19"; words = "One of Nova's own files could not be read. $why"; "exit" = 1 }
            [IO.File]::AppendAllText($answer, "`n" + $bare + "`n")
        } catch { }
    }
}
exit $code
