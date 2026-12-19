<#
Registers a per-user scheduled task that runs `bw.py run` when a disk is attached
(Microsoft-Windows-Partition/Diagnostic event 1006) and once a day as a fallback.
bw.py itself checks that the backup volume is mounted and exits quietly otherwise.
Usage: powershell -File install-task.ps1 -Config <config.json> [-Python <python.exe>] [-Remove]
#>
param(
  [Parameter(Mandatory)] [string]$Config,
  [string]$Python = (Get-Command python).Source,
  [string]$TaskName = 'backupwright',
  [switch]$Remove
)
if ($Remove) { schtasks /Delete /TN $TaskName /F; return }
$bw = Join-Path $PSScriptRoot 'bw.py'
$log = Join-Path (Split-Path $Config) 'state\task.log'
$xml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers>
    <EventTrigger>
      <Enabled>true</Enabled>
      <Delay>PT2M</Delay>
      <Subscription>&lt;QueryList&gt;&lt;Query Id="0" Path="Microsoft-Windows-Partition/Diagnostic"&gt;&lt;Select Path="Microsoft-Windows-Partition/Diagnostic"&gt;*[System[Provider[@Name='Microsoft-Windows-Partition'] and EventID=1006]]&lt;/Select&gt;&lt;/Query&gt;&lt;/QueryList&gt;</Subscription>
    </EventTrigger>
    <CalendarTrigger>
      <StartBoundary>2026-01-01T03:30:00</StartBoundary>
      <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT72H</ExecutionTimeLimit>
  </Settings>
  <Actions>
    <Exec>
      <Command>cmd.exe</Command>
      <Arguments>/c ""$Python" "$bw" run --config "$Config" &gt;&gt; "$log" 2&gt;&amp;1"</Arguments>
    </Exec>
  </Actions>
</Task>
"@
$tmp = Join-Path $env:TEMP 'backupwright-task.xml'
$xml | Out-File -Encoding unicode $tmp
schtasks /Create /TN $TaskName /XML $tmp /F
Remove-Item $tmp
