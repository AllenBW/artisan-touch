<#
.SYNOPSIS
    Makes the roaster build the Artisan you start: writes its launcher and the "Artisan FZ94" shortcuts (desktop,
    Start Menu, taskbar pin), and with -HideStock moves the installed Artisan's shortcuts out of the way.

.DESCRIPTION
    Run by update.ps1 after every update (from the release just installed, so the shortcuts are always the newest
    ones), and by hand for -HideStock. Safe to re-run.

        %LOCALAPPDATA%\artisan-fork\Artisan-FZ94.cmd   the launcher: starts dev\launch.ps1 of the current release
                                                       (which says when a newer build has been pushed)
        %LOCALAPPDATA%\artisan-fork\artisan.ico        the shortcuts' icon (releases come and go, this stays)
        Desktop, Start Menu: "Artisan FZ94"            start the launcher
        Desktop: "Update Artisan FZ94"                 update.ps1 -Pull of the checkout
        Taskbar pin                                    a pin that starts the launcher is kept right and named
                                                       "Artisan FZ94"

    Windows lets no program pin to the taskbar, so the first pin is made by hand, once: Start, type "Artisan",
    right-click "Artisan FZ94", Pin to taskbar. With -HideStock a pin of the installed Artisan is turned into the
    roaster build's instead (same place on the taskbar).

    -HideStock is for the PC where starting the installed Artisan by mistake is the risk: its desktop shortcut and
    Start Menu folder are moved to ~\artisan-backups\stock-shortcuts (asks for administrator rights if it needs them)
    and its taskbar pin becomes "Artisan FZ94". The installed Artisan itself is not touched: it is still
    C:\Program Files\Artisan\artisan.exe, and moving the shortcuts back undoes this.

.EXAMPLE
    .\dev\install-shortcuts.ps1              # launcher and shortcuts for the current release
    .\dev\install-shortcuts.ps1 -HideStock   # and the installed Artisan's shortcuts out of the way
#>
param(
    [string]$SettingsProfile = 'FZ94',
    [string]$Checkout = (Split-Path -Parent $PSScriptRoot),  # the checkout whose update.ps1 the Update shortcut runs
    [string]$Branch = 'main',                                # the pushed branch the launcher compares the release with
    [switch]$HideStock,
    [switch]$Elevated                                        # internal: the administrator part of -HideStock
)

$ErrorActionPreference = 'Stop'
$name     = "Artisan $SettingsProfile"
$root     = Join-Path $env:LOCALAPPDATA 'artisan-fork'
$launcher = Join-Path $root "Artisan-$SettingsProfile.cmd"
$icon     = Join-Path $root 'artisan.ico'
$backup   = Join-Path $HOME 'artisan-backups\stock-shortcuts'
$stock    = @(
    (Join-Path $env:PUBLIC 'Desktop\Artisan.lnk'),
    (Join-Path $env:ProgramData 'Microsoft\Windows\Start Menu\Programs\Artisan')
)

function Move-Stock {
    New-Item -ItemType Directory -Force $backup | Out-Null
    foreach ($p in $stock) {
        if (Test-Path $p) {
            Move-Item $p (Join-Path $backup (($p -replace '^[A-Za-z]:\\', '') -replace '[\\ ]', '_')) -Force
            Write-Host "Moved to $backup : $p"
        }
    }
}
if ($Elevated) { Move-Stock; exit 0 }

$currentFile = Join-Path $root 'current.txt'
if (-not (Test-Path $currentFile)) { throw 'No release installed yet: run .\dev\update.ps1 first.' }
$release = (Get-Content $currentFile -Raw).Trim()

# 1. the launcher. A release from before launch.ps1 (a rollback target) is started the way it was then
@"
@echo off
rem Starts the current release of the roaster build (written by dev\install-shortcuts.ps1 in the repository).
set /p REL=<"%LOCALAPPDATA%\artisan-fork\current.txt"
if exist "%REL%\dev\launch.ps1" goto launch
start "$name" /min powershell -NoProfile -ExecutionPolicy Bypass -File "%REL%\dev\run-dev.ps1" -SettingsProfile $SettingsProfile -Venv "%REL%\.venv" -Record
goto :eof
:launch
start "$name" /min powershell -NoProfile -ExecutionPolicy Bypass -File "%REL%\dev\launch.ps1" -SettingsProfile $SettingsProfile -Branch $Branch
"@ | Set-Content $launcher -Encoding ascii
$releaseIcon = Join-Path $release 'src\artisan.ico'
if (Test-Path $releaseIcon) { Copy-Item $releaseIcon $icon -Force }

