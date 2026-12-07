$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$data = Join-Path $root 'data'
New-Item -ItemType Directory -Force -Path $data | Out-Null
New-Item -ItemType File -Force -Path (Join-Path $data 'stop.flag') | Out-Null
Write-Host 'Stop requested; waiting for the service to exit (up to 60 s; a running scan may need longer)...'

# Only this project's service: the venv launcher (".venv\Scripts\pythonw.exe main.py serve")
# and the interpreter child it spawns (same command line, parent = launcher).
function Get-ServiceProcs {
    $all = Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" |
        Where-Object { $_.CommandLine -and $_.CommandLine -like '*main.py*serve*' }
    $venv = Join-Path $root '.venv'
    $launchers = @($all | Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($venv, [StringComparison]::OrdinalIgnoreCase) })
    $ids = @($launchers | ForEach-Object { $_.ProcessId })
    $children = @($all | Where-Object { $ids -contains $_.ParentProcessId })
    return @($children + $launchers)
}

for ($i = 0; $i -lt 12; $i++) {
    if ((Get-ServiceProcs).Count -eq 0) { Write-Host 'Stopped.'; exit 0 }
    Start-Sleep -Seconds 5
}
foreach ($p in Get-ServiceProcs) {
    Write-Host "Force-stopping PID $($p.ProcessId): $($p.CommandLine)"
    Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
}
Write-Host 'Stopped. (A scan interrupted this way is recorded as failed on next start.)'
