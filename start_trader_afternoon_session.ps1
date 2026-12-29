# Afternoon paper session (owner's decision 2026-10-13), started by the scheduled task "Ecosystem Preopen Check"
# Mon-Fri at 15:00 Athens and waits for 09:00 New York (owner 2026-10-26: one start time for every week of the year,
# whatever the two clock changes). The nightly research run stays research-only; this is the separate paper workflow.
# 1. Pre-open check (09:00 New York): pre-market gap and new 8-Ks, candidate -> watch only (preopen_check.py).
# 0b. When today's nightly run did not complete, the fallback research run on the shortlist and the held positions
#    (fallback_research.py, owner 2026-10-30) is waited for and stands in for it.
# 2. Paper orders only if today's nightly run completed, the traders' files come from it and no session started
#    today: at 09:35 New York, start_trader_paper_trading_today.ps1 on the checked files (preflight, Koulis,
#    Thymios, Alpaca market clock, traders, Miltos 15Min confirmation, position monitors, same-day flat; leftovers
#    closed (sent at 09:00, filled at the open), positions held on their agent's horizon watched by
#    alpaca_multi_day_monitor.py, also on days without orders).
#    Limits are the launcher's defaults; paper account only.
# 0a. Exchange holiday: nothing runs (market_day.py, owner 2026-12-16). Early close: the report comes 10 minutes after it.
# 0c. Started again the same day: monitors back, no new orders, then the report (owner 2026-12-16).
# 3. After the close (16:10 New York): paper_session_report.py and a notification with the day's result.
# 4. Rest (owner's decision 2026-10-14): the computer is kept awake only while there is work. With nothing to
#    trade, after the day's report, or after an error (always with a notification), hibernate_if_idle.ps1
#    hibernates it if nobody is using it (switch power.hibernate_after_afternoon); the 01:30 nightly wakes it.
param(
    [switch]$DryRun  # testing: the rest step decides and logs but does not hibernate
)
$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $projectRoot
$logDir = Join-Path $projectRoot "logs"
New-Item -ItemType Directory -Path $logDir -Force | Out-Null
$log = Join-Path $logDir ("afternoon_session_" + (Get-Date -Format "yyyyMMdd_HHmmss") + ".log")
$python = Join-Path $projectRoot ".venv-next\Scripts\python.exe"
. (Join-Path $projectRoot "run_pointer.ps1")  # Test-RunProcessAlive
# processes that must finish before the computer may rest (entry stalker, position monitors, exit manager)
$sessionWorkers = "miltos_entry_stalker|alpaca_paper_position_monitor|alpaca_paper_exit_manager|alpaca_multi_day_monitor"

function Write-Log([string]$Text) {
    "$((Get-Date).ToString('s')) $Text" | Add-Content -LiteralPath $log -Encoding UTF8
}

