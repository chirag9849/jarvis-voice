# The Suite window: Jarvis, Second Brain and your agents in one place.
# It only draws the window. Everything it does is a call to "python -m suite ..." (see suite\cli.py).
# Keep this file ASCII only: Windows PowerShell 5.1 misreads anything else.
param(
    [string]$Root = "",
    [string]$Python = ""
)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName PresentationFramework | Out-Null
Add-Type -AssemblyName PresentationCore | Out-Null
Add-Type -AssemblyName WindowsBase | Out-Null
Add-Type -AssemblyName Microsoft.VisualBasic | Out-Null

if (-not $Root) { $Root = Split-Path -Parent $PSScriptRoot }
# "python -m suite" finds the suite package in the working folder only, whoever started this window
Set-Location -LiteralPath $Root
if (-not $Python) {
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($cmd) { $Python = $cmd.Source }
}
if (-not $Python) {
    [System.Windows.MessageBox]::Show("Python was not found. Run the Suite installer again.", "Suite") | Out-Null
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
    # A longer job (an update, the website steps) that talks to the person: its own console window.
    $line = "& " + (Quote $Python) + " -E -s -m suite --root " + (Quote $Root) + " $arguments; Write-Host ''; Read-Host 'Press Enter to close this window'"
    Start-Process -FilePath "powershell.exe" -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", $line) | Out-Null
}

$xaml = @"
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Suite" Width="760" Height="680" WindowStartupLocation="CenterScreen" Background="#F7F7F9">
  <DockPanel Margin="16">
    <TextBlock x:Name="Banner" DockPanel.Dock="Top" TextWrapping="Wrap" FontSize="13" Margin="0,0,0,10" Visibility="Collapsed"
               Foreground="#8A1C1C" Background="#FDECEC" Padding="10"/>
    <WrapPanel DockPanel.Dock="Bottom" Margin="0,12,0,0">
      <Button x:Name="UpdateBtn" Content="Update" Padding="14,6" Margin="0,0,8,0"/>
      <Button x:Name="SiteBtn" Content="My agent website" Padding="14,6" Margin="0,0,8,0"/>
      <Button x:Name="AddBtn" Content="Add an agent" Padding="14,6" Margin="0,0,8,0"/>
      <Button x:Name="RefreshBtn" Content="Refresh" Padding="14,6" Margin="0,0,8,0"/>
      <TextBlock x:Name="VersionText" VerticalAlignment="Center" Margin="12,0,0,0" Foreground="#666666" TextWrapping="Wrap" MaxWidth="700"/>
    </WrapPanel>
    <ScrollViewer VerticalScrollBarVisibility="Auto">
      <StackPanel>
        <TextBlock Text="Your apps" FontSize="18" FontWeight="SemiBold" Margin="0,0,0,6"/>
        <StackPanel x:Name="PartsPanel"/>
        <TextBlock Text="Setup checks" FontSize="18" FontWeight="SemiBold" Margin="0,16,0,6"/>
        <StackPanel x:Name="ChecksPanel"/>
        <TextBlock x:Name="Message" TextWrapping="Wrap" Margin="0,12,0,0" Foreground="#444444"/>
      </StackPanel>
    </ScrollViewer>
  </DockPanel>
</Window>
"@
$window = [Windows.Markup.XamlReader]::Parse($xaml)
$banner = $window.FindName("Banner")
$partsPanel = $window.FindName("PartsPanel")
$checksPanel = $window.FindName("ChecksPanel")
$message = $window.FindName("Message")
$versionText = $window.FindName("VersionText")
$updateBtn = $window.FindName("UpdateBtn")
$addBtn = $window.FindName("AddBtn")
$siteBtn = $window.FindName("SiteBtn")

function New-Text($text, $size, $color) {
    $t = New-Object System.Windows.Controls.TextBlock
    $t.Text = $text; $t.FontSize = $size; $t.TextWrapping = "Wrap"
    $t.Foreground = (New-Object System.Windows.Media.BrushConverter).ConvertFromString($color)
    return $t
}

function Add-Row($panel, $title, $subtitle, $status, $buttonText, $onClick) {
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
        $b = New-Object System.Windows.Controls.Button
        $b.Content = $buttonText; $b.Padding = "10,4"; $b.VerticalAlignment = "Center"
        $b.Add_Click($onClick)
        [System.Windows.Controls.Grid]::SetColumn($b, 2)
        $grid.Children.Add($b) | Out-Null
    }
    $panel.Children.Add($grid) | Out-Null
}

