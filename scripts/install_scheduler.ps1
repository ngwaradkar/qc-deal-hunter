<#
Registers ONE Windows Task Scheduler task for the current user:
  Name     : QuickCompareDealHunter
  Action   : <project>\.venv\Scripts\pythonw.exe main.py serve   (working dir = project)
  Triggers : at your logon, and every 15 minutes (relaunches it if it crashed;
             a second copy never runs - the task ignores new instances and the
             app holds a single-instance lock)
  Runs as  : you, only while you are logged on (needed: scans use a visible,
             minimized Edge window), normal privileges (not elevated)
  Settings : no time limit, restart up to 5x (1 min apart) on failure, start when
             available, keep running on battery. It does NOT wake the PC.
Usage:
  powershell -ExecutionPolicy Bypass -File scripts\install_scheduler.ps1            # shows plan, asks to confirm
  powershell -ExecutionPolicy Bypass -File scripts\install_scheduler.ps1 -Uninstall
#>
param([switch]$Uninstall, [switch]$Yes)
$ErrorActionPreference = 'Stop'
$TaskName = 'QuickCompareDealHunter'
$root = Split-Path -Parent $PSScriptRoot
$pyw = Join-Path $root '.venv\Scripts\pythonw.exe'
$user = "$env:USERDOMAIN\$env:USERNAME"

if ($Uninstall) {
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "Removed task $TaskName."
    } else { Write-Host "Task $TaskName is not installed." }
    exit 0
}
if (-not (Test-Path $pyw)) { throw "Run scripts\setup.bat first ($pyw not found)." }

Write-Host "This will register the following scheduled task:" -ForegroundColor Cyan
Write-Host "  Name      : $TaskName"
Write-Host "  Program   : $pyw"
Write-Host "  Arguments : main.py serve"
Write-Host "  Start in  : $root"
Write-Host "  Triggers  : at logon of $user; every 15 min (relaunch if not running)"
Write-Host "  Runs as   : $user, only when logged on, normal privileges"
Write-Host "  Settings  : no time limit; restart 5x every 1 min on failure; ignore new instances; does not wake the PC"
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Write-Host "  (an existing task with this name will be replaced)" -ForegroundColor Yellow
}
if (-not $Yes) {
    $ans = Read-Host "Register it now? (y/N)"
    if ($ans -notin @('y', 'Y', 'yes')) { Write-Host 'Cancelled; nothing changed.'; exit 0 }
}

$action = New-ScheduledTaskAction -Execute $pyw -Argument 'main.py serve' -WorkingDirectory $root
$t1 = New-ScheduledTaskTrigger -AtLogOn -User $user
$t2 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 15)
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger @($t1, $t2) -Settings $settings `
    -Principal $principal -Description 'QuickCompare grocery deal hunter (Telegram alerts)' -Force | Out-Null
Write-Host "Registered $TaskName. Start it now with: Start-ScheduledTask -TaskName $TaskName" -ForegroundColor Green
