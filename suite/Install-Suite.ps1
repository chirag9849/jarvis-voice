# Installs Nova (Jarvis, Second Brain and your agents) on this PC.
#   Install-Suite.ps1                    first install: asks what you want, asks for keys
#   Install-Suite.ps1 -Update ...        an update: no questions, keeps your keys, settings and data
#   Install-Nova-Trial.cmd -Select jarvis,second-brain
#                                        a trial (that launcher adds -Trial -NoKeys -SkipSetup and never elevates): its
#                                        own folder (SuiteTrial), task names ("Suite Trial - ..."), tasks switched off,
#                                        no keys, no PIN used, no app started; "python -m suite remove" undoes it.
#   A normal install stops before it copies anything when a chosen app already runs or is installed on this PC some
#   other way ("python -m suite preflight"); the trial launcher is the way to try Nova on such a PC.
#                                        -Select, -NoKeys and -SkipSetup also work on their own (no questions asked).
#   Install-Suite.ps1 -Window            what Nova-Setup.exe and a double-click on Install-Nova.cmd run: finds Python (or offers to install
#                                        it), then opens Nova window (SuiteApp.ps1) on its install pages. No console.
#   Install-Suite.ps1 -CopyOnly -Target <folder>
#                                        only copies the pack's files into the folder (the window's copy step).
#   Install-Suite.ps1 -GetPython         the small window's second try when winget is missing or fails: Python's own
#                                        installer from python.org, checked, for this person only. Hidden.
# All the real work is done by "python -m suite ..." (plain Python). This file asks the questions and calls it.
# Keep this file ASCII only: Windows PowerShell 5.1 misreads anything else.
param(
    [string]$Target = "",
    [switch]$Update,
    [string]$PythonExe = "",
    # -Elevate: this window is not elevated. Note who is signed in (name and SID), then run this script again elevated
    # with -AsUser / -AsSid / -Pause. Windows may ask for ANOTHER account's password, and an elevated window then
    # belongs to that account: its desktop, its sign-in and its user settings are not the signed-in person's.
    [switch]$Elevate,
    [string]$AsUser = "",
    [string]$AsSid = "",
    [switch]$Pause,
    [switch]$Trial,
    [string[]]$Select = @(),
    [switch]$NoKeys,
    [switch]$SkipSetup,
    [switch]$Window,
    [switch]$CopyOnly,
    [switch]$GetPython,
    [switch]$Probe
)
$ErrorActionPreference = "Stop"

if ($Probe) {
    # Install-Nova.cmd asks this in its own window before it opens the hidden one: can this run here? Exit code 0 is yes.
    # The first line also works where a rule of the PC allows only the simplest scripts.
    $why = ""
    if ($ExecutionContext.SessionState.LanguageMode -ne "FullLanguage") {
        $why = "A rule of this PC does not let scripts like Nova's installer run."
    } elseif (-not [Environment]::Is64BitOperatingSystem) {
        $why = "Nova needs a 64-bit Windows, and this one is 32-bit."
    } else {
        foreach ($f in @("SuiteApp.ps1", "InstallLog.ps1", "RunStep.ps1", "ShellLink.ps1", "__main__.py")) {
            if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot $f))) { $why = "One of Nova's files is missing: suite\" + $f }
        }
    }
    if ($why) { Write-Host $why; exit 3 }
    exit 0
}

trap {
    # nothing ends in silence: a hidden window shows a box, a console keeps the words, and the log has them too
    $words = "Nova's installer stopped: " + $_.Exception.Message + " (Install-Suite.ps1 line " + $_.InvocationInfo.ScriptLineNumber + ")"
    try { Write-Log $words } catch { }
    if ($Window) {
        $box = $words + "`n`nStart the Nova installer again. If it stops again, send this text to the person who gave you Nova."
        try { Tell-Person ($box + " There is a log too: " + $script:LogPlace) }
        catch {
            # InstallLog.ps1 itself could not be read, so Tell-Person is not there: the plainest box Windows has
            try { (New-Object -ComObject WScript.Shell).Popup($box, 0, "Nova", 48) | Out-Null } catch { }
        }
        exit 1
    }
    Write-Host $words -ForegroundColor Yellow
    if ($Pause) { Read-Host "Press Enter to close this window" | Out-Null }
    exit 1
}

$pack = Split-Path -Parent $PSScriptRoot          # the folder that holds suite\, jarvis\, ...
$script:sawStore = $false
$script:sawNew = $false

