# Nova window: Jarvis, Second Brain and your agents in one place.
# It only draws the window. Everything it does is a call to "python -m suite ..." (see suite\cli.py and suite\manage.py).
#   SuiteApp.ps1 -Pack <unzipped pack> -Target <install folder> -Python <python.exe>
#        the installer (Nova-Setup.exe opened, or Install-Nova.cmd double-clicked): choose apps, keys and details, installing, then the dashboard
#   SuiteApp.ps1 -Root <install folder> -Python <python.exe>
#        the dashboard (the Nova icon on the desktop and in the Start menu)
#   SuiteApp.ps1 -Root <install folder> -Python <python.exe> -Update
#        "Update now" on the new version notification: the dashboard, and the same update as its button
#   SuiteApp.ps1 -Root <install folder> -Python <python.exe> -Uninstall
#        remove the whole of Nova (Windows Settings, Apps)
#   SuiteApp.ps1 -Root <any folder> -Pictures <folder>
#        only for whoever works on Nova: suite-pack\Take-Pictures.ps1 takes pictures of every page; nothing is run
# Long calls run in the background and the window looks at them four times a second, so it never freezes.
# A key is never put on a command line, in a file or in a log: it goes to "python -m suite" on standard input.
# Keep this file ASCII only: Windows PowerShell 5.1 misreads anything else.
param(
    [string]$Root = "",
    [string]$Python = "",
    [string]$Pack = "",
    [string]$Target = "",
    [string]$Pictures = "",
    [switch]$Uninstall,
    [switch]$Update
)
$ErrorActionPreference = "Stop"

trap {
    # a window that cannot open says so: it has no console, and the person would see nothing at all
    $words = "Nova could not open: " + $_.Exception.Message + " (SuiteApp.ps1 line " + $_.InvocationInfo.ScriptLineNumber + ")"
    try { Write-Log ("NOVA-34: " + $words) } catch { }
    if ($Pictures) { Write-Host $words; exit 1 }
    try { Tell-Person ($words + "`n`n" + (End-Info "NOVA-34").next + " The log: " + $script:LogPlace + "`n`nCode NOVA-34") }
    catch {
        # InstallLog.ps1 itself could not be read (an antivirus took it): the plainest box Windows has
        try { (New-Object -ComObject WScript.Shell).Popup($words + "`n`nStart the Nova installer again.`n`nCode NOVA-34", 0, "Nova", 48) | Out-Null } catch { }
    }
    exit 1
}

Add-Type -AssemblyName PresentationFramework | Out-Null
Add-Type -AssemblyName PresentationCore | Out-Null
Add-Type -AssemblyName WindowsBase | Out-Null
Add-Type -AssemblyName Microsoft.VisualBasic | Out-Null
Add-Type -AssemblyName System.Windows.Forms | Out-Null
. (Join-Path $PSScriptRoot "InstallLog.ps1")      # the log, the words for every end of an install, Win-Arg
Set-Private $env:USERPROFILE ($env:USERDOMAIN + "\" + $env:USERNAME) $env:COMPUTERNAME
Start-Log (Log-Path)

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
    Tell-Person "A free helper program that Nova needs (Python) is missing. Start the Nova installer again: it puts it back. Your apps, keys and PIN stay."
    exit 1
}

function Run-Suite {
    # One quick command; returns its standard output as text. No 2>&1: under "Stop", Windows PowerShell 5.1 turns a
    # native program's first stderr line (a Python warning) into an error when stderr is redirected (check 2026-12-04).
    $ran = Run-Program $Python (@("-u", "-E", "-s", "-m", "suite", "--root", $Root) + $args) $Root
    if ($ran.err.Trim()) { Write-Log ("Python said: " + (Last-Line $ran.err)) }
    return $ran.out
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
    # Runs "python -m suite" with its answer going to a file (the window reads it while it runs), through RunStep.ps1:
    # it logs and answers before Python starts, and always leaves an end line. With $elevate, Windows asks for
    # permission first; a "No" throws. The arguments go in a file next to the answer: Windows PowerShell 5.1 drops an
    # empty argument from a command line it builds itself (what stopped a friend's install, 22 Dec 2026).
    $me = [Security.Principal.WindowsIdentity]::GetCurrent()
    $lines = @(("root=" + $Root), ("python=" + $Python), ("answer=" + $file), ("log=" + $script:LogFile),
        ("account=" + $me.Name), ("profile=" + $env:USERPROFILE), ("pc=" + $env:COMPUTERNAME))
    foreach ($one in @(Answer-Args $file $argList $elevate)) { $lines += ("arg=" + $one) }
    $job = $file + ".job"
    [IO.File]::WriteAllLines($job, [string[]]$lines, (New-Object Text.UTF8Encoding($false)))
    $runner = Join-Path $Root "suite\RunStep.ps1"
    if (-not (Test-Path -LiteralPath $runner)) { $runner = Join-Path $PSScriptRoot "RunStep.ps1" }
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = Join-Path $PSHOME "powershell.exe"      # its full path: this may run with permission, from TEMP
    $psi.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File " + (Win-Arg $runner) + " -Job " + (Win-Arg $job)
    $psi.WorkingDirectory = $env:TEMP            # never the install folder: a removal deletes it
    $psi.UseShellExecute = $true
    $psi.WindowStyle = "Hidden"
    if ($elevate) { $psi.Verb = "runas" }
    $proc = [System.Diagnostics.Process]::Start($psi)
    if ($null -eq $proc) { throw "Windows started nothing." }
    return $proc
}

function Remove-AnswerFile($file) {
    Remove-Item -LiteralPath $file, ($file + ".job") -ErrorAction SilentlyContinue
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
    $lines += "Every app is stopped. The shortcuts and everything Nova downloaded for the apps are removed, and nothing starts when you sign in any more."
    if (@($plan.keys_removed).Count -gt 0) { $lines += ("Keys and details removed: " + (@($plan.names_removed) -join ", ")) }
    foreach ($k in @($plan.keys_kept)) { $lines += ("Kept: " + $k.name + ". " + $k.why) }
    if ($plan.folder_deleted) { $lines += ("The folder " + $plan.folder + " is deleted, with your data in it.") }
    else { $lines += ("The folder " + $plan.folder + " is kept. Delete it yourself afterwards.") }
    if (@($plan.tasks).Count -gt 0 -and -not (Is-Admin)) {
        $lines += ""
        $lines += "Windows will ask you once for permission. It is needed to stop the apps from starting when you sign in."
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
        # the last line: the one before it only says the step started
        $got = @(Get-Content -Encoding UTF8 -LiteralPath $file | Where-Object { $_.Trim() })[-1] | ConvertFrom-Json
        if ($got.words) { $words = $got.words }
    } catch { }
    Remove-AnswerFile $file
    [System.Windows.MessageBox]::Show($words, "Remove Nova") | Out-Null
    exit $code
}

# ---------------------------------------------------------------- the look: the same colours and shapes as the Nova pages

# Dark and light, as on the page where the PIN is typed. The window follows Windows ("Choose your mode", apps).
$looks = @{
    dark  = @{ bg = "#020306"; panel = "#06080E"; well = "#0A0E18"; hair = "#1C2538"; line = "#3C4A6C"; text = "#F4F6FC"
               soft = "#B9C2D6"; dim = "#96A0B6"; mute = "#6B7385"; blue = "#1E6CFF"; bluehover = "#3A80FF"; bluetext = "#9CC0FF"
               good = "#7FD6A0"; warn = "#FFB547"; bad = "#FF7A7A"; badwell = "#200B0F"; lift = "#A8BEFF"; tilerim = "#5B6B95" }
    light = @{ bg = "#E9EEF8"; panel = "#F4F6FC"; well = "#FAFBFE"; hair = "#C2CDE4"; line = "#8B9CBF"; text = "#050A1C"
               soft = "#272E42"; dim = "#40475B"; mute = "#646E89"; blue = "#1E6CFF"; bluehover = "#1558DB"; bluetext = "#1647B1"
               good = "#0D5B35"; warn = "#744400"; bad = "#9C2121"; badwell = "#F6DEE0"; lift = "#A8BEFF"; tilerim = "#040509" }
}

function Windows-Mode {
    # "dark" or "light": the setting Windows keeps for apps.
    try {
        $v = Get-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize" -Name "AppsUseLightTheme" -ErrorAction Stop
        if ([int]$v.AppsUseLightTheme -eq 0) { return "dark" }
    } catch { }
    return "light"
}

$script:mode = Windows-Mode
if ($Pictures -and $env:NOVA_PICTURE_MODE) { $script:mode = $env:NOVA_PICTURE_MODE }
$look = $looks[$script:mode]
# The apps' pictures stand on nearly black tiles. On the dark window a tile gets this much of "lift" over it and a rim,
# so its shape can be seen; on the light window it needs neither.
$lifts = @{ dark = 0.17; light = 0 }

# Colour names the rest of this file uses -> the look above. A colour that is not here is used as it is written.
$roles = @{ "#111111" = "text"; "#333333" = "soft"; "#5F6368" = "dim"; "#666666" = "dim"; "#80868B" = "mute"; "#9AA0A6" = "mute"
            "#8A1C1C" = "bad"; "#C5221F" = "bad"; "#2E7D32" = "good"; "#1A56B0" = "bluetext"; "#E37400" = "warn"
            "#C9CCD1" = "line"; "#E3E5EA" = "hair"; "#FFFFFF" = "panel"; "#F4F5F8" = "bg"; "#FDECEC" = "badwell" }

