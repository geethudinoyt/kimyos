param([switch]$Elevated)
$ErrorActionPreference = 'Stop'

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin -and -not $Elevated) {
    $script = $PSCommandPath
    Start-Process -FilePath 'powershell.exe' -Verb RunAs -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', ('"' + $script + '"'), '-Elevated')
    exit 0
}

$here = Split-Path -Parent $PSCommandPath
$dest = Join-Path $env:LOCALAPPDATA 'Kimyos'
$legacyDests = @(
    (Join-Path $env:LOCALAPPDATA 'UnderControl'),
    (Join-Path $env:LOCALAPPDATA 'BedControl')
)
New-Item -ItemType Directory -Force -Path $dest | Out-Null
$log = Join-Path $dest 'install.log'
Start-Transcript -Path $log -Force | Out-Null

try {
    $exeSrc = Join-Path $here 'KimyosServer.exe'
    if (-not (Test-Path $exeSrc)) { $exeSrc = Join-Path $here 'windows-client\dist\KimyosServer.exe' }
    if (-not (Test-Path $exeSrc)) { $exeSrc = Join-Path $here 'windows-client\KimyosServer.exe' }
    if (-not (Test-Path $exeSrc)) { throw 'KimyosServer.exe not found next to install.ps1' }

    Write-Output 'Stopping existing Kimyos PC...'
    Get-Process -Name 'KimyosServer','UnderControlServer','BedControlServer' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 800

    Copy-Item -Path $exeSrc -Destination (Join-Path $dest 'KimyosServer.exe') -Force
    $apkSrc = Join-Path $here 'Kimyos.apk'
    if (Test-Path $apkSrc) { Copy-Item -Path $apkSrc -Destination (Join-Path $dest 'Kimyos.apk') -Force }
    Write-Output "Copied app to $dest"

    $exe = Join-Path $dest 'KimyosServer.exe'

    # Clean old firewall rules, then install the new local-subnet rules
    foreach ($name in @(
        'BedControl Server (TCP 47800)', 'BedControl Discovery (UDP 47801)',
        'Under Control Server (TCP 47800)', 'Under Control Discovery (UDP 47801)',
        'Kimyos Server (TCP 47800)', 'Kimyos Discovery (UDP 47801)'
    )) {
        Remove-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue
    }
    New-NetFirewallRule -DisplayName 'Kimyos Server (TCP 47800)' -Direction Inbound -Action Allow -Protocol TCP -LocalPort 47800 -Program $exe -Profile Any -RemoteAddress LocalSubnet | Out-Null
    New-NetFirewallRule -DisplayName 'Kimyos Discovery (UDP 47801)' -Direction Inbound -Action Allow -Protocol UDP -LocalPort 47801 -Program $exe -Profile Any -RemoteAddress LocalSubnet | Out-Null
    Write-Output 'Windows Firewall rules installed (TCP 47800, UDP 47801, LocalSubnet).'

    # Shortcuts
    $ws = New-Object -ComObject WScript.Shell
    function New-KimyosShortcut([string]$path, [string]$arguments, [string]$description) {
        $sc = $ws.CreateShortcut($path)
        $sc.TargetPath = $exe
        $sc.Arguments = $arguments
        $sc.WorkingDirectory = $dest
        $sc.IconLocation = "$exe,0"
        $sc.Description = $description
        $sc.Save()
    }
    $desktop = [Environment]::GetFolderPath('Desktop')
    $startup = [Environment]::GetFolderPath('Startup')
    $programs = [Environment]::GetFolderPath('Programs')
    $sendTo = [Environment]::GetFolderPath('SendTo')
    if (-not $sendTo) { $sendTo = Join-Path $env:APPDATA 'Microsoft\Windows\SendTo' }

    if ($desktop) { New-KimyosShortcut (Join-Path $desktop 'Kimyos PC.lnk') '' 'Kimyos PC - remote control server' }
    if ($programs) { New-KimyosShortcut (Join-Path $programs 'Kimyos PC.lnk') '' 'Kimyos PC - remote control server' }
    if ($startup) { New-KimyosShortcut (Join-Path $startup 'Kimyos PC.lnk') '--minimized' 'Kimyos PC - starts minimized' }

    # Explorer right-click > Send to > Kimyos (per-user SendTo folder, no registry change)
    if (Test-Path $sendTo) {
        New-KimyosShortcut (Join-Path $sendTo 'Kimyos.lnk') '--send-files' 'Send selected files to Kimyos on your phone'
        Write-Output 'SendTo shortcut created (right-click files > Send to > Kimyos).'
    }
    Write-Output 'Shortcuts created (Desktop, Start Menu, Startup, SendTo).'

    # Remove legacy shortcuts and old program folders (settings in %APPDATA%\BedControl stay)
    foreach ($dir in @($desktop, $startup, $programs, $sendTo)) {
        if ($dir) {
            foreach ($name in @('BedControl PC.lnk', 'Under Control PC.lnk', 'Under Control.lnk', 'BedControl.lnk')) {
                $oldLnk = Join-Path $dir $name
                if (Test-Path $oldLnk) { Remove-Item -LiteralPath $oldLnk -Force -ErrorAction SilentlyContinue }
            }
        }
    }
    foreach ($legacy in $legacyDests) {
        if ($legacy -and (Test-Path $legacy)) {
            Remove-Item -LiteralPath $legacy -Recurse -Force -ErrorAction SilentlyContinue
            Write-Output "Removed old program folder: $legacy"
        }
    }

    Write-Output 'Install complete.'
}
catch {
    Write-Output "INSTALL ERROR: $($_.Exception.Message)"
}
finally {
    Stop-Transcript | Out-Null
}

# Launch the app as the normal (non-elevated) desktop user
try {
    Start-Process -FilePath 'explorer.exe' -ArgumentList ('"' + (Join-Path $dest 'KimyosServer.exe') + '"')
} catch { }
