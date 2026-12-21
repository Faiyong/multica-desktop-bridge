param(
    [string]$TargetDir = "",
    [string]$PythonPath = "",
    [switch]$SkipBuild,
    [switch]$SkipConfig,
    [switch]$Force
)

$ErrorActionPreference = "Stop"

function Write-Utf8NoBom {
    param(
        [string]$Path,
        [string]$Content
    )
    $parent = Split-Path -Parent $Path
    if ($parent -and -not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    $enc = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $Content, $enc)
}

function Is-WindowsAppsStub {
    param([string]$Path)
    return ($Path -like "*\Microsoft\WindowsApps\*")
}

function Resolve-Python {
    param([string]$Preferred)

    if ($Preferred) {
        if (-not (Test-Path -LiteralPath $Preferred)) {
            throw "Specified PythonPath does not exist: $Preferred"
        }
        return (Resolve-Path -LiteralPath $Preferred).Path
    }

    $cmds = Get-Command python.exe -All -ErrorAction SilentlyContinue
    foreach ($cmd in $cmds) {
        $src = $cmd.Source
        if ($src -and (Test-Path -LiteralPath $src) -and -not (Is-WindowsAppsStub $src)) {
            return $src
        }
    }

    $commonRoots = @(
        "$env:LOCALAPPDATA\Programs\Python",
        "$env:ProgramFiles",
        "C:\"
    )
    foreach ($root in $commonRoots) {
        if (-not (Test-Path -LiteralPath $root)) { continue }
        $found = Get-ChildItem -LiteralPath $root -Filter "python.exe" -Depth 2 -ErrorAction SilentlyContinue |
            Where-Object { -not (Is-WindowsAppsStub $_.FullName) } |
            Sort-Object FullName -Descending |
            Select-Object -First 1
        if ($found) {
            return $found.FullName
        }
    }

    throw "Could not locate a real Python 3 executable. Install Python 3.9+ or pass -PythonPath <path>."
}

$repoRoot = Split-Path -Parent $PSScriptRoot
$srcDir = Join-Path $repoRoot "sidecar"
if (-not $TargetDir) {
    $TargetDir = Join-Path $env:USERPROFILE ".gemini\config\sidecars\multica-bridge"
}

Write-Host "=== Multica Antigravity Desktop Bridge Installer ==="

$pythonExe = Resolve-Python -Preferred $PythonPath
$verOut = & $pythonExe -c "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}.{sys.version_info[2]}')"
if ($LASTEXITCODE -ne 0) {
    throw "Failed to execute Python at $pythonExe"
}
$verParts = $verOut.Trim().Split('.')
if ([int]$verParts[0] -lt 3 -or ([int]$verParts[0] -eq 3 -and [int]$verParts[1] -lt 9)) {
    throw "Python 3.9+ is required. Found: $verOut ($pythonExe)"
}
Write-Host "[1/5] Using Python $verOut : $pythonExe"

if ((Test-Path -LiteralPath $TargetDir) -and -not $Force) {
    Write-Host "[2/5] Updating existing sidecar directory: $TargetDir"
} else {
    New-Item -ItemType Directory -Path $TargetDir -Force | Out-Null
    Write-Host "[2/5] Created sidecar directory: $TargetDir"
}

foreach ($file in @("server.py", "agy-desktop-shim.py", "shim_launcher.cs", "sidecar.json")) {
    $srcFile = Join-Path $srcDir $file
    if (-not (Test-Path -LiteralPath $srcFile)) {
        throw "Missing source file: $srcFile"
    }
    Copy-Item -LiteralPath $srcFile -Destination (Join-Path $TargetDir $file) -Force
}

$sidecarJsonPath = Join-Path $TargetDir "sidecar.json"
$sidecarJson = Get-Content -LiteralPath $sidecarJsonPath -Raw -Encoding UTF8 | ConvertFrom-Json
$sidecarJson.command = $pythonExe
$sidecarJsonOut = ($sidecarJson | ConvertTo-Json -Depth 10) + "`n"
Write-Utf8NoBom -Path $sidecarJsonPath -Content $sidecarJsonOut
Write-Host "[3/5] Updated sidecar.json with Python path"

