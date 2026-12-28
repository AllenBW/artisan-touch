<#
.SYNOPSIS
    What the "Artisan FZ94" shortcuts start: says when a newer build has been pushed, offers to install it, and then
    runs the roaster build (run-dev.ps1 with the roaster's settings profile and the screen recording).

.DESCRIPTION
    The shortcuts always start the last release that passed the tests (%LOCALAPPDATA%\artisan-fork\current.txt), so an
    update that was installed is what they start from then on. This script closes the other gap: it looks whether
    origin/<branch> has commits the release doesn't, and asks.

        Yes                  dev\update.ps1 -Pull -Yes of the checkout: built, tested (about 10 minutes, the tests take
                             over the screen), switched to only if every check passed; then Artisan starts
        No, or no answer     the release you have starts; Artisan's message line says a newer build is waiting
                             (the question goes away by itself after 30 s: a roast never waits on it)

    Looking never keeps Artisan from starting: offline, a slow network (the fetch is given 10 s) or no git only mean
    that nothing is asked.

.EXAMPLE
    .\dev\launch.ps1                # what the shortcut does
    .\dev\launch.ps1 -CheckOnly     # only say whether a newer build has been pushed
    .\dev\launch.ps1 -NoUpdateCheck # start without looking
#>
param(
    [string]$SettingsProfile = 'FZ94',
    [string]$Branch = 'main',                               # the pushed branch releases come from
    [string]$Release = (Split-Path -Parent $PSScriptRoot),  # the release to start (and to compare with what is pushed)
    [string]$Checkout = '',                                 # the checkout whose update.ps1 installs; default: the release's main worktree
    [switch]$CheckOnly,
    [switch]$NoUpdateCheck
)

$ErrorActionPreference = 'Stop'
$env:GIT_ASK_YESNO = 'false'
$root = Join-Path $env:LOCALAPPDATA 'artisan-fork'

# the subjects of the commits pushed to origin/<branch> that the release does not have (newest first)
function Get-NewerBuilds {
    $ErrorActionPreference = 'Continue' # git reports on stderr
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) { return @() }
    $fetch = Start-Process git -ArgumentList '-C', "`"$Release`"", 'fetch', '--quiet', 'origin' -WindowStyle Hidden -PassThru
    if (-not $fetch.WaitForExit(10000)) { try { $fetch.Kill() } catch { } } # what was fetched earlier still counts
    $subjects = @(git -C $Release log --format=%s "HEAD..origin/$Branch" 2>$null)
    if ($LASTEXITCODE -ne 0) { return @() }
    return $subjects
}

$newer = @()
if (-not $NoUpdateCheck) { try { $newer = @(Get-NewerBuilds) } catch { $newer = @() } }
$changes = if ($newer.Count -eq 1) { '1 change' } else { "$($newer.Count) changes" }

if ($CheckOnly) {
    $have = git -C $Release log -1 --format='%h of %cd' --date=format:'%Y-%m-%d %H:%M'
    if ($newer.Count) {
        Write-Host "A newer build has been pushed ($changes after $have):" -ForegroundColor Yellow
        $newer | ForEach-Object { Write-Host "  - $_" }
    } else { Write-Host "Up to date: build $have is the newest pushed to origin/$Branch." -ForegroundColor Green }
    exit 0
}

if ($newer.Count) {
    $shown = @($newer | Select-Object -First 5 | ForEach-Object { "- $_" })
    if ($newer.Count -gt 5) { $shown += "- and $($newer.Count - 5) more" }
    $text = "A newer Artisan $SettingsProfile build has been pushed ($changes):`n`n" + ($shown -join "`n") +
        "`n`nUpdate now? It is built and tested first: about 10 minutes, and the tests take over the screen." +
        "`n`nNo (or no answer for 30 seconds) starts the build you have."
    $shell = New-Object -ComObject WScript.Shell
    # Yes/No, question mark, No is the default, on top of everything
    $answer = $shell.Popup($text, 30, "Artisan $SettingsProfile", 4 + 32 + 256 + 4096)
    if ($answer -eq 6) {
        if (-not $Checkout) {
            $Checkout = Split-Path -Parent (git -C $Release rev-parse --path-format=absolute --git-common-dir)
        }
        & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Checkout 'dev\update.ps1') -Pull -Yes
        if ($LASTEXITCODE -eq 0) {
            $Release = (Get-Content (Join-Path $root 'current.txt') -Raw).Trim() # the release just installed
        } else {
            $env:ARTISAN_UPDATE_NOTE = 'the update did NOT install (see its e2e-report.md)'
            $shell.Popup("The update was not installed: a check failed, so the build you had starts.`n`nThe ""Update Artisan $SettingsProfile"" shortcut on the desktop shows why.", 30, "Artisan $SettingsProfile", 48 + 4096) | Out-Null
        }
    } else {
        $env:ARTISAN_UPDATE_NOTE = "a newer build is waiting ($changes): start Artisan again and answer Yes"
    }
}

& (Join-Path $Release 'dev\run-dev.ps1') -SettingsProfile $SettingsProfile -Venv (Join-Path $Release '.venv') -Record
