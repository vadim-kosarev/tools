# Installs (or removes with -Uninstall) the tray indicator autostart for the current user
# and (re)starts it. The shortcut points to lang-indicator.ps1 next to this script.

param([switch]$Uninstall)

$script = Join-Path $PSScriptRoot 'lang-indicator.ps1'
$shortcut = Join-Path ([Environment]::GetFolderPath('Startup')) 'LangIndicator.lnk'
$conhost = Join-Path $env:windir 'System32\conhost.exe'
$arguments = "--headless powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`""

# Stop running instances
Get-CimInstance Win32_Process -Filter "name='powershell.exe'" |
    Where-Object { $_.CommandLine -match 'lang-indicator\.ps1' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }

if ($Uninstall) {
    Remove-Item $shortcut -ErrorAction SilentlyContinue
    Write-Host "Removed: $shortcut"
    return
}

$ws = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut($shortcut)
$lnk.TargetPath = $conhost
$lnk.Arguments = $arguments
$lnk.WindowStyle = 7
$lnk.Description = 'Keyboard layout tray indicator'
$lnk.Save()
Write-Host "Autostart: $shortcut"

Start-Process $conhost -ArgumentList $arguments
Write-Host 'Started.'