# The window's two steps write to the install log from their first moment (InstallLog.ps1 says where it is).
$logs = Join-Path $PSScriptRoot "InstallLog.ps1"
. $logs                                            # also Run-Program: every program whose answer is needed goes through it
$script:logging = [bool]($Window -or $CopyOnly -or $GetPython)
if ($script:logging) {
    Set-Private $env:USERPROFILE ($env:USERDOMAIN + "\" + $env:USERNAME) $env:COMPUTERNAME
    Start-Log (Log-Path)
    if ($Window) { Write-Log ("---- Install-Nova started. Windows " + [Environment]::OSVersion.Version + ", PowerShell " + $PSVersionTable.PSVersion + ".") }
}

function Say($text) { Write-Host $text }
function Stop-Here($text) {
    if ($Window) {
        # a double-click has no console to read: without a box the person would see nothing happen at all
        Tell-Person ($text + "`n`nIf you cannot get past this, send the log to the person who gave you Nova: " + $script:LogPlace)
        exit 1
    }
    if ($script:logging) { Write-Log ("The installer stopped: " + $text) }
    Write-Host ""
    Write-Host $text -ForegroundColor Yellow
    if ($Pause) { Read-Host "Press Enter to close this window" | Out-Null }
    exit 1
}

function Find-Python {
    # Python 3.12, 3.13 or 3.14: the one we were told about, else the py launcher (the newest it knows last), else python
    # on the PATH, else the usual install folders (a Python just installed by winget is not on this window's PATH yet).
    # Never a newer one: the apps' packages have no ready-made files for it (21 Dec 2026: onnxruntime has none for
    # 3.15), so every install would stop at "its Python packages". suite\plan.py NEWEST_PYTHON says the same.
    # Python from the Microsoft Store is never used: it is a packaged app, and the files it makes under AppData (the
    # venvs, data\install.json) are moved out of sight of everything else, Task Scheduler included.
    # In the elevated half under another account (-AsSid), only the Python found for the signed-in person counts:
    # this account's own Python lives in its own profile, which the sign-in tasks may not be able to read.
    $tries = @()
    if ($PythonExe) { $tries += ,@($PythonExe) }
    if (-not ($AsSid -and $PythonExe)) {
        # 3.12 first: it is the version every part is tested with (3.13 has fewer ready-made packages)
        $tries += ,@("py", "-3.12")
        $tries += ,@("py", "-3.13")
        $tries += ,@("py", "-3.14")
        $tries += ,@("py", "-3")
        $tries += ,@("python")
        $dirs = @()
        if ($env:LOCALAPPDATA) { $dirs += (Join-Path $env:LOCALAPPDATA "Programs\Python") }
        if ($env:ProgramFiles) { $dirs += $env:ProgramFiles }
        foreach ($d in $dirs) {
            $found = @(Get-ChildItem -Path (Join-Path $d "Python3*\python.exe") -ErrorAction SilentlyContinue |
                Sort-Object FullName -Descending)
            foreach ($f in $found) { $tries += ,@($f.FullName) }
        }
    }
    # 64-bit Intel only: the parts' packages (onnxruntime, PySide6...) have no 32-bit builds, and not all have ARM ones
    # (an ARM PC runs the Intel Python)
    # The answer is ASCII JSON: a pipe is written in one code page and read in another here, so a path with letters like
    # e-acute arrived changed, and one in Hindi stopped the print, and Python "was not found" (21 Dec 2026).
    $code = "import sys, json, sysconfig; s=chr(92); w='WindowsApps' in (sys.executable+s+sys.base_prefix).split(s); " +
        "v=tuple(sys.version_info[:2]); why='store' if w else 'arm' if sysconfig.get_platform() == 'win-arm64' else 'new' if v > (3, 14) else " +
        "'' if (3, 12) <= v <= (3, 14) and sys.maxsize > 2**32 else 'old'; " +
        "print(json.dumps(dict(exe='' if why else sys.executable, why=why)))"
    foreach ($t in $tries) {
        try {
            $rest = @()
            if ($t.Count -gt 1) { $rest = @($t[1..($t.Count - 1)]) }
            # a launcher without this version, or the Store's stand-in, answers with an exit code and words: the next one
            $ran = Run-Program $t[0] ($rest + @("-c", $code)) "" 60
            if ($ran.code -ne 0 -or -not $ran.out.Trim()) { continue }
            $got = (Last-Line $ran.out) | ConvertFrom-Json
            if ($got.why -eq "store") { $script:sawStore = $true }
            if ($got.why -eq "new") { $script:sawNew = $true }
            if (-not $got.exe) { continue }
            return [string]$got.exe
        } catch { }
    }
    return ""
}

function Get-Python {
    # Find Python, or offer to install it for the person running this window (no administrator rights needed).
    $found = Find-Python
    if ($found) { return $found }
    if ($AsSid -and $PythonExe) {
        Stop-Here ("The Python found for you (" + $PythonExe + ") could not be run here. Install Python 3.12 from " +
            "python.org for all users, then run this installer again.")
    }
    if ($Update) { Stop-Here "Python 3.12, 3.13 or 3.14 was not found, so the update could not run." }
    if ($script:sawStore) { Say "Python from the Microsoft Store cannot be used here, so the python.org version is needed." }
    if ($script:sawNew) { Say "The Python on this PC is too new for these apps. 3.12 can be installed next to it." }
    Say "This needs Python 3.12, 3.13 or 3.14, and it was not found on this PC."
    $answer = Read-Host "Install it now with Windows' own installer (winget)? Type yes or no"
    if ($answer -notmatch "^(y|yes)$") { Stop-Here "Install Python 3.12 from python.org, then run this installer again." }
    try {
        & winget.exe install -e --id Python.Python.3.12 --architecture x64 --scope user --accept-source-agreements --accept-package-agreements | Out-Host
        if ($LASTEXITCODE -ne 0) { Say ("Windows' installer ended with code " + $LASTEXITCODE + ".") }
    } catch { Say ("Windows' own installer (winget) is not on this PC: " + $_.Exception.Message) }
    $found = Find-Python
    if (-not $found) { Stop-Here "Python was not installed, or this window cannot see it yet. Install Python 3.12 from python.org, then run this installer again." }
    return $found
}

# ---------------------------------------------------------------- is this a pack?

if (-not (Test-Path -LiteralPath (Join-Path $pack "suite\__main__.py"))) { Stop-Here "Some of Nova's files are missing (suite\__main__.py). Download Nova again and start the new installer." }
# A copy of one app's own code (a clone of jarvis-voice) has suite.json at its top and no pack_version.json. Stop before
# anything is copied: it is not a Nova pack.
if ((Test-Path -LiteralPath (Join-Path $pack "suite.json")) -and -not (Test-Path -LiteralPath (Join-Path $pack "pack_version.json"))) {
    Stop-Here ("This folder is one app's own code, not a Nova pack, so there is nothing to install. The installer needs " +
        "a pack folder (SuitePack, or the unzipped SuitePack-windows.zip) with a suite folder and one folder per app. " +
        "suite\README.md, `"Make a pack from this repository`", shows how to make one. To run this " +
        "app on its own, follow the README in " + $pack + " instead.")
}

if ($Trial -and $Elevate) { Stop-Here "A trial never runs elevated. Run Install-Nova-Trial.cmd from a normal window." }
if ($Elevate) {
    # Python is found (or installed) here, as the signed-in person, before Windows asks for permission: the elevated
    # half may run as another account, whose own Python the sign-in tasks could not use.
    $found = Get-Python
    $me = [Security.Principal.WindowsIdentity]::GetCurrent()
    $again = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ('"' + $PSCommandPath + '"'),
        "-AsUser", ('"' + $me.Name + '"'), "-AsSid", $me.User.Value, "-Pause", "-PythonExe", ('"' + $found + '"'))
    if ($Target) { $again += @("-Target", ('"' + $Target.TrimEnd("\") + '"')) }
    if ($Update) { $again += "-Update" }
    if ($Trial) { $again += "-Trial" }
    if ($NoKeys) { $again += "-NoKeys" }
    if ($SkipSetup) { $again += "-SkipSetup" }
    if ($Select.Count -gt 0) { $again += @("-Select", ($Select -join ",")) }
    try { $run = Start-Process -FilePath "powershell.exe" -ArgumentList $again -Verb RunAs -Wait -PassThru }
    catch { Write-Host "Windows did not give permission, so nothing was installed." -ForegroundColor Yellow; exit 1 }
    exit $run.ExitCode
}

Add-Type -AssemblyName System.Windows.Forms | Out-Null

# The signed-in person. Without -AsSid this is whoever runs the script (the normal case: their own administrator window).
$script:acct = @()
if ($AsSid) { $script:acct = @("--user", $AsUser, "--sid", $AsSid) }

function Profile-Dir {
    if ($AsSid) {
        $key = "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList\" + $AsSid
        $dir = (Get-ItemProperty -Path $key -ErrorAction SilentlyContinue).ProfileImagePath
        if ($dir) { return [Environment]::ExpandEnvironmentVariables($dir) }
    }
    return $env:USERPROFILE
}

function User-Folder($name, $fallback) {
    # The signed-in person's Desktop or Programs folder (their own registry settings first: OneDrive may hold it).
    if (-not $AsSid) { return [Environment]::GetFolderPath($name) }
    $home1 = Profile-Dir
    try {
        $k = Get-ItemProperty -Path ("Registry::HKEY_USERS\" + $AsSid + "\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") -ErrorAction Stop
        $v = $k.$name
        if ($v) {
            $v = $v.Replace("%USERPROFILE%", $home1).Replace("%APPDATA%", (Join-Path $home1 "AppData\Roaming")).Replace("%LOCALAPPDATA%", (Join-Path $home1 "AppData\Local"))
            return [Environment]::ExpandEnvironmentVariables($v)
        }
    } catch { }
    return Join-Path $home1 $fallback
}

$folderName = "Suite"
if ($Trial) { $folderName = "SuiteTrial" }        # never the folder of a real install
if (-not $Target) {
    if ($AsSid) { $Target = Join-Path (Profile-Dir) ("AppData\Local\" + $folderName) }
    else { $Target = Join-Path $env:LOCALAPPDATA $folderName }
}
$script:py = ""

function Suite {
    # Runs one "python -m suite" command against the install folder, in this console: it may ask questions.
    $ErrorActionPreference = "Continue"
    $acct = $script:acct
    & $script:py -u -E -s -m suite --root $Target @acct @args | Out-Host
    return $LASTEXITCODE
}

function Suite-Json {
    # Only standard output is JSON. Under "Stop", Windows PowerShell 5.1 turns a native program's first stderr line
    # (a Python warning) into an error when stderr is redirected, so stderr goes to the screen and the preference is
    # relaxed here only.
    $ErrorActionPreference = "Continue"
    $acct = $script:acct
    $text = & $script:py -u -E -s -m suite --root $Target @acct @args | Out-String
    if (-not $text.Trim()) { Stop-Here ("Nova gave no answer to: " + ($args -join " ")) }
    return ($text | ConvertFrom-Json)
}

function Pack-Suite {
    # "python -m suite" run on the unzipped pack itself (its parts), before anything is copied. Its own folder is the
    # working folder, so the package is the pack's. Returns the exit code; the words go to the screen.
    $ErrorActionPreference = "Continue"
    $acct = $script:acct
    Push-Location -LiteralPath $pack
    try { & $script:py -u -E -s -m suite --root $pack @acct @args | Out-Host; return $LASTEXITCODE }
    finally { Pop-Location }
}

function Pack-Json {
    $ErrorActionPreference = "Continue"
    $acct = $script:acct
    Push-Location -LiteralPath $pack
    try { $text = & $script:py -u -E -s -m suite --root $pack @acct @args | Out-String }
    finally { Pop-Location }
    if (-not $text.Trim()) { Stop-Here ("Nova gave no answer to: " + ($args -join " ")) }
    return ($text | ConvertFrom-Json)
}

function Copy-Pack {
    # Puts the pack's files in the install folder. The person's own data, models, keys files and Python
    # environments are never touched, and neither is a settings file they edited.
    New-Item -ItemType Directory -Force -Path $Target | Out-Null
    $skipDirs = @("data", "venvs", "models", "runtime", ".venv", "venv", "node_modules", "__pycache__")
    $skipFiles = @("config.toml", "config.json")
    # /R:2 /W:1: a file a running part holds is tried twice, a second apart, never for hours (robocopy's own default
    # is a million tries, 30 seconds apart, and the output is hidden).
    $ran = Run-Program "robocopy.exe" (@($pack, $Target, "/E", "/R:2", "/W:1", "/NFL", "/NDL", "/NJH", "/NJS", "/NP", "/XD") + $skipDirs + @("/XF") + $skipFiles)
    if ($ran.code -lt 0 -or $ran.code -ge 8) {
        $said = @($ran.out.Split("`n") | Where-Object { $_ -match "0x[0-9A-Fa-f]{8}" } | Select-Object -First 1) -join ""
        if (-not $said) { $said = Last-Line ($ran.out + "`n" + $ran.err) }
        if ($script:logging) { Write-Log ("robocopy ended with code " + $ran.code + ": " + $ran.out.Trim() + " " + $ran.err.Trim()) }
        $free = Free-MB $Target
        if ($said -match "0x00000070" -or ($free -ge 0 -and $free -lt 100)) { Stop-Here "The disk is full. Free some space (Jarvis needs about 3 GB), then try again." }
        if ($ran.code -lt 0) { Stop-Here ("Windows did not start its own copy program (robocopy): " + $ran.err) }
        Stop-Here ("Copying the files did not work (robocopy code " + $ran.code + "). A running app or an antivirus may be holding " +
            "one of them: close the app, or sign out and in again, then try again. Windows says: " + $said.Trim())
    }
    # a settings file that is not there yet comes from the pack once
    foreach ($f in $skipFiles) {
        Get-ChildItem -LiteralPath $pack -Recurse -Filter $f -File -ErrorAction SilentlyContinue | ForEach-Object {
            $rel = $_.FullName.Substring($pack.Length).TrimStart("\")
            $dest = Join-Path $Target $rel
            if (-not (Test-Path -LiteralPath $dest)) {
                New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dest) | Out-Null
                Copy-Item -LiteralPath $_.FullName -Destination $dest
            }
        }
    }
}

function Ask-Parts($parts) {
    # A box with one tick per part. Returns the chosen ids.
    $form = New-Object System.Windows.Forms.Form
    $form.Text = "What do you want to install?"
    $form.StartPosition = "CenterScreen"
    $form.Width = 560
    $form.Height = 120 + 62 * $parts.Count
    $form.FormBorderStyle = "FixedDialog"
    $form.MaximizeBox = $false
    $boxes = @{}
    $y = 14
    foreach ($p in $parts) {
        $cb = New-Object System.Windows.Forms.CheckBox
        $cb.Text = $p.title
        $cb.Left = 16; $cb.Top = $y; $cb.Width = 500; $cb.Checked = [bool]$p.default_on
        if (-not $p.runs_here) { $cb.Enabled = $false; $cb.Checked = $false; $cb.Text = $p.title + " (not for this PC)" }
        $form.Controls.Add($cb)
        $lb = New-Object System.Windows.Forms.Label
        $lb.Text = $p.about
        $lb.Left = 36; $lb.Top = $y + 22; $lb.Width = 490; $lb.Height = 30
        $form.Controls.Add($lb)
        $boxes[$p.id] = $cb
        $y += 62
    }
    $ok = New-Object System.Windows.Forms.Button
    $ok.Text = "Install"; $ok.Left = 420; $ok.Top = $y + 6; $ok.Width = 100
    $ok.DialogResult = [System.Windows.Forms.DialogResult]::OK
    $form.Controls.Add($ok)
    $form.AcceptButton = $ok
    if ($form.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) { Stop-Here "Nothing was installed." }
    $chosen = @()
    foreach ($p in $parts) { if ($boxes[$p.id].Checked) { $chosen += $p.id } }
    return $chosen
}

function Ask-Keys($chosen) {
    # Each key the chosen parts want: typed into a hidden prompt and sent to Nova on standard input.
    # The key is never shown, never written to a file by this script and never put on a command line.
    # One question per key, the needed ones first: a key several parts share is asked once and saved for each of them.
    $ids = @($chosen) -join ","
    $rows = Suite-Json keys --json --parts $ids
    foreach ($r in $rows) {
        if ($r.saved) { Say ("{0} is already saved." -f $r.name); continue }
        Say ""
        Say ("{0} ({1})" -f $r.name, $r.need)
        Say ("  " + $r.why)
        $prompt = "Paste it and press Enter"
        if ($r.need -ne "required") { $prompt += ", or press Enter to skip" }
        $secure = Read-Host -Prompt ("  " + $prompt) -AsSecureString
        $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
        try { $plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) }
        finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
        if (-not $plain) {
            if ($r.need -eq "required") { Say "  Skipped. You can add it later in the Nova window (Setup checks, Fix)." }
            continue
        }
        $acct = $script:acct
        $plain | & $script:py -u -E -s -m suite --root $Target @acct set-key $r.env --parts $ids | Out-Host
        $plain = $null
    }
}

