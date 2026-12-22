# Steps that run after the research is complete: learning, outcome checks, reports (owner 2026-12-16).
# Dot-source this file; it only defines a function.
#
# Such a step may fail without the run failing: the research is already finished and checked, and a "failed" run
# makes hibernate_after_run.ps1 start the fallback research in its place. The failure is kept by name in
# after_run_warnings of the run pointer, and the daily report shows it.

function Invoke-AfterRunStep {
    # Runs the blocks in order, records the seconds under after_run_seconds.<Name>, and returns $true when every
    # program ended with exit code 0. What the programs print goes to the run's log.
    param(
        [Parameter(Mandatory = $true, Position = 0)] [System.Collections.IDictionary]$State,
        [Parameter(Mandatory = $true, Position = 1)] [string]$Name,
        [Parameter(Mandatory = $true, Position = 2, ValueFromRemainingArguments = $true)] [scriptblock[]]$Blocks
    )
    # A line on stderr is no failure: the exit code decides. Under "Stop" a caller that merges the streams would turn
    # the first such line into an error (Windows PowerShell 5.1, tests/test_powershell_native_calls.py).
    $ErrorActionPreference = "Continue"
    $started = Get-Date
    $problems = @()
    foreach ($block in $Blocks) {
        try {
            $global:LASTEXITCODE = 0
            & $block | Out-Host
            if ($LASTEXITCODE -ne 0) { $problems += "exit code $LASTEXITCODE" }
        } catch {
            $problems += $_.Exception.Message
        }
    }
    if (-not $State.Contains("after_run_seconds")) { $State["after_run_seconds"] = [ordered]@{} }
    $State["after_run_seconds"][$Name] = [math]::Round(((Get-Date) - $started).TotalSeconds, 1)
    if ($problems.Count -gt 0) {
        $problem = $problems -join "; "
        $State["after_run_warnings"] = @(@($State["after_run_warnings"]) + "${Name}: $problem" | Where-Object { $_ })
        Write-Warning "Step '$Name' failed ($problem). The research of this run is complete and stays valid."
        return $false
    }
    return $true
}
