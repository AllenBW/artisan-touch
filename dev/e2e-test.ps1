<#
.SYNOPSIS
    End-to-end test of the complete capture pipeline against the simulated FZ94 (no roaster needed).

.DESCRIPTION
    1. creates the settings profile Artisan-E2E as a copy of the dev (else the installed) Artisan's settings, with MODBUS pointed
       at the simulator (TCP 127.0.0.1) instead of COM3, sampling every 2 s, and autosave into the test folder;
       aborts if the profile does not point at the simulator
    2. starts the FZ94 simulator (dev/fz94_sim.py)
    3. starts the screen recording
    4. runs Artisan from source, operated by dev/e2e_driver.py through a complete roast
       (interaction log and MODBUS trace enabled)
    5. verifies everything with dev/e2e_verify.py and extracts review frames with dev/session_frames.py

    Results: ~/artisan-sessions/e2e-<timestamp>/ (e2e-report.md, logs, trace, .alog, video, review frames).
    The installed Artisan, its settings and the roast folder are not touched.
#>
param(
    [double]$Speed = 4,
    [int]$Port = 5020,
    [switch]$Maximize,                   # maximize the window, as used at the roaster
    [switch]$Faults,                     # inject faults: BT replies dropped in bursts, the drum 25 command rejected, every 4th fan command unanswered once
    [string]$Venv = (Join-Path $env:LOCALAPPDATA 'artisan-dev\.venv'),
    [string]$SourceProfile = '',         # settings to test with (eg. Artisan-FZ94 from update.ps1); default Artisan-Dev, else Artisan
    [switch]$AllowLocked                 # run on a locked screen: every check but the two video checks still holds (update.ps1 never passes it)
)

$ErrorActionPreference = 'Stop'
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
$repo = Split-Path -Parent $PSScriptRoot
$py = Join-Path $Venv 'Scripts\python.exe'
if (-not (Test-Path $py)) { throw "No virtual environment at $Venv. Run .\dev\setup-dev.ps1 first." }

# the test operates Artisan through Qt events, so it runs on a locked screen too, but the recording then shows only the
# lock screen: refuse to start while Windows reports the session locked. (Neither a running LogonUI process nor the
# input desktop tells: on this PC LogonUI keeps running after unlocking, and the Windows Hello lock screen is shown on
# the "Default" desktop.) If the state can't be read, the test runs: the video check in e2e_verify.py still fails a
# run recorded on a locked screen.
Add-Type -Namespace E2E -Name Session -MemberDefinition @'
[DllImport("wtsapi32.dll", SetLastError = true)] static extern bool WTSQuerySessionInformationW(IntPtr hServer, int sessionId, int wtsInfoClass, out IntPtr ppBuffer, out int pBytesReturned);
[DllImport("wtsapi32.dll")] static extern void WTSFreeMemory(IntPtr pMemory);
// this session's WTSSessionInfoEx (25): WTSINFOEXW { DWORD Level; union, 8-byte aligned { WTSINFOEX_LEVEL1_W {
// ULONG SessionId; WTS_CONNECTSTATE_CLASS SessionState; LONG SessionFlags; ... } } }, so SessionFlags is at offset 16:
// 0 = WTS_SESSIONSTATE_LOCK, 1 = WTS_SESSIONSTATE_UNLOCK; -1 when unknown or the query failed
public static int LockState() {
    IntPtr buffer; int bytes;
    if (!WTSQuerySessionInformationW(IntPtr.Zero, -1, 25, out buffer, out bytes)) return -1;
    try { return Marshal.ReadInt32(buffer) == 1 ? Marshal.ReadInt32(buffer, 16) : -1; } finally { WTSFreeMemory(buffer); }
}
'@
if ([E2E.Session]::LockState() -eq 0) {
    if ($AllowLocked) { Write-Warning 'The screen is locked: the two screen recording content checks will fail; all others hold.' }
    else { throw 'The screen is locked. Unlock it before starting the test: the screen recording is part of the checks.' }
}

$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$run = Join-Path (Join-Path $HOME 'artisan-sessions') "e2e-$stamp"
New-Item -ItemType Directory -Force $run | Out-Null

# 1. isolated settings profile pointing at the simulator
$key = 'HKCU\Software\artisan-scope\Artisan-E2E'
Remove-Item 'HKCU:\Software\artisan-scope\Artisan-E2E' -Recurse -Force -ErrorAction SilentlyContinue
# start from the dev profile (it carries the dev build's settings), else from the installed Artisan's
$source = if ($SourceProfile -and (Test-Path "HKCU:\Software\artisan-scope\$SourceProfile")) { $SourceProfile }
    elseif (Test-Path 'HKCU:\Software\artisan-scope\Artisan-Dev') { 'Artisan-Dev' } else { 'Artisan' }
