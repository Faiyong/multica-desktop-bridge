param(
    [string]$TargetDir = "",
    [switch]$DisableOnly,
    [switch]$RemoveData
)

$ErrorActionPreference = "Stop"

function Write-Utf8NoBom {
    param(
        [string]$Path,
        [string]$Content
    )
    $enc = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $Content, $enc)
}

if (-not $TargetDir) {
    $TargetDir = Join-Path $env:USERPROFILE ".gemini\config\sidecars\multica-bridge"
}
$configPath = Join-Path $env:USERPROFILE ".gemini\config\config.json"
$dataDir = Join-Path $env:USERPROFILE ".gemini\antigravity\sidecar_data\multica-bridge"

Write-Host "=== Multica Antigravity Desktop Bridge Uninstaller ==="

if (Test-Path -LiteralPath $configPath) {
    $stamp = Get-Date -Format "yyyyMMddHHmmss"
    $backupPath = "$configPath.bak.$stamp"
    Copy-Item -LiteralPath $configPath -Destination $backupPath -Force
    $cfg = Get-Content -LiteralPath $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if (($cfg.PSObject.Properties.Name -contains "sidecars") -and $cfg.sidecars -and ($cfg.sidecars.PSObject.Properties.Name -contains "multica-bridge")) {
        if ($DisableOnly) {
            $cfg.sidecars."multica-bridge" | Add-Member -MemberType NoteProperty -Name "enabled" -Value $false -Force
            Write-Host "Disabled sidecars.multica-bridge in $configPath (backup: $backupPath)"
        } else {
            $cfg.sidecars.PSObject.Properties.Remove("multica-bridge")
            Write-Host "Removed sidecars.multica-bridge from $configPath (backup: $backupPath)"
        }
        $cfgOut = ($cfg | ConvertTo-Json -Depth 20) + "`n"
        Write-Utf8NoBom -Path $configPath -Content $cfgOut
    } else {
        Write-Host "sidecars.multica-bridge not found in $configPath"
    }
}

if (-not $DisableOnly) {
    if (Test-Path -LiteralPath $TargetDir) {
        Remove-Item -LiteralPath $TargetDir -Recurse -Force
        Write-Host "Removed sidecar directory: $TargetDir"
    } else {
        Write-Host "Sidecar directory not found: $TargetDir"
    }
}

if ($RemoveData) {
    if (Test-Path -LiteralPath $dataDir) {
        Remove-Item -LiteralPath $dataDir -Recurse -Force
        Write-Host "Removed sidecar data directory: $dataDir"
    } else {
        Write-Host "Sidecar data directory not found: $dataDir"
    }
} else {
    Write-Host "Kept logs/runtime data at: $dataDir (pass -RemoveData to delete)"
}

Write-Host ""
Write-Host "If you registered a Multica runtime profile override, you can remove it with:"
Write-Host "  multica runtime profile unset-path <PROFILE_ID>"
Write-Host "Restart Antigravity Desktop to apply changes."
