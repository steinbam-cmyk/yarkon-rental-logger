# Registers two Windows Task Scheduler tasks that start the Rental Logger at boot
# (even if nobody logs in). Run as administrator.
#   .\deploy\install-autostart.ps1            install (and start now)
#   .\deploy\install-autostart.ps1 -Remove    remove both tasks
param([switch]$Remove)
. "$PSScriptRoot\common.ps1"

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    Write-Host 'Please run this in PowerShell opened with "Run as administrator".' -ForegroundColor Yellow
    exit 1
}

$tasks = @(
    @{ Name = 'Rental Logger - server'; Script = (Join-Path $PSScriptRoot 'run-server.ps1') },
    @{ Name = 'Rental Logger - tunnel'; Script = (Join-Path $PSScriptRoot 'run-tunnel.ps1') }
)

if ($Remove) {
    foreach ($t in $tasks) {
        if (Get-ScheduledTask -TaskName $t.Name -ErrorAction SilentlyContinue) {
            Stop-ScheduledTask -TaskName $t.Name -ErrorAction SilentlyContinue
            Unregister-ScheduledTask -TaskName $t.Name -Confirm:$false
            Write-Host "Removed: $($t.Name)"
        }
    }
    Get-CimInstance Win32_Process | Where-Object {
        ($_.Name -in 'python.exe', 'cloudflared.exe') -and $_.CommandLine -like "*$Root*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -Confirm:$false }
    Write-Host 'Rental Logger stopped and will no longer start at boot.'
    exit 0
}

foreach ($t in $tasks) {
    $action = New-ScheduledTaskAction -Execute 'powershell.exe' `
        -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$($t.Script)`"" -WorkingDirectory $Root
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $trigger.Delay = 'PT30S'   # give the network a moment after boot
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
        -MultipleInstances IgnoreNew
    $principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
    Register-ScheduledTask -TaskName $t.Name -Action $action -Trigger $trigger -Settings $settings `
        -Principal $principal -Description 'Yarkon Rental Logger (separate from the golf-cart system)' -Force | Out-Null
    Start-ScheduledTask -TaskName $t.Name
    Write-Host "Installed and started: $($t.Name)"
}
Write-Host ''
Write-Host "Done. The logger now starts at every boot. Check: https://$Hostname"
Write-Host "Logs: $LogDir"
