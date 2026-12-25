# The install log, the words for every way an install can end, and small pieces that the installer (Install-Suite.ps1),
# the window (SuiteApp.ps1) and the install step (RunStep.ps1) share. Dot-sourced by each; it does nothing by itself.
#   The log: %TEMP%\Nova\install-log.txt of the signed-in person. One file for every install on this PC, always added
#   to, cut to its newest part when it grows. No key, PIN, account name or PC name goes in: Hide-Private takes them out.
# Keep this file ASCII only: Windows PowerShell 5.1 misreads anything else.

$script:LogFile = ""
$script:HideWords = @()        # exact words of this PC that never go in the log: @{ find; put }

function Log-Path { return (Join-Path (Join-Path $env:TEMP "Nova") "install-log.txt") }

function Set-Private($userProfile, $account, $pc) {
    # The longest first: the profile folder holds the account's name.
    $list = @()
    if ($userProfile) { $list += @{ find = [string]$userProfile; put = "%USERPROFILE%" } }
    if ($account) {
        $list += @{ find = [string]$account; put = "(you)" }
        $short = ([string]$account).Split("\")[-1]
        if ($short.Length -ge 3 -and $short -notin @("user", "admin", "nova", "suite", "python")) { $list += @{ find = $short; put = "(you)" } }
    }
    if ($pc -and ([string]$pc).Length -ge 3) { $list += @{ find = [string]$pc; put = "(this PC)" } }
    $script:HideWords = $list
}

function Hide-Private($text) {
    $t = [string]$text
    foreach ($w in $script:HideWords) {
        # whole words only: an account called "user" must not change every word that holds it
        $t = [regex]::Replace($t, '(?<![A-Za-z0-9])' + [regex]::Escape($w.find) + '(?![A-Za-z0-9])', $w.put, "IgnoreCase")
        $twice = $w.find.Replace("\", "\\")          # the same path inside JSON or a Python error
        if ($twice -ne $w.find) { $t = [regex]::Replace($t, [regex]::Escape($twice) + '(?![A-Za-z0-9])', $w.put, "IgnoreCase") }
    }
    # another account's profile folder, a Windows account number, an e-mail address
    $t = [regex]::Replace($t, '(?i)([a-z]:\\+Users\\+)[^\\"''<>|:*?\r\n]+', '$1(name)')
    $t = [regex]::Replace($t, 'S-1-5-21(-\d+)+', '(account number)')
    $t = [regex]::Replace($t, '[\w.+-]+@[\w-]+\.[\w.-]+', '(address)')
    # keys and tokens: the known beginnings, a bot token, a PIN (ABCD-2345), "key=...", any long run of letters and digits
    $t = [regex]::Replace($t, '(?i)\b(sk|pk|gsk|ghp|gho|xai|AIza|hf)[-_a-z0-9]{12,}', '(hidden)')
    $t = [regex]::Replace($t, '\b\d{6,}:[A-Za-z0-9_-]{20,}', '(hidden)')
    $t = [regex]::Replace($t, '(?i)(?<![\w-])(?=[a-z0-9-]*\d)[a-z0-9]{4}-[a-z0-9]{4}(?![\w-])', '(hidden)')
    $t = [regex]::Replace($t, '(?i)\b(pin|password|passcode|secret|token|api[_ -]?key)(["'']?\s*[:=]\s*["'']?)[^\s"'',]+', '$1$2(hidden)')
    $t = [regex]::Replace($t, '\b(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[A-Za-z])[A-Za-z0-9_-]{32,}', '(hidden)')
    return $t
}

function Start-Log($path) {
    # Never stops an install: a log that cannot be written is only a log that is not there.
    $script:LogFile = $path
    try {
        $dir = Split-Path -Parent $path
        if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
        if ((Test-Path -LiteralPath $path) -and (Get-Item -LiteralPath $path).Length -gt 1MB) {
            $keep = [IO.File]::ReadAllLines($path, [Text.Encoding]::UTF8)
            $keep = $keep[([Math]::Max(0, $keep.Length - 2000))..($keep.Length - 1)]
            [IO.File]::WriteAllLines($path, [string[]]$keep, (New-Object Text.UTF8Encoding($false)))
        }
    } catch { }
}

function Add-Line($path, $text) {
    # One or more whole lines at the end of a file that another process may be writing or reading too.
    $bytes = (New-Object Text.UTF8Encoding($false)).GetBytes([string]$text + "`n")
    for ($i = 0; $i -lt 20; $i++) {
        try {
            $fs = New-Object IO.FileStream($path, [IO.FileMode]::Append, [IO.FileAccess]::Write, [IO.FileShare]"ReadWrite, Delete")
            try { $fs.Write($bytes, 0, $bytes.Length) } finally { $fs.Close() }
            return $true
        } catch { Start-Sleep -Milliseconds 25 }
    }
    return $false
}

function Write-Log($text) {
    if (-not $script:LogFile) { return }
    try {
        $clean = (Hide-Private $text).Replace("`r", "").TrimEnd().Replace("`n", "`r`n    ")
        [void](Add-Line $script:LogFile ((Get-Date).ToString("yyyy-MM-dd HH:mm:ss") + "  " + $clean + "`r"))
    } catch { }
}

function Log-Tail($count) {
    # The newest lines of the log, for "Copy the details". Hidden words were taken out when they were written.
    try {
        $lines = [IO.File]::ReadAllLines($script:LogFile, [Text.Encoding]::UTF8)
        if ($lines.Length -eq 0) { return "" }
        return ($lines[([Math]::Max(0, $lines.Length - $count))..($lines.Length - 1)] -join "`r`n")
    } catch { return "(the log could not be read)" }
}

function Win-Arg($text) {
    # One argument for a Windows command line (the rules Python and most programs read it back with).
    $t = [string]$text
    if ($t -eq "") { return '""' }
    if ($t -notmatch '[\s"]') { return $t }
    $out = '"'
    $bs = 0
    foreach ($ch in $t.ToCharArray()) {
        if ($ch -eq '\') { $bs++; continue }
        if ($ch -eq '"') { $out += ('\' * (2 * $bs + 1)) + '"'; $bs = 0; continue }
        $out += ('\' * $bs) + $ch
        $bs = 0
    }
    return $out + ('\' * (2 * $bs)) + '"'
}

function Run-Program($exe, $argList, $folder = "", $seconds = 0) {
    # Runs another program, hidden, and waits: @{ code; out; err }. Never throws; code -1: Windows did not start it (err
    # says why); code -2: it took longer than $seconds and was closed. Every script here that needs a program's answer
    # comes through this. "& program 2>$null" does not do: under "Stop", Windows PowerShell 5.1 turns the program's first
    # word on standard error into an error that ends the script ("py -3.12" on a PC with another Python, 22 Dec 2026), and
    # it drops an empty argument.
    try {
        # the PATH's own answer first: a program that is a .bat there is found only by its full name
        $there = Get-Command ([string]$exe) -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($there) { $exe = $there.Path }
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = [string]$exe
        $psi.Arguments = ((@($argList) | ForEach-Object { Win-Arg $_ }) -join " ")
        if ($folder) { $psi.WorkingDirectory = [string]$folder }
        $psi.UseShellExecute = $false
        $psi.CreateNoWindow = $true
        $psi.RedirectStandardInput = $true
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        $p = [System.Diagnostics.Process]::Start($psi)
        try { $p.StandardInput.Close() } catch { }
        $out = $p.StandardOutput.ReadToEndAsync()
        $err = $p.StandardError.ReadToEndAsync()
        $code = -2
        if ($seconds -gt 0) {
            if ($p.WaitForExit($seconds * 1000)) { $code = $p.ExitCode } else { try { $p.Kill() } catch { } }
        } else { $p.WaitForExit(); $code = $p.ExitCode }
        # something it started may still hold its output open: a few seconds, never for ever
        $got = @{ code = $code; out = ""; err = "" }
        if ($out.Wait(5000)) { $got.out = [string]$out.Result }
        if ($err.Wait(5000)) { $got.err = [string]$err.Result }
        return $got
    } catch { return @{ code = -1; out = ""; err = $_.Exception.GetBaseException().Message } }
}

function Last-Line($text) {
    # The last line with words in it: a program's own reason is almost always there.
    $lines = @(([string]$text).Split("`n") | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    if ($lines.Count -eq 0) { return "" }
    return $lines[$lines.Count - 1]
}

# Where the log is, as a person can type it into Explorer: never the full path, which holds the account's name.
$script:LogPlace = "%TEMP%\Nova\install-log.txt"

function Tell-Person($text, $title = "Nova") {
    # A box for the ends where Nova has no window of its own. Three ways, the next one only when the one before cannot be
    # used: a PC whose Windows parts are damaged still gets the words. The words go to the log too, and hold no name.
    $text = Hide-Private $text
    Write-Log ("Shown in a box: " + $text)
    try {
        Add-Type -AssemblyName PresentationFramework -ErrorAction Stop | Out-Null
        [System.Windows.MessageBox]::Show($text, $title) | Out-Null
        return
    } catch { }
    try {
        Add-Type -AssemblyName System.Windows.Forms -ErrorAction Stop | Out-Null
        [System.Windows.Forms.MessageBox]::Show($text, $title) | Out-Null
        return
    } catch { }
    try { (New-Object -ComObject WScript.Shell).Popup($text, 0, $title, 48) | Out-Null } catch { }
}

function Free-MB($folder) {
    # Free space on the disk of this folder, or -1 when Windows cannot say.
    try { return [int]((New-Object IO.DriveInfo ([IO.Path]::GetPathRoot([string]$folder))).AvailableFreeSpace / 1MB) } catch { return -1 }
}

function End-Info($code) {
    # What happened, and what to do next, for every code. suite\manage.py gives 15, 18, 19, 20 and 21; the rest are
    # given by the window or by RunStep.ps1.
    $kept = " What is done is kept."
    switch ($code) {
        "NOVA-10" { return @{ title = "Windows permission is needed"
            what = "Windows did not give permission, so the apps are not installed yet."
            next = "It is needed once, so the apps can start when you sign in. Press Try again and choose Yes. If Windows asks for an administrator's password, ask the person who looks after this PC to type it. Your PIN and keys are saved." } }
        "NOVA-11" { return @{ title = "The install could not start"
            what = "Windows refused to start the install step."
            next = "An antivirus or a rule of a work or school PC can do this. Allow Nova there, then press Try again." } }
        "NOVA-12" { return @{ title = "The install could not start"
            what = "The install step was closed before it could begin."
            next = "Most often an antivirus or a rule of a work or school PC closes it. Look in the antivirus history, allow Nova, then press Try again." } }
        "NOVA-13" { return @{ title = "A helper program did not start"
            what = "The free helper program that Nova runs on (Python) could not be started."
            next = "Close Nova, then start the Nova installer again: it puts the helper back." } }
        "NOVA-14" { return @{ title = "The install stopped"
            what = "Nova's installer stopped before its first step."
            next = "Press Try again. If it stops again, press Copy the details and send them to the person who gave you Nova." } }
        # 15 and 16, half way: "again" is said only when it stops a second time
        "NOVA-15" { return @{ title = "It stopped halfway. Nothing is lost."
            what = ("The install stopped before it finished." + $kept)
            next = "Press Try again: it goes on where it stopped."
            again = "It stopped more than once, so also press Copy the details and send them to the person who gave you Nova." } }
        "NOVA-16" { return @{ title = "It stopped halfway. Nothing is lost."
            what = ("The install was closed before it finished: by an antivirus, by Windows, or in Task Manager." + $kept)
            next = "Press Try again: it goes on where it stopped."
            again = "It was closed more than once: look in the antivirus history and allow Nova, or press Copy the details and send them to the person who gave you Nova." } }
        "NOVA-17" { return @{ title = "The install ended, but its answer could not be read"
            what = "The window could not read what the install step wrote."
            next = "Press Try again to go on, or Open Nova to see what is there." } }
        "NOVA-18" { return @{ title = "The install could not start"
            what = "Nova's installer did not understand the window. This is a mistake in Nova, not on your PC."
            next = "Press Copy the details and send them to the person who gave you Nova." } }
        "NOVA-19" { return @{ title = "This copy of Nova is damaged"
            what = "Some of Nova's own files are missing or changed."
            next = "Close Nova, then download it again from where you got it, and start the new installer. Your PIN and keys stay." } }
        "NOVA-20" { return @{ title = "Nova did not start the install"
            what = "Something on this PC has to be put right first."
            next = "Do what the line above says, then press Try again." } }
        "NOVA-21" { return @{ title = "Some apps need attention"
            what = ("Not every app finished." + $kept)
            next = "Each app below says why. Press Retry next to it, or Try again for all of them." } }
        "NOVA-30" { return @{ title = "Nothing was installed"; what = "The check of this PC did not pass."
            next = "Do what the line above says, then press Install again." } }
        "NOVA-31" { return @{ title = "Nothing was installed"; what = "The files could not be copied."
            next = "Do what the line above says, then press Install again. Your PIN is not used up." } }
        "NOVA-32" { return @{ title = "Nothing was installed"; what = "The PIN was not accepted or could not be checked."
            next = "When that is put right, press Install again." } }
        "NOVA-33" { return @{ title = "Nothing was installed"; what = "The keys and details could not be saved."
            next = "Put right any box marked in red, then press the blue button again." } }
        "NOVA-34" { return @{ title = "Nova could not open"
            what = "Nova's window stopped before it was open."
            next = "Restart the PC and open Nova again. If it stops again, send the log to the person who gave you Nova." } }
        "NOVA-35" { return @{ title = "Nova's window made a mistake"
            what = ("Something went wrong inside Nova's window, not on your PC." + $kept)
            next = "Press the same button again. If it happens again, press Copy the details and send them to the person who gave you Nova." } }
        "NOVA-36" { return @{ title = "Nova gave no answer"
            what = "One of Nova's own quick steps gave no answer the window could read."
            next = "Try once more. If it stays like this: close Nova, then download it again and start the new installer: your apps, keys and PIN stay." } }
    }
    return @{ title = "The install stopped"; what = "The install stopped."; next = "Press Try again." }
}
