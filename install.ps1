# DysFunction Windows PowerShell Installer (by SimplStudios)
# CLI command stays short: `dysfunc`
#
# One-line install from GitHub:
#   irm https://raw.githubusercontent.com/SimplStudios/DysFunc/main/install.ps1 | iex
#
# Local install (inside repo/zip folder):
#   powershell -ExecutionPolicy Bypass -File .\install.ps1

param(
    [string]$InstallDir = "$env:LOCALAPPDATA\dysfunc",
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"

if ($Uninstall) {
    if (Test-Path $InstallDir) {
        Remove-Item -Recurse -Force $InstallDir
    }
    $binDir = "$InstallDir\bin"
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    if ($userPath -and $userPath.Contains($binDir)) {
        $newPath = ($userPath.Split(";") | Where-Object { $_ -and $_ -ne $binDir }) -join ";"
        [Environment]::SetEnvironmentVariable("Path", $newPath, "User")
    }
    Write-Host "`n  DysFunction has been uninstalled. Your files and reports were untouched.`n"
    exit 0
}

Write-Host @"

  ____              _____                 _   _
 |  _ \ _   _ ___  |  ___|   _ _ __   ___| |_(_) ___  _ __
 | | | | | | / __| | |_ | | | | '_ \ / __| __| |/ _ \| '_ \
 | |_| | |_| \__ \ |  _|| |_| | | | | (__| |_| | (_) | | | |
 |____/ \__, |___/ |_|   \__,_|_| |_|\___|\__|_|\___/|_| |_|
        |___/

  ╔════════════════════════════════════════════════════════╗
  ║  Welcome to DysFunction  ·  v4.0.2                     ║
  ║  by SimplStudios  ·  Organize your digital life        ║
  ╚════════════════════════════════════════════════════════╝
"@

# Locate Python 3.8+
$pyCmd = $null
foreach ($cand in @("python", "py", "python3")) {
    if (Get-Command $cand -ErrorAction SilentlyContinue) {
        $ok = & $cand -c "import sys; print(1 if sys.version_info >= (3, 8) else 0)" 2>$null
        if ($ok -eq "1") {
            $pyCmd = $cand
            break
        }
    }
}
if (-not $pyCmd) {
    Write-Host "`n  DysFunction needs Python 3.8+ on Windows." -ForegroundColor Yellow
    Write-Host "  Install it from https://www.python.org/downloads/ (check 'Add Python to PATH').`n"
    exit 1
}

$scriptDir = if ($PSScriptRoot) { $PSScriptRoot } else { (Get-Location).Path }
$sourceDir = $null
if ((Test-Path "$scriptDir\dysfunc_cli") -and (Test-Path "$scriptDir\dysfunc")) {
    $sourceDir = $scriptDir
} elseif ((Test-Path "$scriptDir\dysfunc\dysfunc_cli") -and (Test-Path "$scriptDir\dysfunc\dysfunc")) {
    $sourceDir = "$scriptDir\dysfunc"
}

$tmpDir = $null
try {
    if (-not $sourceDir) {
        $branch = if ($env:DYSFUNC_BRANCH) { $env:DYSFUNC_BRANCH } else { "main" }
        $zipUrl = "https://github.com/SimplStudios/DysFunc/archive/refs/heads/$branch.zip"
        Write-Host "  Downloading DysFunction from github.com/SimplStudios/DysFunc ($branch)..."
        $tmpDir = Join-Path $env:TEMP ("dysfunc-install-" + [Guid]::NewGuid().ToString("N"))
        New-Item -ItemType Directory -Path $tmpDir | Out-Null
        $zipFile = Join-Path $tmpDir "dysfunc.zip"
        Invoke-WebRequest -Uri $zipUrl -OutFile $zipFile -UseBasicParsing
        Expand-Archive -Path $zipFile -DestinationPath $tmpDir -Force
        $found = Get-ChildItem -Path $tmpDir -Directory | Where-Object {
            (Test-Path "$($_.FullName)\dysfunc_cli") -and (Test-Path "$($_.FullName)\dysfunc")
        } | Select-Object -First 1
        if (-not $found) {
            $found = Get-ChildItem -Path $tmpDir -Directory | ForEach-Object { "$($_.FullName)\dysfunc" } | Where-Object {
                (Test-Path "$_\dysfunc_cli") -and (Test-Path "$_\dysfunc")
            } | Select-Object -First 1
        }
        if (-not $found) {
            throw "Could not find dysfunc_cli/ inside downloaded archive."
        }
        $sourceDir = if ($found -is [string]) { $found } else { $found.FullName }
    }

    $libDir = Join-Path $InstallDir "app"
    $binDir = Join-Path $InstallDir "bin"
    New-Item -ItemType Directory -Path $libDir -Force | Out-Null
    New-Item -ItemType Directory -Path $binDir -Force | Out-Null

    foreach ($item in @("dysfunc_cli", "dysfunc", "docs", "README.md", "CHANGELOG.md", "PRIVACY_AND_DISCLAIMER.md")) {
        $src = Join-Path $sourceDir $item
        $dst = Join-Path $libDir $item
        if (Test-Path $dst) { Remove-Item -Recurse -Force $dst }
        if (Test-Path $src) { Copy-Item -Recurse -Force $src $dst }
    }

    # Create `dysfunc.cmd` shim so command stays short: `dysfunc`
    $shimPath = Join-Path $binDir "dysfunc.cmd"
    $shimBody = "@echo off`r`n$pyCmd `"$libDir\dysfunc`" %*`r`n"
    Set-Content -Path $shimPath -Value $shimBody -Encoding ASCII

    # Add bin dir to user PATH if missing
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    if (-not $userPath) { $userPath = "" }
    if (-not ($userPath.Split(";") -contains $binDir)) {
        $updated = if ($userPath) { "$userPath;$binDir" } else { $binDir }
        [Environment]::SetEnvironmentVariable("Path", $updated, "User")
        $env:Path = "$env:Path;$binDir"
    }

    $ver = & $shimPath --version
    Write-Host "  Verified: $ver runs cleanly!" -ForegroundColor Green
    Write-Host "`n  All done! Open a new PowerShell or CMD window and run:"
    Write-Host "    dysfunc" -ForegroundColor Cyan
    Write-Host "    dysfunc ai" -ForegroundColor Cyan
    Write-Host "    dysfunc help" -ForegroundColor Cyan
    Write-Host "`n  You're all set — run dysfunc whenever you're ready.`n"
} finally {
    if ($tmpDir -and (Test-Path $tmpDir)) {
        Remove-Item -Recurse -Force $tmpDir -ErrorAction SilentlyContinue
    }
}