function Refresh-All($quick = $false) {
    # $quick: the timer's look every few seconds. One Python run that trusts install.json for the tasks, and no update
    # check, so the window does not stall. Opening the window, Refresh and the buttons do the full look.
    if (-not $quick) { $window.Cursor = [System.Windows.Input.Cursors]::Wait }
    try {
        if ($quick) { $s = Run-Json status --json --quick } else { $s = Run-Json status --json }
        $partsPanel.Children.Clear()
        $checksPanel.Children.Clear()
        if ($null -eq $s) {
            $banner.Text = "The Suite could not read its own status. Run the Suite installer again."
            $banner.Visibility = "Visible"
            return
        }
        if ($s.message) { $banner.Text = $s.message; $banner.Visibility = "Visible" } else { $banner.Visibility = "Collapsed" }
        # buttons for the agents only when this install has them (a Jarvis-only pack has none)
        if ($s.can_add_agent -and -not $s.trial) { $addBtn.Visibility = "Visible" } else { $addBtn.Visibility = "Collapsed" }
        if ($s.can_make_site -and -not $s.trial) { $siteBtn.Visibility = "Visible" } else { $siteBtn.Visibility = "Collapsed" }
        # a trial: no Update, no website, no new agent (each also refuses in "python -m suite"; check 2026-12-04)
        if ($s.trial) { $updateBtn.Visibility = "Collapsed" }
        if (@($s.parts).Count -eq 0 -and -not $s.message) {
            $message.Text = "Nothing is installed yet. Run Install-Suite.cmd in the suite folder of your download."
        }
        foreach ($p in $s.parts) {
            $id = $p.id
            $sub = $p.about
            if ($p.note) { $sub = $sub + " " + $p.note }
            if ($p.version) { $sub = $sub + " (version " + $p.version + ")" }
            $label = ""
            $action = ""
            if ($p.can_stop) { $label = "Stop"; $action = "stop" }
            elseif ($p.can_start) { $label = "Start"; $action = "start" }
            # Plain script blocks, not closures: GetNewClosure would run them in a separate module that cannot see
            # this script's functions (Run-Suite, Refresh-All) or variables ($Python, $Root). Their data is in the
            # button's Tag instead.
            $handler = {
                param($sender, $e)
                $info = $sender.Tag
                $out = Run-Suite $info.action $info.id
                $message.Text = $out.Trim()
                Refresh-All
            }
            Add-Row $partsPanel $p.title $sub $p.status $label $handler
            if ($label) {
                $last = $partsPanel.Children[$partsPanel.Children.Count - 1]
                $btn = $last.Children[$last.Children.Count - 1]
                $btn.Tag = @{ action = $action; id = $id }
            }
        }
        foreach ($row in @($s.checks)) {
            $fixLabel = ""
            if ($row.fix -and $row.status -ne "OK") { $fixLabel = "Fix" }
            $fixHandler = {
                param($sender, $e)
                $checkId = $sender.Tag
                Run-InConsole ("fix " + (Quote $checkId))
            }
            Add-Row $checksPanel $row.label $row.note $row.status $fixLabel $fixHandler
            if ($fixLabel) {
                $last = $checksPanel.Children[$checksPanel.Children.Count - 1]
                $btn = $last.Children[$last.Children.Count - 1]
                $btn.Tag = $row.id
            }
        }
        if (-not $quick -and -not $s.trial) {
            $u = Run-Json update --status --json
            # open mode with no app that names its repository: no Update button, just how to update by hand
            if ($u -and $u.mode -eq "open" -and -not $u.can_update) { $updateBtn.Visibility = "Collapsed" }
            else { $updateBtn.Visibility = "Visible" }
            if ($u -and $u.newer) {
                $versionText.Text = "Version " + $u.version + ". A newer one is ready: " + $u.newer
                $updateBtn.Content = "Update to " + $u.newer
            } elseif ($u -and $u.version) {
                $versionText.Text = "Version " + $u.version
            } else { $versionText.Text = "" }
            if ($u -and $u.how) { $versionText.Text = ($versionText.Text + " " + $u.how).Trim() }
        }
        if ($s.problems) {
            $message.Text = (@($s.problems | ForEach-Object { "Skipped " + $_.folder + ": " + $_.why }) -join "`n")
        }
    } finally {
        if (-not $quick) { $window.Cursor = $null }
    }
}

$updateBtn.Add_Click({ Run-InConsole "update" })        # in a trial these are hidden, and the commands refuse anyway
$siteBtn.Add_Click({ Run-InConsole "site" })
$window.FindName("RefreshBtn").Add_Click({ Refresh-All })
$addBtn.Add_Click({
    $id = [Microsoft.VisualBasic.Interaction]::InputBox("A short id: lower case letters, digits and hyphens (for example: weather-watcher).", "Add an agent", "")
    if (-not $id) { return }
    $title = [Microsoft.VisualBasic.Interaction]::InputBox("A title people will see (for example: Weather Watcher).", "Add an agent", "")
    if (-not $title) { return }
    $out = Run-Suite add-agent $id $title
    [System.Windows.MessageBox]::Show($out.Trim(), "Add an agent") | Out-Null
    Refresh-All
})

# look again every few seconds (the quick look: install.json for the tasks, no update check)
$timer = New-Object System.Windows.Threading.DispatcherTimer
$timer.Interval = [TimeSpan]::FromSeconds(8)
$timer.Add_Tick({ Refresh-All $true })
$window.Add_ContentRendered({ Refresh-All; $timer.Start() })
$window.Add_Closed({ $timer.Stop() })
$window.ShowDialog() | Out-Null
