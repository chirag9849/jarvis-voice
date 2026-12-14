# Nova window: Jarvis, Second Brain and your agents in one place.
# It only draws the window. Everything it does is a call to "python -m suite ..." (see suite\cli.py and suite\manage.py).
#   SuiteApp.ps1 -Pack <unzipped pack> -Target <install folder> -Python <python.exe>
#        the installer (Install-Nova.cmd, double-clicked): choose apps, keys and details, installing, then the dashboard
#   SuiteApp.ps1 -Root <install folder> -Python <python.exe>
#        the dashboard (the Nova icon on the desktop and in the Start menu)
#   SuiteApp.ps1 -Root <install folder> -Python <python.exe> -Uninstall
#        remove the whole of Nova (Windows Settings, Apps)
# Long calls run in the background and the window looks at them four times a second, so it never freezes.
# A key is never put on a command line, in a file or in a log: it goes to "python -m suite" on standard input.
# Keep this file ASCII only: Windows PowerShell 5.1 misreads anything else.
param(
    [string]$Root = "",
    [string]$Python = "",
    [string]$Pack = "",
    [string]$Target = "",
    [switch]$Uninstall
)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName PresentationFramework | Out-Null
Add-Type -AssemblyName PresentationCore | Out-Null
Add-Type -AssemblyName WindowsBase | Out-Null
Add-Type -AssemblyName Microsoft.VisualBasic | Out-Null
Add-Type -AssemblyName System.Windows.Forms | Out-Null

