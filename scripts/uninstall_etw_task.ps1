# Gracefully stops and removes the ETW collector logon task. Run from an elevated PowerShell if removal is refused.
# This script never triggers UAC by itself.
# Usage:  powershell -ExecutionPolicy Bypass -File scripts\uninstall_etw_task.ps1 [-Port 18768]

param(
    [int]$Port = 18768,
    [string]$TaskName = "DaozaiLighthouseETW",
    [string]$SessionName = "DaozaiLighthouseTrafficNet"
)

$ErrorActionPreference = "Stop"

# Step 1: Ask the windowless collector to exit gracefully so ControlTraceW(STOP) releases the ETW session.
try {
    Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:$Port/shutdown" -TimeoutSec 2 -ErrorAction SilentlyContinue | Out-Null
    Start-Sleep -Seconds 1
} catch {
    # Collector may already be stopped
}

$task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if (-not $task) {
    Write-Host "[ok] Task '$TaskName' not found; checking residual ETW session."
} else {
    try {
        Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "[ok] Removed task '$TaskName'."
    } catch {
        Write-Host "[!] Failed to remove '$TaskName': $($_.Exception.Message)"
        Write-Host "    Re-run this script from an elevated PowerShell (no automatic UAC)."
        exit 1
    }
}

# Step 2: Best-effort safety net to ensure no orphan kernel ETW session remains.
try {
    & logman stop $SessionName -ets 2>$null | Out-Null
} catch {
    # Ignore if session already stopped
}

exit 0
