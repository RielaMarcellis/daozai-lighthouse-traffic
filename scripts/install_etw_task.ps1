# Registers a per-user logon task that runs the ETW collector elevated and windowless (no UAC prompt at runtime).
# Must be run from an ALREADY elevated PowerShell. This script never triggers UAC by itself.
# Usage (elevated):  powershell -ExecutionPolicy Bypass -File scripts\install_etw_task.ps1 [-Port 18768]

param(
    [int]$Port = 18768,
    [string]$TaskName = "DaozaiLighthouseETW"
)

$ErrorActionPreference = "Stop"

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "[!] Not elevated. Open PowerShell as Administrator, then re-run this script."
    Write-Host "    (This script does not pop a UAC prompt automatically.)"
    exit 1
}

$root = Split-Path -Parent $PSScriptRoot
$collector = Join-Path $root "dist\lighthouse-etw-collector.exe"
if (-not (Test-Path $collector)) {
    Write-Host "[!] Collector not found: $collector"
    Write-Host '    Build it first (windowless GUI subsystem):'
    Write-Host '    cd collector; go build -ldflags "-H=windowsgui -s -w" -o ..\dist\lighthouse-etw-collector.exe .'
    exit 1
}

# Verify PE subsystem: 2 = IMAGE_SUBSYSTEM_WINDOWS_GUI (windowless), 3 = CUI (pops black console window).
try {
    $bytes = [System.IO.File]::ReadAllBytes($collector)
    $peOffset = [System.BitConverter]::ToInt32($bytes, 0x3C)
    $subsystem = [System.BitConverter]::ToUInt16($bytes, $peOffset + 24 + 68)
    if ($subsystem -ne 2) {
        Write-Host "[!] WARNING: $collector has PE Subsystem=$subsystem (expected 2=WINDOWS_GUI)."
        Write-Host '    Rebuild with: cd collector; go build -ldflags "-H=windowsgui -s -w" -o ..\dist\lighthouse-etw-collector.exe .'
    }
} catch {
    # Non-fatal header check
}

# Gracefully stop any running collector instance first so its ETW session is cleanly released.
try {
    Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:$Port/shutdown" -TimeoutSec 2 -ErrorAction SilentlyContinue | Out-Null
    Start-Sleep -Seconds 1
} catch {
    # Not running or older binary without /shutdown
}

$user = "$env:USERDOMAIN\$env:USERNAME"
$action = New-ScheduledTaskAction -Execute $collector -Argument "-port $Port" -WorkingDirectory (Split-Path -Parent $collector)
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$taskPrincipal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
    -Principal $taskPrincipal -Settings $settings -Description "Daozai lighthouse ETW traffic collector (127.0.0.1:$Port)" -Force | Out-Null
Write-Host "[ok] Registered task '$TaskName' (runs at logon, highest privilege, windowless, port $Port)."

Start-ScheduledTask -TaskName $TaskName
Start-Sleep -Seconds 3
$info = Get-ScheduledTaskInfo -TaskName $TaskName
Write-Host "[ok] Started. LastTaskResult=$($info.LastTaskResult) (0 = success, 267009 = still running)."
Write-Host "     Check: Invoke-RestMethod http://127.0.0.1:$Port/usage"
exit 0