# Held open from here to the script's end (owner 2026-12-16): an install that cannot open this file for writing knows
# that the session runs, also when it was started by hand. Windows releases it when the script ends or crashes; the
# workers do not inherit it. It is only a sign for others: without it, or with a second copy running, the session goes on.
$lockBusy = $false  # true when another program holds the lock: a second copy of this session
function Test-LockHolder {
    try {
        $reader = [System.IO.File]::Open((Join-Path $logDir "afternoon_session.lock"), [System.IO.FileMode]::Open,
            [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
        try { $text = (New-Object System.IO.StreamReader($reader)).ReadToEnd() } finally { $reader.Dispose() }
    } catch { return $true }  # cannot be read: keep to the safe side
    if ($text -notmatch "pid=(\d+) started=(\S+)") { return $true }  # maybe between emptying the file and writing it
    $holderPid, $since = [int]$Matches[1], $Matches[2]
    $holder = Get-Process -Id $holderPid -ErrorAction SilentlyContinue
    if ($null -ne $holder -and $holder.ProcessName -like "powershell*") {
        # the pid of a session that ended may since belong to another PowerShell: that one started after the mark
        try { if ($holder.StartTime -le ([datetime]::Parse($since)).AddSeconds(2)) { return $true } } catch { return $true }
    }
    Write-Log "The lock's holder (pid $holderPid) is not a session; going on."
    return $false
}
function Get-SessionLock {
    $script:lockBusy = $false
    for ($attempt = 1; $attempt -le 3; $attempt++) {  # an install may look at it just now
        try {
            $lock = [System.IO.File]::Open((Join-Path $logDir "afternoon_session.lock"),
                [System.IO.FileMode]::OpenOrCreate, [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::Read)
            $lock.SetLength(0)
            $mark = [System.Text.Encoding]::ASCII.GetBytes("pid=$PID started=$((Get-Date).ToString('s'))")
            $lock.Write($mark, 0, $mark.Length)
            $lock.Flush()
            return $lock
        } catch {
            $failure = $_.Exception
            if ($failure.InnerException) { $failure = $failure.InnerException }
            # 0x80070020: in use by another process. It counts as a second session only when the pid written in the
            # file is a live PowerShell; any other holder (a sync or backup tool) stops nothing (code review 2026-12-21)
            $script:lockBusy = $failure.HResult -eq -2147024864 -and (Test-LockHolder)
            if ($attempt -lt 3) { Start-Sleep -Seconds 1 } else { Write-Log "Session lock not taken: $($_.Exception.Message)" }
        }
    }
    return $null
}
$sessionLock = Get-SessionLock

# Windows PowerShell 5.1 turns every line a native program writes to stderr into an error record, and with
# $ErrorActionPreference = "Stop" the first one (a yfinance warning, say) ends this whole script (it did on
# 2026-10-13). Native calls therefore run with "Continue" here; their exit code decides, and their stderr goes
# to the log as text. tests/test_powershell_native_calls.py keeps every redirected call inside this function.
function Invoke-Logged([scriptblock]$Block) {
    $ErrorActionPreference = "Continue"
    & $Block *>&1 | ForEach-Object { "$_" } | Add-Content -LiteralPath $log -Encoding UTF8
    return $LASTEXITCODE
}

# On 2026-10-19 every program started after the close failed with 0xC0000142 (STATUS_DLL_INIT_FAILED: Windows
# could not start it from this hidden console) and ran fine when started again later. The after-close steps are
# therefore retried on that code only: up to 3 attempts, 60 seconds apart. Any other exit code is final.
$startFailure = -1073741502
function Invoke-Retried([string]$Name, [scriptblock]$Block) {
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        $code = Invoke-Logged $Block
        if ($code -ne $startFailure) { return $code }
        Write-Log "$Name could not start (0xC0000142), attempt $attempt of 3."
        if ($attempt -lt 3) { Start-Sleep -Seconds 60 }
    }
    return $code
}

function Show-Notice([string]$Title, [string]$Text) {
    try {
        Add-Type -AssemblyName System.Windows.Forms
        Add-Type -AssemblyName System.Drawing
        $n = New-Object System.Windows.Forms.NotifyIcon
        $n.Icon = [System.Drawing.SystemIcons]::Information
        $n.Visible = $true
        $n.BalloonTipTitle = $Title
        $n.BalloonTipText = $Text
        $n.ShowBalloonTip(30000)
        Start-Sleep -Seconds 31
        $n.Dispose()
    } catch { }
}

Add-Type -Namespace Ecosystem -Name Awake -MemberDefinition @"
[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint esFlags);
"@

function Invoke-Rest([string]$Reason, [string]$WaitFor = "") {
    [void][Ecosystem.Awake]::SetThreadExecutionState([uint32]2147483648)  # ES_CONTINUOUS: release the awake hold
    for ($attempt = 1; $attempt -le 2; $attempt++) {
        try {
            & (Join-Path $projectRoot "hibernate_if_idle.ps1") -LogPath $log -Switch "hibernate_after_afternoon" `
                -Reason $Reason -WaitForPattern $WaitFor -DryRun:$DryRun
            return
        } catch {
            Write-Log "Rest step failed (attempt $attempt of 2): $($_.Exception.Message)"
            if ($attempt -lt 2) { Start-Sleep -Seconds 60 }
        }
    }
    Write-Log "Rest step gave up; the computer stays on."
}

$eastern = [System.TimeZoneInfo]::FindSystemTimeZoneById("Eastern Standard Time")
function Get-Eastern { [System.TimeZoneInfo]::ConvertTime((Get-Date), $eastern) }
function Wait-Eastern([int]$Hour, [int]$Minute) {
    $now = Get-Eastern
    $target = $now.Date.AddHours($Hour).AddMinutes($Minute)
    if ($now -lt $target) { Start-Sleep -Seconds ([int][Math]::Ceiling(($target - $now).TotalSeconds)) }
}

# The exchange calendar (market_day.py): "open", "closed" or "unknown". An unknown day runs as before: a real session is
# never skipped, or held up, because the calendar could not be read. "closed" is the one answer that skips a session, so
# an answer counts only with exit code 0 and today's New York date, and a read that hangs is stopped (debug 2026-12-16).
function Get-MarketDay([int]$Seconds = 60) {
    $ErrorActionPreference = "Continue"
    $why = "could not start"
    $files = @()
    try {
        $files = @([System.IO.Path]::GetTempFileName(), [System.IO.Path]::GetTempFileName())
        $process = Start-Process -FilePath $python -ArgumentList "-W", "ignore", "market_day.py" `
            -WorkingDirectory (Get-Location).Path -WindowStyle Hidden -PassThru -ErrorAction Stop `
            -RedirectStandardOutput $files[0] -RedirectStandardError $files[1]
        $null = $process.Handle  # without it ExitCode stays empty in Windows PowerShell 5.1
        if (-not $process.WaitForExit($Seconds * 1000)) {
            $why = "no answer in $Seconds seconds"
            $process.Kill()
            $null = $process.WaitForExit(5000)
        } elseif ($process.ExitCode -ne 0) {
            $why = "exit code $($process.ExitCode): $(Get-Content -LiteralPath $files[1] -ErrorAction SilentlyContinue | Select-Object -Last 1)"
        } else {
            $why = "unreadable answer"
            $answer = Get-Content -LiteralPath $files[0] | Select-Object -Last 1 | ConvertFrom-Json -ErrorAction Stop
            if ($answer.session -in @("open", "closed")) {
                if ([string]$answer.date -eq (Get-Eastern).ToString("yyyy-MM-dd")) { return $answer }
                $why = "answer for $($answer.date)"
            } elseif ($answer.session -eq "unknown") { $why = "the exchange calendar does not cover this day" }
        }
    } catch { $why = "${why}: $($_.Exception.Message)" }
    finally { $files | ForEach-Object { Remove-Item -LiteralPath $_ -Force -ErrorAction SilentlyContinue } }
    return [pscustomobject]@{ session = "unknown"; close = $null; report_at = $null; why = $why }
}

# The registry of held positions (positions_registry.py check). While it cannot be read no monitor acts on the held
# positions and nothing closes them, so the owner is told (owner 2026-12-21).
function Test-Registry([string]$When) {
    $code = Invoke-Retried "Registry check" { & $python -W ignore "positions_registry.py" "check" }
    if ($code -ne 0 -and $code -ne 3) { Write-Log "Registry check did not run ($When, exit $code); nothing is known about it." }
    if ($code -eq 3) {
        Write-Log "REGISTRY OF HELD POSITIONS UNREADABLE ($When, exit $code): data\paper_positions.json must be repaired."
        Show-Notice "Paper trading: PROSOCHI" "To mitroo ton theseon (data\paper_positions.json) den diavazetai ($When). Oi palies theseis den parakolouthountai."
    }
}

# The report, the ledger, the learning and Jarvis, in this order; each one reads the files of the one before.
function Invoke-AfterClose([bool]$Wait) {
    if ($Wait) { Wait-Eastern $reportAt[0] $reportAt[1] }
    Test-Registry "after the close"
    Write-Log "Session report..."
    $reportExit = Invoke-Retried "Session report" { & $python -W ignore "paper_session_report.py" }
    $day = $null
    try { $day = Get-Content -LiteralPath (Join-Path $projectRoot "output\paper_session\session_report_latest.json") -Raw | ConvertFrom-Json } catch { }
    if ($null -ne $day -and [string]$day.session_date -ne (Get-Eastern).ToString("yyyy-MM-dd")) { $day = $null }
    if ($null -eq $day) {
        Write-Log "Session report for today is missing (exit $reportExit); it can be written later with paper_session_report.py."
        Show-Notice "Paper trading - anafora" "I anafora tis imeras den grafitike (exit $reportExit). Log: $log"
    }
    if ($null -ne $day) {
        $average = if ($null -eq $day.day_result.average_result_pct) { "agnosto" } else { "$($day.day_result.average_result_pct)%" }
        Show-Notice "Paper trading - telos imeras" "Theseis: $($day.day_result.positions), meso apotelesma: $average. Anafora: output\paper_session\session_report_latest.md"
    }

    # Learning from the session (owner 2026-10-15): the ledger, then the evaluation of all sessions so far.
    Write-Log "Paper trade ledger and learning evaluation..."
    $ledgerExit = Invoke-Retried "Ledger" { & $python -W ignore "paper_trade_ledger.py" }
    $learnExit = Invoke-Retried "Learning evaluation" { & $python -W ignore "paper_learning.py" "evaluate" }
    Write-Log "Ledger exit $ledgerExit, evaluation exit $learnExit."
    $jarvisExit = Invoke-Retried "Jarvis" { & $python -W ignore "jarvis.py" "after-session" }; Write-Log "Jarvis ended with exit code $jarvisExit."  # Jarvis: daily report (owner 2026-11-15)
    if ($jarvisExit -eq 0) { Show-Notice "Jarvis" "I anafora tis imeras einai etoimi: Kentro Elegxou -> Jarvis" }  # Jarvis notice
    # The day is done only when every step ran: a second start the same day has nothing left to resume. On 2026-12-28 no
    # step could start and the day was marked all the same.
    $missed = @()
    if ($reportExit -ne 0 -or $null -eq $day) { $missed += "Session report" }
    if ($ledgerExit -ne 0) { $missed += "Ledger" }
    if ($learnExit -ne 0) { $missed += "Learning evaluation" }
    if ($jarvisExit -ne 0) { $missed += "Jarvis" }
    if ($missed.Count -gt 0) {
        Write-Log "The day is not done, these steps did not finish: $($missed -join ', '). Started again today, this script repeats them."
        Show-Notice "Paper trading: PROSOCHI" "Den oloklirothikan meta to kleisimo: $($missed -join ', '). Na ginoun prin to nychterino. Log: $log"
        return
    }
    try { Set-Content -LiteralPath (Join-Path $projectRoot ("output\paper_session\after_close_done_{0}.txt" -f (Get-Eastern).ToString("yyyyMMdd"))) -Value (Get-Date).ToString("s") } catch { }
}

# Held positions are watched whatever happens to the new orders (owner 2026-12-16): the multi-day monitor always, the day
# monitors for the traders that opened something today. No entry is sent here: Miltos is not started.
function Start-Watch([string]$Why) {
    if ((Get-Eastern) -ge (Get-Eastern).Date.AddHours($marketClose)) { return }
    Test-Registry $Why
    $agents = @()
    foreach ($agent in @("yankos", "periklis")) {
        try {
            $report = Get-Content -LiteralPath (Join-Path $projectRoot "output\${agent}_paper_trades_latest.json") -Raw | ConvertFrom-Json
            if ([datetime]::Parse([string]$report.run_timestamp).Date -eq (Get-Date).Date -and @($report.openings).Count -gt 0) { $agents += $agent }
        } catch { }
    }
    # a trader whose day monitor still runs keeps it; only the missing ones start (code review 2026-12-16)
    $running = @(Get-CimInstance Win32_Process -Filter "Name like 'python%'" -ErrorAction SilentlyContinue |
        Where-Object { "$($_.CommandLine)" -match "alpaca_paper_position_monitor" } | ForEach-Object { "$($_.CommandLine)" })
    $agents = @($agents | Where-Object { $agent = $_; -not ($running | Where-Object { $_ -match "${agent}_paper_trades_latest" }) })
    Write-Log "Watching the positions already open ($Why); traders whose day monitor starts: $(if ($agents) { $agents -join ', ' } else { 'none' })."
    if ($agents.Count -gt 0) {
        $null = Invoke-Logged { & (Join-Path $projectRoot "start_trader_position_monitors_today.ps1") -PythonExe $python -Agents $agents }
    }
    $null = Invoke-Logged { & (Join-Path $projectRoot "start_multi_day_monitor_today.ps1") -PythonExe $python -UntilClose }
}

# A second copy stands aside (owner 2026-12-21): while another copy of this session holds the lock, this one does
# nothing at all - no check, no order, no monitor. A lock that fails for another reason stops nothing.
if ($null -eq $sessionLock -and $lockBusy) {
    Write-Log "Another copy of the afternoon session holds the lock; this one ends without doing anything."
    Show-Notice "Paper trading" "Trechei idi i apogevmatini synedria; to deytero antigrafo stamatise."
    exit 0
}

# Held positions are watched from 09:35 New York also while a research run is waited for (owner 2026-12-22: on
# 2026-12-21 the wait left 146 positions without a monitor until 14:00). Until the close, so positions handed over
# later in the day are covered; the later steps find it running and start no second one. Never stops the session.
$script:heldWatchStarted = $false
function Start-HeldWatch {
    if ($script:heldWatchStarted -or (Get-Eastern) -lt (Get-Eastern).Date.AddHours(9).AddMinutes(35)) { return }
    $script:heldWatchStarted = $true
    try {
        $null = Invoke-Logged { & (Join-Path $projectRoot "start_multi_day_monitor_today.ps1") -PythonExe $python -UntilClose }
        Write-Log "Held positions are watched while the research run is waited for."
        # An unreadable registry leaves that monitor idle: the owner is told now, not only after the wait (code review
        # 2026-12-22). After the monitor's start, so it never delays it; once, like the monitor.
        Test-Registry "during the research wait"
    } catch { Write-Log "The held positions' monitor or registry check could not start during the wait: $($_.Exception.Message)" }
}

if ((Get-Eastern).DayOfWeek -in @([DayOfWeek]::Saturday, [DayOfWeek]::Sunday)) {
    Write-Log "Weekend in New York; nothing to do."
    exit 0
}
[void][Ecosystem.Awake]::SetThreadExecutionState([uint32]2147483649)  # ES_CONTINUOUS | ES_SYSTEM_REQUIRED

try {
    # 0a. Exchange calendar (owner 2026-12-16): on Thanksgiving 2026-11-26 the whole session ran on a closed market. On
    #     a holiday nothing runs: no check, no broker call, no report, no learning records. On an early close the
    #     report is written 10 minutes after it, not at 16:10, and neither orders nor the waits for a late research
    #     run go past it (code review 2026-12-16).
    $reportAt = @(16, 10)
    $marketClose = 16.0
    $marketDay = Get-MarketDay
    if ($marketDay.session -eq "closed") {
        Write-Log "No paper orders today: the New York exchange is closed (holiday). Nothing runs."
        Show-Notice "Paper trading" "Argia sti Nea Yorki: simera den trexei tipota."
        Invoke-Rest "The New York exchange is closed today" "jarvis\.py"  # the morning pass after a late nightly
        exit 0
    }
    if ($marketDay.session -eq "unknown") { Write-Log "Exchange calendar unknown ($($marketDay.why)); running as on a normal weekday." }
    elseif ([string]$marketDay.report_at -match '^(\d{2}):(\d{2})$') { $reportAt = @([int]$Matches[1], [int]$Matches[2]) }
    if ([string]$marketDay.close -match '^(\d{2}):(\d{2})$') { $marketClose = [int]$Matches[1] + [int]$Matches[2] / 60 }
    $waitUntil = [Math]::Min(14.0, $marketClose)  # the latest New York hour a late research run is waited for
    $waitLabel = [TimeSpan]::FromHours($waitUntil).ToString('hh\:mm')

    # The task starts at 15:00 Athens (owner 2026-10-26): Europe and the US change their clocks on different dates,
    # so for a few weeks a year Athens is 6 hours ahead of New York instead of 7 (on 2026-10-26 the 16:00 start was
    # 10:00 New York and the "pre-open" check ran after the open). Starting at 15:00 and waiting for 09:00 New York
    # keeps the check before the open in every week.
    Wait-Eastern 9 0

    # 0c. Started again on a day whose orders already began (the computer restarted, or a second start by hand; owner
    #     2026-12-16). Nothing of the morning is repeated and no order is sent: the positions already open get their
    #     monitors back and the day's report follows. While another copy still runs, this one leaves it alone.
    $begun = $null
    try {
        $begun = Get-Content -LiteralPath (Join-Path $projectRoot "output\trader_paper_trading_run_latest.json") -Raw | ConvertFrom-Json
        if ([datetime]::Parse([string]$begun.started_at).Date -ne (Get-Date).Date) { $begun = $null }
    } catch { $begun = $null }
    if ($null -ne $begun) {
        if ($null -eq $sessionLock) { $sessionLock = Get-SessionLock }  # three failed tries prove nothing yet
        if ($null -eq $sessionLock -and $lockBusy) {
            Write-Log "Another copy of today's session is running; this one ends."
            exit 0
        }
        if (Test-Path -LiteralPath (Join-Path $projectRoot ("output\paper_session\after_close_done_{0}.txt" -f (Get-Eastern).ToString("yyyyMMdd")))) {
            Write-Log "Today's session is over: report, ledger, learning and Jarvis are done; nothing to resume."
            exit 0
        }
        Write-Log "Today's orders began at $($begun.started_at); resuming without new orders."
        Show-Notice "Paper trading" "I synedria synechizetai choris nees entoles. Oi anoichtes theseis parakolouthountai."
        Start-Watch "resumed after a restart"
        Invoke-AfterClose $true
        Invoke-Rest "Resumed paper session finished" $sessionWorkers
        exit 0
    }

    # 0. One-off, owner's choice (not daily): only on the date in paper_session.wait_for_late_run_date
    #    (scanner_config.json) a research run still active is waited for until 14:00 New York, so its traders'
    #    files are the ones checked and traded. On every other day a run not finished by 16:00 means no orders.
    $pointerPath = Join-Path $projectRoot "output\full_research_control_plane_background_latest.json"
    $terminalStates = @("completed", "completed_review_required", "failed", "stopped_by_owner", "interrupted")
    $waitDate = ""
    try { $waitDate = [string](Get-Content -LiteralPath (Join-Path $projectRoot "scanner_config.json") -Raw | ConvertFrom-Json).paper_session.wait_for_late_run_date } catch { }
    $waited = $false
    while ($waitDate -eq (Get-Date -Format "yyyy-MM-dd")) {
        $active = $null
        try { $active = Get-Content -LiteralPath $pointerPath -Raw | ConvertFrom-Json } catch { }
        $alive = $null -ne $active -and $active.status -notin $terminalStates -and $active.pid -and
            (Get-Process -Id ([int]$active.pid) -ErrorAction SilentlyContinue)
        if (-not $alive) { break }
        if ((Get-Eastern) -ge (Get-Eastern).Date.AddHours($waitUntil)) {
            Write-Log "Research run $($active.run_id) still active at $waitLabel New York; no more waiting."
            break
        }
        if (-not $waited) {
            Write-Log "Research run $($active.run_id) is still active; waiting for it (until $waitLabel New York)."
            Show-Notice "Paper trading" "Perimeno na teleiosei to run $($active.run_id) prin ton elegxo."
            $waited = $true
        }
        Start-HeldWatch
        Start-Sleep -Seconds 60
    }
    if ($waited) { Write-Log "Done waiting for the research run." }

    # 0b. Fallback research (owner's decision 2026-10-30): when today's nightly run did not complete,
    #     fallback_research.py runs a research-only daily_pipeline.py on the last good shortlist and the held
    #     positions - started by the nightly script, or when the computer is opened (maybe by this task's own wake-up,
    #     so its record may appear a few minutes late). Its run is waited for until 14:00 New York; step 2 then applies
    #     the same checks to it, so orders go only to its symbols. Switch: paper_session.fallback_research.
    $fallback = $null
    $fallbackState = $null
    $fallbackOn = $true
    try { $fallbackOn = [string](Get-Content -LiteralPath (Join-Path $projectRoot "scanner_config.json") -Raw | ConvertFrom-Json).paper_session.fallback_research -ne "off" } catch { }
    $nightlyDone = $false
    try {
        $night = Get-Content -LiteralPath $pointerPath -Raw | ConvertFrom-Json
        $nightlyDone = $night.status -in @("completed", "completed_review_required") -and
            [datetime]::Parse([string]$night.finished_at).Date -eq (Get-Date).Date
    } catch { }
    if ($fallbackOn -and -not $nightlyDone) {
        $today = Get-Date -Format "yyyy-MM-dd"
        $recordDeadline = (Get-Date).AddMinutes(10)
        $noticed = $false
        $goneChecks = 0
        while ($true) {
            $fallback = $null
            $fallbackState = $null
            try { $fallback = Get-Content -LiteralPath (Join-Path $projectRoot "output\fallback_research_latest.json") -Raw | ConvertFrom-Json } catch { }
            if ($null -ne $fallback -and [string]$fallback.date -ne $today) { $fallback = $null }
            if ($null -ne $fallback) {
                try { $fallbackState = Get-Content -LiteralPath (Join-Path $projectRoot ("output\pipeline_runs\{0}\pipeline_state.json" -f $fallback.run_id)) -Raw | ConvertFrom-Json } catch { }
                if ($null -ne $fallbackState -and $fallbackState.status -ne "running") { break }
                if ($null -eq $fallbackState -and $fallback.status -notin @("started", "running")) { break }  # ended before its run began
            } elseif ((Get-Date) -gt $recordDeadline) { break }  # no fallback research today
            # A run whose process is gone (or its PID now another program's) never ends: 2026-12-21. Three looks a
            # minute apart, so a run just starting or writing its last state is not taken for a dead one.
            if ($null -ne $fallback) {
                if (Test-RunProcessAlive -Pointer $fallback -ProcessName "python*") { $goneChecks = 0 } else { $goneChecks++ }
                if ($goneChecks -ge 3) {
                    Write-Log "Fallback research $($fallback.run_id) says 'running' but its process is gone; no more waiting."
                    $fallbackState = [pscustomobject]@{ run_id = [string]$fallback.run_id; status = "interrupted"; finished_at = $null }
                    break
                }
            }
            if ((Get-Eastern) -ge (Get-Eastern).Date.AddHours($waitUntil)) {
                Write-Log "Fallback research still not finished at $waitLabel New York; no more waiting."
                break
            }
            if ($null -ne $fallback -and -not $noticed) {
                Write-Log "Fallback research $($fallback.run_id) is running ($($fallback.reason)); waiting for it (until $waitLabel New York)."
                Show-Notice "Paper trading" "Perimeno na teleiosei i efedriki erevna $($fallback.run_id) prin ton elegxo."
                $noticed = $true
            }
            Start-HeldWatch
            Start-Sleep -Seconds 60
        }
        if ($null -eq $fallback) { Write-Log "No fallback research today." }
        else {
            $seen = if ($null -eq $fallbackState) { "no state file" } else { [string]$fallbackState.status }
            Write-Log "Fallback research $($fallback.run_id): $seen."
        }
    }

    # 1. Pre-open check
    Write-Log "Pre-open check..."
    $checkExit = Invoke-Logged { & $python -W ignore "preopen_check.py" }
    Write-Log "Pre-open check finished with exit code $checkExit."

    # 1a. Leftovers closed before the open (owner 2026-10-23, after four positions of 10/22 stayed open overnight):
    #     positions and open orders that are not registered positions held on their agent's horizon
    #     (data\paper_positions.json) get their closing orders now; queued, they fill at the 09:30 open, before any new
    #     position. Skipped when a paper session already started today (its own positions are not leftovers).
    $startedToday = $false
    try {
        $earlier = Get-Content -LiteralPath (Join-Path $projectRoot "output\trader_paper_trading_run_latest.json") -Raw | ConvertFrom-Json
        $startedToday = [datetime]::Parse([string]$earlier.started_at).Date -eq (Get-Date).Date
    } catch { }
    if (-not $startedToday) {
        $leftoverExit = Invoke-Logged { & $python -W ignore "alpaca_account_preflight.py" "--out-prefix" "output\alpaca_preflight_leftovers" `
            "--auto-flatten" "--keep-registered" "data\paper_positions.json" }
        Write-Log "Leftover positions sent to close at the open (exit $leftoverExit): output\alpaca_preflight_leftovers_latest.md"
        if ($leftoverExit -ne 0) { Show-Notice "Paper trading: PROSOCHI" "O proinos elegchos ton theseon apetyche (exit $leftoverExit). Des: output\alpaca_preflight_leftovers_latest.md" }
    }

    # 1b. SHORT gates (owner's choice B, 2026-10-24): shortability and borrow from the broker, short interest and
    #     float from Giannis / the yfinance cache / yfinance for the day's short candidates, read-only. Without them
    #     Koulis keeps the shorts with open gates blocked.
    $shortGatesExit = Invoke-Logged { & $python -W ignore "alpaca_short_gate_data.py" }
    Write-Log "Short gate data finished with exit code ${shortGatesExit}: output\short_gate_data_latest.json"

    # 2. Paper orders, only on today's completed research run
    $reason = $null
    $pointer = $null
    try { $pointer = Get-Content -LiteralPath (Join-Path $projectRoot "output\full_research_control_plane_background_latest.json") -Raw | ConvertFrom-Json } catch { }
    if ($null -ne $fallbackState -and [string]$fallbackState.run_id -eq [string]$fallback.run_id) {
        # step 0b's fallback run stands in for the nightly pointer; "completed_with_warnings" is the runner's word for
        # the nightly "completed_review_required" (warn-only steps); a failed or unfinished run still means no orders
        $status = if ($fallbackState.status -eq "completed_with_warnings") { "completed_review_required" } else { [string]$fallbackState.status }
        $pointer = [pscustomobject]@{ run_id = [string]$fallbackState.run_id; status = $status; finished_at = [string]$fallbackState.finished_at }
        Write-Log "Paper orders judged on the fallback research run $($pointer.run_id) (fallback_research.py)."
    }
    if ($checkExit -ne 0) { $reason = "the pre-open check failed (exit $checkExit)" }
    elseif ($null -eq $pointer) { $reason = "no research run pointer" }
    elseif ($pointer.status -notin @("completed", "completed_review_required")) { $reason = "the research run $($pointer.run_id) is '$($pointer.status)'" }
    else {
        $finished = $null
        try { $finished = [datetime]::Parse([string]$pointer.finished_at) } catch { }
        if ($null -eq $finished -or $finished.Date -ne (Get-Date).Date) { $reason = "no research run finished today (last: $($pointer.run_id))" }
    }
    $checked = @{}
    if ($null -eq $reason) {
        foreach ($agent in @("yankos", "periklis")) {
            $path = Join-Path $projectRoot "output\preopen\${agent}_strategy_preopen_latest.json"
            $runId = $null
            try { $runId = [string](Get-Content -LiteralPath $path -Raw | ConvertFrom-Json).run_id } catch { }
            if ($runId -ne $pointer.run_id) { $reason = "$agent checked signals are from '$runId', not from $($pointer.run_id)"; break }
            $checked[$agent] = "output\preopen\${agent}_strategy_preopen_latest.json"
        }
    }
    if ($null -eq $reason) {
        try {
            $previous = Get-Content -LiteralPath (Join-Path $projectRoot "output\trader_paper_trading_run_latest.json") -Raw | ConvertFrom-Json
            if ([datetime]::Parse([string]$previous.started_at).Date -eq (Get-Date).Date) { $reason = "paper trading already started today" }
        } catch { }
    }
    # Entry cutoff; on an early close nothing starts once the market has closed (the approvals would reach the ledger)
    if ($null -eq $reason -and (Get-Eastern) -ge (Get-Eastern).Date.AddHours($marketClose)) { $reason = "the New York market has closed" }
    if ($null -eq $reason -and (Get-Eastern) -gt (Get-Eastern).Date.AddHours(15)) { $reason = "after the 15:00 New York entry cutoff" }

    if ($null -ne $reason) {
        Write-Log "No paper orders today: $reason"
        Show-Notice "Paper trading" "Xoris entoles simera: $reason"
        # Positions held on their agent's horizon are still watched without new orders (ADR-001 step 3, owner
        # 2026-10-23); the leftovers were already sent to close at 09:00 (step 1a).
        if ($reason -ne "paper trading already started today") {
            Wait-Eastern 9 35
            $null = Invoke-Logged { & (Join-Path $projectRoot "start_multi_day_monitor_today.ps1") -PythonExe $python }
        }
        $jarvisExit = Invoke-Retried "Jarvis" { & $python -W ignore "jarvis.py" "after-session" }; Write-Log "Jarvis ended with exit code $jarvisExit."  # Jarvis: daily report (owner 2026-11-15)
        Invoke-Rest "No paper orders today ($reason)" $sessionWorkers
        exit 0
    }

    # 1b. Recheck at the open (owner 2026-10-22, the VRTX case): the ideas taken down at 09:00 are judged again with
    #     the opening price. Switch preopen.recheck_at_open: off / log (decisions written only) / on (restored ideas
    #     go back into the checked files). A failure leaves the checked files as they are.
    Wait-Eastern 9 32
    $recheckExit = Invoke-Retried "Open recheck" { & $python -W ignore "preopen_open_recheck.py" }
    Write-Log "Open recheck finished with exit code $recheckExit."

    # before the launcher (it returns only at the close on a normal day) and before the 09:35 wait, so that its retries
    # never delay the orders
    Test-Registry "at the start of the orders"
    Wait-Eastern 9 35
    Write-Log "Starting paper trading for $($pointer.run_id) on the pre-open checked files..."
    $env:ECOSYSTEM_RUN_ID = [string]$pointer.run_id
    $tradeExit = Invoke-Logged { & "C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass `
        -File ".\start_trader_paper_trading_today.ps1" -PythonExe $python -YankosStrategy $checked["yankos"] `
        -PeriklisStrategy $checked["periklis"] }
    Write-Log "Paper trading launcher finished with exit code $tradeExit."
    $summary = "exit $tradeExit"
    $approved = $null
    try {
        $started = Get-Content -LiteralPath (Join-Path $projectRoot "output\trader_paper_trading_run_latest.json") -Raw | ConvertFrom-Json
        if ([datetime]::Parse([string]$started.started_at).Date -eq (Get-Date).Date) {
            $approved = [int]$started.approved_intent_count
            $summary = "egkrithikan $($started.approved_intent_count), stalthikan $($started.submitted_total)"
        }
    } catch { }
    if ($tradeExit -ne 0) {
        # a blocked preflight, Koulis or a trader ended the launcher before any monitor started
        Show-Notice "Paper trading: PROSOCHI" "Oi nees entoles stamatisan (exit $tradeExit). Oi anoichtes theseis parakolouthountai. Log: $log"
        Start-Watch "the launcher ended with exit code $tradeExit"
    } else { Show-Notice "Paper trading" "Xekinise: $summary" }

    # 3. After the close (at once when nothing was approved: no position can open)
    Invoke-AfterClose ($approved -ne 0 -or $tradeExit -ne 0)

    # 4. Rest, once the session's workers are done
    Invoke-Rest "Paper session finished" $sessionWorkers
} catch {
    $message = $_.Exception.Message
    Write-Log "Afternoon session stopped by an error: $message"
    Show-Notice "Paper trading: sfalma" "To apogevmatino stamatise: $message. Log: $log"
    try { if ($null -ne $sessionLock) { Start-Watch "the session stopped by an error" } } catch { Write-Log "Monitors not started: $($_.Exception.Message)" }
    try { $jarvisExit = Invoke-Retried "Jarvis" { & $python -W ignore "jarvis.py" "after-session" }; Write-Log "Jarvis ended with exit code $jarvisExit." } catch { Write-Log "Jarvis step failed: $($_.Exception.Message)" }
    Invoke-Rest "Afternoon session stopped by an error" $sessionWorkers
    exit 1
}