# Two small Windows calls: Nova's own place on the taskbar (its star, not the PowerShell icon) and the dark title bar.
# Without them the window works the same.
$NovaWindowCode = @'
using System;
using System.Runtime.InteropServices;
public static class NovaWindow {
    [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
    static extern int SetCurrentProcessExplicitAppUserModelID(string id);
    [DllImport("dwmapi.dll")]
    static extern int DwmSetWindowAttribute(IntPtr window, int what, ref int value, int size);
    public static void OwnTaskbarPlace() { SetCurrentProcessExplicitAppUserModelID("Nova.Window"); }
    public static void DarkTitle(IntPtr window) { int on = 1; DwmSetWindowAttribute(window, 20, ref on, 4); }
}
'@
try {
    if (-not ('NovaWindow' -as [type])) { Add-Type -TypeDefinition $NovaWindowCode -ErrorAction Stop }
    [NovaWindow]::OwnTaskbarPlace()
} catch { }

# The controls. A button with FontWeight SemiBold is the page's main one: it is filled blue.
$styles = @"
<ResourceDictionary xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
                    xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml">
  <Style TargetType="Button">
    <Setter Property="Padding" Value="16,7"/>
    <Setter Property="Margin" Value="0,0,8,6"/>
    <Setter Property="MinWidth" Value="80"/>
    <Setter Property="Foreground" Value="$($look.text)"/>
    <Setter Property="Background" Value="Transparent"/>
    <Setter Property="BorderBrush" Value="$($look.line)"/>
    <Setter Property="Cursor" Value="Hand"/>
    <Setter Property="Template">
      <Setter.Value>
        <ControlTemplate TargetType="Button">
          <Border x:Name="Box" Background="{TemplateBinding Background}" BorderBrush="{TemplateBinding BorderBrush}"
                  BorderThickness="1" CornerRadius="2" Padding="{TemplateBinding Padding}">
            <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
          </Border>
          <ControlTemplate.Triggers>
            <Trigger Property="IsMouseOver" Value="True">
              <Setter TargetName="Box" Property="BorderBrush" Value="$($look.blue)"/>
            </Trigger>
            <Trigger Property="IsKeyboardFocused" Value="True">
              <Setter TargetName="Box" Property="BorderBrush" Value="$($look.bluetext)"/>
            </Trigger>
            <Trigger Property="FontWeight" Value="SemiBold">
              <Setter TargetName="Box" Property="Background" Value="$($look.blue)"/>
              <Setter TargetName="Box" Property="BorderBrush" Value="$($look.blue)"/>
              <Setter Property="Foreground" Value="#FFFFFF"/>
            </Trigger>
            <MultiTrigger>
              <MultiTrigger.Conditions>
                <Condition Property="FontWeight" Value="SemiBold"/>
                <Condition Property="IsMouseOver" Value="True"/>
              </MultiTrigger.Conditions>
              <Setter TargetName="Box" Property="Background" Value="$($look.bluehover)"/>
            </MultiTrigger>
            <MultiTrigger>
              <MultiTrigger.Conditions>
                <Condition Property="FontWeight" Value="SemiBold"/>
                <Condition Property="IsKeyboardFocused" Value="True"/>
              </MultiTrigger.Conditions>
              <Setter TargetName="Box" Property="BorderBrush" Value="$($look.text)"/>
            </MultiTrigger>
            <Trigger Property="IsEnabled" Value="False">
              <Setter TargetName="Box" Property="Opacity" Value="0.4"/>
            </Trigger>
          </ControlTemplate.Triggers>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>
  <Style TargetType="CheckBox">
    <Setter Property="Foreground" Value="$($look.text)"/>
    <Setter Property="Cursor" Value="Hand"/>
    <Setter Property="Template">
      <Setter.Value>
        <ControlTemplate TargetType="CheckBox">
          <DockPanel Background="Transparent">
            <Border x:Name="Box" DockPanel.Dock="Left" Width="18" Height="18" Margin="0,1,9,0" VerticalAlignment="Center"
                    Background="$($look.well)" BorderBrush="$($look.line)" BorderThickness="1" CornerRadius="2">
              <Path x:Name="Tick" Data="M 3.5 8 L 6.8 11.3 L 12.5 4.7" Stroke="#FFFFFF" StrokeThickness="2" Visibility="Collapsed"/>
            </Border>
            <ContentPresenter VerticalAlignment="Center"/>
          </DockPanel>
          <ControlTemplate.Triggers>
            <Trigger Property="IsMouseOver" Value="True">
              <Setter TargetName="Box" Property="BorderBrush" Value="$($look.blue)"/>
            </Trigger>
            <Trigger Property="IsKeyboardFocused" Value="True">
              <Setter TargetName="Box" Property="BorderBrush" Value="$($look.bluetext)"/>
            </Trigger>
            <Trigger Property="IsChecked" Value="True">
              <Setter TargetName="Tick" Property="Visibility" Value="Visible"/>
              <Setter TargetName="Box" Property="Background" Value="$($look.blue)"/>
              <Setter TargetName="Box" Property="BorderBrush" Value="$($look.blue)"/>
            </Trigger>
            <Trigger Property="IsEnabled" Value="False">
              <Setter TargetName="Box" Property="Opacity" Value="0.5"/>
            </Trigger>
          </ControlTemplate.Triggers>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>
  <Style TargetType="TextBox">
    <Setter Property="Foreground" Value="$($look.text)"/>
    <Setter Property="Background" Value="$($look.well)"/>
    <Setter Property="BorderBrush" Value="$($look.line)"/>
    <Setter Property="CaretBrush" Value="$($look.text)"/>
    <Setter Property="Template">
      <Setter.Value>
        <ControlTemplate TargetType="TextBox">
          <Border x:Name="Box" Background="{TemplateBinding Background}" BorderBrush="{TemplateBinding BorderBrush}"
                  BorderThickness="1" CornerRadius="2" Padding="{TemplateBinding Padding}">
            <ScrollViewer x:Name="PART_ContentHost" VerticalAlignment="Center"/>
          </Border>
          <ControlTemplate.Triggers>
            <Trigger Property="IsKeyboardFocused" Value="True">
              <Setter TargetName="Box" Property="BorderBrush" Value="$($look.blue)"/>
            </Trigger>
            <Trigger Property="IsEnabled" Value="False">
              <Setter TargetName="Box" Property="Opacity" Value="0.5"/>
            </Trigger>
          </ControlTemplate.Triggers>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>
  <Style TargetType="PasswordBox">
    <Setter Property="Foreground" Value="$($look.text)"/>
    <Setter Property="Background" Value="$($look.well)"/>
    <Setter Property="BorderBrush" Value="$($look.line)"/>
    <Setter Property="CaretBrush" Value="$($look.text)"/>
    <Setter Property="Template">
      <Setter.Value>
        <ControlTemplate TargetType="PasswordBox">
          <Border x:Name="Box" Background="{TemplateBinding Background}" BorderBrush="{TemplateBinding BorderBrush}"
                  BorderThickness="1" CornerRadius="2" Padding="{TemplateBinding Padding}">
            <ScrollViewer x:Name="PART_ContentHost" VerticalAlignment="Center"/>
          </Border>
          <ControlTemplate.Triggers>
            <Trigger Property="IsKeyboardFocused" Value="True">
              <Setter TargetName="Box" Property="BorderBrush" Value="$($look.blue)"/>
            </Trigger>
          </ControlTemplate.Triggers>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>
  <Style TargetType="ProgressBar">
    <Setter Property="Foreground" Value="$($look.blue)"/>
    <Setter Property="Background" Value="$($look.hair)"/>
    <Setter Property="Template">
      <Setter.Value>
        <ControlTemplate TargetType="ProgressBar">
          <Grid>
            <Border x:Name="PART_Track" Background="{TemplateBinding Background}" CornerRadius="2"/>
            <Border x:Name="PART_Indicator" Background="{TemplateBinding Foreground}" CornerRadius="2" HorizontalAlignment="Left"/>
          </Grid>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>
  <Style TargetType="Expander">
    <Setter Property="Foreground" Value="$($look.text)"/>
    <Setter Property="Template">
      <Setter.Value>
        <ControlTemplate TargetType="Expander">
          <DockPanel>
            <ToggleButton DockPanel.Dock="Top" Cursor="Hand" Foreground="{TemplateBinding Foreground}"
                          Content="{TemplateBinding Header}" FontSize="{TemplateBinding FontSize}"
                          IsChecked="{Binding IsExpanded, Mode=TwoWay, RelativeSource={RelativeSource TemplatedParent}}">
              <ToggleButton.Template>
                <ControlTemplate TargetType="ToggleButton">
                  <Border x:Name="Line" Background="Transparent" BorderBrush="$($look.hair)" BorderThickness="0,1,0,0" Padding="0,12">
                    <DockPanel>
                      <Grid DockPanel.Dock="Left" Width="22" VerticalAlignment="Center">
                        <Path x:Name="Shut" Data="M 2 0 L 7 5 L 2 10" Stroke="$($look.bluetext)" StrokeThickness="1.6"/>
                        <Path x:Name="Open" Data="M 0 2 L 5 7 L 10 2" Stroke="$($look.bluetext)" StrokeThickness="1.6" Visibility="Collapsed"/>
                      </Grid>
                      <ContentPresenter VerticalAlignment="Center"/>
                    </DockPanel>
                  </Border>
                  <ControlTemplate.Triggers>
                    <Trigger Property="IsChecked" Value="True">
                      <Setter TargetName="Shut" Property="Visibility" Value="Collapsed"/>
                      <Setter TargetName="Open" Property="Visibility" Value="Visible"/>
                    </Trigger>
                    <Trigger Property="IsMouseOver" Value="True">
                      <Setter TargetName="Line" Property="BorderBrush" Value="$($look.blue)"/>
                    </Trigger>
                    <Trigger Property="IsKeyboardFocused" Value="True">
                      <Setter TargetName="Line" Property="BorderBrush" Value="$($look.bluetext)"/>
                    </Trigger>
                  </ControlTemplate.Triggers>
                </ControlTemplate>
              </ToggleButton.Template>
            </ToggleButton>
            <ContentPresenter x:Name="Inside" Visibility="Collapsed"/>
          </DockPanel>
          <ControlTemplate.Triggers>
            <Trigger Property="IsExpanded" Value="True">
              <Setter TargetName="Inside" Property="Visibility" Value="Visible"/>
            </Trigger>
          </ControlTemplate.Triggers>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>
  <Style x:Key="ScrollSide" TargetType="RepeatButton">
    <Setter Property="Focusable" Value="False"/>
    <Setter Property="Template">
      <Setter.Value>
        <ControlTemplate TargetType="RepeatButton"><Border Background="Transparent"/></ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>
  <ControlTemplate x:Key="UprightBar" TargetType="ScrollBar">
    <Grid Background="Transparent">
      <Track x:Name="PART_Track" IsDirectionReversed="True">
        <Track.DecreaseRepeatButton>
          <RepeatButton Style="{StaticResource ScrollSide}" Command="ScrollBar.PageUpCommand"/>
        </Track.DecreaseRepeatButton>
        <Track.Thumb>
          <Thumb>
            <Thumb.Template>
              <ControlTemplate TargetType="Thumb">
                <Border Background="$($look.line)" CornerRadius="3" Margin="3,2"/>
              </ControlTemplate>
            </Thumb.Template>
          </Thumb>
        </Track.Thumb>
        <Track.IncreaseRepeatButton>
          <RepeatButton Style="{StaticResource ScrollSide}" Command="ScrollBar.PageDownCommand"/>
        </Track.IncreaseRepeatButton>
      </Track>
    </Grid>
  </ControlTemplate>
  <Style TargetType="ScrollBar">
    <Style.Triggers>
      <Trigger Property="Orientation" Value="Vertical">
        <Setter Property="Width" Value="12"/>
        <Setter Property="MinWidth" Value="12"/>
        <Setter Property="Template" Value="{StaticResource UprightBar}"/>
      </Trigger>
    </Style.Triggers>
  </Style>
</ResourceDictionary>
"@
$controls = $null
try { $controls = [Windows.Markup.XamlReader]::Parse($styles) }
catch { $script:mode = "light"; $look = $looks.light }       # plain Windows controls: they are made for a light window

$xaml = @"
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Nova" Width="1100" Height="760" MinWidth="640" MinHeight="460" WindowStartupLocation="CenterScreen"
        Background="$($look.bg)" Foreground="$($look.text)" FontFamily="Segoe UI" FontSize="13" UseLayoutRounding="True">
  <DockPanel>
    <Border DockPanel.Dock="Top" Background="$($look.panel)" BorderBrush="$($look.hair)" BorderThickness="0,0,0,1" Padding="24,14">
      <DockPanel>
        <Grid DockPanel.Dock="Left" Width="40" Height="40" Margin="0,0,14,0">
          <Image x:Name="HeaderIcon"/>
          <Border Background="$($look.lift)" Opacity="$($lifts[$script:mode])" CornerRadius="8"/>
          <Border BorderBrush="$($look.tilerim)" BorderThickness="1" CornerRadius="8" Opacity="$([int]($script:mode -eq 'dark'))"/>
        </Grid>
        <TextBlock x:Name="StepText" DockPanel.Dock="Right" VerticalAlignment="Center" FontFamily="Consolas" FontSize="12"
                   Foreground="$($look.bluetext)"/>
        <StackPanel VerticalAlignment="Center">
          <TextBlock x:Name="HeaderTitle" Text="Nova" FontSize="22" FontFamily="Segoe UI Light"/>
          <TextBlock x:Name="HeaderSub" Text="Small helpers for your PC" Foreground="$($look.dim)" TextWrapping="Wrap"/>
        </StackPanel>
      </DockPanel>
    </Border>
    <Border DockPanel.Dock="Bottom" Background="$($look.panel)" BorderBrush="$($look.hair)" BorderThickness="0,1,0,0" Padding="24,12,16,6">
      <DockPanel>
        <WrapPanel DockPanel.Dock="Right" VerticalAlignment="Center">
          <Button x:Name="BackBtn" Content="Back" Visibility="Collapsed"/>
          <Button x:Name="SkipKeysBtn" Content="Skip keys for now" Visibility="Collapsed"/>
          <Button x:Name="NextBtn" Content="Next" Visibility="Collapsed" FontWeight="SemiBold"/>
          <Button x:Name="InstallBtn" Content="Install" Visibility="Collapsed" FontWeight="SemiBold"/>
          <Button x:Name="DoneBtn" Content="Open Nova" Visibility="Collapsed" FontWeight="SemiBold"/>
        </WrapPanel>
        <StackPanel VerticalAlignment="Center">
          <TextBlock x:Name="Message" TextWrapping="Wrap" Margin="0,0,16,6" Foreground="$($look.soft)"/>
          <WrapPanel x:Name="StopTools" Visibility="Collapsed">
            <Button x:Name="CopyBtn" Content="Copy the details"/>
            <Button x:Name="LogBtn" Content="Open the log"/>
          </WrapPanel>
        </StackPanel>
      </DockPanel>
    </Border>
    <TextBlock x:Name="Banner" DockPanel.Dock="Top" TextWrapping="Wrap" Margin="24,16,24,0" Visibility="Collapsed"
               Foreground="$($look.bad)" Background="$($look.badwell)" Padding="12"/>
    <Grid>
      <ScrollViewer x:Name="ChoosePage" VerticalScrollBarVisibility="Auto" Visibility="Collapsed">
        <StackPanel Margin="24,20,24,20">
          <TextBlock Text="Choose your apps" FontSize="26" FontFamily="Segoe UI Light"/>
          <TextBlock x:Name="ChooseText" TextWrapping="Wrap" Margin="0,4,0,18" Foreground="$($look.dim)"
                     Text="Nova puts small helper apps on your PC. Start with Jarvis: you talk, it does the work. Add or remove apps any time."/>
          <WrapPanel x:Name="ChooseCards" Margin="0,0,-12,0"/>
        </StackPanel>
      </ScrollViewer>
      <ScrollViewer x:Name="KeysPage" VerticalScrollBarVisibility="Auto" Visibility="Collapsed">
        <StackPanel Margin="24,20,24,20">
          <TextBlock x:Name="KeysTitle" Text="Your keys" FontSize="26" FontFamily="Segoe UI Light"/>
          <TextBlock x:Name="KeysText" TextWrapping="Wrap" Margin="0,4,0,18" Foreground="$($look.dim)"/>
          <TextBlock x:Name="NeededTitle" Text="Needed" FontSize="16" FontWeight="SemiBold" Margin="0,0,0,10" Visibility="Collapsed"/>
          <Border x:Name="PinBox" Visibility="Collapsed" Background="$($look.panel)" BorderBrush="$($look.hair)" BorderThickness="1"
                  CornerRadius="5" Padding="16" Margin="0,0,0,10">
            <DockPanel>
              <StackPanel DockPanel.Dock="Left" Width="340" Margin="0,0,32,0">
                <TextBlock Text="Your PIN" FontSize="15" FontWeight="SemiBold"/>
                <TextBlock Text="It came with your invite: 8 letters and digits, like ABCD-2345." TextWrapping="Wrap" Foreground="$($look.dim)" Margin="0,4,0,8"/>
                <TextBox x:Name="PinText" Padding="8,6" FontFamily="Consolas" FontSize="18"/>
                <TextBlock x:Name="PinResult" TextWrapping="Wrap" Margin="0,6,0,0"/>
              </StackPanel>
              <StackPanel>
                <TextBlock Text="What Nova sends" FontSize="12" FontWeight="SemiBold" Foreground="$($look.dim)"/>
                <Grid Margin="0,8,0,0">
                  <Grid.ColumnDefinitions><ColumnDefinition Width="Auto"/><ColumnDefinition/></Grid.ColumnDefinitions>
                  <Grid.RowDefinitions><RowDefinition Height="Auto"/><RowDefinition Height="Auto"/><RowDefinition Height="Auto"/></Grid.RowDefinitions>
                  <TextBlock Grid.Row="0" Text="&#xE72C;" FontFamily="Segoe MDL2 Assets" FontSize="18" Foreground="$($look.bluetext)" Margin="0,0,0,8"/>
                  <TextBlock Grid.Row="0" Grid.Column="1" Text="Checks your invite about once an hour" TextWrapping="Wrap" Margin="12,0,0,8"/>
                  <TextBlock Grid.Row="1" Text="&#xE7E8;" FontFamily="Segoe MDL2 Assets" FontSize="18" Foreground="$($look.bluetext)" Margin="0,0,0,8"/>
                  <TextBlock Grid.Row="1" Grid.Column="1" Text="The person who invited you can switch it off" TextWrapping="Wrap" Margin="12,0,0,8"/>
                  <TextBlock Grid.Row="2" Text="&#xE9D9;" FontFamily="Segoe MDL2 Assets" FontSize="18" Foreground="$($look.bluetext)" Margin="0,0,0,8"/>
                  <TextBlock Grid.Row="2" Grid.Column="1" Text="Sends counts only, never your words" TextWrapping="Wrap" Margin="12,0,0,8"/>
                </Grid>
                <Expander x:Name="PinDetails" Header="Details" FontSize="12">
                  <TextBlock x:Name="PinNotice" TextWrapping="Wrap" Foreground="$($look.dim)" Margin="0,4,0,0"/>
                </Expander>
              </StackPanel>
            </DockPanel>
          </Border>
          <StackPanel x:Name="KeysPanel"/>
          <Expander x:Name="OptionalBox" Header="Optional" FontSize="16" Margin="0,8,0,0" Visibility="Collapsed">
            <StackPanel TextElement.FontSize="13">
              <TextBlock x:Name="OptionalText" TextWrapping="Wrap" FontSize="13" Margin="0,0,0,12" Foreground="$($look.dim)"/>
              <StackPanel x:Name="OptionalPanel"/>
            </StackPanel>
          </Expander>
          <DockPanel x:Name="AdminBox" Margin="0,8,0,0" Visibility="Collapsed">
            <TextBlock DockPanel.Dock="Left" Text="&#xEA18;" FontFamily="Segoe MDL2 Assets" FontSize="18" Margin="0,0,10,0" Foreground="$($look.bluetext)"/>
            <TextBlock x:Name="AdminText" TextWrapping="Wrap" VerticalAlignment="Center" Foreground="$($look.dim)"/>
          </DockPanel>
        </StackPanel>
      </ScrollViewer>
      <ScrollViewer x:Name="InstallPage" VerticalScrollBarVisibility="Auto" Visibility="Collapsed">
        <StackPanel Margin="24,20,24,20">
          <TextBlock x:Name="InstallTitle" Text="Installing" FontSize="26" FontFamily="Segoe UI Light"/>
          <TextBlock x:Name="InstallText" TextWrapping="Wrap" Margin="0,4,0,18" Foreground="$($look.dim)"
                     Text="You can keep using your PC. The first time often takes 10 minutes or more."/>
          <StackPanel x:Name="InstallAll" Margin="0,0,0,18" Visibility="Collapsed">
            <TextBlock x:Name="InstallCount" FontSize="15" FontWeight="SemiBold" Margin="0,0,0,8"/>
            <ProgressBar x:Name="InstallBar" Height="10"/>
          </StackPanel>
          <StackPanel x:Name="NextPanel"/>
          <CheckBox x:Name="StartBox" Content="Start them now" FontSize="15" IsChecked="True" Margin="0,0,0,18" Visibility="Collapsed"/>
          <StackPanel x:Name="InstallRows"/>
        </StackPanel>
      </ScrollViewer>
      <ScrollViewer x:Name="DashPage" VerticalScrollBarVisibility="Auto" Visibility="Collapsed">
        <StackPanel Margin="24,20,24,20">
          <WrapPanel Margin="0,0,0,8">
            <Button x:Name="AddAppsBtn" Content="Add apps"/>
            <Button x:Name="KeysBtn" Content="Change keys"/>
            <Button x:Name="UpdateBtn" Content="Update"/>
            <Button x:Name="RefreshBtn" Content="Refresh"/>
            <Button x:Name="SiteBtn" Content="My agent website" ToolTip="Puts your apps' page on the web with your own password, so you can open it on your phone. Needs a free Cloudflare account."/>
            <Button x:Name="AddBtn" Content="Add an agent" ToolTip="For people who write code: makes a new, empty app to build on."/>
            <TextBlock x:Name="VersionText" VerticalAlignment="Center" Margin="8,0,0,6" Foreground="$($look.dim)" TextWrapping="Wrap"/>
          </WrapPanel>
          <TextBlock x:Name="TodoTitle" Text="To do" FontSize="16" FontWeight="SemiBold" Margin="0,8,0,10"/>
          <StackPanel x:Name="TodoPanel"/>
          <TextBlock Text="Your apps" FontSize="16" FontWeight="SemiBold" Margin="0,14,0,10"/>
          <WrapPanel x:Name="DashCards" Margin="0,0,-12,0"/>
          <Expander x:Name="ChecksBox" Header="Setup checks" Margin="0,12,0,0" FontSize="16">
            <StackPanel x:Name="ChecksPanel" Margin="0,8,0,0" TextElement.FontSize="13"/>
          </Expander>
          <WrapPanel x:Name="UsageLine" Margin="0,18,0,0" Visibility="Collapsed">
            <TextBlock x:Name="UsageText" VerticalAlignment="Center" Margin="0,0,12,6" Foreground="$($look.dim)"/>
            <Button x:Name="UsageSeeBtn" Content="Show the counts"/>
            <Button x:Name="UsageBtn" Content="Turn off"/>
          </WrapPanel>
          <Button x:Name="RemoveAllBtn" Content="Remove Nova" HorizontalAlignment="Left" Margin="0,12,0,0"/>
        </StackPanel>
      </ScrollViewer>
    </Grid>
  </DockPanel>
</Window>
"@
$window = [Windows.Markup.XamlReader]::Parse($xaml)
if ($controls) { $window.Resources.MergedDictionaries.Add($controls) }
# never larger than the screen it opens on (a small laptop, large text)
$area = [System.Windows.SystemParameters]::WorkArea
$window.Width = [Math]::Max($window.MinWidth, [Math]::Min($window.Width, $area.Width - 40))
$window.Height = [Math]::Max($window.MinHeight, [Math]::Min($window.Height, $area.Height - 40))
foreach ($name in @("HeaderIcon", "HeaderTitle", "HeaderSub", "StepText", "BackBtn", "NextBtn", "InstallBtn", "SkipKeysBtn", "DoneBtn", "Message", "StopTools", "CopyBtn", "LogBtn",
                    "Banner", "ChoosePage", "ChooseCards", "KeysPage", "KeysTitle", "KeysText", "PinBox", "PinNotice",
                    "PinText", "PinResult", "NeededTitle", "KeysPanel", "OptionalBox", "OptionalText", "OptionalPanel", "AdminBox", "AdminText", "InstallPage", "InstallTitle", "InstallText", "InstallAll", "InstallCount", "InstallBar", "NextPanel", "StartBox",
                    "InstallRows", "DashPage", "AddAppsBtn", "KeysBtn", "UpdateBtn", "SiteBtn", "AddBtn", "RefreshBtn",
                    "VersionText", "DashCards", "TodoTitle", "TodoPanel", "ChecksBox", "ChecksPanel", "RemoveAllBtn",
                    "UsageLine", "UsageText", "UsageSeeBtn", "UsageBtn")) {
    Set-Variable -Name ("ui" + $name) -Value $window.FindName($name) -Scope Script
}
$banner = $uiBanner
$message = $uiMessage
$versionText = $uiVersionText
$updateBtn = $uiUpdateBtn
$addBtn = $uiAddBtn
$siteBtn = $uiSiteBtn
$checksPanel = $uiChecksPanel

# Nova's star: the window's corner, the taskbar and the header (never the PowerShell icon)
$novaIcon = Join-Path $PSScriptRoot "nova.ico"
try {
    $pages = New-Object System.Windows.Media.Imaging.IconBitmapDecoder(([IO.MemoryStream]::new([IO.File]::ReadAllBytes($novaIcon))), "None", "OnLoad")
    $window.Icon = $pages.Frames[0]
    $uiHeaderIcon.Source = @($pages.Frames | Sort-Object PixelWidth)[-1]
} catch { }
$window.Add_SourceInitialized({
    if ($script:mode -ne "dark") { return }
    try { [NovaWindow]::DarkTitle((New-Object System.Windows.Interop.WindowInteropHelper($window)).Handle) } catch { }
})

# ---------------------------------------------------------------- small helpers

function Brush($hex) {
    if ($roles.ContainsKey([string]$hex)) { $hex = $look[$roles[[string]$hex]] }
    return (New-Object System.Windows.Media.BrushConverter).ConvertFromString($hex)
}

function Fit-Cards($panel) {
    # The cards of a page fill its whole width, in rows as even as they can be (five apps: three, then two wider ones).
    # The first page also shares its height: with few apps the cards, their icons and their words are larger.
    $count = $panel.Children.Count
    if ($count -eq 0 -or $panel.ActualWidth -lt 100) { return }
    $choosing = ($panel -eq $uiChooseCards)
    $most = 5
    if ($choosing) { $most = 3 }
    $columns = [int][Math]::Max(1, [Math]::Min($most, [Math]::Floor($panel.ActualWidth / 330)))
    $rows = [int][Math]::Ceiling([double]$count / $columns)
    $each = [int][Math]::Floor([double]$count / $rows)
    $more = $count % $rows                                        # this many rows, the first ones, have one card more
    $high = 0
    if ($choosing) { $high = [Math]::Min(380, [Math]::Floor(($uiChoosePage.ActualHeight - 130) / $rows) - 12) }
    $at = 0
    for ($r = 0; $r -lt $rows; $r++) {
        $here = $each
        if ($r -lt $more) { $here++ }
        for ($n = 0; $n -lt $here; $n++) {
            $card = $panel.Children[$at]
            $card.Width = [Math]::Max(200, [Math]::Floor($panel.ActualWidth / $here) - 12)
            if ($choosing) { $card.MinHeight = [Math]::Max(0, $high) }
            $at++
        }
    }
    if (-not $choosing) { return }
    # 0 in a small window, 1 in a full 1920 one
    $grow = [Math]::Min(1.0, [Math]::Max(0.0, [Math]::Min(($panel.ActualWidth / $columns - 340) / 240, ($high - 190) / 130)))
    foreach ($c in @($script:choose.Values)) {
        Size-Icon $c.icon (48 + 8 * [Math]::Round(8 * $grow))     # in steps: a 49 pixel picture is not sharp
        $c.box.FontSize = 16 + [Math]::Round(12 * $grow)
        $c.about.FontSize = 14 + [Math]::Round(6 * $grow)
        $c.note.FontSize = 12 + [Math]::Round(4 * $grow)
        foreach ($t in @($c.small)) { $t.FontSize = 12 + [Math]::Round(3 * $grow) }
        if ($c.signs) { $c.signs.Visibility = $(if ($grow -ge 0.7) { "Visible" } else { "Collapsed" }) }
    }
}
foreach ($panel in @($uiChooseCards, $uiDashCards)) { $panel.Add_SizeChanged({ param($src, $e) Fit-Cards $src }) }
$uiChoosePage.Add_SizeChanged({ param($src, $e) Fit-Cards $uiChooseCards })
$uiKeysPage.Add_SizeChanged({
    # the PIN and the keys use a wide window too: up to a third larger
    param($src, $e)
    $by = [Math]::Min(1.3, [Math]::Max(1.0, $uiKeysPage.ActualWidth / 1450))
    foreach ($p in @($uiPinBox, $uiKeysPanel)) { $p.LayoutTransform = New-Object System.Windows.Media.ScaleTransform($by, $by) }
})

function New-Text($text, $size, $color) {
    $t = New-Object System.Windows.Controls.TextBlock
    $t.Text = [string]$text; $t.FontSize = $size; $t.TextWrapping = "Wrap"
    $t.Foreground = Brush $color
    return $t
}

function New-Sign($sign, $size, $color) {
    # a small drawn sign from the font Windows has for them (0xE720 is a microphone)
    $t = New-Text ([string][char]$sign) $size $color
    $t.FontFamily = "Segoe MDL2 Assets"; $t.HorizontalAlignment = "Center"; $t.VerticalAlignment = "Center"
    return $t
}

function New-Steps($steps, $size) {
    # What to do, side by side: each step is a sign, a few words and one line under them.
    $grid = New-Object System.Windows.Controls.Grid
    $at = 0
    foreach ($s in $steps) {
        $c = New-Object System.Windows.Controls.ColumnDefinition
        $c.Width = "*"
        $grid.ColumnDefinitions.Add($c)
        $one = New-Object System.Windows.Controls.DockPanel
        $one.Margin = "0,0,20,0"
        $tile = New-Object System.Windows.Controls.Border
        $tile.Width = $size * 3; $tile.Height = $size * 3; $tile.CornerRadius = "8"; $tile.Margin = "0,0,12,0"
        $tile.VerticalAlignment = "Top"; $tile.Background = Brush $look.well
        $tile.Child = New-Sign $s.sign ($size * 1.5) "#1A56B0"
        [System.Windows.Controls.DockPanel]::SetDock($tile, "Left")
        $one.Children.Add($tile) | Out-Null
        $words = New-Object System.Windows.Controls.StackPanel
        $at += 1
        $head = New-Text ([string]$at + ". " + $s.head) $size "#111111"
        $head.FontWeight = "SemiBold"
        $words.Children.Add($head) | Out-Null
        $words.Children.Add((New-Text $s.words 13 "#5F6368")) | Out-Null
        $one.Children.Add($words) | Out-Null
        [System.Windows.Controls.Grid]::SetColumn($one, $at - 1)
        $grid.Children.Add($one) | Out-Null
    }
    return $grid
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

function Size-Icon($icon, $size) {
    # The rim keeps the round corners of the picture's own tile at every size.
    $icon.Width = $size; $icon.Height = $size
    foreach ($one in @($icon.Children)) { if ($one -is [System.Windows.Controls.Border]) { $one.CornerRadius = [string][Math]::Round($size * 3 / 16) } }
}

function Set-CardIcon($card, $source) {
    # The picture on its tile. Without a picture the place stays empty.
    if ($null -eq $source) { return }
    $img = New-Object System.Windows.Controls.Image
    $img.Source = $source
    $card.icon.Children.Add($img) | Out-Null
    if ($script:mode -ne "dark") { return }
    $lift = New-Object System.Windows.Controls.Border
    $lift.Background = Brush $look.lift; $lift.Opacity = $lifts[$script:mode]
    $card.icon.Children.Add($lift) | Out-Null
    $rim = New-Object System.Windows.Controls.Border
    $rim.BorderBrush = Brush $look.tilerim; $rim.BorderThickness = "1"
    $card.icon.Children.Add($rim) | Out-Null
    Size-Icon $card.icon $card.icon.Width
}

function New-Card($iconPath, $width) {
    $border = New-Object System.Windows.Controls.Border
    # the cards of a page get their width from Fit-Cards, the others take the page's whole width
    $border.Margin = "0,0,12,12"
    $border.Padding = "16"
    $border.Background = Brush "#FFFFFF"
    $border.BorderBrush = Brush "#E3E5EA"
    $border.BorderThickness = "1"
    $border.CornerRadius = "5"
    $dock = New-Object System.Windows.Controls.DockPanel
    $icon = New-Object System.Windows.Controls.Grid
    $icon.Width = 40; $icon.Height = 40; $icon.Margin = "0,0,14,0"; $icon.VerticalAlignment = "Top"
    [System.Windows.Controls.DockPanel]::SetDock($icon, "Left")
    $dock.Children.Add($icon) | Out-Null
    $body = New-Object System.Windows.Controls.StackPanel
    $dock.Children.Add($body) | Out-Null
    $border.Child = $dock
    $card = @{ border = $border; body = $body; icon = $icon }
    Set-CardIcon $card (Load-Image $iconPath)
    return $card
}

function Say-Msg($text, $bad = $false) {
    $message.Text = [string]$text
    if ($bad) { $message.Foreground = Brush "#8A1C1C" } else { $message.Foreground = Brush "#333333"; $uiStopTools.Visibility = "Collapsed" }
}

function Say-Stop($code, $words) {
    # Something ended before the install page is open: what happened, what to do, the code, and the log to send.
    $info = End-Info $code
    $said = @(Hide-Private $words)
    if (-not $words) { $said = @($info.what) }
    $script:endInfo = @{ code = $code; words = ($said -join " "); step = $uiStepText.Text; "exit" = 1 }
    Write-Log ($code + ": " + ($said -join " "))
    Say-Msg (($said + @($info.next, ("Code " + $code + ".")) | Where-Object { $_ }) -join " ") $true
    $uiStopTools.Visibility = "Visible"
}

function Show-Page($name) {
    $uiStopTools.Visibility = "Collapsed"
    foreach ($p in @($uiChoosePage, $uiKeysPage, $uiInstallPage, $uiDashPage)) { $p.Visibility = "Collapsed" }
    foreach ($b in @($uiBackBtn, $uiNextBtn, $uiInstallBtn, $uiSkipKeysBtn, $uiDoneBtn)) { $b.Visibility = "Collapsed" }
    $script:page = $name
    $uiStepText.Text = ""
    if ($name -eq "choose" -or ($name -ne "dash" -and $script:keysMode -ne "change")) {
        $uiStepText.Text = @{ choose = "1 OF 3   APPS"; keys = "2 OF 3   KEYS"; install = "3 OF 3   INSTALL" }[$name]
    }
    switch ($name) {
        "choose" {
            $uiChoosePage.Visibility = "Visible"; $uiNextBtn.Visibility = "Visible"
            if (-not $script:packMode) { $uiBackBtn.Content = "Back to the dashboard"; $uiBackBtn.Visibility = "Visible" }
        }
        "keys" {
            $uiKeysPage.Visibility = "Visible"; $uiInstallBtn.Visibility = "Visible"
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
$script:NoPermission = "Windows did not give permission, so nothing was changed."

$script:callSaid = ""                                         # why the last quick call failed, in the program's own words

$script:quickLimit = 300                                      # seconds a quick call may take: then it is closed and says so

function Start-Call($where, $argList, $stdinText, $done, $tag, $limit = $script:quickLimit) {
    # $where: "pack" (the unzipped pack, before anything is copied) or "root" (the install folder).
    $dir = $Root
    if ($where -eq "pack") { $dir = $Pack }
    Start-Hidden $Python (@("-u", "-E", "-s", "-m", "suite", "--root", $dir) + @($argList)) $dir $stdinText $done $tag $limit
}

function Start-Hidden($exe, $all, $dir, $stdinText, $done, $tag, $limit = $script:quickLimit) {
    # A program in the background; Poll-Calls gives its answer to $done. $limit: seconds until it is closed (0: never).
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $exe
    $psi.Arguments = ((@($all) | ForEach-Object { Win-Arg $_ }) -join " ")
    $psi.WorkingDirectory = $dir
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = [Text.Encoding]::Default      # a pipe is written in the PC's own code page
    $psi.StandardErrorEncoding = [Text.Encoding]::Default
    try { $proc = [System.Diagnostics.Process]::Start($psi) }
    catch {
        $script:callSaid = "Windows did not start it: " + $_.Exception.GetBaseException().Message
        Write-Log ($script:callSaid + " (" + $exe + ")")
        & $done "" 1 $tag
        return
    }
    try {                                                   # it may have stopped already: its exit code and words say why
        if ($stdinText) { $proc.StandardInput.Write($stdinText) }
        $proc.StandardInput.Close()
    } catch { }
    [void]$script:calls.Add(@{ proc = $proc; out = $proc.StandardOutput.ReadToEndAsync();
                               err = $proc.StandardError.ReadToEndAsync(); done = $done; tag = $tag
                               limit = $limit; looks = 0; after = 0 })
}

function Start-Answer($argList, $elevate, $onLine, $done, $tag) {
    $file = New-AnswerFile
    $script:ending = $null
    try { $proc = Start-Answer-Process $file $argList $elevate }
    catch {
        # 1223: the person said No (or closed the question). Anything else: Windows itself refused.
        $why = $_.Exception.GetBaseException()
        $number = 0
        if ($why -is [System.ComponentModel.Win32Exception]) { $number = $why.NativeErrorCode }
        if ($number -eq 1223) {
            $script:ending = @{ code = "NOVA-10"; words = ""; "exit" = $number }
            $words = $script:NoPermission
        } else {
            $words = (End-Info "NOVA-11").what + " Windows says: " + $why.Message + " (" + $number + ")"
            $script:ending = @{ code = "NOVA-11"; words = $words; "exit" = $number }
        }
        Write-Log ($script:ending.code + ": " + $words)
        Remove-AnswerFile $file
        & $done 1 $words $tag
        return
    }
    [void]$script:answers.Add(@{ proc = $proc; file = $file; pos = [long]0; rest = ""; onLine = $onLine;
                                 done = $done; tag = $tag; last = ""; started = $false; "end" = $null; unread = "" })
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
        if ($line.StartsWith('{"event":"start"')) { $a.started = $true; continue }       # RunStep.ps1's first line
        if ($line.Contains('"event":"end"')) { $a.end = Parse $line }                     # and its last, when Python left none
        $a.last = $line
        if ($a.onLine) { Give-Line $a $line }
    }
}

function Give-Line($a, $line) {
    # One line that cannot be shown must not take the lines after it with it: the last one says how the install ended.
    try { & $a.onLine $line $a.tag }
    catch { Write-Log ("A line could not be shown: " + $_.Exception.Message + " (line " + $_.InvocationInfo.ScriptLineNumber + ")") }
}

function End-Of($a, $exit) {
    # How a step ended that gave no "done" of its own: the end line RunStep.ps1 left, or what its silence means.
    if ($a.end) { return @{ code = [string]$a.end.code; words = [string]$a.end.words; "exit" = $a.end.exit } }
    $code = "NOVA-16"                                   # it had begun, and was closed before it could say anything
    if (-not $a.started) {
        $code = "NOVA-12"
        if ($a.unread) { $code = "NOVA-17" }
    }
    $words = (End-Info $code).what
    if ($a.unread) { $words += " " + $a.unread }
    return @{ code = $code; words = $words; "exit" = $exit }
}

function Said-By($read) {
    # What a program wrote, or "" when something it started still holds its output open.
    if (-not $read.IsCompleted) { return "" }
    try { return [string]$read.Result } catch { return "" }
}

function Call-Over($c) {
    # True when a quick call is over. Counted in looks (four a second), so the hours a PC slept are not counted.
    if ($c.proc.HasExited) {
        if ($c.out.IsCompleted -and $c.err.IsCompleted) { return $true }
        $c.after += 1                                       # an app it started may hold its output: five seconds, not for ever
        return ($c.after -gt 20)
    }
    $c.looks += 1
    if ($c.limit -le 0 -or $c.looks -le 4 * $c.limit) { return $false }
    $c.late = $true
    try { $c.proc.Kill() } catch { }
    return $true
}

function Window-Fault($err, $release = $false) {
    # A mistake in the window itself: said, logged, and the buttons work again. Before, the window stayed on "Checking
    # this PC..." with every button off.
    $words = [string]$err.Exception.Message
    if ($err.InvocationInfo) { $words += " (SuiteApp.ps1 line " + $err.InvocationInfo.ScriptLineNumber + ")" }
    $again = ($words -eq $script:lastFault)                 # the timer meets the same one four times a second: logged once
    $script:lastFault = $words
    if ($script:answers.Count -eq 0 -and ($release -or $script:calls.Count -eq 0)) {
        $script:busy = $false
        $script:dashBusy = $false
        $uiBackBtn.IsEnabled = $true
        $uiDoneBtn.IsEnabled = $true
        if ($script:page -eq "install" -and $null -eq $script:lastDone) { Show-Ending "NOVA-35" $words 1; return }
        if ($script:page -eq "keys") { Check-Ready }
    }
    if (-not $again) { Say-Stop "NOVA-35" ((End-Info "NOVA-35").what + " It said: " + $words) }
}

function Poll-Calls {
    foreach ($c in @($script:calls)) {
        if (-not (Call-Over $c)) { continue }
        $script:calls.Remove($c)
        $code = -2
        if (-not $c.late) { $code = $c.proc.ExitCode }
        $script:callSaid = ""
        if ($code -eq 0 -and -not $c.out.IsCompleted) { $script:callSaid = "Its answer could not be read." }
        if ($code -ne 0) {
            $script:callSaid = Last-Line (Said-By $c.err)
            if ($c.late) { $script:callSaid = "It took longer than " + $c.limit + " seconds, so it was closed." }
            if ($script:callSaid) { Write-Log ("A quick call ended with code " + $code + ": " + $script:callSaid) }
        }
        try { & $c.done (Said-By $c.out) $code $c.tag } catch { Window-Fault $_ $true }
    }
    foreach ($a in @($script:answers)) {
        try { Read-Answer $a } catch { }                 # held for a moment: the next look reads it
        if (-not $a.proc.HasExited) { continue }
        for ($try = 0; $try -lt 5; $try++) {
            try { Read-Answer $a; $a.unread = ""; break } catch { $a.unread = $_.Exception.GetBaseException().Message; Start-Sleep -Milliseconds 100 }
        }
        if ($a.rest.Trim()) { $a.last = $a.rest.Trim(); if ($a.onLine) { Give-Line $a $a.last }; $a.rest = "" }
        $script:answers.Remove($a)
        $code = 1
        try { $code = $a.proc.ExitCode } catch { }
        Remove-AnswerFile $a.file
        $script:ending = End-Of $a $code
        if (-not $a.last) { $a.last = $script:ending.words; Write-Log ($script:ending.code + ": " + $a.last + " Exit code " + $code + ".") }
        try { & $a.done $code $a.last $a.tag } catch { Window-Fault $_ $true }
    }
}

function Call-Why {
    # The last quick call's own reason, to put after a sentence; "" when it gave none.
    if (-not $script:callSaid) { return "" }
    if ($script:callSaid -match "^It(s answer| took)") { return " " + $script:callSaid }
    return " It said: " + (Hide-Private $script:callSaid)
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
    try { return @((Get-Content -Raw -Encoding UTF8 -LiteralPath $file | ConvertFrom-Json).selected) } catch { return @() }
}

function Waiting-Install {
    # The choice of an install that has not finished (data\pending.json): @{ parts; options }.
    $got = $null
    $file = Join-Path $Root "data\pending.json"
    if (Test-Path -LiteralPath $file) {
        try { $got = Get-Content -Raw -Encoding UTF8 -LiteralPath $file | ConvertFrom-Json } catch { }
    }
    $out = @{ parts = @(); options = @() }
    if ($got) {
        $out.parts = @(([string]$got.parts).Split(",") | Where-Object { $_ })
        $out.options = @(([string]$got.options).Split(",") | Where-Object { $_ })
    }
    return $out
}

function Save-Waiting {
    # Written before anything can stop the install, so the choice is never asked from the start again. No key is in it.
    try {
        $dir = Join-Path $Root "data"
        if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
        $text = ConvertTo-Json -Compress @{ parts = (@($script:chosen) -join ","); options = (@($script:optIds) -join ",") }
        [IO.File]::WriteAllText((Join-Path $dir "pending.json"), $text, (New-Object Text.UTF8Encoding($false)))
    } catch { Write-Log ("The choice could not be kept: " + $_.Exception.Message) }
}

# what each app does for a person who has never heard of it (an app that is not here shows its own words)
function New-Signs($signs) {
    # What an app is about at a glance: a few signs in a row, a word or two under each.
    $row = New-Object System.Windows.Controls.WrapPanel
    $row.Margin = "0,12,0,4"
    foreach ($s in $signs) {
        $one = New-Object System.Windows.Controls.StackPanel
        $one.Width = 100; $one.Margin = "0,0,10,0"
        $tile = New-Object System.Windows.Controls.Border
        $tile.Height = 60; $tile.CornerRadius = "8"; $tile.Background = Brush $look.well
        $tile.Child = New-Sign $s.sign 26 "#1A56B0"
        $one.Children.Add($tile) | Out-Null
        $word = New-Text $s.word 14 "#5F6368"
        $word.HorizontalAlignment = "Center"; $word.Margin = "0,5,0,0"
        $one.Children.Add($word) | Out-Null
        $row.Children.Add($one) | Out-Null
    }
    return $row
}
$plainSigns = @{
    "jarvis" = @(@{ sign = 0xEC4F; word = "Music" }, @{ sign = 0xE71D; word = "Open apps" }, @{ sign = 0xE916; word = "Timers" })
    "second-brain" = @(@{ sign = 0xE736; word = "Reading" }, @{ sign = 0xE70F; word = "Notes" }, @{ sign = 0xE721; word = "Find it" })
    "orchestrator" = @(@{ sign = 0xE715; word = "Mail" }, @{ sign = 0xE9D9; word = "Your shares" })
    "outlook-tasks-guardian" = @(@{ sign = 0xE715; word = "Mail" }, @{ sign = 0xE9D5; word = "Tasks" }, @{ sign = 0xE787; word = "Your day" })
    "equity-intelligence" = @(@{ sign = 0xE9D9; word = "Your shares" }, @{ sign = 0xE708; word = "Each evening" })
}
$plainWords = @{
    "jarvis" = 'Talk to your PC. Say "Hey Jarvis" to play music, open things and set timers.'
    "second-brain" = "Reads the window you work in and sends it to Claude, to save notes on what you read and show tips beside your work. Needs a paid Claude key; at most Rs 10 a day."
    "orchestrator" = "One page showing what Guardian and Equity found today. Only useful if you add one of those two."
    "outlook-tasks-guardian" = "Reads your Outlook mail, lists what needs you and reminds you. Needs a work or college Outlook account and Brave, Edge or Chrome."
    "equity-intelligence" = "For people who own shares: prices, news and a short summary after the market closes. Needs a paid Claude key."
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
    if ($null -eq $got) { Say-Stop "NOVA-36" ("Nova could not read its apps." + (Call-Why)); return }
    foreach ($pr in @($got.problems)) { Say-Msg ("Skipped " + $pr.folder + ": " + $pr.why) $true }
    if (@($got.parts).Count -eq 0) { Say-Msg $got.hint $true; return }
    $script:installed = @(Installed-Ids)
    $script:choose = @{}
    foreach ($p in @($got.parts)) {
        $card = New-Card $p.icon 330
        $card.border.Padding = "20"
        $card.icon.Margin = "0,0,18,0"
        $box = New-Object System.Windows.Controls.CheckBox
        $box.FontSize = 15; $box.FontWeight = "SemiBold"
        $box.Content = $p.title
        $box.Tag = $p.id
        $note = New-Text "" 12 "#5F6368"
        $isIn = $script:installed -contains $p.id
        if (-not $p.runs_here) {
            $box.IsEnabled = $false; $note.Text = "Not for this PC."
        } elseif ($isIn -and $script:packMode -and ($script:preTick -contains $p.id)) {
            $box.IsChecked = $true; $box.IsEnabled = $false; $note.Text = "Not finished yet. It goes on where it stopped."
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
        $line = New-Object System.Windows.Controls.WrapPanel
        $line.Children.Add($box) | Out-Null
        if ($p.id -eq "jarvis" -and -not $isIn -and $p.runs_here) {
            $first = New-Object System.Windows.Controls.Border
            $first.Background = Brush $look.well; $first.CornerRadius = "8"; $first.Padding = "8,2"; $first.Margin = "10,0,0,0"
            $first.VerticalAlignment = "Center"
            $first.Child = New-Text "Start with this one" 12 "#1A56B0"
            $line.Children.Add($first) | Out-Null
        }
        $card.body.Children.Add($line) | Out-Null
        $does = $plainWords[[string]$p.id]
        if (-not $does) { $does = $p.about }
        $about = New-Text $does 13 "#333333"
        $about.Margin = "0,4,0,4"
        $card.body.Children.Add($about) | Out-Null
        $card.body.Children.Add($note) | Out-Null
        $signs = $null
        if ($plainSigns[[string]$p.id]) {
            $signs = New-Signs $plainSigns[[string]$p.id]
            $card.body.Children.Add($signs) | Out-Null
        }
        $optBoxes = @()
        $small = @()
        if (-not $isIn -and $p.runs_here) {
            foreach ($o in @($p.options)) {
                $ob = New-Object System.Windows.Controls.CheckBox
                $ob.FontSize = 13
                $ob.Margin = "0,6,0,0"
                $sz = ""
                if ($o.size_mb -gt 0) { $sz = "  (about " + [Math]::Round($o.size_mb / 1000.0, 1) + " GB)" }
                $ob.Content = $o.label + $sz
                $ob.Tag = $o.id
                $ob.IsChecked = ([bool]$o.default -or ($script:optIds -contains $o.id))
                $card.body.Children.Add($ob) | Out-Null
                $says = New-Text ("Optional, can be set up later. " + $o.about) 12 "#5F6368"
                $card.body.Children.Add($says) | Out-Null
                $optBoxes += $ob
                $small += $says
            }
        }
        $script:choose[$p.id] = @{ box = $box; row = $p; opts = $optBoxes; icon = $card.icon; about = $about; note = $note
                                     signs = $signs; small = $small }
        $box.Add_Checked({ param($src, $e) Edge-Card $src.Tag; Tick-Needs $src.Tag })
        $box.Add_Unchecked({ param($src, $e) Edge-Card $src.Tag; Untick-Users $src.Tag })
        $script:choose[$p.id].border = $card.border
        Edge-Card $p.id
        $uiChooseCards.Children.Add($card.border) | Out-Null
    }
    Fit-Cards $uiChooseCards
    Say-Msg ""
    if ($script:packMode -and @($script:preTick).Count -gt 0) {
        Say-Msg "Your last install did not finish. The same apps are ticked: press Next to go on where it stopped."
    }
    # a part ticked from the start brings what it needs (the boxes made before it could not be ticked then)
    foreach ($key in @($script:choose.Keys)) {
        if ($script:choose[$key].box.IsChecked -and $script:choose[$key].box.IsEnabled) { Tick-Needs $key }
    }
}

function Edge-Card($id) {
    # a ticked app has a blue edge
    $c = $script:choose[$id]
    if ($c.box.IsChecked) { $c.border.BorderBrush = Brush $look.blue } else { $c.border.BorderBrush = Brush "#E3E5EA" }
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
    $uiOptionalPanel.Children.Clear()
    $uiNeededTitle.Visibility = "Collapsed"
    $uiOptionalBox.Visibility = "Collapsed"
    $uiPinBox.Visibility = "Collapsed"
    $uiAdminBox.Visibility = "Collapsed"
    $uiInstallBtn.IsEnabled = $false
    if ($script:keysMode -eq "change") {
        $uiKeysTitle.Text = "Change keys"
        $uiInstallBtn.Content = "Save"
    } else {
        $uiKeysTitle.Text = "Almost there"
        $uiInstallBtn.Content = "Install"
    }
    $uiKeysText.Text = "Reading what the apps need..."
    Say-Msg ""
    $a = @("needs", "--parts", ($ids -join ","), "--json")
    # from the unzipped pack, an update: the PIN state is the install folder's own
    if ($script:where -eq "pack" -and (Test-Path -LiteralPath (Join-Path $Root "data"))) { $a += @("--into", $Root) }
    Start-Call $script:where $a "" $script:onNeeds $null
}

$script:onNeeds = {
    param($text, $code, $tag)
    $n = Parse $text
    if ($null -eq $n) {
        $uiKeysText.Text = "Nova could not read what the apps need. Press Back, then Next, to try again."
        Say-Stop "NOVA-36" ("Nova could not read what the apps need." + (Call-Why))
        return
    }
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
        if (@($n.keys).Count -gt 0 -or @($n.inputs).Count -gt 0) { $lines += "What you type here is saved only on this PC, for your Windows account." }
        else { $lines += "These apps need nothing more from you." }
        $asks = @()
        if ($n.pin.needed) { $asks += "PIN" }
        if (@($n.keys | Where-Object { $_.test -eq "anthropic" -and $_.need -eq "required" }).Count -gt 0) { $asks += "Claude key" }
        if ($asks.Count -gt 0) { $uiKeysTitle.Text = "Your " + ($asks -join " and ") }
    }
    $uiKeysText.Text = ($lines -join "`n")
    if ($n.pin.needed -and $script:keysMode -ne "change") {
        $uiPinBox.Visibility = "Visible"
        $uiPinNotice.Text = (@($n.pin.notice) -join "`n")
        if ($n.pin.message) { $uiPinResult.Text = $n.pin.message; $uiPinResult.Foreground = Brush "#8A1C1C" }
    }
    foreach ($k in @($n.keys)) { Add-KeyRow $k }
    foreach ($i in @($n.inputs)) { Add-InputRow $i }
    Show-Groups
    if ($n.admin -and $script:keysMode -ne "change" -and -not (Is-Admin)) { $uiAdminText.Text = $n.admin; $uiAdminBox.Visibility = "Visible" }
    Check-Ready
}

function Panel-For($need) {
    # what an app cannot run without on top, the rest folded under Optional
    if ($need -eq "required") { return $uiKeysPanel }
    return $uiOptionalPanel
}

function Show-Groups {
    $optional = $uiOptionalPanel.Children.Count
    if ($uiKeysPanel.Children.Count -gt 0 -or $uiPinBox.Visibility -eq "Visible") { $uiNeededTitle.Visibility = "Visible" }
    if ($optional -eq 0) { return }
    $uiOptionalBox.Visibility = "Visible"
    $uiOptionalBox.Header = "Optional, can be set up later (" + $optional + ")"
    $uiOptionalBox.IsExpanded = ($script:keysMode -eq "change")
    $uiOptionalText.Text = "Your apps run without these. To set one up later, open Nova and press Change keys."
    if ($script:keysMode -eq "change") {
        $uiOptionalBox.Header = "Optional (" + $optional + ")"
        $uiOptionalText.Text = "Your apps run without these."
    }
}

function Used-By($row) {
    # "For Jarvis. What it does with it."
    return ("For " + (@($row.parts) -join ", ") + ". " + $row.why)
}

function Add-KeyRow($k) {
    $card = New-Card "" 0
    $card.border.ClearValue([System.Windows.FrameworkElement]::WidthProperty)
    $card.border.Margin = "0,0,0,10"
    ($card.border.Child.Children[0]).Visibility = "Collapsed"
    $claude = ($k.test -eq "anthropic")
    $head = New-Text $k.name 15 "#111111"
    if ($claude) { $head.Text = "Claude key (paid by use)" }
    $head.FontWeight = "SemiBold"
    $card.body.Children.Add($head) | Out-Null
    $line = New-Object System.Windows.Controls.WrapPanel
    $line.Margin = "0,8,0,0"
    $box = New-Object System.Windows.Controls.PasswordBox
    $box.Width = 340; $box.Padding = "6"; $box.Margin = "0,0,8,6"
    $short = $k.name
    if ($claude) { $short = "Claude key" }
    $row = @{ env = $k.env; name = $short; need = $k.need; test = $k.test; saved = [bool]$k.saved; box = $box;
              state = ""; result = $null; get = $null; long = 0; turn = 0; asked = -1; hint = "" }
    if ($claude) {
        # the one key a beginner has to make: what it is, three steps, and the page they happen on
        $card.body.Children.Add((New-Text "Claude is the AI your apps think with. One key works for all of them." 13 "#5F6368")) | Out-Null
        if (-not $k.saved) {
            if ($script:needs.mode -eq "friend") { $row.hint = "Stuck? Ask the person who invited you." }
            $steps = New-Steps @(
                @{ sign = 0xE77B; head = "Sign in"; words = "Make an account with Anthropic, who make Claude." },
                @{ sign = 0xE8C7; head = "Add a little credit"; words = "Under Billing. A Claude subscription does not count here." },
                @{ sign = 0xE8D7; head = "Create a key"; words = "Press Create Key, copy it and paste it below." }) 15
            $steps.Margin = "0,14,0,10"
            $card.body.Children.Add($steps) | Out-Null
            # the price of Jarvis, word for word as in suite.json (control mode)
            if (@($k.ids) -contains "jarvis") {
                $card.body.Children.Add((New-Text "How much? About 60 rupees a month at 20 commands a day, control mode included, paid with your own keys." 13 "#5F6368")) | Out-Null
            }
        }
        $row.get = New-Button "Get your key" { param($src, $e) Start-Process $src.Tag } ([string]$k.get_url)
        $row.get.FontWeight = "SemiBold"
        $line.Children.Add($row.get) | Out-Null
    } else { $card.body.Children.Add((New-Text (Used-By $k) 13 "#5F6368")) | Out-Null }
    $line.Children.Add($box) | Out-Null
    if ($k.test) { $line.Children.Add((New-Button "Test" { param($src, $e) Test-Key $src.Tag } $row)) | Out-Null }
    if ($k.get_url -and -not $claude) {
        $url = [string]$k.get_url
        $line.Children.Add((New-Button "Get one" { param($src, $e) Start-Process $src.Tag } $url)) | Out-Null
    }
    $card.body.Children.Add($line) | Out-Null
    $result = New-Text $row.hint 13 "#5F6368"
    if ($k.saved) { $result.Text = "Saved already. Leave the box empty to keep it." ; $result.Foreground = Brush "#2E7D32" }
    $card.body.Children.Add($result) | Out-Null
    $row.result = $result
    $box.Tag = $row
    $box.Add_PasswordChanged({
        param($src, $e)
        $r = $src.Tag
        $r.state = ""; $r.turn += 1
        $pasted = ($src.Password.Length - $r.long -ge 8)
        $r.long = $src.Password.Length
        if ($src.Password) { $r.result.Text = ""; $r.result.Foreground = Brush "#5F6368" }
        elseif ($r.saved) { $r.result.Text = "Saved already. Leave the box empty to keep it."; $r.result.Foreground = Brush "#2E7D32" }
        else { $r.result.Text = $r.hint; $r.result.Foreground = Brush "#5F6368" }
        # a pasted Claude key is tested at once: nobody has to know what Test is for
        if ($pasted -and $r.test -eq "anthropic") { Test-Key $r } else { Check-Ready }
    })
    $script:keyRows += $row
    (Panel-For $k.need).Children.Add($card.border) | Out-Null
}

function Test-Key($row) {
    $value = $row.box.Password.Trim()
    if (-not $value) { $row.result.Text = "Paste the key first."; $row.result.Foreground = Brush "#8A1C1C"; return }
    if ($row.test -eq "anthropic" -and $value -cnotmatch "^sk-ant-\S+$") {     # another text was copied: said here, sent nowhere
        $row.state = "bad"
        $row.result.Text = "This is not a Claude key: a key starts with sk-ant-. Copy the key again and paste it here. Nothing was sent."
        $row.result.Foreground = Brush "#8A1C1C"
        Check-Ready
        return
    }
    $row.asked = $row.turn
    $row.state = "testing"
    $row.result.Text = "Testing..."
    $row.result.Foreground = Brush "#5F6368"
    Check-Ready
    Start-Call $script:where @("test-key", $row.env, "--json") ($value + "`n") $script:onTested $row
}

$script:onTested = {
    param($text, $code, $row)
    if ($row.asked -ne $row.turn) { return }      # the box was changed while its old text was being tested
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
    $head = New-Text $i.label 15 "#111111"
    $head.FontWeight = "SemiBold"
    $card.body.Children.Add($head) | Out-Null
    $card.body.Children.Add((New-Text (Used-By $i) 13 "#5F6368")) | Out-Null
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
        $c.Width = 420; $c.Padding = "6"; $c.Margin = "0,0,8,6"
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
    (Panel-For $i.need).Children.Add($card.border) | Out-Null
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

function Pin-Look($typed) {
    # The shape only, the same as suite\friend.py normalize_pin: whether it is a real PIN is asked when Install is pressed.
    $bare = ($typed -replace "[\s\-\u2010-\u2015\u2212\u200b-\u200d\u2060\ufeff]", "").ToUpperInvariant()
    if (-not $bare) { return @{ ok = $false; words = "" } }
    if ($bare -cmatch "[01OIL]") { return @{ ok = $false; words = "A PIN never has 0, O, 1, I or L in it. Look at your PIN again." } }
    if ($bare -cmatch "[^2-9A-Z]" -or $bare.Length -gt 8) { return @{ ok = $false; words = "A PIN is 8 letters and digits, like ABCD-2345." } }
    if ($bare.Length -lt 8) { return @{ ok = $false; words = "" } }
    return @{ ok = $true; words = "This looks like a PIN. It is checked when you press Install." }
}

function Show-PinLook {
    $look8 = Pin-Look $uiPinText.Text
    $uiPinResult.Text = $look8.words
    if ($look8.ok) { $uiPinResult.Foreground = Brush "#2E7D32" } else { $uiPinResult.Foreground = Brush "#8A1C1C" }
}

function Check-Ready {
    # Install stays switched off until every required key and detail is there, and every typed key with a test passed it.
    $missing = @()
    $other = @()     # what Skip keys for now cannot skip: the PIN, required details, a key being tested
    if ($uiPinBox.Visibility -eq "Visible" -and -not (Pin-Look $uiPinText.Text).ok) { $missing += "your PIN"; $other += "your PIN" }
    foreach ($r in $script:keyRows) {
        $typed = $r.box.Password.Trim()
        # Get your key is the page's blue button until there is a key
        if ($r.get) { if ($r.state -eq "ok" -or $r.saved) { $r.get.FontWeight = "Normal" } else { $r.get.FontWeight = "SemiBold" } }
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
    $uiInstallBtn.IsEnabled = ($missing.Count -eq 0 -and $null -ne $script:needs -and -not $script:busy)
    # Skip keys for now: install without the keys (a friend without a key yet, a test PC). Shown only while a key is
    # still missing; the dashboard then says which key each app needs, and Change keys adds it later.
    # Not there at all while it could do nothing: a grey button would need a reason.
    $skip = ($script:page -eq "keys" -and $script:keysMode -eq "install" -and $missing.Count -gt 0 -and $other.Count -eq 0 -and $null -ne $script:needs -and -not $script:busy)
    $uiSkipKeysBtn.IsEnabled = $skip
    if ($skip) { $uiSkipKeysBtn.Visibility = "Visible" } else { $uiSkipKeysBtn.Visibility = "Collapsed" }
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
    return (Ascii-Json (ConvertTo-Json @{ keys = $keys; inputs = $inputs; parts = @($script:needs.parts) } -Compress -Depth 3))
}

# ---------------------------------------------------------------- the install: check, copy, PIN, keys, then the steps

function Lock-Keys($on) {
    $script:busy = $on
    $uiBackBtn.IsEnabled = -not $on
    Check-Ready
}

function Begin-Install {
    $uiStopTools.Visibility = "Collapsed"
    if ($script:keysMode -eq "change") { Lock-Keys $true; Say-Msg "Saving..."; Step-Save; return }
    Lock-Keys $true
    Write-Log ("Install pressed. Apps: " + (@($script:chosen) -join ", ") + ". Add-ons: " + (@($script:optIds) -join ", ") + ".")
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
        if (-not $why) { $why = "Nova could not check this PC." + (Call-Why) }
        Lock-Keys $false
        Say-Stop "NOVA-30" ($why + " Nothing was installed and nothing on this PC was changed.")
        return
    }
    if ($script:packMode -and -not $script:copied) { Start-Copy } else { Step-Activate }
}

$script:copied = $false

function Start-Copy {
    # The installer's own copy step (Install-Suite.ps1 -CopyOnly): your data, models, settings and environments are kept.
    Say-Msg "Copying the files..."
    $installer = Join-Path $Pack "suite\Install-Suite.ps1"
    Start-Hidden (Join-Path $PSHOME "powershell.exe") @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $installer, "-CopyOnly", "-Target", $Root) `
        $env:TEMP "" $script:onCopied $null 1800
}

$script:onCopied = {
    param($text, $code, $tag)
    if ($code -ne 0) {
        Lock-Keys $false
        $why = Last-Line $text                              # the copy step's own reason
        if (-not $why) { $why = "The files could not be copied." + (Call-Why) }
        Write-Log ("The copy step ended with code " + $code + ".")
        Say-Stop "NOVA-31" $why
        return
    }
    $script:copied = $true
    Write-Log "The files are copied."
    $script:where = "root"
    Set-Location -LiteralPath $Root
    Step-Activate
}

function Step-Activate {
    Save-Waiting
    if ($uiPinBox.Visibility -ne "Visible") { Step-Save; return }
    Say-Msg "Checking your PIN..."
    Start-Call "root" @("activate", "--json") ($uiPinText.Text.Trim() + "`n") $script:onActivated $null
}

$script:onActivated = {
    param($text, $code, $tag)
    $got = Parse $text
    if ($null -eq $got -or -not $got.ok) {
        $why = "Your PIN could not be checked." + (Call-Why) + " Try again."
        if ($got -and $got.words) { $why = $got.words }
        $uiPinResult.Text = $why
        $uiPinResult.Foreground = Brush "#8A1C1C"
        Lock-Keys $false
        Say-Stop "NOVA-32" ("Nova was not activated, so nothing was installed. " + $why)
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
                    if ($r.env -eq $env) { if ($r.need -ne "required") { $uiOptionalBox.IsExpanded = $true }; $r.result.Text = $prop.Value; $r.result.Foreground = Brush "#8A1C1C"; $hit = $true }
                }
                if (-not $hit) { $words += $prop.Value }
            }
            if ($got.words) { $words += $got.words }
        } else { $words += ("Nova could not save them." + (Call-Why)) }
        Say-Stop "NOVA-33" ("Nothing was saved. " + ($words -join " ")).Trim()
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

$script:rows = [ordered]@{}  # part id (or "suite") -> row controls and counts
$script:stepPart = @{}       # step id -> row key
$script:stepWords = @{}      # step id -> plain words
$script:lastDone = $null
$script:ending = $null       # how the last long step ended when it gave no "done" of its own (End-Of)
$script:stops = 0            # how often it stopped half way since this window opened
$script:endBox = $null       # the card that says why an install stopped
$script:lastStep = ""        # the step the install is at, in words
$script:waitText = $uiInstallText.Text
$script:stepRow = $null      # the row of the step that runs now, and how long it runs already (in five-second looks)
$script:stepLooks = 0

function Ask-Windows($elevate) {
    # Windows puts its question over this window, or only as a flashing icon on the taskbar, and this window stands still
    # until it is answered. So it says so first, and is drawn before Windows takes over.
    if (-not $elevate) { Say-Msg "Starting..."; return }
    Say-Msg "Windows asks for your permission now: choose Yes. If you see no question, look for a flashing shield on the taskbar."
    try { $window.Dispatcher.Invoke([Action]{ }, [System.Windows.Threading.DispatcherPriority]::Render) } catch { }
}

function Show-Waiting {
    # Every five seconds of an install: a step that takes long shows its minutes, so a slow download never looks stopped.
    if ($null -eq $script:stepRow) { return }
    $script:stepLooks += 1
    if ($script:stepLooks % 12 -ne 0) { return }
    $minutes = [int]($script:stepLooks / 12)
    $script:stepRow.status.Text = $script:stepNow + "... " + $minutes + " min"
    if ($minutes % 15 -eq 0) {
        Write-Log ("Still at: " + $script:lastStep + ", " + $minutes + " minutes.")
        Say-Msg ("Still working: " + $minutes + " minutes on this step. A slow connection does that. You can close this window: the install goes on, and Nova shows how far it is.")
    }
}

function Download-Words($ids) {
    # What is known: Jarvis's models, and the size each ticked add-on gives. Nobody
    # measured the rest, so it says "more than".
    $mb = 0
    if (@($ids) -contains "jarvis") { $mb += 1000 }
    foreach ($o in @($script:needs.options)) { if ($o -and @($script:optIds) -contains $o.id -and -not $o.installed) { $mb += $o.size_mb } }
    if ($mb -lt 1000) { return "" }
    return (" It downloads more than " + [Math]::Floor($mb / 1000) + " GB.")
}

function Run-Install($ids) {
    Show-Page "install"
    Clear-Ending
    $uiDoneBtn.IsEnabled = $false
    $uiInstallTitle.Text = "Installing"
    $uiInstallText.Text += Download-Words $ids
    if ($script:skipped -and @($ids) -contains "jarvis") { $uiInstallText.Text += "`n" + $script:withoutKey + " Add it later with Change keys." }
    $script:lastDone = $null
    $desk = [Environment]::GetFolderPath("Desktop")
    $progs = [Environment]::GetFolderPath("Programs")
    $elevate = ($script:needs -and $script:needs.admin -and -not (Is-Admin))
    $script:busy = $true
    Ask-Windows $elevate
    Write-Log ("Starting the install step. Windows is asked for permission: " + [bool]$elevate + ".")
    # "--options=" in one piece: never an argument that is empty
    Start-Answer @("install", "--progress-json", "--parts", (@($ids) -join ","), ("--options=" + (@($script:optIds) -join ",")), "--desktop", $desk, "--programs", $progs) `
        $elevate $script:onEvent $script:onInstalled $null
}

function Show-Count {
    # the whole install in one bar: how many of its steps are done
    $total = 0; $done = 0
    foreach ($r in @($script:rows.Values)) { $total += $r.total; $done += $r.done }
    $uiInstallBar.Maximum = [Math]::Max(1, $total); $uiInstallBar.Value = $done
    $uiInstallCount.Text = [string]$done + " of " + $total + " steps done"
    $uiInstallAll.Visibility = "Visible"
}

function Install-Row($key, $title, $icon) {
    if ($script:rows.Contains($key)) { return $script:rows[$key] }
    $card = New-Card $icon 0
    $card.border.ClearValue([System.Windows.FrameworkElement]::WidthProperty)
    $card.border.Margin = "0,0,0,10"
    if ($key -eq "suite") { Set-CardIcon $card $uiHeaderIcon.Source }
    $head = New-Text $title 15 "#111111"
    $head.FontWeight = "SemiBold"
    $card.body.Children.Add($head) | Out-Null
    $bar = New-Object System.Windows.Controls.ProgressBar
    $bar.Height = 4; $bar.Margin = "0,6,0,6"; $bar.Maximum = 1; $bar.Value = 0
    $card.body.Children.Add($bar) | Out-Null
    $st = New-Text "Waiting" 13 "#5F6368"
    $card.body.Children.Add($st) | Out-Null
    $retry = New-Button "Retry" { param($src, $e) Retry-Part $src.Tag } $key
    $retry.HorizontalAlignment = "Left"
    $retry.Margin = "0,8,0,0"
    $retry.Visibility = "Collapsed"
    $card.body.Children.Add($retry) | Out-Null
    $row = @{ key = $key; title = $title; bar = $bar; status = $st; retry = $retry; total = 0; done = 0; failed = $false; card = $card.border }
    $script:rows[$key] = $row
    $uiInstallRows.Children.Add($card.border) | Out-Null
    return $row
}

$script:onEvent = {
    param($line, $tag)
    $ev = Parse $line
    if ($null -eq $ev) { return }
    if ($ev.event -eq "plan") {
        Say-Msg ""
        Write-Log ("The plan: " + @($ev.steps).Count + " steps for " + ((@($ev.parts) | ForEach-Object { $_.id }) -join ", ") + ".")
        $icons = Join-Path $Root "data\icons"
        foreach ($p in @($ev.parts)) {
            $icon = [string]$p.icon
            if (-not $icon) { $icon = Join-Path $icons ($p.id + ".png") }
            if (-not (Test-Path -LiteralPath $icon) -and $script:iconDir) { $icon = Join-Path $script:iconDir ($p.id + ".png") }
            [void](Install-Row $p.id $p.title $icon)
        }
        $named = @{}
        foreach ($p in @($ev.parts)) { $named[$p.id] = $true }
        foreach ($s in @($ev.steps)) {
            $key = $s.part
            if (-not $key) { $key = "suite"; [void](Install-Row "suite" "Nova itself: its icon and shortcuts" "") }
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
        Show-Count
        return
    }
    if ($ev.event -eq "step") {
        $key = $script:stepPart[$ev.id]
        if (-not $key) { return }
        $r = $script:rows[$key]
        $script:stepRow = $null
        if ($ev.state -eq "running") {
            $script:lastStep = $r.title + ": " + $script:stepWords[$ev.id]
            $script:stepRow = $r; $script:stepNow = $script:stepWords[$ev.id]; $script:stepLooks = 0
            $r.card.BringIntoView()
        }
        Write-Log ("Step " + $ev.id + ": " + $ev.state + ". " + $ev.why)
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
        Show-Count
        return
    }
    if ($ev.event -eq "done") { $script:lastDone = $ev }
}

$script:onInstalled = {
    param($code, $last, $tag)
    $script:busy = $false
    $script:stepRow = $null
    $uiInstallAll.Visibility = "Collapsed"
    $uiDoneBtn.IsEnabled = $true
    if ($null -eq $script:lastDone) {
        $e = $script:ending
        if ($null -eq $e) { $e = @{ code = "NOVA-15"; words = [string]$last; "exit" = $code } }
        # every app that did not finish can be tried again from here
        foreach ($r in @($script:rows.Values)) {
            if ($r.key -ne "suite" -and ($r.failed -or $r.done -lt $r.total)) {
                $r.status.Text = "Not finished"; $r.status.Foreground = Brush "#8A1C1C"
                $r.retry.Visibility = "Visible"
            }
        }
        Show-Ending $e.code $e.words $e.exit
        return
    }
    Write-Log ("The install ended: " + $script:lastDone.words)
    $open = @($script:rows.Values | Where-Object { $_.key -ne "suite" -and ($_.failed -or $_.done -lt $_.total) })
    if ($script:lastDone.ok -and $open.Count -gt 0) {         # a Retry of one app went well; another still waits
        Show-Ending "NOVA-21" ((@($open | ForEach-Object { $_.title }) -join " and ") + " did not finish yet.") $code
    } elseif ($script:lastDone.ok) {
        $uiInstallTitle.Text = "All set"
        $script:stops = 0
        $uiInstallText.Text = "Your apps are installed. What to do now:"
        $script:startIds = @($script:rows.Values | Where-Object { $_.key -ne "suite" } | ForEach-Object { $_.key })
        $names = @($script:rows.Values | Where-Object { $_.key -ne "suite" } | ForEach-Object { $_.title })
        $uiStartBox.Content = "Start " + ($names -join ", ") + " now"
        if ($names.Count -gt 3) { $uiStartBox.Content = "Start all " + $names.Count + " apps now" }
        $uiStartBox.IsChecked = $true
        $uiStartBox.Visibility = "Visible"
        Show-Next
        $own = $script:rows["suite"]
        if ($own -and $own.failed) { Say-Msg ($script:lastDone.words + " One small thing: " + $own.status.Text) $true }
        else { Say-Msg $script:lastDone.words }
    } else {
        $ended = [string]$script:lastDone.code
        if (-not $ended) { $ended = "NOVA-15" }
        Show-Ending $ended $script:lastDone.words $code
    }
    if ($script:packMode -and (Test-Path -LiteralPath (Join-Path $Root "data\install.json"))) {
        $script:packMode = $false
        $script:where = "root"
    }
}

function Show-Next {
    # "All set": the first thing to do with what was just installed, and where Nova is later.
    $steps = @(@{ sign = 0xE768; head = "Press Open Nova"; words = "It starts your apps. The first time takes up to a minute." })
    if ($script:startIds -contains "jarvis") {
        $steps += @{ sign = 0xE720; head = 'Say "Hey Jarvis, what time is it?"'; words = "You need a microphone. A small box at the bottom of the screen shows what Jarvis heard." }
    }
    $steps += @{ sign = 0xE735; head = "Come back any time"; words = "Nova's star is on your desktop and in the Start menu." }
    $card = New-Card "" 0
    $card.border.ClearValue([System.Windows.FrameworkElement]::WidthProperty)
    $card.border.Margin = "0,0,0,18"
    $card.border.Padding = "20"
    $card.border.BorderBrush = Brush $look.blue
    ($card.border.Child.Children[0]).Visibility = "Collapsed"
    $card.body.Children.Add((New-Steps $steps 18)) | Out-Null
    $uiNextPanel.Children.Add($card.border) | Out-Null
}

function Clear-Ending {
    $uiNextPanel.Children.Clear()
    $uiDoneBtn.FontWeight = "SemiBold"
    if ($script:endBox) { $uiInstallRows.Children.Remove($script:endBox) }
    $script:endBox = $null
    $script:lastStep = ""
    $uiInstallText.Text = $script:waitText
    $uiStartBox.Visibility = "Collapsed"
}

function Show-Ending($code, $words, $exit) {
    # Every end that is not "All set": what happened, at which step, the code, what to do next, and three buttons.
    Clear-EndBoxOnly
    $uiNextPanel.Children.Clear()
    $uiStartBox.Visibility = "Collapsed"
    $uiInstallAll.Visibility = "Collapsed"
    $uiDoneBtn.FontWeight = "Normal"                             # here Try again is the blue button
    $info = End-Info $code
    $halfway = [bool]$info.again
    if ($halfway) { $script:stops += 1 }
    $first = ($halfway -and $script:stops -eq 1)
    $lines = @()
    if (-not ([string]$words).StartsWith($info.what)) { $lines += $info.what }
    if ($words) { $lines += (Hide-Private $words) }
    $log = $lines
    # the first time only a reason that says more than "it stopped" is shown; the log and Copy the details have it all
    if ($first) { $lines = @(@([string]$words) | Where-Object { $_ -and -not $_.StartsWith($info.what) } | ForEach-Object { Hide-Private $_ }) }
    $free = Free-MB $Root
    if ($free -ge 0 -and $free -lt 200 -and $code -in @("NOVA-14", "NOVA-15", "NOVA-16", "NOVA-17", "NOVA-21")) {
        $full = "The disk is full (" + $free + " MB free). Free some space first: Jarvis needs about 3 GB."
        $lines += $full
        if ($first) { $log += $full } else { $log = $lines }
    }
    $script:endInfo = @{ code = $code; words = ($log -join " "); step = $script:lastStep; "exit" = $exit }
    Write-Log ("Shown to the person: " + $code + ". " + ($log -join " ") + " Step: " + $script:lastStep + ". Exit code: " + $exit + ".")
    $uiInstallTitle.Text = $info.title
    $uiInstallText.Text = ""
    $card = New-Card "" 0
    $card.border.ClearValue([System.Windows.FrameworkElement]::WidthProperty)
    $card.border.Margin = "0,0,0,18"
    $card.border.Padding = "20"
    $card.icon.Children.Add((New-Sign 0xE7BA 32 "#E37400")) | Out-Null
    if ($lines.Count -gt 0) { $card.body.Children.Add((New-Text ($lines -join "`n") 14 "#333333")) | Out-Null }
    $do = New-Text $info.next 16 "#111111"
    if ($halfway -and -not $first) { $do.Text += " " + $info.again }
    if ($lines.Count -gt 0) { $do.Margin = "0,8,0,0" }
    $card.body.Children.Add($do) | Out-Null
    $buttons = New-Object System.Windows.Controls.WrapPanel
    $buttons.Margin = "0,14,0,4"
    $again = New-Button "Try again" { param($src, $e) Guarded { if (-not $script:busy) { Run-Install $script:chosen } } } $null
    $again.FontWeight = "SemiBold"
    $buttons.Children.Add($again) | Out-Null
    if (-not $first) { $buttons.Children.Add((New-Button "Copy the details" { param($src, $e) Copy-Details } $null)) | Out-Null }
    $openLog = New-Button "Open the log" { param($src, $e) Open-Log } $null
    if ($first) { $openLog.FontSize = 12; $openLog.Padding = "10,4"; $openLog.VerticalAlignment = "Center" }
    $buttons.Children.Add($openLog) | Out-Null
    $card.body.Children.Add($buttons) | Out-Null
    $small = "Code " + $code + " (" + $exit + ")"
    if ($script:lastStep) { $small = "It was at: " + $script:lastStep + ".  " + $small }
    $card.body.Children.Add((New-Text $small 12 "#5F6368")) | Out-Null
    $script:endBox = $card.border
    $uiInstallRows.Children.Insert(0, $card.border)
    Say-Msg ($info.title.TrimEnd(".") + ". Code " + $code + ".") $true
}

function Clear-EndBoxOnly {
    if ($script:endBox) { $uiInstallRows.Children.Remove($script:endBox) }
    $script:endBox = $null
}

function Copy-Details {
    $i = $script:endInfo
    $text = @("Nova install details", ("Code: " + $i.code + " (exit code " + $i.exit + ")"), ("What happened: " + $i.words),
        ("Step: " + $i.step), ("Apps: " + (@($script:chosen) -join ", ")),
        ("Windows " + [Environment]::OSVersion.Version + ", PowerShell " + $PSVersionTable.PSVersion),
        "", "The end of the log (no keys, PIN or names are in it):", (Log-Tail 80)) -join "`r`n"
    try {
        [System.Windows.Clipboard]::SetText((Hide-Private $text))
        $tools = $uiStopTools.Visibility
        Say-Msg "The details are copied. Paste them in a message to the person who gave you Nova."
        $uiStopTools.Visibility = $tools
    }
    catch { Say-Msg "Copying did not work: another program was copying at the same moment. Press Copy the details again, or use Open the log." $true }
}

function Open-Log {
    if (-not (Test-Path -LiteralPath $script:LogFile)) { Say-Msg ("There is no log at " + $script:LogFile) $true; return }
    try { Start-Process -FilePath "notepad.exe" -ArgumentList (Win-Arg $script:LogFile) | Out-Null }
    catch { Say-Msg ("The log is here: " + $script:LogFile) }
}

function Retry-Part($key) {
    if ($script:busy) { return }
    Clear-Ending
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
    Ask-Windows $elevate
    Write-Log ("Retry of " + $key + ".")
    Start-Answer @("install", "--progress-json", "--parts", $key, ("--options=" + ($mine -join ",")), "--desktop", $desk, "--programs", $progs) `
        $elevate $script:onEvent $script:onInstalled $null
}

# ---------------------------------------------------------------- the dashboard

$script:dashBusy = $false
$script:ticks = 0
$script:startIds = @()       # the apps the "Start them now" box is about

function Leave-Install {
    # The last page's one button. With the box ticked it starts what was installed; the dashboard shows it, and says
    # plainly for each app that does not run why not.
    $start = ($uiStartBox.Visibility -eq "Visible" -and $uiStartBox.IsChecked)
    $uiStartBox.Visibility = "Collapsed"
    Open-Dashboard
    if (-not $start -or @($script:startIds).Count -eq 0) { return }
    Say-Msg "Starting your apps. The first time takes up to a minute..."
    Write-Log ("Start them now: " + ($script:startIds -join ", ") + ".")
    Start-Call "root" @("start-apps", "--parts", ($script:startIds -join ","), "--json") "" $script:onStarted $null
}

$script:onStarted = {
    param($text, $code, $tag)
    $got = Parse $text
    if ($null -eq $got) { Say-Msg ("Nova could not tell whether the apps started." + (Call-Why) + " Each card says it; press Start where one is stopped.") $true }
    else {
        foreach ($r in @($got.rows)) { Write-Log ("Start of " + $r.id + ": " + $r.words) }
        $said = $got.words
        if ($got.ok -and $script:startIds -contains "jarvis") { $said += " " + $script:jarvisStarts }
        Say-Msg $said (-not $got.ok)
    }
    Refresh-All
}

function Open-Dashboard {
    # The files are in the install folder by now, whatever happened after that: the dashboard is that folder's.
    if ($script:copied) { $script:packMode = $false; $script:where = "root" }
    $script:endBox = $null
    Show-Page "dash"
    $uiInstallRows.Children.Clear()
    $script:rows = [ordered]@{}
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
        "Not finished" { return "#E37400" }
        "Switched off" { return "#C5221F" }
        "Trial" { return "#1A56B0" }
        default { return "#C9CCD1" }
    }
}

$script:goOnBox = $null

function Show-GoOn($waiting) {
    # On top of the dashboard while an install has not finished: which apps, and one button that goes on with it.
    $panel = $uiDashPage.Content
    if ($script:goOnBox) { $panel.Children.Remove($script:goOnBox) }
    $script:goOnBox = $null
    if ($null -eq $waiting -or @($waiting.parts | Where-Object { $_ }).Count -eq 0) { return }
    $card = New-Card "" 0
    $card.border.ClearValue([System.Windows.FrameworkElement]::WidthProperty)
    $card.border.Margin = "0,0,0,12"
    $card.icon.Visibility = "Collapsed"
    if ($waiting.working) {
        # its window was closed, or its step was ended, and the install itself goes on: never a second one next to it
        $head = New-Text "The install is still working" 16 "#111111"
        $head.FontWeight = "SemiBold"
        $card.body.Children.Add($head) | Out-Null
        $card.body.Children.Add((New-Text ("It goes on by itself: " + (@($waiting.titles) -join ", ") +
            ". This page looks again every few seconds.") 13 "#333333")) | Out-Null
        $script:goOnBox = $card.border
        $panel.Children.Insert(1, $card.border)
        return
    }
    $head = New-Text "The install is not finished" 16 "#111111"
    $head.FontWeight = "SemiBold"
    $card.body.Children.Add($head) | Out-Null
    $card.body.Children.Add((New-Text ("Still to do: " + (@($waiting.titles) -join ", ") +
        ". What is done is kept, and so are your choices and keys.") 13 "#333333")) | Out-Null
    $row = New-Object System.Windows.Controls.WrapPanel
    $row.Margin = "0,10,0,0"
    $go = New-Button "Go on with the install" { param($src, $e) Guarded { Go-On $src.Tag } } $waiting
    $go.FontWeight = "SemiBold"
    $row.Children.Add($go) | Out-Null
    $row.Children.Add((New-Button "Open the log" { param($src, $e) Open-Log } $null)) | Out-Null
    $card.body.Children.Add($row) | Out-Null
    $script:goOnBox = $card.border
    $panel.Children.Insert(1, $card.border)
}

function Go-On($waiting) {
    if ($script:busy) { return }
    $script:busy = $true                                       # a second click starts nothing
    $script:chosen = @($waiting.parts | Where-Object { $_ })
    $script:optIds = @($waiting.options | Where-Object { $_ })
    $script:keysMode = "install"
    Say-Msg "Going on with the install..."
    Write-Log ("Go on pressed. Apps: " + ($script:chosen -join ", ") + ".")
    Start-Call "root" @("needs", "--parts", ($script:chosen -join ","), "--json") "" $script:onGoOn $null
}

$script:onGoOn = {
    param($text, $code, $tag)
    $script:busy = $false
    $n = Parse $text
    if ($null -eq $n) { Say-Stop "NOVA-36" ("Nova could not read what the apps need." + (Call-Why)); return }
    $script:needs = $n
    if ($n.pin.needed) { Open-Keys $script:chosen; return }     # only the PIN is still missing: its page asks for it
    Run-Install $script:chosen
}

function Draw-Dashboard($s, $quick) {
    $uiDashCards.Children.Clear()
    $uiTodoPanel.Children.Clear()
    $checksPanel.Children.Clear()
    if ($null -eq $s) {
        $banner.Text = "Nova could not read its own status." + (Call-Why) + " " + (End-Info "NOVA-36").next + " Code NOVA-36."
        $banner.Visibility = "Visible"
        # an install that stopped can still go on from here: its own small file says which apps it was about
        $kept = Waiting-Install
        if (@($kept.parts).Count -gt 0) { Show-GoOn @{ parts = $kept.parts; options = $kept.options; titles = $kept.parts; working = $false } }
        if (-not $quick) { Say-Stop "NOVA-36" ("Nova could not read its own status." + (Call-Why)) }
        return
    }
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
    # an install that has not finished: only its apps and the installed ones are shown, never the whole choice again
    $waiting = 0
    if ($s.pending -and -not $s.trial) {
        $waiting = @($s.pending.parts | Where-Object { $_ }).Count
        Show-GoOn $s.pending
        if ($waiting -gt 0) { $uiAddAppsBtn.Visibility = "Collapsed" }
    }
    foreach ($c in @($s.cards)) {
        if ($c.installed) { $script:installed += $c.id }
        if ($waiting -gt 0 -and -not $c.installed -and -not $c.pending) { continue }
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
        $dot.Width = 8; $dot.Height = 8; $dot.Margin = "0,0,6,0"; $dot.VerticalAlignment = "Center"
        $dot.Fill = Brush (Status-Color $c.status)
        $line.Children.Add($dot) | Out-Null
        $word = New-Text $c.status 13 "#333333"
        if ($c.action) { $word.Text = $c.action }        # "Sign in to Outlook" says more than "Needs attention"
        $word.FontWeight = "SemiBold"
        $line.Children.Add($word) | Out-Null
        $card.body.Children.Add($line) | Out-Null
        $card.body.Children.Add((New-Text $c.why 12 "#5F6368")) | Out-Null
        if ($c.id -eq "jarvis" -and $c.status -eq "Running") {
            $card.body.Children.Add((New-Text 'To stop it: say "Hey Jarvis, shut down", or press Stop.' 12 "#5F6368")) | Out-Null
        }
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
            # a part with nothing to download is a switch: on or off
            $offWord = "Remove"; $onWord = "Add"
            if ($o.switch) { $offWord = "Turn off"; $onWord = "Turn on" }
            if ($o.can_remove) { $oinfo.way = "remove"; $obtn = New-Button $offWord { param($src, $e) Option-Action $src.Tag } $oinfo }
            elseif ($o.can_add) { $obtn = New-Button $onWord { param($src, $e) Option-Action $src.Tag } $oinfo }
            if ($obtn) {
                $obtn.VerticalAlignment = "Top"
                [System.Windows.Controls.DockPanel]::SetDock($obtn, "Right")
                $orow.Children.Add($obtn) | Out-Null
            }
            $otext = New-Object System.Windows.Controls.StackPanel
            $state = "not added"
            if ($o.installed) { $state = "added" }
            if ($o.switch) { $state = "off"; if ($o.installed) { $state = "on" } }
            $otext.Children.Add((New-Text ($o.label + ": " + $state) 13 "#333333")) | Out-Null
            # its first sentence; the choose page has all of it, and so does the line under the mouse
            $line1 = New-Text (([string]$o.about) -replace "(?s)(?<=\.) .*$", "") 12 "#5F6368"
            $line1.ToolTip = [string]$o.about
            $otext.Children.Add($line1) | Out-Null
            $orow.Children.Add($otext) | Out-Null
            $card.body.Children.Add($orow) | Out-Null
        }
        $card.body.Children.Add($buttons) | Out-Null
        $uiDashCards.Children.Add($card.border) | Out-Null
    }
    if ($waiting -gt 0) {
        if (-not $quick -and -not $s.pending.working) { Say-Msg "The install is not finished. Press Go on with the install." }
    } elseif (@($s.cards | Where-Object { $_.installed }).Count -eq 0 -and -not $s.message) {
        Say-Msg "Nothing is installed yet. Press Add apps."
    }
    $todo = @($s.todo)
    Fit-Cards $uiDashCards
    # Jarvis works without his own steps (they only make him hear better), so they are never called "first"
    $better = @($todo | Where-Object { $_ -and $_.part -eq "jarvis" })
    $needed = @($todo | Where-Object { $_ -and $_.part -ne "jarvis" })
    if ($needed.Count -eq 0) { $uiTodoTitle.Visibility = "Collapsed" } else { $uiTodoTitle.Visibility = "Visible" }
    $uiTodoTitle.Text = "To do first"
    if (@($needed | Where-Object { -not $_.done }).Count -eq 0) { $uiTodoTitle.Text = "To do (all done)" }
    Add-Todos $needed $true
    if (@($better | Where-Object { -not $_.done }).Count -gt 0) {
        if (@($s.cards | Where-Object { $_.id -eq "jarvis" -and $_.status -eq "Running" }).Count -gt 0) {
            $ready = New-Object System.Windows.Controls.StackPanel
            $ready.Orientation = "Horizontal"; $ready.Margin = "0,8,0,8"
            $ready.Children.Add((New-Sign 0xE720 22 "#1A56B0")) | Out-Null
            $say = New-Text 'Jarvis is ready: say "Hey Jarvis, what time is it?"' 16 "#111111"
            $say.Margin = "10,0,0,0"
            $ready.Children.Add($say) | Out-Null
            $uiTodoPanel.Children.Add($ready) | Out-Null
        }
    }
    if ($better.Count -gt 0) {
        $title = New-Text "Get the best from Jarvis" 16 "#111111"
        $title.FontWeight = "SemiBold"; $title.Margin = "0,8,0,10"
        if (@($better | Where-Object { -not $_.done }).Count -eq 0) { $title.Text += " (all done)" }
        $uiTodoPanel.Children.Add($title) | Out-Null
        Add-Todos $better $false
    }
    if ($s.usage) { Show-Usage $s.usage.on; $uiUsageLine.Visibility = "Visible" } else { $uiUsageLine.Visibility = "Collapsed" }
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

$script:jarvisStarts = "Jarvis is starting. Look at the bottom of your screen: a small box says when it is ready."
$script:withoutKey = "Without a Claude key, Jarvis only does simple orders, such as the time or opening an app."

function Do-Todo($t) {
    # Jarvis's steps say everything in his own box, so nothing else opens. Another app's step may talk in a console.
    if ($t.part -ne "jarvis") {
        Say-Msg "A text window opens for this step. Do what it says there."
        Run-InConsole ("todo " + (Quote $t.part) + " " + (Quote $t.id))
        return
    }
    if ($script:todoBusy) { Say-Msg "A step is still open. Look at the bottom of your screen."; return }
    $script:todoBusy = $true
    if ($t.id -eq "tour") { Say-Msg "The tour opens in your browser." }
    else { Say-Msg "Look at the bottom of your screen: a small box tells you what to do." }
    Start-Call "root" @("todo", $t.part, $t.id) "" $script:onTodo $t 0
}

$script:skipped = $false     # Skip keys for now was pressed
$script:todoBusy = $false
$script:onTodo = {
    param($text, $code, $t)
    $script:todoBusy = $false
    if ($code -eq 0) { Say-Msg ("Done: " + $t.label + ".") } else { Say-Msg (([string]$text).Trim() + (Call-Why)) $true }
    Refresh-All
}

function Add-Todos($items, $named) {
    # The rows of one To do list. $named: say which app each step is for.
    $stepNo = 0
    foreach ($t in @($items)) {
        $stepNo += 1
        $grid = New-Object System.Windows.Controls.DockPanel
        $grid.Margin = "0,0,0,8"
        $label = "Do it"
        if ($t.done) { $label = "Do it again" }
        $b = New-Button $label { param($src, $e) Guarded { Do-Todo $src.Tag } } $t
        $b.VerticalAlignment = "Top"
        [System.Windows.Controls.DockPanel]::SetDock($b, "Right")
        $grid.Children.Add($b) | Out-Null
        $left = New-Object System.Windows.Controls.StackPanel
        $mark = ""
        if (@($items).Count -gt 1) { $mark = "Step " + $stepNo + ": " }
        $color = "#111111"
        if ($t.done) { $mark = "Done: "; $color = "#2E7D32" }
        $for = ""
        if ($named) { $for = " (" + $t.part_title + ")" }
        $left.Children.Add((New-Text ($mark + $t.label + $for) 14 $color)) | Out-Null
        if ($t.why) { $left.Children.Add((New-Text $t.why 12 "#5F6368")) | Out-Null }
        $grid.Children.Add($left) | Out-Null
        $uiTodoPanel.Children.Add($grid) | Out-Null
    }
}

function Show-Usage($on) {
    $script:usageOn = [bool]$on
    if ($on) { $uiUsageText.Text = "Use counts sent to the person who invited you: on"; $uiUsageBtn.Content = "Turn off" }
    else { $uiUsageText.Text = "Use counts sent to the person who invited you: off"; $uiUsageBtn.Content = "Turn on" }
}

$script:onUsage = {
    param($text, $code, $way)
    $got = Parse $text
    if ($null -eq $got -or $code -ne 0) { Say-Msg ("Nova could not do that. Try again." + (Call-Why)) $true; return }
    Show-Usage $got.on
    if ($way -eq "status") { [System.Windows.MessageBox]::Show($got.words, "What Nova sends") | Out-Null; return }
    if ($got.on) { Say-Msg "Use counts are on again." } else { Say-Msg "Off. No use counts are sent any more." }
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
    $done = $script:onPartDone
    if ($action -eq "start" -and $info.id -eq "jarvis") { $done = $script:onJarvisStarted }
    Start-Call "root" @($action, $info.id) "" $done $info
}

$script:onPartDone = {
    param($text, $code, $info)
    Say-Msg $text.Trim() ($code -ne 0)
    Refresh-All
}

$script:onJarvisStarted = {
    param($text, $code, $info)
    if ($code -eq 0) { Say-Msg $script:jarvisStarts } else { Say-Msg $text.Trim() $true }
    Refresh-All
}

function Open-Part($info) {
    if ($info.page) { Start-Process $info.page; return }
    Say-Msg ("Starting " + $info.title + "...")
    Start-Call "root" @("open", $info.id) "" $script:onPartDone $info
}

function Option-Action($info) {
    # An app's optional add-on (control mode): add or remove it. The plan comes first; Remove asks before it goes.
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
    if ($info.way -eq "remove" -and -not $plan.switch) {
        $yes = [System.Windows.MessageBox]::Show(($plan.words + "`n`nRemove it?"), ("Remove " + $info.label), "YesNo", "Warning")
        if ($yes -ne "Yes") { $script:busy = $false; return }
    }
    Say-Msg ($plan.words + " This can take a few minutes. You can keep using the window.")
    Start-Call "root" @("option", $info.part, $info.option, $info.way, "--json") "" $script:onOptionDone $info 0
}

$script:onOptionDone = {
    param($text, $code, $info)
    $script:busy = $false
    $got = Parse $text
    if ($got -and $got.words) { Say-Msg $got.words (-not $got.ok) }
    else { Say-Stop "NOVA-36" ($info.label + " gave no answer." + (Call-Why)) }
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
    if ($plan.task) { $lines += "- stop it from starting when you sign in" }
    if ($plan.shortcut) { $lines += "- delete its Start menu shortcut" }
    if ($plan.venv) { $lines += "- delete the parts it downloaded" }
    if ($plan.folder) { $lines += ("- delete its folder, with its data: " + $plan.folder) }
    if (@($plan.keys_removed).Count -gt 0) { $lines += ("- remove these keys and details: " + (@($plan.names_removed) -join ", ")) }
    foreach ($k in @($plan.keys_kept)) { $lines += ("Kept: " + $k.name + ". " + $k.why) }
    $lines += ""
    $lines += "Your other apps keep running."
    if ($plan.task -and -not (Is-Admin)) { $lines += "Windows will ask you once for permission, so it no longer starts when you sign in." }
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
    try { & $block } catch { Window-Fault $_ }
}

$uiNextBtn.Add_Click({ Guarded { Choose-Next } })
$uiInstallBtn.Add_Click({ Guarded { $script:skipped = $false; Begin-Install } })
$uiSkipKeysBtn.Add_Click({
    Guarded {
        # Keys typed but not passed are not sent: only the PIN and the details go on, then the install.
        foreach ($r in $script:keyRows) { $r.box.Clear() }
        Say-Msg "Installing without keys. Add them later with Change keys on the dashboard."
        $script:skipped = $true
        Begin-Install
    }
})
$uiBackBtn.Add_Click({
    Guarded {
        if ($script:page -eq "keys" -and $script:keysMode -eq "install") {
            if ($script:choose.Count -eq 0) { Open-Dashboard } else { Show-Page "choose"; Say-Msg "" }
        }
        else { Open-Dashboard }
    }
})
$uiDoneBtn.Add_Click({ Guarded { Leave-Install } })
$uiCopyBtn.Add_Click({ Guarded { Copy-Details } })
$uiLogBtn.Add_Click({ Guarded { Open-Log } })
$uiPinText.Add_TextChanged({ Show-PinLook; Check-Ready })
$uiAddAppsBtn.Add_Click({ Guarded { Open-Choose @() } })
$uiKeysBtn.Add_Click({ Guarded { $script:keysMode = "change"; Open-Keys $script:installed } })
$uiUsageSeeBtn.Add_Click({ Guarded { Start-Call "root" @("usage", "status", "--json") "" $script:onUsage "status" } })
$uiUsageBtn.Add_Click({ Guarded { $way = "on"; if ($script:usageOn) { $way = "off" }; Start-Call "root" @("usage", $way, "--json") "" $script:onUsage $way } })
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
        $script:ticks += 1
        if ($script:ticks -ge 20) {
            $script:ticks = 0
            if ($script:page -eq "dash" -and -not $script:busy) { Refresh-All $true }
            elseif ($script:page -eq "install" -and $script:busy) { Show-Waiting }
        }
    } catch { Window-Fault $_ }
})
$window.Dispatcher.Add_UnhandledException({
    param($src, $e)
    $e.Handled = $true
    Window-Fault $e
})
$window.Add_Closing({
    param($src, $e)
    if ($script:busy -or $script:todoBusy) {
        $ask = "Nova is still getting ready. If you close this window now, the install stops here. To go on later, start the Nova installer again. Close anyway?"
        if ($script:answers.Count -gt 0) { $ask = "Nova is still working. If you close this window now, it goes on in the background. Close anyway?" }
        if (-not $script:busy) { $ask = "A step for Jarvis is still open at the bottom of your screen. If you close this window now, that step goes on. Close anyway?" }
        $q = [System.Windows.MessageBox]::Show($ask, "Nova", "YesNo")
        if ($q -ne "Yes") { $e.Cancel = $true } else { Write-Log "The window was closed while it was working." }
    }
})
$window.Add_ContentRendered({
    if ($Pictures) { return }              # the pages are drawn by picture_pages.ps1: opening the first one here would empty it
    $timer.Start()
    if ($script:packMode) {
        $kept = Waiting-Install                                # an install that stopped: the same apps are ticked again
        $script:optIds = @($kept.options)
        Open-Choose @($kept.parts)
    } else { Open-Dashboard }
    if ($Update) { Run-InConsole "update" }
})
$window.Add_Closed({ $timer.Stop() })
if ($Pictures) { . (Join-Path (Split-Path -Parent $PSScriptRoot) "suite-pack\picture_pages.ps1"); exit 0 }
$window.ShowDialog() | Out-Null
