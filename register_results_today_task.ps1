# Registers the scheduled task "Ecosystem Results Reading" (owner's decision 2026-12-23): Monday to Friday it wakes the
# computer at 14:30 and runs "results_today.py preopen" without a window. The script itself waits for 08:40 New York
# (15:40 here; 14:40 in the weeks when the clocks of Europe and the US differ), ends by 08:50, and does nothing on a day
# without a session. It reads what the held and proposed companies announced; it sends no order.
# Run it once yourself; running it again replaces the task.
$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonw = Join-Path $projectRoot ".venv-next\Scripts\pythonw.exe"
foreach ($needed in @($pythonw, (Join-Path $projectRoot "results_today.py"))) {
    if (-not (Test-Path -LiteralPath $needed)) { throw "Missing file: $needed" }
}
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$start = (Get-Date).Date.AddHours(14).AddMinutes(30).ToString("s")
$xml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Results of held and proposed companies before the open (results_today.py). Shadow: no order.</Description></RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>$start</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByWeek>
        <DaysOfWeek><Monday /><Tuesday /><Wednesday /><Thursday /><Friday /></DaysOfWeek>
        <WeeksInterval>1</WeeksInterval>
      </ScheduleByWeek>
    </CalendarTrigger>
  </Triggers>
  <Principals><Principal id="Author"><UserId>$user</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <WakeToRun>true</WakeToRun>
    <ExecutionTimeLimit>PT2H</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>$pythonw</Command>
      <Arguments>-W ignore results_today.py preopen</Arguments>
      <WorkingDirectory>$projectRoot</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"@
Register-ScheduledTask -TaskName "Ecosystem Results Reading" -Xml $xml -Force | Out-Null
Write-Host "[TASK] Ecosystem Results Reading registered for $user (Monday to Friday 14:30)."