reg copy "HKCU\Software\artisan-scope\$source" $key /s /f | Out-Null
Remove-Item 'HKCU:\Software\artisan-scope\Artisan-E2E\TouchControls' -Recurse -Force -ErrorAction SilentlyContinue # first start: display preset applied
reg add "$key\Modbus" /v type /t REG_DWORD /d 3 /f | Out-Null
reg add "$key\Modbus" /v host /t REG_SZ /d 127.0.0.1 /f | Out-Null
reg add "$key\Modbus" /v port /t REG_DWORD /d $Port /f | Out-Null
reg add $key /v Delay /t REG_DWORD /d 2000 /f | Out-Null
reg add $key /v autosavepath /t REG_SZ /d $run /f | Out-Null
reg add $key /v profilepath /t REG_SZ /d $run /f | Out-Null
# fresh roast assist state; the roast guide reads (never writes) the real roast history to match backgrounds and targets
Remove-Item 'HKCU:\Software\artisan-scope\Artisan-E2E\RoastAssist' -Recurse -Force -ErrorAction SilentlyContinue
$history = (Get-ItemProperty 'HKCU:\Software\artisan-scope\Artisan' -ErrorAction SilentlyContinue).profilepath
if ($history) { reg add "$key\RoastAssist" /v historyFolder /t REG_SZ /d $history /f | Out-Null }
# tastings go to the test folder, never to the real tasting log next to the roasts
reg add "$key\RoastAssist" /v tastingLog /t REG_SZ /d (Join-Path $run 'tasting-log.jsonl') /f | Out-Null
# roast plans of the test run, never the real plans next to the roasts: one for a bean with no roast yet (the roast
# setup's checks) and one for the bean the test roasts, with an action for the guide to prompt that is never due (BT
# 300) and two drum changes early in the roast for AUTO: one it makes, one that is stopped while announced
$plans = Join-Path $run 'bean-plans.json'
Set-Content $plans -Encoding ascii -Value '{"plans": [{"bean": "E2E Plan Bean", "about": "A bean of the test run: a plan and no roast yet.", "weight_g": 1200, "charge_et": 185, "dry_time": "5:45", "fcs_time": "8:45", "fcs_bt": 188, "dev_time": "2:15", "level": "City", "cues": {"drying": "Keep all three elements on.", "development": "Drop as City shows."}, "lessons": [{"date": "2026-01-01", "roast": "#6", "text": "An older one."}, {"date": "2026-01-02", "roast": "#7", "text": "It ran fast."}]}, {"bean": "India Natural", "actions": [{"at": "BT 300", "do": "Fan to 60"}, {"at": "0:50", "do": "Drum 40"}, {"at": "1:00", "do": "Drum 45"}]}]}'
reg add "$key\RoastAssist" /v beanPlans /t REG_SZ /d $plans /f | Out-Null
# the roast archive commits to a throwaway repository with a local "remote", never to the real archive
Remove-Item 'HKCU:\Software\artisan-scope\Artisan-E2E\RoastArchive' -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item 'HKCU:\Software\artisan-scope\Artisan-E2E\Assistant' -Recurse -Force -ErrorAction SilentlyContinue
# its own MCP port, so the probe can never reach a dev or roaster build that is open at the same time
$mcpPort = $Port + 3746 # 8766 by default (the dev and roaster builds use 8765)
reg add "$key\Assistant" /v mcpPort /t REG_DWORD /d $mcpPort /f | Out-Null
$archiveRemote = Join-Path $run 'archive-remote.git'
$archive = Join-Path $run 'archive'
git init --quiet --bare $archiveRemote
git init --quiet $archive
git -C $archive remote add origin $archiveRemote
git -C $archive config user.name 'Artisan E2E'
git -C $archive config user.email 'e2e@localhost'
Remove-ItemProperty 'HKCU:\Software\artisan-scope\Artisan-E2E' -Name lastLoadedProfile -ErrorAction SilentlyContinue
$modbus = Get-ItemProperty "HKCU:\Software\artisan-scope\Artisan-E2E\Modbus"
if ($modbus.type -ne 3 -or $modbus.host -ne '127.0.0.1') { throw 'Safety check failed: the E2E profile does not point MODBUS at the simulator. Aborting.' }
Write-Host "Profile Artisan-E2E -> MODBUS TCP 127.0.0.1:$Port (simulator), results in $run" -ForegroundColor Cyan

# 2. simulator, 3. screen recording
$faultSpec = if ($Faults) { 'drop=25:10:3;reject=22:8193:250;dropwrite=23:4' } else { '' }
$simArgs = @((Join-Path $repo 'dev\fz94_sim.py'), '--port', $Port, '--speed', $Speed)
if ($Faults) { $simArgs += @('--drop', '25:10:3', '--reject', '22:8193:250', '--drop-write', '23:4') }
$sim = Start-Process $py -ArgumentList $simArgs -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $run 'simulator.out.log') -RedirectStandardError (Join-Path $run 'simulator.log')
Start-Sleep 2
$seconds = [int](680 / $Speed + 150)
$rec = Start-Process powershell -ArgumentList '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $repo 'dev\record-session.ps1'), '-NoAudio', '-Seconds', $seconds, '-OutDir', $run `
    -PassThru -WindowStyle Hidden
