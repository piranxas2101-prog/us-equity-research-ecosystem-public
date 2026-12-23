# Loaded by run.py at the top of every copied script of a rehearsal: the rehearsal's clock, no desktop notices, no
# hibernation. The copied scripts are otherwise those of the repository.
$rehearsalClock = $env:REHEARSAL_CLOCK -split "," | ForEach-Object { [double]::Parse($_, [Globalization.CultureInfo]::InvariantCulture) }
$rehearsalEpoch = New-Object DateTime(1970, 1, 1, 0, 0, 0, [DateTimeKind]::Utc)
function Get-Date([string]$Format) {
    $real = ([DateTime]::UtcNow - $rehearsalEpoch).TotalSeconds
    $now = $rehearsalEpoch.AddSeconds($rehearsalClock[1] + ($real - $rehearsalClock[0]) * $rehearsalClock[2]).ToLocalTime()
    if ($Format) { return $now.ToString($Format) }
    return $now
}
function Start-Sleep([double]$Seconds, [double]$Milliseconds) {
    $wait = ($Seconds * 1000 + $Milliseconds) / $rehearsalClock[2]
    Microsoft.PowerShell.Utility\Start-Sleep -Milliseconds ([int][Math]::Max(20, $wait))
}
function New-Object {
    if ("$args" -like "*NotifyIcon*") {  # $Title and $Text are Show-Notice's own
        "$((Get-Date).ToString('s'))`t$Title`t$Text" | Add-Content -LiteralPath (Join-Path $env:REHEARSAL_ROOT "notices.log") -Encoding UTF8
        throw "no desktop notices in a rehearsal"
    }
    Microsoft.PowerShell.Utility\New-Object @args
}
function shutdown.exe { "REHEARSAL: the computer would now hibernate ($args)" }