if ($Pack) {
    $Pack = $Pack.TrimEnd("\")
    if (-not $Target) { $Target = Join-Path $env:LOCALAPPDATA "Suite" }
    $Root = $Target.TrimEnd("\")
}
if (-not $Root) { $Root = Split-Path -Parent $PSScriptRoot }
$Root = $Root.TrimEnd("\")
# "python -m suite" finds the suite package in the working folder only, whoever started this window. Before the first
# install the install folder may not exist yet: then the unzipped pack is the working folder.
if (Test-Path -LiteralPath $Root) { Set-Location -LiteralPath $Root } else { Set-Location -LiteralPath $Pack }
if (-not $Python) {
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($cmd) { $Python = $cmd.Source }
}
if (-not $Python) {
    [System.Windows.MessageBox]::Show("Python was not found. Run the Nova installer again.", "Nova") | Out-Null
    exit 1
}

function Run-Suite {
    # One quick command; returns its standard output as text. No 2>&1: under "Stop", Windows PowerShell 5.1 turns a
    # native program's first stderr line (a Python warning) into an error when stderr is redirected, so stderr goes
    # nowhere here and the preference is relaxed in this function only (check 2026-12-04).
    $ErrorActionPreference = "Continue"
    $text = & $Python -u -E -s -m suite --root $Root @args | Out-String
    return $text
}

function Run-Json {
    $text = Run-Suite @args
    try { return ($text | ConvertFrom-Json) } catch { return $null }
}

function Quote($text) {
    # One PowerShell single-quoted word. A quote inside (a folder like C:\Users\O'Brien) is doubled, as PowerShell
    # wants. PowerShell also takes the curly quotes as single quotes, so they are doubled too.
    $t = [string]$text
    foreach ($q in @("'", [string][char]0x2018, [string][char]0x2019, [string][char]0x201A, [string][char]0x201B)) {
        $t = $t.Replace($q, $q + $q)
    }
    return "'" + $t + "'"
}

function Run-InConsole($arguments) {
    # A longer job that talks to the person (an update, the website steps, a To do item): its own console window.
    $line = "& " + (Quote $Python) + " -E -s -m suite --root " + (Quote $Root) + " $arguments; Write-Host ''; Read-Host 'Press Enter to close this window'"
    Start-Process -FilePath "powershell.exe" -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", $line) -WorkingDirectory $Root | Out-Null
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

function Ascii-Json($text) {
    # Python reads standard input in the PC's own code page: anything past plain ASCII goes as \uXXXX.
    $sb = New-Object System.Text.StringBuilder
    foreach ($ch in ([string]$text).ToCharArray()) {
        if ([int]$ch -gt 126) { [void]$sb.Append(('\u{0:x4}' -f [int]$ch)) } else { [void]$sb.Append($ch) }
    }
    return $sb.ToString()
}

function Is-Admin {
    $me = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    return $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Answer-Args($file, $argList, $elevate) {
    # --user and --sid: when Windows asks for another account's password, the command still works for this person.
    $all = @("-u", "-E", "-s", "-m", "suite", "--root", $Root)
    if ($elevate) {
        $me = [Security.Principal.WindowsIdentity]::GetCurrent()
        $all += @("--user", $me.Name, "--sid", $me.User.Value)
    }
    return $all + @("--answer-file", $file) + @($argList)
}

function Start-Answer-Process($file, $argList, $elevate) {
    # Runs "python -m suite" with its answer going to a file (the window reads it while it runs). With $elevate,
    # Windows asks for permission first; a "No" throws.
    $all = Answer-Args $file $argList $elevate
    if ($elevate) {
        $line = "Set-Location -LiteralPath " + (Quote $Root) + "; & " + (Quote $Python) + " " +
            ((@($all) | ForEach-Object { Quote $_ }) -join " ") + "; exit `$LASTEXITCODE"
        $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($line))
        return Start-Process -FilePath "powershell.exe" -Verb RunAs -WindowStyle Hidden -PassThru -ArgumentList @(
            "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-EncodedCommand", $encoded)
    }
    return Start-Process -FilePath $Python -ArgumentList ((@($all) | ForEach-Object { Win-Arg $_ }) -join " ") `
        -WorkingDirectory $Root -WindowStyle Hidden -PassThru
}

function New-AnswerFile {
    return (Join-Path $env:TEMP ("suite-answer-" + [guid]::NewGuid().ToString("N") + ".jsonl"))
}

# ---------------------------------------------------------------- remove the whole of Nova (Windows Settings, Apps)

if ($Uninstall) {
    $plan = Run-Json remove-all --plan --json
    if ($null -eq $plan -or -not $plan.ok) {
        $why = "Nova could not read what it would remove."
        if ($plan -and $plan.words) { $why = $plan.words }
        [System.Windows.MessageBox]::Show($why, "Remove Nova") | Out-Null
        exit 1
    }
    $lines = @("Remove Nova from this PC?", "")
    if (@($plan.titles).Count -gt 0) { $lines += ("Apps: " + (@($plan.titles) -join ", ")) }
    $lines += "Every app is stopped. Its sign-in tasks, shortcuts and Python environments are removed."
    if (@($plan.keys_removed).Count -gt 0) { $lines += ("Keys and details removed: " + (@($plan.keys_removed) -join ", ")) }
    foreach ($k in @($plan.keys_kept)) { $lines += ("Kept: " + $k.env + ". " + $k.why) }
    if ($plan.folder_deleted) { $lines += ("The folder " + $plan.folder + " is deleted, with your data in it.") }
    else { $lines += ("The folder " + $plan.folder + " is kept. Delete it yourself afterwards.") }
    if (@($plan.tasks).Count -gt 0 -and -not (Is-Admin)) {
        $lines += ""
        $lines += "Windows will ask you once for permission. It is needed to remove the sign-in tasks."
    }
    $yes = [System.Windows.MessageBox]::Show(($lines -join "`n"), "Remove Nova", "YesNo", "Warning")
    if ($yes -ne "Yes") { exit 0 }
    # nothing of this window may hold the folder that is about to be deleted
    Set-Location -LiteralPath $env:TEMP
    [IO.Directory]::SetCurrentDirectory($env:TEMP)
    $file = New-AnswerFile
    $code = 1
    try {
        $p = Start-Answer-Process $file @("remove-all", "--json") (@($plan.tasks).Count -gt 0 -and -not (Is-Admin))
        $p.WaitForExit()
        $code = $p.ExitCode
    } catch {
        [System.Windows.MessageBox]::Show("Windows did not give permission, so nothing was removed.", "Remove Nova") | Out-Null
        exit 1
    }
    $words = "Nova gave no answer. Open Nova and try again."
    try {
        $got = (Get-Content -Raw -LiteralPath $file) | ConvertFrom-Json
        if ($got.words) { $words = $got.words }
    } catch { }
    Remove-Item -LiteralPath $file -ErrorAction SilentlyContinue
    [System.Windows.MessageBox]::Show($words, "Remove Nova") | Out-Null
    exit $code
}

$xaml = @"
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Nova" Width="1180" Height="720" MinWidth="640" MinHeight="460" WindowStartupLocation="CenterScreen"
        WindowState="Maximized" Background="#F4F5F8" FontFamily="Segoe UI" FontSize="13">
  <Window.Resources>
    <Style TargetType="Button">
      <Setter Property="Padding" Value="14,6"/>
      <Setter Property="Margin" Value="0,0,8,6"/>
      <Setter Property="MinWidth" Value="80"/>
    </Style>
  </Window.Resources>
  <DockPanel>
    <Border DockPanel.Dock="Top" Background="#FFFFFF" BorderBrush="#E3E5EA" BorderThickness="0,0,0,1" Padding="20,12">
      <DockPanel>
        <Image x:Name="HeaderIcon" DockPanel.Dock="Left" Width="40" Height="40" Margin="0,0,14,0"/>
        <StackPanel VerticalAlignment="Center">
          <TextBlock x:Name="HeaderTitle" Text="Nova" FontSize="22" FontWeight="SemiBold"/>
          <TextBlock x:Name="HeaderSub" Text="Jarvis, Second Brain and your agents" Foreground="#5F6368" TextWrapping="Wrap"/>
        </StackPanel>
      </DockPanel>
    </Border>
    <Border DockPanel.Dock="Bottom" Background="#FFFFFF" BorderBrush="#E3E5EA" BorderThickness="0,1,0,0" Padding="20,10,14,4">
      <DockPanel>
        <WrapPanel DockPanel.Dock="Right" VerticalAlignment="Center">
          <Button x:Name="BackBtn" Content="Back" Visibility="Collapsed"/>
          <Button x:Name="NextBtn" Content="Next" Visibility="Collapsed" FontWeight="SemiBold"/>
          <Button x:Name="SkipKeysBtn" Content="Skip keys for now" Visibility="Collapsed"/>
          <Button x:Name="InstallBtn" Content="Install" Visibility="Collapsed" FontWeight="SemiBold"/>
          <Button x:Name="DoneBtn" Content="Open the dashboard" Visibility="Collapsed" FontWeight="SemiBold"/>
        </WrapPanel>
        <TextBlock x:Name="Message" TextWrapping="Wrap" VerticalAlignment="Center" Margin="0,0,16,6" Foreground="#333333"/>
      </DockPanel>
    </Border>
    <TextBlock x:Name="Banner" DockPanel.Dock="Top" TextWrapping="Wrap" Margin="20,12,20,0" Visibility="Collapsed"
               Foreground="#8A1C1C" Background="#FDECEC" Padding="10"/>
    <Grid>
      <ScrollViewer x:Name="ChoosePage" VerticalScrollBarVisibility="Auto" Visibility="Collapsed">
        <StackPanel Margin="20,16,20,20">
          <TextBlock Text="Choose your apps" FontSize="20" FontWeight="SemiBold"/>
          <TextBlock x:Name="ChooseText" TextWrapping="Wrap" Margin="0,4,0,14" Foreground="#5F6368"
                     Text="Tick the apps you want on this PC. You can add or remove apps later from the Nova icon."/>
          <WrapPanel x:Name="ChooseCards"/>
        </StackPanel>
      </ScrollViewer>
      <ScrollViewer x:Name="KeysPage" VerticalScrollBarVisibility="Auto" Visibility="Collapsed">
        <StackPanel Margin="20,16,20,20">
          <TextBlock x:Name="KeysTitle" Text="Your keys and details" FontSize="20" FontWeight="SemiBold"/>
          <TextBlock x:Name="KeysText" TextWrapping="Wrap" Margin="0,4,0,14" Foreground="#5F6368"/>
          <Border x:Name="PinBox" Visibility="Collapsed" Background="#FFFFFF" BorderBrush="#E3E5EA" BorderThickness="1"
                  CornerRadius="6" Padding="14" Margin="0,0,0,10">
            <StackPanel>
              <TextBlock Text="Your PIN" FontSize="15" FontWeight="SemiBold"/>
              <TextBlock x:Name="PinNotice" TextWrapping="Wrap" Foreground="#5F6368" Margin="0,4,0,8"/>
              <TextBox x:Name="PinText" MaxWidth="320" HorizontalAlignment="Left" MinWidth="220" Padding="4"/>
              <TextBlock x:Name="PinResult" TextWrapping="Wrap" Margin="0,6,0,0"/>
            </StackPanel>
          </Border>
          <StackPanel x:Name="KeysPanel"/>
          <TextBlock x:Name="AdminText" TextWrapping="Wrap" Margin="0,8,0,0" Foreground="#5F6368"/>
        </StackPanel>
      </ScrollViewer>
      <ScrollViewer x:Name="InstallPage" VerticalScrollBarVisibility="Auto" Visibility="Collapsed">
        <StackPanel Margin="20,16,20,20">
          <TextBlock x:Name="InstallTitle" Text="Installing" FontSize="20" FontWeight="SemiBold"/>
          <TextBlock x:Name="InstallText" TextWrapping="Wrap" Margin="0,4,0,14" Foreground="#5F6368"
                     Text="This can take a while the first time: it downloads Python packages and models. You can leave this window open and do other things."/>
          <StackPanel x:Name="InstallRows"/>
        </StackPanel>
      </ScrollViewer>
      <ScrollViewer x:Name="DashPage" VerticalScrollBarVisibility="Auto" Visibility="Collapsed">
        <StackPanel Margin="20,16,20,20">
          <WrapPanel Margin="0,0,0,8">
            <Button x:Name="AddAppsBtn" Content="Add apps"/>
            <Button x:Name="KeysBtn" Content="Change keys"/>
            <Button x:Name="UpdateBtn" Content="Update"/>
            <Button x:Name="SiteBtn" Content="My agent website"/>
            <Button x:Name="AddBtn" Content="Add an agent"/>
            <Button x:Name="RefreshBtn" Content="Refresh"/>
            <TextBlock x:Name="VersionText" VerticalAlignment="Center" Margin="8,0,0,6" Foreground="#666666" TextWrapping="Wrap"/>
          </WrapPanel>
          <TextBlock x:Name="TodoTitle" Text="To do" FontSize="18" FontWeight="SemiBold" Margin="0,4,0,8"/>
          <StackPanel x:Name="TodoPanel"/>
          <TextBlock Text="Your apps" FontSize="18" FontWeight="SemiBold" Margin="0,14,0,8"/>
          <WrapPanel x:Name="DashCards"/>
          <Expander x:Name="ChecksBox" Header="Setup checks" Margin="0,16,0,0" FontSize="14">
            <StackPanel x:Name="ChecksPanel" Margin="0,8,0,0"/>
          </Expander>
          <Button x:Name="RemoveAllBtn" Content="Remove Nova" HorizontalAlignment="Left" Margin="0,18,0,0"/>
        </StackPanel>
      </ScrollViewer>
    </Grid>
  </DockPanel>
</Window>
"@
$window = [Windows.Markup.XamlReader]::Parse($xaml)
foreach ($name in @("HeaderIcon", "HeaderTitle", "HeaderSub", "BackBtn", "NextBtn", "InstallBtn", "SkipKeysBtn", "DoneBtn", "Message",
                    "Banner", "ChoosePage", "ChooseCards", "KeysPage", "KeysTitle", "KeysText", "PinBox", "PinNotice",
                    "PinText", "PinResult", "KeysPanel", "AdminText", "InstallPage", "InstallTitle", "InstallText",
                    "InstallRows", "DashPage", "AddAppsBtn", "KeysBtn", "UpdateBtn", "SiteBtn", "AddBtn", "RefreshBtn",
                    "VersionText", "DashCards", "TodoTitle", "TodoPanel", "ChecksBox", "ChecksPanel", "RemoveAllBtn")) {
    Set-Variable -Name ("ui" + $name) -Value $window.FindName($name) -Scope Script
}
$banner = $uiBanner
$message = $uiMessage
$versionText = $uiVersionText
$updateBtn = $uiUpdateBtn
$addBtn = $uiAddBtn
$siteBtn = $uiSiteBtn
$checksPanel = $uiChecksPanel

# ---------------------------------------------------------------- small helpers

function Brush($hex) { return (New-Object System.Windows.Media.BrushConverter).ConvertFromString($hex) }

function New-Text($text, $size, $color) {
    $t = New-Object System.Windows.Controls.TextBlock
    $t.Text = [string]$text; $t.FontSize = $size; $t.TextWrapping = "Wrap"
    $t.Foreground = Brush $color
    return $t
}

function New-Button($text, $onClick, $tag) {
    $b = New-Object System.Windows.Controls.Button
    $b.Content = $text
    $b.Tag = $tag
    $b.Add_Click($onClick)
    return $b
}

function Load-Image($path) {
    # Read into memory: the window never holds the picture's file (a removal deletes that folder).
    if (-not $path -or -not (Test-Path -LiteralPath $path)) { return $null }
    try {
        $ms = [IO.MemoryStream]::new([IO.File]::ReadAllBytes($path))
        $img = New-Object System.Windows.Media.Imaging.BitmapImage
        $img.BeginInit(); $img.CacheOption = "OnLoad"; $img.StreamSource = $ms; $img.EndInit(); $img.Freeze()
        return $img
    } catch { return $null }
}

function New-Card($iconPath, $width) {
    $border = New-Object System.Windows.Controls.Border
    $border.Width = $width
    $border.Margin = "0,0,12,12"
    $border.Padding = "14"
    $border.Background = Brush "#FFFFFF"
    $border.BorderBrush = Brush "#E3E5EA"
    $border.BorderThickness = "1"
    $border.CornerRadius = "8"
    $dock = New-Object System.Windows.Controls.DockPanel
    $img = New-Object System.Windows.Controls.Image
    $img.Width = 44; $img.Height = 44; $img.Margin = "0,0,12,0"; $img.VerticalAlignment = "Top"
    $img.Source = Load-Image $iconPath
    [System.Windows.Controls.DockPanel]::SetDock($img, "Left")
    $dock.Children.Add($img) | Out-Null
    $body = New-Object System.Windows.Controls.StackPanel
    $dock.Children.Add($body) | Out-Null
    $border.Child = $dock
    return @{ border = $border; body = $body }
}

function Say-Msg($text, $bad = $false) {
    $message.Text = [string]$text
    if ($bad) { $message.Foreground = Brush "#8A1C1C" } else { $message.Foreground = Brush "#333333" }
}

function Show-Page($name) {
    foreach ($p in @($uiChoosePage, $uiKeysPage, $uiInstallPage, $uiDashPage)) { $p.Visibility = "Collapsed" }
    foreach ($b in @($uiBackBtn, $uiNextBtn, $uiInstallBtn, $uiSkipKeysBtn, $uiDoneBtn)) { $b.Visibility = "Collapsed" }
    $script:page = $name
    switch ($name) {
        "choose" {
            $uiChoosePage.Visibility = "Visible"; $uiNextBtn.Visibility = "Visible"
            if (-not $script:packMode) { $uiBackBtn.Content = "Back to the dashboard"; $uiBackBtn.Visibility = "Visible" }
        }
        "keys" {
            $uiKeysPage.Visibility = "Visible"; $uiInstallBtn.Visibility = "Visible"
            if ($script:keysMode -eq "install") { $uiSkipKeysBtn.Visibility = "Visible" }
            $uiBackBtn.Content = "Back"; $uiBackBtn.Visibility = "Visible"
        }
        "install" { $uiInstallPage.Visibility = "Visible"; $uiDoneBtn.Visibility = "Visible" }
        "dash" { $uiDashPage.Visibility = "Visible" }
    }
}

# ---------------------------------------------------------------- background calls

$script:calls = New-Object System.Collections.ArrayList       # quick calls: the whole answer at the end
$script:answers = New-Object System.Collections.ArrayList     # long calls: their answer file, read while they run
$script:busy = $false                                         # an install or a removal is running

function Start-Call($where, $argList, $stdinText, $done, $tag) {
    # $where: "pack" (the unzipped pack, before anything is copied) or "root" (the install folder).
    $dir = $Root
    if ($where -eq "pack") { $dir = $Pack }
    $all = @("-u", "-E", "-s", "-m", "suite", "--root", $dir) + @($argList)
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $Python
    $psi.Arguments = ((@($all) | ForEach-Object { Win-Arg $_ }) -join " ")
    $psi.WorkingDirectory = $dir
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    try { $proc = [System.Diagnostics.Process]::Start($psi) }
    catch { & $done "" 1 $tag; return }
    if ($stdinText) { $proc.StandardInput.Write($stdinText) }
    $proc.StandardInput.Close()
    [void]$script:calls.Add(@{ proc = $proc; out = $proc.StandardOutput.ReadToEndAsync();
                               err = $proc.StandardError.ReadToEndAsync(); done = $done; tag = $tag })
}

function Start-Answer($argList, $elevate, $onLine, $done, $tag) {
    $file = New-AnswerFile
    try { $proc = Start-Answer-Process $file $argList $elevate }
    catch {
        & $done 1 "Windows did not give permission, so nothing was changed." $tag
        return
    }
    [void]$script:answers.Add(@{ proc = $proc; file = $file; pos = [long]0; rest = ""; onLine = $onLine;
                                 done = $done; tag = $tag; last = "" })
}

function Read-Answer($a) {
    # New whole lines of an answer file since the last look.
    if (-not (Test-Path -LiteralPath $a.file)) { return }
    $fs = New-Object IO.FileStream($a.file, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]"ReadWrite, Delete")
    try {
        [void]$fs.Seek($a.pos, [IO.SeekOrigin]::Begin)
        $len = [int]($fs.Length - $a.pos)
        if ($len -le 0) { return }
        $buf = New-Object byte[] $len
        $n = $fs.Read($buf, 0, $len)
    } finally { $fs.Close() }
    $a.pos += $n
    $text = $a.rest + [Text.Encoding]::UTF8.GetString($buf, 0, $n)
    $parts = $text.Split("`n")
    $a.rest = $parts[$parts.Length - 1]
    for ($i = 0; $i -lt $parts.Length - 1; $i++) {
        $line = $parts[$i].Trim()
        if (-not $line) { continue }
        $a.last = $line
        if ($a.onLine) { & $a.onLine $line $a.tag }
    }
}

function Poll-Calls {
    foreach ($c in @($script:calls)) {
        if (-not ($c.out.IsCompleted -and $c.err.IsCompleted -and $c.proc.HasExited)) { continue }
        $script:calls.Remove($c)
        $code = $c.proc.ExitCode
        try { & $c.done ([string]$c.out.Result) $code $c.tag }
        catch { Say-Msg ("Something went wrong in the window: " + $_.Exception.Message) $true }
    }
    foreach ($a in @($script:answers)) {
        try { Read-Answer $a } catch { }
        if (-not $a.proc.HasExited) { continue }
        try { Read-Answer $a } catch { }
        if ($a.rest.Trim()) { $a.last = $a.rest.Trim(); if ($a.onLine) { & $a.onLine $a.last $a.tag }; $a.rest = "" }
        $script:answers.Remove($a)
        $code = 1
        try { $code = $a.proc.ExitCode } catch { }
        Remove-Item -LiteralPath $a.file -ErrorAction SilentlyContinue
        try { & $a.done $code $a.last $a.tag }
        catch { Say-Msg ("Something went wrong in the window: " + $_.Exception.Message) $true }
    }
}

function Parse($text) {
    try { return ($text | ConvertFrom-Json) } catch { return $null }
}

# ---------------------------------------------------------------- page 1: choose your apps

$script:packMode = [bool]$Pack
$script:where = "root"
if ($script:packMode) { $script:where = "pack" }
$script:choose = @{}          # id -> @{ box; row }
$script:chosen = @()
$script:optIds = @()           # the add-ons ticked on the choose page, as part.option ids
$script:keysMode = "install"   # install | change
$script:installed = @()

function Installed-Ids {
    # The apps this install folder already has (its own data\install.json).
    $file = Join-Path $Root "data\install.json"
    if (-not (Test-Path -LiteralPath $file)) { return @() }
    try { return @((Get-Content -Raw -LiteralPath $file | ConvertFrom-Json).selected) } catch { return @() }
}

function Open-Choose($preTick) {
    Show-Page "choose"
    Say-Msg "Reading the apps..."
    $uiChooseCards.Children.Clear()
    $script:preTick = @($preTick)
    if ($script:packMode) {
        $script:iconDir = Join-Path $env:TEMP "suite-pack-icons"
        Start-Call "pack" @("parts", "--json", "--icons", $script:iconDir) "" $script:onParts $null
    } else {
        Start-Call "root" @("parts", "--json", "--icons", (Join-Path $Root "data\icons")) "" $script:onParts $null
    }
}

$script:onParts = {
    param($text, $code, $tag)
    $got = Parse $text
    if ($null -eq $got) { Say-Msg "Nova could not read its apps. Run Install-Nova.cmd again." $true; return }
    foreach ($pr in @($got.problems)) { Say-Msg ("Skipped " + $pr.folder + ": " + $pr.why) $true }
    if (@($got.parts).Count -eq 0) { Say-Msg $got.hint $true; return }
    if ($script:packMode) {
        $uiHeaderIcon.Source = Load-Image (Join-Path $script:iconDir "suite.png")
    }
    $script:installed = @(Installed-Ids)
    $script:choose = @{}
    foreach ($p in @($got.parts)) {
        $card = New-Card $p.icon 330
        $box = New-Object System.Windows.Controls.CheckBox
        $box.FontSize = 15; $box.FontWeight = "SemiBold"
        $box.Content = $p.title
        $box.Tag = $p.id
        $note = New-Text "" 12 "#5F6368"
        $isIn = $script:installed -contains $p.id
        if (-not $p.runs_here) {
            $box.IsEnabled = $false; $note.Text = "Not for this PC."
        } elseif ($isIn -and $script:packMode) {
            $box.IsChecked = $true; $box.IsEnabled = $false; $note.Text = "Installed. It is updated with the others."
        } elseif ($isIn) {
            $box.IsChecked = $true; $box.IsEnabled = $false; $note.Text = "Installed."
        } else {
            $box.IsChecked = [bool]$p.default_on
            if (@($script:preTick).Count -gt 0) { $box.IsChecked = ($script:preTick -contains $p.id) }
            if (-not $script:packMode -and @($script:preTick).Count -eq 0) { $box.IsChecked = $false }
            if (@($p.needs_titles).Count -gt 0) { $note.Text = "Needs " + (@($p.needs_titles) -join " and ") + ", so it adds it too." }
        }
        $card.body.Children.Add($box) | Out-Null
        $about = New-Text $p.about 13 "#333333"
        $about.Margin = "0,4,0,4"
        $card.body.Children.Add($about) | Out-Null
        $card.body.Children.Add($note) | Out-Null
        $optBoxes = @()
        if (-not $isIn -and $p.runs_here) {
            foreach ($o in @($p.options)) {
                $ob = New-Object System.Windows.Controls.CheckBox
                $ob.FontSize = 13
                $ob.Margin = "0,6,0,0"
                $sz = ""
                if ($o.size_mb -gt 0) { $sz = "  (about " + [Math]::Round($o.size_mb / 1000.0, 1) + " GB)" }
                $ob.Content = $o.label + $sz
                $ob.Tag = $o.id
                $ob.IsChecked = [bool]$o.default
                $card.body.Children.Add($ob) | Out-Null
                $card.body.Children.Add((New-Text $o.about 12 "#5F6368")) | Out-Null
                $optBoxes += $ob
            }
        }
        $script:choose[$p.id] = @{ box = $box; row = $p; opts = $optBoxes }
        $box.Add_Checked({ param($src, $e) Tick-Needs $src.Tag })
        $box.Add_Unchecked({ param($src, $e) Untick-Users $src.Tag })
        $uiChooseCards.Children.Add($card.border) | Out-Null
    }
    Say-Msg ""
    # a part ticked from the start brings what it needs (the boxes made before it could not be ticked then)
    foreach ($key in @($script:choose.Keys)) {
        if ($script:choose[$key].box.IsChecked -and $script:choose[$key].box.IsEnabled) { Tick-Needs $key }
    }
}

function Tick-Needs($id) {
    foreach ($need in @($script:choose[$id].row.needs)) {
        $other = $script:choose[$need]
        if ($other -and $other.box.IsEnabled -and -not $other.box.IsChecked) {
            $other.box.IsChecked = $true
            Say-Msg ($script:choose[$id].row.title + " needs " + $other.row.title + ", so it is ticked too.")
        }
    }
}

function Untick-Users($id) {
    foreach ($key in @($script:choose.Keys)) {
        $other = $script:choose[$key]
        if ($other.box.IsChecked -and $other.box.IsEnabled -and (@($other.row.needs) -contains $id)) {
            $other.box.IsChecked = $false
            Say-Msg ($other.row.title + " needs " + $script:choose[$id].row.title + ", so it is unticked too.")
        }
    }
}

function Choose-Next {
    $ids = @()
    $script:optIds = @()
    foreach ($key in @($script:choose.Keys)) {
        $c = $script:choose[$key]
        if (-not $c.box.IsChecked) { continue }
        foreach ($ob in @($c.opts)) { if ($ob.IsChecked) { $script:optIds += [string]$ob.Tag } }
        if (-not $c.box.IsEnabled -and -not $script:packMode) { continue }     # already installed
        if (-not $c.row.runs_here) { continue }
        $ids += $c.row.id
    }
    if ($ids.Count -eq 0) { Say-Msg "Tick at least one app." $true; return }
    $script:chosen = $ids
    $script:keysMode = "install"
    Open-Keys $ids
}

# ---------------------------------------------------------------- page 2: your keys and details

$script:keyRows = @()
$script:inputRows = @()
$script:needs = $null

function Open-Keys($ids) {
    Show-Page "keys"
    $uiKeysPanel.Children.Clear()
    $uiPinBox.Visibility = "Collapsed"
    $uiAdminText.Text = ""
    $uiInstallBtn.IsEnabled = $false
    if ($script:keysMode -eq "change") {
        $uiKeysTitle.Text = "Change keys and details"
        $uiInstallBtn.Content = "Save"
    } else {
        $uiKeysTitle.Text = "Your keys and details"
        $uiInstallBtn.Content = "Install"
    }
    $uiKeysText.Text = "Reading what the apps need..."
    Say-Msg ""
    $a = @("needs", "--parts", ($ids -join ","), "--json")
    # from the unzipped pack, an update: the PIN state is the install folder's own
    if ($script:where -eq "pack" -and (Test-Path -LiteralPath (Join-Path $Root "data"))) { $a += @("--into", $Root) }
    Start-Call $script:where $a "" $script:onNeeds $null
}

function Kind-Words($need) { if ($need -eq "required") { return "Required" } else { return "Optional" } }

$script:onNeeds = {
    param($text, $code, $tag)
    $n = Parse $text
    if ($null -eq $n) { $uiKeysText.Text = "Nova could not read what the apps need."; return }
    $script:needs = $n
    $script:keyRows = @()
    $script:inputRows = @()
    $lines = @()
    if ($script:keysMode -eq "change") {
        $lines += "A saved key stays as it is when you leave its box empty. Stop and start an app to make it use a new key."
    } else {
        $lines += ("Installing: " + (@($n.titles) -join ", ") + ".")
        foreach ($a in @($n.added)) { $lines += ($a.title + " is added too: " + (@($a.because) -join " and ") + " needs it.") }
        foreach ($s in @($n.skipped)) { $lines += $s.why }
        foreach ($t in @($n.notes)) { $lines += $t }
        if (@($n.keys).Count -gt 0 -or @($n.inputs).Count -gt 0) {
            $lines += "Each key is saved only on this PC, for your Windows account. Press Test to check a key before you install."
        } else { $lines += "These apps need nothing more from you." }
    }
    $uiKeysText.Text = ($lines -join "`n")
    if ($n.pin.needed -and $script:keysMode -ne "change") {
        $uiPinBox.Visibility = "Visible"
        $uiPinNotice.Text = (@($n.pin.notice) -join "`n")
        if ($n.pin.message) { $uiPinResult.Text = $n.pin.message; $uiPinResult.Foreground = Brush "#8A1C1C" }
    }
    foreach ($k in @($n.keys)) { Add-KeyRow $k }
    foreach ($i in @($n.inputs)) { Add-InputRow $i }
    if ($n.admin -and $script:keysMode -ne "change" -and -not (Is-Admin)) { $uiAdminText.Text = $n.admin }
    Check-Ready
}

function Add-KeyRow($k) {
    $card = New-Card "" 0
    $card.border.ClearValue([System.Windows.FrameworkElement]::WidthProperty)
    $card.border.Margin = "0,0,0,10"
    ($card.border.Child.Children[0]).Visibility = "Collapsed"
    $head = New-Text ($k.name + "   (" + (Kind-Words $k.need) + ")") 15 "#111111"
    $head.FontWeight = "SemiBold"
    $card.body.Children.Add($head) | Out-Null
    $card.body.Children.Add((New-Text ("Used by " + (@($k.parts) -join ", ") + ". " + $k.why) 12 "#5F6368")) | Out-Null
    $line = New-Object System.Windows.Controls.WrapPanel
    $line.Margin = "0,8,0,0"
    $box = New-Object System.Windows.Controls.PasswordBox
    $box.Width = 340; $box.Padding = "4"; $box.Margin = "0,0,8,6"
    $line.Children.Add($box) | Out-Null
    $row = @{ env = $k.env; name = $k.name; need = $k.need; test = $k.test; saved = [bool]$k.saved; box = $box;
              state = ""; result = $null }
    if ($k.test) { $line.Children.Add((New-Button "Test" { param($src, $e) Test-Key $src.Tag } $row)) | Out-Null }
    if ($k.get_url) {
        $url = [string]$k.get_url
        $line.Children.Add((New-Button "Get one" { param($src, $e) Start-Process $src.Tag } $url)) | Out-Null
    }
    $card.body.Children.Add($line) | Out-Null
    $result = New-Text "" 12 "#5F6368"
    if ($k.saved) { $result.Text = "Saved already. Leave the box empty to keep it." ; $result.Foreground = Brush "#2E7D32" }
    $card.body.Children.Add($result) | Out-Null
    $row.result = $result
    $box.Tag = $row
    $box.Add_PasswordChanged({
        param($src, $e)
        $r = $src.Tag
        $r.state = ""
        if ($src.Password) { $r.result.Text = ""; $r.result.Foreground = Brush "#5F6368" }
        elseif ($r.saved) { $r.result.Text = "Saved already. Leave the box empty to keep it."; $r.result.Foreground = Brush "#2E7D32" }
        Check-Ready
    })
    $script:keyRows += $row
    $uiKeysPanel.Children.Add($card.border) | Out-Null
}

function Test-Key($row) {
    $value = $row.box.Password.Trim()
    if (-not $value) { $row.result.Text = "Paste the key first."; $row.result.Foreground = Brush "#8A1C1C"; return }
    $row.state = "testing"
    $row.result.Text = "Testing..."
    $row.result.Foreground = Brush "#5F6368"
    Check-Ready
    Start-Call $script:where @("test-key", $row.env, "--json") ($value + "`n") $script:onTested $row
}

$script:onTested = {
    param($text, $code, $row)
    $got = Parse $text
    if ($null -eq $got) { $row.state = "bad"; $row.result.Text = "The test did not answer. Try again."; Check-Ready; return }
    if ($got.usable) { $row.state = "ok"; $row.result.Foreground = Brush "#2E7D32" }
    else { $row.state = "bad"; $row.result.Foreground = Brush "#8A1C1C" }
    $row.result.Text = $got.words
    Check-Ready
}

function Add-InputRow($i) {
    $card = New-Card "" 0
    $card.border.ClearValue([System.Windows.FrameworkElement]::WidthProperty)
    $card.border.Margin = "0,0,0,10"
    ($card.border.Child.Children[0]).Visibility = "Collapsed"
    $head = New-Text ($i.label + "   (" + (Kind-Words $i.need) + ")") 15 "#111111"
    $head.FontWeight = "SemiBold"
    $card.body.Children.Add($head) | Out-Null
    $card.body.Children.Add((New-Text ("Used by " + (@($i.parts) -join ", ") + ". " + $i.why) 12 "#5F6368")) | Out-Null
    $line = New-Object System.Windows.Controls.WrapPanel
    $line.Margin = "0,8,0,0"
    $row = @{ env = $i.env; label = $i.label; need = $i.need; kind = $i.kind; control = $null; result = $null }
    $start = [string]$i.value
    if (-not $start -and $i.default) { $start = [string]$i.default }
    if ($i.kind -eq "choice") {
        $c = New-Object System.Windows.Controls.ComboBox
        $c.MinWidth = 220; $c.Margin = "0,0,8,6"
        foreach ($ch in @($i.choices)) { [void]$c.Items.Add([string]$ch) }
        if ($start) { $c.SelectedItem = $start }
        $c.Add_SelectionChanged({ Check-Ready })
    } else {
        $c = New-Object System.Windows.Controls.TextBox
        $c.Width = 420; $c.Padding = "4"; $c.Margin = "0,0,8,6"
        $c.Text = $start
        $c.Add_TextChanged({ Check-Ready })
    }
    $row.control = $c
    $line.Children.Add($c) | Out-Null
    if ($i.kind -eq "file" -or $i.kind -eq "folder") {
        $line.Children.Add((New-Button "Browse" { param($src, $e) Browse-For $src.Tag } $row)) | Out-Null
    }
    $card.body.Children.Add($line) | Out-Null
    $result = New-Text "" 12 "#8A1C1C"
    $card.body.Children.Add($result) | Out-Null
    $row.result = $result
    $script:inputRows += $row
    $uiKeysPanel.Children.Add($card.border) | Out-Null
}

function Browse-For($row) {
    if ($row.kind -eq "folder") {
        $d = New-Object System.Windows.Forms.FolderBrowserDialog
        if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { $row.control.Text = $d.SelectedPath }
        return
    }
    $d = New-Object Microsoft.Win32.OpenFileDialog
    $d.Filter = "Programs (*.exe)|*.exe|All files (*.*)|*.*"
    if ($d.ShowDialog($window)) { $row.control.Text = $d.FileName }
}

function Input-Value($row) {
    if ($row.kind -eq "choice") { return [string]$row.control.SelectedItem }
    return $row.control.Text.Trim()
}

function Check-Ready {
    # Install stays switched off until every required key and detail is there, and every typed key with a test passed it.
    $missing = @()
    $other = @()     # what Skip keys for now cannot skip: the PIN, required details, a key being tested
    foreach ($r in $script:keyRows) {
        $typed = $r.box.Password.Trim()
        if ($r.state -eq "testing") { $missing += ($r.name + " (being tested)"); $other += $r.name; continue }
        if ($typed -and $r.test -and $r.state -eq "bad") { $missing += ($r.name + " (the test did not pass)"); continue }
        if ($r.need -eq "required" -and -not $r.saved) {
            if (-not $typed) { $missing += $r.name }
            elseif ($r.test -and $r.state -ne "ok") { $missing += ($r.name + " (press Test)") }
        }
    }
    foreach ($r in $script:inputRows) {
        if ($r.need -eq "required" -and -not (Input-Value $r)) { $missing += $r.label; $other += $r.label }
    }
    if ($uiPinBox.Visibility -eq "Visible" -and -not $uiPinText.Text.Trim()) { $missing += "your PIN"; $other += "your PIN" }
    $uiInstallBtn.IsEnabled = ($missing.Count -eq 0 -and $null -ne $script:needs -and -not $script:busy)
    # Skip keys for now: install without the keys (a friend without a key yet, a test PC). Shown only while a key is
    # still missing; the dashboard then says which key each app needs, and Change keys adds it later.
    $uiSkipKeysBtn.IsEnabled = ($missing.Count -gt 0 -and $other.Count -eq 0 -and $null -ne $script:needs -and -not $script:busy)
    if ($script:page -eq "keys" -and -not $script:busy) {
        if ($missing.Count -gt 0) { Say-Msg ("Still needed: " + ($missing -join ", ") + ".") } else { Say-Msg "" }
    }
}

function Typed-Payload {
    $keys = @{}
    foreach ($r in $script:keyRows) { $v = $r.box.Password.Trim(); if ($v) { $keys[$r.env] = $v } }
    $inputs = @{}
    foreach ($r in $script:inputRows) { $v = Input-Value $r; if ($v) { $inputs[$r.env] = $v } }
    if ($keys.Count -eq 0 -and $inputs.Count -eq 0) { return "" }
    return (Ascii-Json (ConvertTo-Json @{ keys = $keys; inputs = $inputs } -Compress -Depth 3))
}

# ---------------------------------------------------------------- the install: check, copy, PIN, keys, then the steps

function Lock-Keys($on) {
    $script:busy = $on
    $uiBackBtn.IsEnabled = -not $on
    Check-Ready
}

function Begin-Install {
    if ($script:keysMode -eq "change") { Lock-Keys $true; Say-Msg "Saving..."; Step-Save; return }
    Lock-Keys $true
    Say-Msg "Checking this PC..."
    $pre = @("preflight")
    if ($script:packMode) { $pre += @("--into", $Root) }
    $pre += "--select"
    $pre += $script:chosen
    Start-Call $script:where $pre "" $script:onPreflight $null
}

$script:onPreflight = {
    param($text, $code, $tag)
    if ($code -ne 0) {
        $why = $text.Trim()
        if (-not $why) { $why = "Nova could not check this PC." }
        Lock-Keys $false
        Say-Msg ($why + " Nothing was installed and nothing on this PC was changed.") $true
        return
    }
    if ($script:packMode -and -not $script:copied) { Start-Copy } else { Step-Activate }
}

$script:copied = $false
$script:copyProc = $null

function Start-Copy {
    # The installer's own copy step (Install-Suite.ps1 -CopyOnly): your data, models, settings and environments are kept.
    Say-Msg "Copying the files..."
    $installer = Join-Path $Pack "suite\Install-Suite.ps1"
    $argLine = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File " + (Win-Arg $installer) +
        " -CopyOnly -Target " + (Win-Arg $Root)
    try { $script:copyProc = Start-Process -FilePath "powershell.exe" -ArgumentList $argLine -WindowStyle Hidden -PassThru }
    catch { Lock-Keys $false; Say-Msg "The files could not be copied." $true }
}

function Poll-Copy {
    if ($null -eq $script:copyProc -or -not $script:copyProc.HasExited) { return }
    $code = $script:copyProc.ExitCode
    $script:copyProc = $null
    if ($code -ne 0) {
        Lock-Keys $false
        Say-Msg ("Copying Nova files did not work. A running app may be holding one of its files: close it, or " +
            "sign out and in again, then press Install again.") $true
        return
    }
    $script:copied = $true
    $script:where = "root"
    Set-Location -LiteralPath $Root
    Step-Activate
}

function Step-Activate {
    if ($uiPinBox.Visibility -ne "Visible") { Step-Save; return }
    Say-Msg "Checking your PIN..."
    Start-Call "root" @("activate", "--json") ($uiPinText.Text.Trim() + "`n") $script:onActivated $null
}

$script:onActivated = {
    param($text, $code, $tag)
    $got = Parse $text
    if ($null -eq $got -or -not $got.ok) {
        $why = "Your PIN could not be checked. Try again."
        if ($got -and $got.words) { $why = $got.words }
        $uiPinResult.Text = $why
        $uiPinResult.Foreground = Brush "#8A1C1C"
        Lock-Keys $false
        Say-Msg ("Nova was not activated, so nothing was installed. " + $why) $true
        return
    }
    $uiPinResult.Text = $got.words
    $uiPinResult.Foreground = Brush "#2E7D32"
    $uiPinBox.Visibility = "Collapsed"
    Step-Save
}

function Step-Save {
    $payload = Typed-Payload
    if (-not $payload) { Saved-Next; return }
    Say-Msg "Saving your keys and details..."
    Start-Call "root" @("save-keys", "--json") ($payload + "`n") $script:onSaved $null
    $payload = $null
}

$script:onSaved = {
    param($text, $code, $tag)
    $got = Parse $text
    if ($null -eq $got -or -not $got.ok) {
        Lock-Keys $false
        $words = @()
        if ($got) {
            foreach ($prop in $got.problems.PSObject.Properties) {
                $env = $prop.Name
                $hit = $false
                foreach ($r in @($script:keyRows) + @($script:inputRows)) {
                    if ($r.env -eq $env) { $r.result.Text = $prop.Value; $r.result.Foreground = Brush "#8A1C1C"; $hit = $true }
                }
                if (-not $hit) { $words += $prop.Value }
            }
        }
        Say-Msg ("Nothing was saved. Fix the boxes marked in red. " + ($words -join " ")) $true
        return
    }
    foreach ($r in $script:keyRows) { $r.box.Clear() }
    Saved-Next
}

function Saved-Next {
    if ($script:keysMode -eq "change") {
        Lock-Keys $false
        Open-Dashboard
        Say-Msg "Saved. Stop and start an app to make it use a new key."
        return
    }
    Run-Install $script:chosen
}

# ---------------------------------------------------------------- page 3: installing

$script:rows = @{}           # part id (or "suite") -> row controls and counts
$script:stepPart = @{}       # step id -> row key
$script:stepWords = @{}      # step id -> plain words
$script:lastDone = $null

function Run-Install($ids) {
    Show-Page "install"
    $uiDoneBtn.IsEnabled = $false
    $uiInstallTitle.Text = "Installing"
    Say-Msg "Starting..."
    $script:lastDone = $null
    $desk = [Environment]::GetFolderPath("Desktop")
    $progs = [Environment]::GetFolderPath("Programs")
    $elevate = ($script:needs -and $script:needs.admin -and -not (Is-Admin))
    $script:busy = $true
    Start-Answer @("install", "--progress-json", "--parts", (@($ids) -join ","), "--options", (@($script:optIds) -join ","), "--desktop", $desk, "--programs", $progs) `
        $elevate $script:onEvent $script:onInstalled $null
}

function Install-Row($key, $title, $icon) {
    if ($script:rows.ContainsKey($key)) { return $script:rows[$key] }
    $card = New-Card $icon 0
    $card.border.ClearValue([System.Windows.FrameworkElement]::WidthProperty)
    $card.border.Margin = "0,0,0,10"
    $head = New-Text $title 15 "#111111"
    $head.FontWeight = "SemiBold"
    $card.body.Children.Add($head) | Out-Null
    $bar = New-Object System.Windows.Controls.ProgressBar
    $bar.Height = 8; $bar.Margin = "0,6,0,6"; $bar.Maximum = 1; $bar.Value = 0
    $card.body.Children.Add($bar) | Out-Null
    $st = New-Text "Waiting" 13 "#5F6368"
    $card.body.Children.Add($st) | Out-Null
    $retry = New-Button "Retry" { param($src, $e) Retry-Part $src.Tag } $key
    $retry.HorizontalAlignment = "Left"
    $retry.Margin = "0,8,0,0"
    $retry.Visibility = "Collapsed"
    $card.body.Children.Add($retry) | Out-Null
    $row = @{ key = $key; title = $title; bar = $bar; status = $st; retry = $retry; total = 0; done = 0; failed = $false }
    $script:rows[$key] = $row
    $uiInstallRows.Children.Add($card.border) | Out-Null
    return $row
}

$script:onEvent = {
    param($line, $tag)
    $ev = Parse $line
    if ($null -eq $ev) { return }
    if ($ev.event -eq "plan") {
        $icons = Join-Path $Root "data\icons"
        foreach ($p in @($ev.parts)) {
            $icon = Join-Path $icons ($p.id + ".png")
            if (-not (Test-Path -LiteralPath $icon) -and $script:iconDir) { $icon = Join-Path $script:iconDir ($p.id + ".png") }
            [void](Install-Row $p.id $p.title $icon)
        }
        $named = @{}
        foreach ($p in @($ev.parts)) { $named[$p.id] = $true }
        foreach ($s in @($ev.steps)) {
            $key = $s.part
            if (-not $key) { $key = "suite"; [void](Install-Row "suite" "Nova: icons, shortcuts and Windows Settings" "") }
            $named[$key] = $true
        }
        # this run starts the rows it names again (a Retry names one app); the other rows keep what they showed
        foreach ($key in @($named.Keys)) {
            $r = $script:rows[$key]
            $r.total = 0; $r.done = 0; $r.failed = $false; $r.retry.Visibility = "Collapsed"
            $r.status.Text = "Waiting"; $r.status.Foreground = Brush "#5F6368"
        }
        foreach ($s in @($ev.steps)) {
            $key = $s.part
            if (-not $key) { $key = "suite" }
            $script:stepPart[$s.id] = $key
            $script:stepWords[$s.id] = $s.words
            $script:rows[$key].total += 1
        }
        foreach ($key in @($named.Keys)) {
            $r = $script:rows[$key]
            $r.bar.Maximum = [Math]::Max(1, $r.total); $r.bar.Value = 0
            if ($r.total -eq 0) { $r.status.Text = "Nothing to do"; $r.bar.Value = 1 }
        }
        foreach ($s in @($ev.skipped)) { Say-Msg $s.why }
        return
    }
    if ($ev.event -eq "step") {
        $key = $script:stepPart[$ev.id]
        if (-not $key) { return }
        $r = $script:rows[$key]
        switch ($ev.state) {
            "running" { $r.status.Text = ($script:stepWords[$ev.id] + "..."); $r.status.Foreground = Brush "#1A56B0" }
            { $_ -eq "done" -or $_ -eq "skipped" } {
                $r.done += 1; $r.bar.Value = $r.done
                if ($r.done -ge $r.total -and -not $r.failed) { $r.status.Text = "Done"; $r.status.Foreground = Brush "#2E7D32" }
            }
            "failed" {
                $r.failed = $true
                $r.status.Text = ("Did not finish: " + $script:stepWords[$ev.id] + ". " + $ev.why)
                $r.status.Foreground = Brush "#8A1C1C"
                if ($key -ne "suite") { $r.retry.Visibility = "Visible" }
            }
        }
        return
    }
    if ($ev.event -eq "done") { $script:lastDone = $ev }
}

$script:onInstalled = {
    param($code, $last, $tag)
    $script:busy = $false
    $uiDoneBtn.IsEnabled = $true
    if ($null -eq $script:lastDone) {
        Say-Msg ("The install stopped without an answer. " + $last) $true
        $uiInstallTitle.Text = "The install stopped"
        return
    }
    if ($script:lastDone.ok) {
        $uiInstallTitle.Text = "All set"
        Say-Msg ($script:lastDone.words + " Open Nova from your desktop or Start menu any time.")
    } else {
        $uiInstallTitle.Text = "Some apps need attention"
        Say-Msg $script:lastDone.words $true
    }
    if ($script:packMode -and (Test-Path -LiteralPath (Join-Path $Root "data\install.json"))) {
        $script:packMode = $false
        $script:where = "root"
    }
}

function Retry-Part($key) {
    if ($script:busy) { return }
    $r = $script:rows[$key]
    $r.retry.Visibility = "Collapsed"
    $elevate = ($script:needs -and $script:needs.admin -and -not (Is-Admin))
    $uiDoneBtn.IsEnabled = $false
    $uiInstallTitle.Text = ("Trying " + $r.title + " again")
    $script:lastDone = $null
    $script:busy = $true
    $desk = [Environment]::GetFolderPath("Desktop")
    $progs = [Environment]::GetFolderPath("Programs")
    $mine = @($script:optIds | Where-Object { $_ -like ($key + ".*") })
    Start-Answer @("install", "--progress-json", "--parts", $key, "--options", ($mine -join ","), "--desktop", $desk, "--programs", $progs) `
        $elevate $script:onEvent $script:onInstalled $null
}

# ---------------------------------------------------------------- the dashboard

$script:dashBusy = $false
$script:ticks = 0

function Open-Dashboard {
    Show-Page "dash"
    $uiInstallRows.Children.Clear()
    $script:rows = @{}
    Refresh-All
}

function Refresh-All($quick = $false) {
    # $quick: the timer's look every few seconds. It trusts install.json for the tasks and skips the update check, so
    # it stays light. Opening the dashboard, Refresh and the buttons do the full look.
    if ($script:dashBusy) { return }
    $script:dashBusy = $true
    $a = @("dashboard", "--json")
    if ($quick) { $a += "--quick" }
    Start-Call "root" $a "" $script:onDash $quick
}

$script:onDash = {
    param($text, $code, $quick)
    $script:dashBusy = $false
    if ($script:page -ne "dash") { return }
    Draw-Dashboard (Parse $text) $quick
}

function Status-Color($word) {
    switch ($word) {
        "Running" { return "#2E7D32" }
        "Stopped" { return "#9AA0A6" }
        "Needs attention" { return "#E37400" }
        "Switched off" { return "#C5221F" }
        "Trial" { return "#1A56B0" }
        default { return "#C9CCD1" }
    }
}

function Draw-Dashboard($s, $quick) {
    $uiDashCards.Children.Clear()
    $uiTodoPanel.Children.Clear()
    $checksPanel.Children.Clear()
    if ($null -eq $s) {
        $banner.Text = "Nova could not read its own status. Run the Nova installer again."
        $banner.Visibility = "Visible"
        return
    }
    $uiHeaderIcon.Source = Load-Image $s.icon
    if ($s.message) { $banner.Text = $s.message; $banner.Visibility = "Visible" } else { $banner.Visibility = "Collapsed" }
    # buttons for the agents only when this install has them (a Jarvis-only pack has none)
    if ($s.can_add_agent -and -not $s.trial) { $addBtn.Visibility = "Visible" } else { $addBtn.Visibility = "Collapsed" }
    if ($s.can_make_site -and -not $s.trial) { $siteBtn.Visibility = "Visible" } else { $siteBtn.Visibility = "Collapsed" }
    # a trial: no Update, no website, no new agent (each also refuses in "python -m suite"; check 2026-12-04)
    if ($s.trial) { $updateBtn.Visibility = "Collapsed" }
    if ($s.can_add_apps) { $uiAddAppsBtn.Visibility = "Visible" } else { $uiAddAppsBtn.Visibility = "Collapsed" }
    if ($s.can_change_keys) { $uiKeysBtn.Visibility = "Visible" } else { $uiKeysBtn.Visibility = "Collapsed" }
    if ($s.trial) { $uiRemoveAllBtn.Visibility = "Collapsed" } else { $uiRemoveAllBtn.Visibility = "Visible" }
    $script:installed = @()
    foreach ($c in @($s.cards)) {
        if ($c.installed) { $script:installed += $c.id }
        if (-not $c.installed -and $c.status -eq "Not for this PC") { continue }
        $card = New-Card $c.icon 340
        if (-not $c.installed) { $card.border.Opacity = 0.75 }
        $head = New-Text $c.title 16 "#111111"
        $head.FontWeight = "SemiBold"
        $card.body.Children.Add($head) | Out-Null
        $line = New-Object System.Windows.Controls.StackPanel
        $line.Orientation = "Horizontal"
        $line.Margin = "0,4,0,4"
        $dot = New-Object System.Windows.Shapes.Ellipse
        $dot.Width = 10; $dot.Height = 10; $dot.Margin = "0,0,6,0"; $dot.VerticalAlignment = "Center"
        $dot.Fill = Brush (Status-Color $c.status)
        $line.Children.Add($dot) | Out-Null
        $word = New-Text $c.status 13 "#333333"
        $word.FontWeight = "SemiBold"
        $line.Children.Add($word) | Out-Null
        $card.body.Children.Add($line) | Out-Null
        $card.body.Children.Add((New-Text $c.why 12 "#5F6368")) | Out-Null
        if ($c.version) { $card.body.Children.Add((New-Text ("Version " + $c.version) 11 "#80868B")) | Out-Null }
        $buttons = New-Object System.Windows.Controls.WrapPanel
        $buttons.Margin = "0,10,0,0"
        $info = @{ id = $c.id; title = $c.title; page = $c.page }
        if ($c.can_stop) { $buttons.Children.Add((New-Button "Stop" { param($src, $e) Part-Action "stop" $src.Tag } $info)) | Out-Null }
        elseif ($c.can_start) { $buttons.Children.Add((New-Button "Start" { param($src, $e) Part-Action "start" $src.Tag } $info)) | Out-Null }
        if ($c.installed -and $c.has_page) {
            $buttons.Children.Add((New-Button "Open" { param($src, $e) Open-Part $src.Tag } $info)) | Out-Null
        }
        if ($c.can_remove) { $buttons.Children.Add((New-Button "Remove" { param($src, $e) Ask-Remove $src.Tag } $info)) | Out-Null }
        if (-not $c.installed -and $c.status -eq "Not installed" -and $s.can_add_apps) {
            $buttons.Children.Add((New-Button "Add" { param($src, $e) Open-Choose @($src.Tag.id) } $info)) | Out-Null
        }
        foreach ($o in @($c.options)) {
            $orow = New-Object System.Windows.Controls.DockPanel
            $orow.Margin = "0,10,0,0"
            $oinfo = @{ part = $c.id; title = $c.title; option = $o.id; label = $o.label; way = "add" }
            $obtn = $null
            if ($o.can_remove) { $oinfo.way = "remove"; $obtn = New-Button "Remove" { param($src, $e) Option-Action $src.Tag } $oinfo }
            elseif ($o.can_add) { $obtn = New-Button "Add" { param($src, $e) Option-Action $src.Tag } $oinfo }
            if ($obtn) {
                [System.Windows.Controls.DockPanel]::SetDock($obtn, "Right")
                $orow.Children.Add($obtn) | Out-Null
            }
            $otext = New-Object System.Windows.Controls.StackPanel
            $state = "not added"
            if ($o.installed) { $state = "added" }
            $otext.Children.Add((New-Text ($o.label + ": " + $state) 13 "#333333")) | Out-Null
            $otext.Children.Add((New-Text $o.about 12 "#5F6368")) | Out-Null
            $orow.Children.Add($otext) | Out-Null
            $card.body.Children.Add($orow) | Out-Null
        }
        $card.body.Children.Add($buttons) | Out-Null
        $uiDashCards.Children.Add($card.border) | Out-Null
    }
    if (@($s.cards | Where-Object { $_.installed }).Count -eq 0 -and -not $s.message) {
        Say-Msg "Nothing is installed yet. Press Add apps."
    }
    $todo = @($s.todo)
    if ($todo.Count -eq 0) { $uiTodoTitle.Visibility = "Collapsed" } else { $uiTodoTitle.Visibility = "Visible" }
    $undone = @($todo | Where-Object { -not $_.done }).Count
    if ($undone -gt 0) { $uiTodoTitle.Text = "To do first, in this order" } else { $uiTodoTitle.Text = "To do (all done)" }
    $stepNo = 0
    foreach ($t in $todo) {
        $stepNo += 1
        $grid = New-Object System.Windows.Controls.DockPanel
        $grid.Margin = "0,0,0,8"
        $label = "Do it"
        if ($t.done) { $label = "Do it again" }
        $b = New-Button $label { param($src, $e) Run-InConsole ("todo " + (Quote $src.Tag.part) + " " + (Quote $src.Tag.id)) } $t
        [System.Windows.Controls.DockPanel]::SetDock($b, "Right")
        $grid.Children.Add($b) | Out-Null
        $left = New-Object System.Windows.Controls.StackPanel
        $mark = "Step " + $stepNo + ": "
        $color = "#111111"
        if ($t.done) { $mark = "Done (step " + $stepNo + "): "; $color = "#2E7D32" }
        $head = New-Text ($mark + $t.label + " (" + $t.part_title + ")") 14 $color
        $left.Children.Add($head) | Out-Null
        if ($t.why) { $left.Children.Add((New-Text $t.why 12 "#5F6368")) | Out-Null }
        $grid.Children.Add($left) | Out-Null
        $uiTodoPanel.Children.Add($grid) | Out-Null
    }
    $open = 0
    foreach ($row in @($s.checks)) {
        $fixLabel = ""
        if ($row.fix -and $row.status -ne "OK") { $fixLabel = "Fix"; $open += 1 }
        $fixHandler = {
            param($src, $e)
            $checkId = $src.Tag
            Run-InConsole ("fix " + (Quote $checkId))
        }
        Add-Row $checksPanel $row.label $row.note $row.status $fixLabel $fixHandler $row.id
    }
    if ($open -gt 0) { $uiChecksBox.Header = ("Setup checks (" + $open + " to fix)") } else { $uiChecksBox.Header = "Setup checks" }
    if ($s.problems) {
        Say-Msg (@($s.problems | ForEach-Object { "Skipped " + $_.folder + ": " + $_.why }) -join "`n") $true
    }
    if (-not $quick -and -not $s.trial) {
        Start-Call "root" @("update", "--status", "--json") "" $script:onUpdate $null
    }
}

function Add-Row($panel, $title, $subtitle, $status, $buttonText, $onClick, $tag) {
    $grid = New-Object System.Windows.Controls.Grid
    $grid.Margin = "0,0,0,8"
    foreach ($w in @("*", "130", "90")) {
        $c = New-Object System.Windows.Controls.ColumnDefinition
        $c.Width = $w
        $grid.ColumnDefinitions.Add($c)
    }
    $left = New-Object System.Windows.Controls.StackPanel
    $left.Children.Add((New-Text $title 14 "#111111")) | Out-Null
    if ($subtitle) { $left.Children.Add((New-Text $subtitle 12 "#666666")) | Out-Null }
    [System.Windows.Controls.Grid]::SetColumn($left, 0)
    $grid.Children.Add($left) | Out-Null
    $st = New-Text $status 13 "#333333"
    $st.VerticalAlignment = "Center"
    [System.Windows.Controls.Grid]::SetColumn($st, 1)
    $grid.Children.Add($st) | Out-Null
    if ($buttonText) {
        $b = New-Button $buttonText $onClick $tag
        $b.VerticalAlignment = "Center"
        [System.Windows.Controls.Grid]::SetColumn($b, 2)
        $grid.Children.Add($b) | Out-Null
    }
    $panel.Children.Add($grid) | Out-Null
}

$script:onUpdate = {
    param($text, $code, $tag)
    $u = Parse $text
    # open mode with no app that names its repository: no Update button, just how to update by hand
    if ($u -and $u.mode -eq "open" -and -not $u.can_update) { $updateBtn.Visibility = "Collapsed" }
    else { $updateBtn.Visibility = "Visible" }
    $updateBtn.Content = "Update"
    if ($u -and $u.newer) {
        $versionText.Text = "Version " + $u.version + ". A newer one is ready: " + $u.newer
        $updateBtn.Content = "Update to " + $u.newer
    } elseif ($u -and $u.version) {
        $versionText.Text = "Version " + $u.version
    } else { $versionText.Text = "" }
    if ($u -and $u.how) { $versionText.Text = ($versionText.Text + " " + $u.how).Trim() }
}

function Part-Action($action, $info) {
    Say-Msg ($info.title + ": " + $action + "...")
    Start-Call "root" @($action, $info.id) "" $script:onPartDone $info
}

$script:onPartDone = {
    param($text, $code, $info)
    Say-Msg $text.Trim() ($code -ne 0)
    Refresh-All
}

function Open-Part($info) {
    if ($info.page) { Start-Process $info.page; return }
    Say-Msg ("Starting " + $info.title + "...")
    Start-Call "root" @("open", $info.id) "" $script:onPartDone $info
}

function Option-Action($info) {
    # An app's optional add-on (the backup brain): add or remove it. The plan comes first; Remove asks before it goes.
    if ($script:busy) { return }
    $script:busy = $true                                       # a second click while the plan is read starts nothing
    Start-Call "root" @("option", $info.part, $info.option, $info.way, "--plan", "--json") "" $script:onOptionPlan $info
}

$script:onOptionPlan = {
    param($text, $code, $info)
    $plan = Parse $text
    if ($null -eq $plan -or -not $plan.ok) {
        $why = "Nova could not read what this would do."
        if ($plan -and $plan.words) { $why = $plan.words }
        $script:busy = $false
        [System.Windows.MessageBox]::Show($why, $info.label) | Out-Null
        return
    }
    if ($info.way -eq "remove") {
        $yes = [System.Windows.MessageBox]::Show(($plan.words + "`n`nRemove it?"), ("Remove " + $info.label), "YesNo", "Warning")
        if ($yes -ne "Yes") { $script:busy = $false; return }
    }
    Say-Msg ($plan.words + " This can take a few minutes. You can keep using the window.")
    Start-Call "root" @("option", $info.part, $info.option, $info.way, "--json") "" $script:onOptionDone $info
}

$script:onOptionDone = {
    param($text, $code, $info)
    $script:busy = $false
    $got = Parse $text
    if ($got -and $got.words) { Say-Msg $got.words (-not $got.ok) }
    else { Say-Msg ($info.label + " gave no answer. Press Refresh.") $true }
    Refresh-All
}

function Ask-Remove($info) {
    if ($script:busy) { return }
    Start-Call "root" @("remove", $info.id, "--plan", "--json") "" $script:onRemovePlan $info
}

$script:onRemovePlan = {
    param($text, $code, $info)
    $plan = Parse $text
    if ($null -eq $plan -or -not $plan.ok) {
        $why = "Nova could not read what it would remove."
        if ($plan -and $plan.words) { $why = $plan.words }
        [System.Windows.MessageBox]::Show($why, "Remove " + $info.title) | Out-Null
        return
    }
    $lines = @(("Remove " + $plan.title + " from this PC?"), "", "This will:")
    if ($plan.running) { $lines += "- stop it" }
    if ($plan.task) { $lines += "- remove its sign-in task" }
    if ($plan.shortcut) { $lines += "- delete its Start menu shortcut" }
    if ($plan.venv) { $lines += "- delete its Python environment" }
    if ($plan.folder) { $lines += ("- delete its folder, with its data: " + $plan.folder) }
    if (@($plan.keys_removed).Count -gt 0) { $lines += ("- remove these keys and details: " + (@($plan.keys_removed) -join ", ")) }
    foreach ($k in @($plan.keys_kept)) { $lines += ("Kept: " + $k.env + ". " + $k.why) }
    $lines += ""
    $lines += "Your other apps keep running."
    if ($plan.task -and -not (Is-Admin)) { $lines += "Windows will ask you once for permission, to remove the sign-in task." }
    $yes = [System.Windows.MessageBox]::Show(($lines -join "`n"), ("Remove " + $plan.title), "YesNo", "Warning")
    if ($yes -ne "Yes") { return }
    $script:busy = $true
    Say-Msg ("Removing " + $plan.title + "...")
    Start-Answer @("remove", $plan.part, "--json") ([bool]$plan.task -and -not (Is-Admin)) $null $script:onRemoved $plan
}

$script:onRemoved = {
    param($code, $last, $plan)
    $script:busy = $false
    $got = Parse $last
    if ($got -and $got.words) { Say-Msg $got.words (-not $got.ok) }
    elseif ($last) { Say-Msg $last ($code -ne 0) }
    else { Say-Msg "The removal gave no answer. Press Refresh." $true }
    Refresh-All
}

function Remove-Everything {
    # The same as Windows Settings, Apps, Suite, Uninstall: this window closes and a new one asks first.
    $args2 = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File " + (Win-Arg $PSCommandPath) + " -Root " +
        (Win-Arg $Root) + " -Python " + (Win-Arg $Python) + " -Uninstall"
    Start-Process -FilePath "powershell.exe" -ArgumentList $args2 -WorkingDirectory $env:TEMP -WindowStyle Hidden | Out-Null
    $window.Close()
}

# ---------------------------------------------------------------- buttons

function Guarded($block) {
    try { & $block } catch { Say-Msg ("Something went wrong in the window: " + $_.Exception.Message) $true }
}

$uiNextBtn.Add_Click({ Guarded { Choose-Next } })
$uiInstallBtn.Add_Click({ Guarded { Begin-Install } })
$uiSkipKeysBtn.Add_Click({
    Guarded {
        # Keys typed but not passed are not sent: only the PIN and the details go on, then the install.
        foreach ($r in $script:keyRows) { $r.box.Clear() }
        Say-Msg "Installing without keys. Add them later with Change keys on the dashboard."
        Begin-Install
    }
})
$uiBackBtn.Add_Click({
    Guarded {
        if ($script:page -eq "keys" -and $script:keysMode -eq "install") { Show-Page "choose"; Say-Msg "" }
        else { Open-Dashboard }
    }
})
$uiDoneBtn.Add_Click({ Guarded { Open-Dashboard } })
$uiPinText.Add_TextChanged({ Check-Ready })
$uiAddAppsBtn.Add_Click({ Guarded { Open-Choose @() } })
$uiKeysBtn.Add_Click({ Guarded { $script:keysMode = "change"; Open-Keys $script:installed } })
$uiRemoveAllBtn.Add_Click({ Guarded { Remove-Everything } })
$updateBtn.Add_Click({ Run-InConsole "update" })        # in a trial these are hidden, and the commands refuse anyway
$siteBtn.Add_Click({ Run-InConsole "site" })
$uiRefreshBtn.Add_Click({ Guarded { Refresh-All } })
$addBtn.Add_Click({
    $id = [Microsoft.VisualBasic.Interaction]::InputBox("A short id: lower case letters, digits and hyphens (for example: weather-watcher).", "Add an agent", "")
    if (-not $id) { return }
    $title = [Microsoft.VisualBasic.Interaction]::InputBox("A title people will see (for example: Weather Watcher).", "Add an agent", "")
    if (-not $title) { return }
    $out = Run-Suite add-agent $id $title
    [System.Windows.MessageBox]::Show($out.Trim(), "Add an agent") | Out-Null
    Refresh-All
})

# the window looks at its background calls four times a second, and at the dashboard every five seconds (the quick
# look: install.json for the tasks, no update check)
$timer = New-Object System.Windows.Threading.DispatcherTimer
$timer.Interval = [TimeSpan]::FromMilliseconds(250)
$timer.Add_Tick({
    try {
        Poll-Calls
        Poll-Copy
        $script:ticks += 1
        if ($script:ticks -ge 20) {
            $script:ticks = 0
            if ($script:page -eq "dash" -and -not $script:busy) { Refresh-All $true }
        }
    } catch { Say-Msg ("Something went wrong in the window: " + $_.Exception.Message) $true }
})
$window.Dispatcher.Add_UnhandledException({
    param($src, $e)
    $e.Handled = $true
    Say-Msg ("Something went wrong in the window: " + $e.Exception.Message) $true
})
$window.Add_Closing({
    param($src, $e)
    if ($script:busy) {
        $q = [System.Windows.MessageBox]::Show("Nova is still working. If you close this window now, it goes on in the background. Close anyway?", "Nova", "YesNo")
        if ($q -ne "Yes") { $e.Cancel = $true }
    }
})
$window.Add_ContentRendered({
    $timer.Start()
    if ($script:packMode) { Open-Choose @() } else { Open-Dashboard }
})
$window.Add_Closed({ $timer.Stop() })
$window.ShowDialog() | Out-Null
