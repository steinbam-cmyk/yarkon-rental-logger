# Runs the Rental Logger server and restarts it if it stops. Used by start.ps1 and the autostart task.
. "$PSScriptRoot\common.ps1"
$ErrorActionPreference = 'Continue'
New-Item -ItemType Directory -Force $LogDir | Out-Null
Set-Location $Root
$env:PYTHONIOENCODING = 'utf-8'
while ($true) {
    $stamp = Get-Date -Format 'yyyy-MM-dd_HHmmss'
    $out = Join-Path $LogDir "server_$stamp.log"
    $err = Join-Path $LogDir "server_$stamp.err.log"
    Write-Host "$(Get-Date -Format s) starting server (log: $out)"
    $p = Start-Process -FilePath $Py -ArgumentList @('-u', "`"$(Join-Path $Root 'serve.py')`"") -WorkingDirectory $Root `
        -NoNewWindow -PassThru -Wait -RedirectStandardOutput $out -RedirectStandardError $err
    Write-Host "$(Get-Date -Format s) server stopped (exit $($p.ExitCode)), restarting in 20s"
    Start-Sleep -Seconds 20
}