function Make-Shortcuts {
    # Nova makes them itself (with its icons, and one per app); the code below is the fallback for a Nova that
    # cannot (it was never needed so far). A normal install also gets its entry in Windows Settings, Apps.
    $desk = User-Folder "Desktop" "Desktop"
    $progs = User-Folder "Programs" "AppData\Roaming\Microsoft\Windows\Start Menu\Programs"
    $code = Suite shortcuts --desktop $desk --programs $progs
    if (-not $Trial) { Suite register-uninstall | Out-Null }
    if ($code -eq 0) { return }
    . (Join-Path $PSScriptRoot "ShellLink.ps1")
    $app = Join-Path $Target "suite\SuiteApp.ps1"
    $name = "Nova.lnk"
    if ($Trial) { $name = "Nova Trial.lnk" }
    $targets = @(
        (Join-Path (User-Folder "Desktop" "Desktop") $name),
        (Join-Path (User-Folder "Programs" "AppData\Roaming\Microsoft\Windows\Start Menu\Programs") $name)
    )
    foreach ($lnk in $targets) {
        # recorded first, so "python -m suite remove" deletes exactly the shortcuts this installer made
        Suite note-shortcut $lnk | Out-Null
        $s = Get-SuiteLink $lnk
        $s.TargetPath = "powershell.exe"
        $s.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$app`" -Root `"$Target`" -Python `"$script:py`""
        $s.WorkingDirectory = $Target
        $s.Description = "Jarvis, Second Brain and your agents"
        $s.Save()
    }
}