# 2. the shortcuts. They start cmd.exe with the launcher: Windows offers "Pin to taskbar" for a shortcut to a
#    program, not for one to a .cmd file
$shell = New-Object -ComObject WScript.Shell
function Test-Ours($link) { "$($link.TargetPath) $($link.Arguments)" -like "*$launcher*" }
function Set-Link([string]$path) {
    $s = $shell.CreateShortcut($path)
    $s.TargetPath = Join-Path $env:SystemRoot 'System32\cmd.exe'
    $s.Arguments = "/c `"$launcher`""
    $s.WorkingDirectory = $root
    if (Test-Path $icon) { $s.IconLocation = "$icon,0" }
    $s.WindowStyle = 7 # the console window that starts the launcher stays minimized
    $s.Description = 'Artisan, roaster build (current tested release)'
    $s.Save()
    Write-Host "Shortcut: $path"
}
$desktop = [Environment]::GetFolderPath('Desktop')
Set-Link (Join-Path $desktop "$name.lnk")
Set-Link (Join-Path ([Environment]::GetFolderPath('Programs')) "$name.lnk")

# one tap to get the newest pushed work onto the roaster: the window stays open to show how it went
$updateLnk = Join-Path $desktop "Update $name.lnk"
$s = $shell.CreateShortcut($updateLnk)
$s.TargetPath = (Get-Command powershell).Source
$s.Arguments = "-NoExit -NoProfile -ExecutionPolicy Bypass -File `"$(Join-Path $Checkout 'dev\update.ps1')`" -Pull"
$s.WorkingDirectory = $Checkout
$s.Description = 'Builds, tests and installs the newest pushed roaster build (about 10 minutes)'
$s.Save()

# 3. the taskbar pin
$pinDir = Join-Path $env:APPDATA 'Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar'
$pins = @(Get-ChildItem $pinDir -Filter *.lnk -ErrorAction SilentlyContinue)
$pin = $pins | Where-Object { Test-Ours ($shell.CreateShortcut($_.FullName)) } | Select-Object -First 1
if (-not $pin -and $HideStock) {
    $pin = $pins | Where-Object { $shell.CreateShortcut($_.FullName).TargetPath -like '*\Artisan\artisan.exe' } | Select-Object -First 1
    if ($pin) {
        New-Item -ItemType Directory -Force $backup | Out-Null
        Copy-Item $pin.FullName (Join-Path $backup "taskbar-$($pin.Name)") -Force
    }
}
if ($pin) {
    Set-Link $pin.FullName
    if ($pin.BaseName -ne $name) {
        # renamed through the shell, as Properties > General does, so that the taskbar follows; its list of pins is
        # saved first (reg import, then sign out and in, brings it back)
        New-Item -ItemType Directory -Force $backup | Out-Null
        reg export 'HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\Taskband' (Join-Path $backup "taskband-$(Get-Date -Format 'yyyyMMdd-HHmmss').reg") /y | Out-Null
        (New-Object -ComObject Shell.Application).Namespace($pinDir).ParseName($pin.Name).Name = $name
        if (Test-Path (Join-Path $pinDir "$name.lnk")) { Write-Host "Taskbar pin renamed: $($pin.BaseName) -> $name" }
        else { Write-Warning "The taskbar pin could not be renamed: it is still called $($pin.BaseName)" }
    }
} else {
    Write-Host "No taskbar pin yet. Once, by hand: Start, type ""Artisan"", right-click ""$name"", Pin to taskbar." -ForegroundColor Yellow
}

# 4. the installed Artisan's shortcuts out of the way
if ($HideStock) {
    try { Move-Stock } catch {
        Write-Host 'Administrator rights are needed to move the installed Artisan''s shortcuts: answer the prompt.' -ForegroundColor Yellow
        Start-Process powershell -Verb RunAs -Wait -ArgumentList '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`"", '-Elevated'
    }
    foreach ($p in $stock) { if (Test-Path $p) { Write-Warning "Still there: $p" } }
}

# 5. the taskbar, Start and the desktop show the shortcuts' new icons without signing out
try {
    Add-Type -Namespace ArtisanFork -Name Shell -MemberDefinition '[DllImport("shell32.dll")] public static extern void SHChangeNotify(int wEventId, uint uFlags, IntPtr dwItem1, IntPtr dwItem2);'
    [ArtisanFork.Shell]::SHChangeNotify(0x08000000, 0x1000, [IntPtr]::Zero, [IntPtr]::Zero) # SHCNE_ASSOCCHANGED, SHCNF_FLUSH
} catch { Write-Warning "Icons not refreshed (they are after signing out and in): $_" }
