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
#   Install-Suite.ps1 -Window            what a double-click on Install-Nova.cmd runs: finds Python (or offers to install
#                                        it), then opens Nova window (SuiteApp.ps1) on its install pages. No console.
#   Install-Suite.ps1 -CopyOnly -Target <folder>
#                                        only copies the pack's files into the folder (the window's copy step).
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
    [switch]$CopyOnly
)
$ErrorActionPreference = "Stop"

$pack = Split-Path -Parent $PSScriptRoot          # the folder that holds suite\, jarvis\, ...
$script:sawStore = $false

function Say($text) { Write-Host $text }
function Stop-Here($text) {
    Write-Host ""
    Write-Host $text -ForegroundColor Yellow
    if ($Pause) { Read-Host "Press Enter to close this window" | Out-Null }
    exit 1
}

function Find-Python {
    # Python 3.12 or newer: the one we were told about, else the py launcher (the newest it knows last), else python
    # on the PATH, else the usual install folders (a Python just installed by winget is not on this window's PATH yet).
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
    # 64-bit only: the parts' packages (onnxruntime, PySide6...) have no 32-bit builds
    $code = "import sys; s=chr(92); w='WindowsApps' in (sys.executable+s+sys.base_prefix).split(s); " +
        "print('store' if w else (sys.executable if sys.version_info >= (3, 12) and sys.maxsize > 2**32 else ''))"
    $ErrorActionPreference = "Continue"           # a Python that writes to stderr must not stop the search
    foreach ($t in $tries) {
        try {
            $exe = $t[0]
            $rest = @()
            if ($t.Count -gt 1) { $rest = $t[1..($t.Count - 1)] }
            $out = & $exe @rest -c $code 2>$null
            if ($LASTEXITCODE -ne 0 -or -not $out) { continue }
            $out = ($out | Select-Object -First 1).Trim()
            if ($out -eq "store") { $script:sawStore = $true; continue }
            return $out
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
    if ($Update) { Stop-Here "Python 3.12 or newer was not found, so the update could not run." }
    if ($script:sawStore) { Say "Python from the Microsoft Store cannot be used here, so the python.org version is needed." }
    Say "This needs Python 3.12 or newer, and it was not found on this PC."
    $answer = Read-Host "Install it now with Windows' own installer (winget)? Type yes or no"
    if ($answer -notmatch "^(y|yes)$") { Stop-Here "Install Python 3.12 from python.org, then run this installer again." }
    & winget.exe install -e --id Python.Python.3.12 --scope user --accept-source-agreements --accept-package-agreements
    $found = Find-Python
    if (-not $found) { Stop-Here "Python was installed, but this window cannot see it yet. Close this window and run the installer again." }
    return $found
}

# ---------------------------------------------------------------- is this a pack?

if (-not (Test-Path (Join-Path $pack "suite\__main__.py"))) { Stop-Here "This does not look like the unzipped Nova folder (suite\__main__.py is missing)." }
# A copy of one app's own code (a clone of jarvis-voice) has suite.json at its top and no pack_version.json. Stop before
# anything is copied: it is not a Nova pack.
if ((Test-Path (Join-Path $pack "suite.json")) -and -not (Test-Path (Join-Path $pack "pack_version.json"))) {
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
    # Runs one "python -m suite" command against the install folder. Output goes to the screen.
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
    & robocopy.exe $pack $Target /E /R:2 /W:1 /NFL /NDL /NJH /NJS /NP /XD @skipDirs /XF @skipFiles | Out-Null
    if ($LASTEXITCODE -ge 8) {
        Stop-Here ("Copying Nova files did not work (robocopy code $LASTEXITCODE). A running part may be holding " +
            "one of its files: stop the parts in the Nova window, or sign out and in again, then run this again.")
    }
    # a settings file that is not there yet comes from the pack once
    foreach ($f in $skipFiles) {
        Get-ChildItem -Path $pack -Recurse -Filter $f -File -ErrorAction SilentlyContinue | ForEach-Object {
            $rel = $_.FullName.Substring($pack.Length).TrimStart("\")
            $dest = Join-Path $Target $rel
            if (-not (Test-Path $dest)) {
                New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dest) | Out-Null
                Copy-Item $_.FullName $dest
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
    $rows = Suite-Json keys --json
    $parts = Suite-Json parts --json
    $wanted = @{}
    foreach ($p in $parts.parts) { if ($chosen -contains $p.id) { foreach ($k in $p.keys) { $wanted[$k.env] = $true } } }
    foreach ($r in $rows) {
        if (-not $wanted.ContainsKey($r.env)) { continue }
        if ($r.saved) { Say ("{0} is already saved." -f $r.env); continue }
        Say ""
        Say ("{0} ({1})" -f $r.env, $r.need)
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
        $plain | & $script:py -u -E -s -m suite --root $Target @acct set-key $r.env | Out-Host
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
    $shell = New-Object -ComObject WScript.Shell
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
        $s = $shell.CreateShortcut($lnk)
        $s.TargetPath = "powershell.exe"
        $s.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$app`" -Root `"$Target`" -Python `"$script:py`""
        $s.WorkingDirectory = $Target
        $s.Description = "Jarvis, Second Brain and your agents"
        $s.Save()
    }
}

# ---------------------------------------------------------------- the window and the copy step

if ($CopyOnly) {
    # the window's copy step: the same copy as below, in a hidden window; Stop-Here ends it with exit 1
    if ($Trial) { Stop-Here "A trial is installed with Install-Nova-Trial.cmd." }
    Copy-Pack
    exit 0
}

if ($Window) {
    # a double-click on Install-Nova.cmd: no console, every question is in the Nova window
    Add-Type -AssemblyName PresentationFramework | Out-Null
    if ($Trial) { Stop-Here "A trial is installed with Install-Nova-Trial.cmd." }
    $script:py = Find-Python
    if (-not $script:py) {
        $q = "Nova needs Python 3.12 or newer, and it was not found on this PC."
        if ($script:sawStore) { $q += " Python from the Microsoft Store cannot be used here." }
        $q += " Install it now with Windows' own installer (winget)? It takes a minute or two and needs no administrator."
        $yes = [System.Windows.MessageBox]::Show($q, "Nova", "YesNo", "Question")
        if ($yes -ne "Yes") {
            [System.Windows.MessageBox]::Show("Install Python 3.12 from python.org, then double-click Install-Nova.cmd again.", "Nova") | Out-Null
            exit 1
        }
        try {
            $w = Start-Process -FilePath "winget.exe" -Wait -PassThru -ArgumentList @("install", "-e", "--id",
                "Python.Python.3.12", "--scope", "user", "--accept-source-agreements", "--accept-package-agreements")
        } catch { $w = $null }
        $script:py = Find-Python
        if (-not $script:py) {
            [System.Windows.MessageBox]::Show("Python could not be installed or found. Install Python 3.12 from python.org, then double-click Install-Nova.cmd again.", "Nova") | Out-Null
            exit 1
        }
    }
    & (Join-Path $PSScriptRoot "SuiteApp.ps1") -Pack $pack -Target $Target -Python $script:py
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
    $state = Get-Content -Raw -Path (Join-Path $Target "data\install.json") -ErrorAction SilentlyContinue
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
Say "Setting up (the first time takes a while: it downloads Python packages and models)..."
$applyArgs = @()
if ($Trial) { $applyArgs += "--trial" }
if ($SkipSetup) { $applyArgs += "--skip-setup" }
$applyArgs += "--select"
$applyArgs += $chosen
$code = Suite apply @applyArgs
Make-Shortcuts
Say ""
if ($code -eq 0) { Say "Done. Open Nova from your desktop or Start menu." }
else { Say "Done, but some steps need attention. Open Nova and use Fix in the setup list." }
if ($Pause) { Read-Host "Press Enter to close this window" | Out-Null }
exit $code
} catch {
    # anything unexpected ends with words and a paused window, never a window that closes before it can be read
    Stop-Here ("The installer stopped: " + $_.Exception.Message + " (line " + $_.InvocationInfo.ScriptLineNumber + ")")
}