# ---------------------------------------------------------------- the helper program (Python), before the window can open

# amd64 on every PC, an ARM one too: the apps' packages are the 64-bit Intel ones, and Windows 11 on ARM runs those.
$script:PythonUrl = "https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe"

function Save-Web($url, $file) {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $web = New-Object Net.WebClient
    if ($web.Proxy) { $web.Proxy.Credentials = [Net.CredentialCache]::DefaultCredentials }      # a school or work proxy
    try { $web.DownloadFile($url, $file) } finally { $web.Dispose() }
}

function Signer-Of($file) {
    # Who signed this program: the name in the certificate, or "" when Windows does not call the signature valid.
    $sig = Get-AuthenticodeSignature -LiteralPath $file
    if ([string]$sig.Status -ne "Valid" -or -not $sig.SignerCertificate) { return "" }
    return $sig.SignerCertificate.GetNameInfo("SimpleName", $false)
}

function Install-FromWeb {
    # Python's own installer, into a new folder that is removed again. It runs only when the Python Software Foundation
    # signed it: whatever else came down is never started. Returns the exit code: 0 good, 41 no download, 42 not theirs.
    $dir = Join-Path (Join-Path $env:TEMP "Nova") ("python-" + [Guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $file = Join-Path $dir "python-3.12.10-amd64.exe"
    try {
        Write-Log ("Getting " + $script:PythonUrl)
        try { Save-Web $script:PythonUrl $file }
        catch { Write-Log ("The download did not work: " + $_.Exception.GetBaseException().Message); return 41 }
        $signer = ""
        try { $signer = Signer-Of $file } catch { Write-Log ("The signature could not be read: " + $_.Exception.Message) }
        if ($signer -cne "Python Software Foundation") {
            Write-Log ("The download was not started: it is not signed by the Python Software Foundation. Signer: '" + $signer + "'.")
            return 42
        }
        # for this person only, so no administrator; it goes where Find-Python looks (AppData\Local\Programs\Python\Python312)
        # without its tests, manuals and developer files: on a clean PC each part took two minutes (25 Dec 2026)
        $run = Run-Program $file @("/quiet", "InstallAllUsers=0", "PrependPath=0", "Include_launcher=0", "Include_test=0", "Include_doc=0", "Include_dev=0")
        Write-Log ("Python's installer ended with code " + $run.code + ". " + $run.err)
        return $run.code
    } finally { Remove-Item -LiteralPath $dir -Recurse -Force -ErrorAction SilentlyContinue }
}

function Start-SecondTry($h, $why) {
    # Windows' own installer (winget) is not on every PC (Windows Sandbox has none) and can fail: the same button goes on
    # with python.org's installer, in a hidden step of its own so that this window keeps moving.
    $h.second = $true
    $h.said = $why
    Write-Log ("Python with winget did not work." + $why + " Trying python.org.")
    $h.window.FindName("Words").Text = "Still on it: getting Python from python.org. Nova opens by itself when it is done, in a few minutes."
    try {
        $h.run = Start-Process -FilePath "powershell.exe" -WindowStyle Hidden -PassThru -ArgumentList @("-NoProfile",
            "-ExecutionPolicy", "Bypass", "-File", ('"' + (Join-Path $PSScriptRoot "Install-Suite.ps1") + '"'), "-GetPython")
        $null = $h.run.Handle
        $h.timer.Start()
    } catch {
        $h.said += " Getting it from python.org could not be started: " + $_.Exception.GetBaseException().Message
        $h.window.Close()
    }
}

function Watch-Helper($h) {
    # Twice a second while the small window installs Python: has the run ended, and is Python there now?
    if (-not $h.run.HasExited) {
        if ($h.second -or ((Get-Date) - $h.since).TotalMinutes -lt 10) { return }
        $h.timer.Stop()
        $null = Run-Program "taskkill.exe" @("/PID", [string]$h.run.Id, "/T", "/F") "" 20      # winget and what it started
        Start-SecondTry $h " Windows' installer was not done after 10 minutes, so it was ended."
        return
    }
    $h.timer.Stop()
    $code = $h.run.ExitCode
    # whether Python is there now counts, not the code: winget also ends with one when there was nothing to do
    if (Find-Python) { $h.window.Close(); return }
    if (-not $h.second) { Start-SecondTry $h (" Windows' installer ended with code " + $code + "."); return }
    if ($code -eq 41) { $h.said += " Python could not be downloaded from python.org: is the internet connection on?" }
    elseif ($code -eq 42) { $h.said += " The download from python.org was not the real one, so it was not used." }
    else { $h.said += " The installer from python.org ended with code " + $code + "." }
    $h.window.Close()
}

function New-HelperWindow($more) {
    # Nova's own window needs Python to say anything, so this small one comes before it: what is missing, in plain words,
    # and one button. The installer it starts (Windows' own, winget; then python.org's) works out of sight; this window closes
    # when Python is there, or when both did not work.
    $light = 1
    try { $light = [int](Get-ItemProperty "HKCU:\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize" -Name AppsUseLightTheme -ErrorAction Stop).AppsUseLightTheme } catch { }
    if ($env:NOVA_PICTURE_MODE) { $light = [int]($env:NOVA_PICTURE_MODE -eq "light") }
    # SuiteApp.ps1's colours: ground, words, quiet words, blue, line
    $c = @("#020306", "#F4F6FC", "#96A0B6", "#1E6CFF", "#1C2538")
    if ($light) { $c = @("#E9EEF8", "#050A1C", "#40475B", "#1E6CFF", "#C2CDE4") }
    $small = [Windows.Markup.XamlReader]::Parse(@"
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation" xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Nova" Width="560" SizeToContent="Height" ResizeMode="NoResize" WindowStartupLocation="CenterScreen"
        Background="$($c[0])" Foreground="$($c[1])" FontFamily="Segoe UI" FontSize="14" UseLayoutRounding="True">
  <Border Padding="28,26,28,28"><DockPanel>
    <Image x:Name="Star" DockPanel.Dock="Left" Width="64" Height="64" Margin="0,4,22,0" VerticalAlignment="Top"/>
    <StackPanel>
      <TextBlock Text="First, one free helper" FontSize="26" FontFamily="Segoe UI Light"/>
      <TextBlock x:Name="Words" TextWrapping="Wrap" Margin="0,6,0,0"
                 Text="Nova needs a free program called Python. This installs it for you. There is nothing to choose, and it takes a minute or two."/>
      <TextBlock x:Name="More" TextWrapping="Wrap" FontSize="12" Foreground="$($c[2])" Margin="0,8,0,0"/>
      <ProgressBar x:Name="Bar" Height="6" IsIndeterminate="True" Foreground="$($c[3])" Background="$($c[4])" BorderThickness="0" Margin="0,20,0,0" Visibility="Collapsed"/>
      <Button x:Name="Go" Content="Install it" HorizontalAlignment="Left" Margin="0,18,0,0" FontWeight="SemiBold" Foreground="#FFFFFF" Cursor="Hand">
        <Button.Template>
          <ControlTemplate TargetType="Button">
            <Border Background="$($c[3])" CornerRadius="5" Padding="22,9"><ContentPresenter/></Border>
          </ControlTemplate>
        </Button.Template>
      </Button>
    </StackPanel>
  </DockPanel></Border>
</Window>
"@)
    try {
        $star = [IO.MemoryStream]::new([IO.File]::ReadAllBytes((Join-Path $PSScriptRoot "nova.ico")))
        $sizes = New-Object System.Windows.Media.Imaging.IconBitmapDecoder($star, "None", "OnLoad")
        $small.Icon = $sizes.Frames[0]
        $small.FindName("Star").Source = @($sizes.Frames | Sort-Object PixelWidth)[-1]
    } catch { }
    if ($more) { $small.FindName("More").Text = $more } else { $small.FindName("More").Visibility = "Collapsed" }
    $timer = New-Object System.Windows.Threading.DispatcherTimer
    $timer.Interval = [TimeSpan]::FromMilliseconds(500)
    $script:helper = @{ window = $small; timer = $timer; run = $null; asked = $false; second = $false; said = ""; since = $null }
    $timer.Add_Tick({ Watch-Helper $script:helper })
    $small.FindName("Go").Add_Click({
        $h = $script:helper
        $h.asked = $true
        $h.window.FindName("Go").Visibility = "Collapsed"
        $h.window.FindName("Bar").Visibility = "Visible"
        $h.window.FindName("Words").Text = "Installing Python. Nova opens by itself when it is done, in a minute or two."
        try {
            $h.run = Start-Process -FilePath "winget.exe" -WindowStyle Hidden -PassThru -ArgumentList @("install", "-e", "--id",
                "Python.Python.3.12", "--architecture", "x64", "--scope", "user", "--accept-source-agreements", "--accept-package-agreements")
            $h.since = Get-Date
            $null = $h.run.Handle                       # without it Windows PowerShell 5.1 has no exit code later
            $h.timer.Start()
        } catch {
            Start-SecondTry $h (" Windows' own installer (winget) could not be started: " + $_.Exception.GetBaseException().Message)
        }
    })
    $small.Add_Closed({
        $script:helper.timer.Stop()
        if ($script:helper.run -and -not $script:helper.run.HasExited) { $script:helper.said += " Its window was closed before it was done." }
    })
    return $small
}

# ---------------------------------------------------------------- the window and the copy step

if ($CopyOnly) {
    # the window's copy step: the same copy as below, in a hidden window; Stop-Here ends it with exit 1
    if ($Trial) { Stop-Here "A trial is installed with Install-Nova-Trial.cmd." }
    Copy-Pack
    exit 0
}

if ($GetPython) { exit (Install-FromWeb) }

if ($Window) {
    # Nova-Setup.exe, or a double-click on Install-Nova.cmd: no console, every question is in the Nova window
    Add-Type -AssemblyName PresentationFramework | Out-Null
    if ($Trial) { Stop-Here "A trial is installed with Install-Nova-Trial.cmd." }
    $script:py = Find-Python
    if ($script:logging) { Write-Log ("Python: " + $script:py + ". Store Python seen: " + $script:sawStore + ". Too new seen: " + $script:sawNew + ".") }
    if (-not $script:py) {
        $more = ""
        if ($script:sawStore) { $more = "The Python from the Microsoft Store that is here cannot be used. This one goes next to it and changes nothing else." }
        if ($script:sawNew) { $more = "The Python that is here is too new for Nova. This one goes next to it and changes nothing else." }
        $first = New-HelperWindow $more          # never $window: that is this script's own -Window switch
        $first.ShowDialog() | Out-Null
        if (-not $script:helper.asked) {
            # the window was closed with its X: the person knows, so no second box
            Write-Log "The helper program (Python) was not wanted. Nothing was installed."
            exit 0
        }
        Write-Log ("The small window for Python is done." + $script:helper.said)
        if ($script:helper.run -and -not $script:helper.run.HasExited) {
            # closed half way: the hidden installer goes on, and a Python it is still writing must not be used yet
            Stop-Here "Python is still being installed. Start the Nova installer again in a few minutes."
        }
        $script:py = Find-Python
        if (-not $script:py) {
            Stop-Here ("The helper program (Python) could not be installed." + $script:helper.said +
                " Get Python 3.12 from python.org and install it, then start the Nova installer again.")
        }
    }
    try {
        & (Join-Path $PSScriptRoot "SuiteApp.ps1") -Pack $pack -Target $Target -Python $script:py
    } catch {
        Stop-Here ("The Nova window could not open: " + $_.Exception.Message)
    }
    exit 0
}

# ---------------------------------------------------------------- the install

# -Select a,b from cmd.exe arrives as one string: split it
$Select = @($Select | ForEach-Object { $_ -split "," } | ForEach-Object { $_.Trim() } | Where-Object { $_ })

try {
Say "Nova installer"
Say "---------------"
$script:py = Get-Python
Say ("Python: " + $script:py)

if ($Trial -and $Update) { Stop-Here "A trial is never updated. Remove it (python -m suite remove) and make a new one." }

if ($Update) {
    $state = Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $Target "data\install.json") -ErrorAction SilentlyContinue
    $chosen = @()
    if ($state) {
        $old = ConvertFrom-Json $state
        if ($old.trial -eq $true) { Stop-Here "This folder holds a trial install. A trial is never updated, so nothing was changed." }
        $chosen = @($old.selected)
    }
    if ($chosen.Count -eq 0) { Stop-Here "There is no earlier install to update (data\install.json has no parts)." }
} else {
    # The choice and the checks come from the pack itself, before anything is copied into the install folder: a refusal
    # leaves that folder exactly as it was (check 2026-12-04).
    $parts = Pack-Json parts --json
    foreach ($problem in $parts.problems) { Say ("Skipped " + $problem.folder + ": " + $problem.why) }
    if (@($parts.parts).Count -eq 0) { Stop-Here $parts.hint }
    if ($Select.Count -gt 0) { $chosen = $Select }       # no questions (a test run, or a script)
    else { $chosen = Ask-Parts $parts.parts }
    if ($chosen.Count -eq 0) { Stop-Here "Nothing was ticked, so nothing was installed." }
    $pre = @("preflight", "--into", $Target)
    if ($Trial) { $pre += "--trial" }
    $pre += "--select"
    $pre += $chosen
    $code = Pack-Suite @pre
    if ($code -ne 0) { Stop-Here "Nothing was installed and nothing on this PC was changed." }
}

Copy-Pack
Say ("Files are in " + $Target)
# "python -m suite" finds the suite package in the working folder only (-E ignores PYTHONPATH). A double-clicked
# .cmd starts in suite\ and an elevated window in System32, so every command from here on runs in the install folder.
Set-Location -LiteralPath $Target

if (-not $Update) {
    # Friend mode only: the PIN. Open mode has no activation files and skips this; a trial never uses up a PIN.
    $friendCopy = (Test-Path (Join-Path $Target "suite\activation_public.json")) -and (Test-Path (Join-Path $Target "suite\invite.json"))
    if ($friendCopy -and -not $Trial) {
        Say ""
        $code = Suite activate
        if ($code -ne 0) { Stop-Here "Nova was not activated, so nothing was installed. Run this installer again with your PIN." }
    }
    if ($Trial -or $NoKeys) { Say "No keys are asked for. Add them later in the Nova window (Setup checks, Fix)." }
    else { Ask-Keys $chosen }
}

Say ""
Say "Setting up (the first time takes a while: it downloads the parts the apps run on)..."
$applyArgs = @()
if ($Trial) { $applyArgs += "--trial" }
if ($SkipSetup) { $applyArgs += "--skip-setup" }
$applyArgs += "--select"
$applyArgs += $chosen
$code = Suite apply @applyArgs
Make-Shortcuts
Say ""
if ($code -eq 0) { Say "Done. Open Nova from your desktop or Start menu." }
else { Say "Done, but some steps need attention. Open Nova and press Fix under Setup checks." }
if ($Pause) { Read-Host "Press Enter to close this window" | Out-Null }
exit $code
} catch {
    # anything unexpected ends with words and a paused window, never a window that closes before it can be read
    Stop-Here ("The installer stopped: " + $_.Exception.Message + " (line " + $_.InvocationInfo.ScriptLineNumber + ")")
}
