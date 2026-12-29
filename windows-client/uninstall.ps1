param([switch]$Elevated)
$ErrorActionPreference = 'SilentlyContinue'

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin -and -not $Elevated) {
    Start-Process -FilePath 'powershell.exe' -Verb RunAs -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', ('"' + $PSCommandPath + '"'), '-Elevated')
    exit 0
}

Get-Process -Name 'KimyosServer','UnderControlServer','BedControlServer' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 800

foreach ($name in @(
    'Kimyos Server (TCP 47800)', 'Kimyos Discovery (UDP 47801)',
    'Under Control Server (TCP 47800)', 'Under Control Discovery (UDP 47801)',
    'BedControl Server (TCP 47800)', 'BedControl Discovery (UDP 47801)'
)) {
    Remove-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue
}

$sendTo = [Environment]::GetFolderPath('SendTo')
if (-not $sendTo) { $sendTo = Join-Path $env:APPDATA 'Microsoft\Windows\SendTo' }
foreach ($dir in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Startup'), [Environment]::GetFolderPath('Programs'), $sendTo)) {
    if ($dir) {
        foreach ($name in @('Kimyos PC.lnk', 'Kimyos.lnk', 'Under Control PC.lnk', 'Under Control.lnk', 'BedControl PC.lnk', 'BedControl.lnk')) {
            $lnk = Join-Path $dir $name
            if (Test-Path $lnk) { Remove-Item -LiteralPath $lnk -Force -ErrorAction SilentlyContinue }
        }
    }
}

foreach ($dest in @(
    (Join-Path $env:LOCALAPPDATA 'Kimyos'),
    (Join-Path $env:LOCALAPPDATA 'UnderControl'),
    (Join-Path $env:LOCALAPPDATA 'BedControl'),
    (Join-Path $env:APPDATA 'Kimyos'),
    (Join-Path $env:APPDATA 'UnderControl'),
    (Join-Path $env:APPDATA 'BedControl')
)) {
    if (Test-Path $dest) { Remove-Item -LiteralPath $dest -Recurse -Force -ErrorAction SilentlyContinue }
}
Write-Output 'Kimyos PC uninstalled.'