Start-Sleep 2

# 4. the app, operated by the driver
$env:ARTISAN_SETTINGS_PROFILE = 'E2E'
$env:ARTISAN_INTERACTION_LOG = '1'
$env:ARTISAN_MODBUS_TRACE = '1'
$env:ARTISAN_MCP = '1'
$env:ARTISAN_ROAST_ARCHIVE = $archive
# the agent panel's Anthropic connection talks to a stand-in for the Claude API (no key, no cost); it records every request
$claudePort = $Port + 1
$env:ANTHROPIC_BASE_URL = "http://127.0.0.1:$claudePort"
$env:ANTHROPIC_API_KEY = 'e2e-test-key'
$fakeClaude = Start-Process $py -ArgumentList @((Join-Path $repo 'dev\fake_claude_api.py'), '--port', $claudePort, '--log', (Join-Path $run 'claude-requests.jsonl')) `
    -PassThru -WindowStyle Hidden -RedirectStandardError (Join-Path $run 'fake-claude.log')
# an agent's view: connect to the MCP server mid-roast, call the read tools and leave a note in the roast
$probeOut = Join-Path $run 'mcp-probe.json'
$probeCmd = "Start-Sleep 75; & '$py' '$(Join-Path $repo 'dev\mcp_probe.py')' --url 'http://127.0.0.1:$mcpPort/mcp' --note 'probe note from e2e' --tasting 'probe tasting from e2e' --out '$probeOut'"
$probe = Start-Process powershell -ArgumentList '-NoProfile', '-Command', $probeCmd -PassThru -WindowStyle Hidden
$env:ARTISAN_SESSION_DIR = $run
# keep the display on for the run, so Windows doesn't turn it off and lock (the test's taps don't count as input);
# set right before the try, so the finally always resets it. A screen saver set to lock still can: the video check
# catches that.
Add-Type -Namespace E2E -Name Power -MemberDefinition '[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint esFlags);'
$ES_CONTINUOUS, $ES_SYSTEM_REQUIRED, $ES_DISPLAY_REQUIRED = [uint32]'0x80000000', [uint32]1, [uint32]2
[void][E2E.Power]::SetThreadExecutionState($ES_CONTINUOUS -bor $ES_SYSTEM_REQUIRED -bor $ES_DISPLAY_REQUIRED)
try {
    $driverArgs = @((Join-Path $repo 'dev\e2e_driver.py'), '--speed', $Speed, '--port', $Port)
    if ($Maximize) { $driverArgs += '--maximize' }
    if ($faultSpec) { $driverArgs += @('--faults', $faultSpec) }
    & $py @driverArgs
    Write-Host "Artisan exited with code $LASTEXITCODE"
} finally {
    Write-Host 'Waiting for the screen recording to finish ...'
    Wait-Process -Id $rec.Id -Timeout ($seconds + 30) -ErrorAction SilentlyContinue
    Stop-Process -Id $sim.Id -Force -ErrorAction SilentlyContinue
    Remove-Item Env:ARTISAN_SETTINGS_PROFILE, Env:ARTISAN_INTERACTION_LOG, Env:ARTISAN_MODBUS_TRACE, Env:ARTISAN_SESSION_DIR, Env:ARTISAN_MCP, `
        Env:ARTISAN_ROAST_ARCHIVE, Env:ANTHROPIC_BASE_URL, Env:ANTHROPIC_API_KEY -ErrorAction SilentlyContinue
    Stop-Process -Id $probe.Id -Force -ErrorAction SilentlyContinue
    Stop-Process -Id $fakeClaude.Id -Force -ErrorAction SilentlyContinue
    [void][E2E.Power]::SetThreadExecutionState($ES_CONTINUOUS) # the display may turn off again
}

# 5. verification and review frames
& $py (Join-Path $repo 'dev\e2e_verify.py') $run
$verified = $LASTEXITCODE
$session = Get-ChildItem $run -Filter 'session-*.json' | Select-Object -First 1
$alog = Get-ChildItem $run -Filter '*.alog' | Select-Object -First 1
$inter = Get-ChildItem $run -Filter 'interactions-*.jsonl' | Select-Object -First 1
if ($session) {
    $frameArgs = @((Join-Path $repo 'dev\session_frames.py'), $session.FullName, '--every', '10')
    if ($inter) { $frameArgs += @('--interactions', $inter.FullName) }
    if ($alog) { $frameArgs += @('--alog', $alog.FullName) }
    & $py @frameArgs
}
Write-Host "Report: $(Join-Path $run 'e2e-report.md')" -ForegroundColor $(if ($verified -eq 0) { 'Green' } else { 'Red' })
exit $verified
