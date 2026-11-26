# Starts the Rental Logger by hand: the server and the tunnel, each in its own window.
# (Not needed if the autostart tasks are installed - they start it at boot.)
. "$PSScriptRoot\deploy\common.ps1"

if (-not (Test-Path $Py)) {
    Write-Host 'First time here: run .\deploy\setup-safari-pc.ps1 first.' -ForegroundColor Yellow
    exit 1
}
$port = Get-Port
if (Test-PortInUse $port) {
    Write-Host "Port $port is already in use - the logger is probably already running (autostart task?)." -ForegroundColor Yellow
    Write-Host "Check https://$Hostname . To stop the autostart version: .\deploy\install-autostart.ps1 -Remove (as admin)."
    exit 1
}
$server = Join-Path $PSScriptRoot 'deploy\run-server.ps1'
$tunnel = Join-Path $PSScriptRoot 'deploy\run-tunnel.ps1'
Start-Process powershell.exe -ArgumentList "-NoExit -NoProfile -ExecutionPolicy Bypass -Command `"`$host.UI.RawUI.WindowTitle='Rental Logger SERVER - keep open'; & '$server'`""
Start-Process powershell.exe -ArgumentList "-NoExit -NoProfile -ExecutionPolicy Bypass -Command `"`$host.UI.RawUI.WindowTitle='Rental Logger TUNNEL - keep open'; & '$tunnel'`""
Write-Host "Started. Two windows opened - keep them open. In ~15 seconds open: https://$Hostname"
Write-Host "To stop: close both windows."