$exePath = Join-Path $TargetDir "agy-desktop-shim.exe"
$prebuiltExe = Join-Path $srcDir "agy-desktop-shim.exe"
if ($SkipBuild) {
    if (Test-Path -LiteralPath $prebuiltExe) {
        Copy-Item -LiteralPath $prebuiltExe -Destination $exePath -Force
        Write-Host "[4/5] Copied prebuilt agy-desktop-shim.exe"
    } else {
        Write-Host "[4/5] Skipped building agy-desktop-shim.exe (-SkipBuild specified)"
    }
} else {
    try {
        & (Join-Path $PSScriptRoot "build.ps1") `
            -SourcePath (Join-Path $TargetDir "shim_launcher.cs") `
            -OutputPath $exePath
        Write-Host "[4/5] Compiled native launcher: $exePath"
    } catch {
        if (Test-Path -LiteralPath $prebuiltExe) {
            Write-Warning "Build failed ($($_.Exception.Message)); falling back to prebuilt agy-desktop-shim.exe."
            Copy-Item -LiteralPath $prebuiltExe -Destination $exePath -Force
        } else {
            throw
        }
    }
}

if (-not $SkipConfig) {
    $configPath = Join-Path $env:USERPROFILE ".gemini\config\config.json"
    if (Test-Path -LiteralPath $configPath) {
        $stamp = Get-Date -Format "yyyyMMddHHmmss"
        $backupPath = "$configPath.bak.$stamp"
        Copy-Item -LiteralPath $configPath -Destination $backupPath -Force
        $rawCfg = Get-Content -LiteralPath $configPath -Raw -Encoding UTF8
        $cfg = $rawCfg | ConvertFrom-Json
        Write-Host "      Backed up config.json -> $backupPath"
    } else {
        $cfg = [pscustomobject]@{}
    }

    if (-not ($cfg.PSObject.Properties.Name -contains "sidecars") -or $null -eq $cfg.sidecars) {
        $cfg | Add-Member -MemberType NoteProperty -Name "sidecars" -Value ([pscustomobject]@{}) -Force
    }

    $entry = $null
    if ($cfg.sidecars.PSObject.Properties.Name -contains "multica-bridge") {
        $entry = $cfg.sidecars."multica-bridge"
        $entry | Add-Member -MemberType NoteProperty -Name "enabled" -Value $true -Force
        $entry | Add-Member -MemberType NoteProperty -Name "schemaVersion" -Value 1 -Force
    } else {
        $entry = [pscustomobject]@{
            enabled = $true
            schemaVersion = 1
        }
        $cfg.sidecars | Add-Member -MemberType NoteProperty -Name "multica-bridge" -Value $entry -Force
    }

    $cfgOut = ($cfg | ConvertTo-Json -Depth 20) + "`n"
    Write-Utf8NoBom -Path $configPath -Content $cfgOut
    Write-Host "[5/5] Enabled sidecars.multica-bridge in $configPath"
} else {
    Write-Host "[5/5] Skipped updating Antigravity config.json (-SkipConfig specified)"
}

if (Test-Path -LiteralPath $exePath) {
    Write-Host ""
    Write-Host "Smoke test:"
    $shimVer = & $exePath --version
    Write-Host "  agy-desktop-shim.exe --version => $shimVer"
}

Write-Host ""
Write-Host "Installation complete!"
Write-Host "Next steps:"
Write-Host "  1. Restart Antigravity Desktop so it starts the 'multica-bridge' sidecar."
Write-Host "  2. Register a Custom Runtime Profile in Multica (replace <PROFILE_ID> with the returned ID):"
Write-Host ""
Write-Host '     multica runtime profile create `'
Write-Host '       --display-name "Antigravity Desktop" `'
Write-Host '       --command-name "agy-desktop-shim" `'
Write-Host '       --protocol-family "antigravity" `'
Write-Host '       --description "Bridge Multica daemon to local Antigravity Desktop app"'
Write-Host ""
Write-Host "     multica runtime profile set-path <PROFILE_ID> --path `"$exePath`""
Write-Host ""
Write-Host "  3. Start (or restart) your Multica daemon:"
Write-Host "     multica daemon restart"
Write-Host "     # Optional: enable auto-start at login"
Write-Host "     multica daemon autostart enable"
