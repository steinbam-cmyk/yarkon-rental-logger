# Keeps the server PC awake on logging days.
#   .\deploy\logging-day-power.ps1 -On     never sleep / hibernate while plugged in (screen may still turn off)
#   .\deploy\logging-day-power.ps1 -Off    back to normal: sleep after 30 min, hibernate after 3 h
param([switch]$On, [switch]$Off)
if ($On) {
    powercfg /change standby-timeout-ac 0
    powercfg /change hibernate-timeout-ac 0
    powercfg /change monitor-timeout-ac 10
    Write-Host 'Logging-day mode ON: the PC will not sleep while plugged in. The screen may turn off - that is fine.'
    Write-Host 'Laptop? Keep it plugged in, and set "When I close the lid" to "Do nothing" (Control Panel > Power Options).'
    Write-Host 'Also: Settings > Windows Update > Change active hours > 07:00-23:00, so it does not restart during the day.'
} elseif ($Off) {
    powercfg /change standby-timeout-ac 30
    powercfg /change hibernate-timeout-ac 180
    Write-Host 'Logging-day mode OFF: sleep after 30 min, hibernate after 3 h (plugged in).'
} else {
    Write-Host 'Use -On or -Off.'
}
