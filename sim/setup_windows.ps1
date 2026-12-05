<#
.SYNOPSIS
    Sets up Mindset MiSTer FPGA Simulation & Verification on Windows using MSYS2 (UCRT64).
.DESCRIPTION
    Installs Verilator, MinGW-w64 GCC, GNU Make, libpng, pkgconf, Python, pytest, and Pillow
    inside MSYS2 UCRT64 so `.\sim\run_sim.ps1 test` works directly from PowerShell.
    (For cocotb VPI unit tests on Windows, use WSL2, since upstream cocotb builds
    libcocotbvpi_verilator on POSIX platforms only.)
.PARAMETER Msys2Root
    Path to the MSYS2 installation (default: $env:MSYS2_ROOT or C:\msys64).
#>
param(
    [string]$Msys2Root = $(if ($env:MSYS2_ROOT) { $env:MSYS2_ROOT } else { "C:\msys64" })
)

$ErrorActionPreference = "Stop"

$BashExe = Join-Path $Msys2Root "usr\bin\bash.exe"
if (-not (Test-Path $BashExe)) {
    Write-Host "MSYS2 was not found at '$Msys2Root'." -ForegroundColor Yellow
    Write-Host "Install MSYS2 first using winget or from https://www.msys2.org/ :"
    Write-Host "  winget install --id MSYS2.MSYS2 -e" -ForegroundColor Cyan
    Write-Host "Then re-run: .\sim\setup_windows.ps1"
    exit 1
}

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path

Write-Host "==> Installing MSYS2 UCRT64 packages (Verilator, GCC, Make, Python, pytest, Pillow, libpng, SDL2)..." -ForegroundColor Green
$env:MSYSTEM = "UCRT64"
$env:CHERE_INVOKING = "1"

Push-Location $RepoRoot
try {
    & $BashExe -lc @"
set -euo pipefail
pacman -S --needed --noconfirm \
    make \
    mingw-w64-ucrt-x86_64-gcc \
    mingw-w64-ucrt-x86_64-verilator \
    mingw-w64-ucrt-x86_64-python \
    mingw-w64-ucrt-x86_64-python-pillow \
    mingw-w64-ucrt-x86_64-python-pytest \
    mingw-w64-ucrt-x86_64-libpng \
    mingw-w64-ucrt-x86_64-SDL2 \
    mingw-w64-ucrt-x86_64-pkgconf
"@
    if ($LASTEXITCODE -ne 0) {
        throw "MSYS2 setup failed with exit code $LASTEXITCODE"
    }
} finally {
    Pop-Location
}

Write-Host ""
Write-Host "Setup complete! Run simulation & verification from PowerShell:" -ForegroundColor Green
Write-Host "  .\sim\run_sim.ps1 test" -ForegroundColor Cyan
Write-Host "Or build the standalone Windows simulator (sim\build\Vmindset_top.exe):" -ForegroundColor Green
Write-Host "  .\sim\run_sim.ps1 sim" -ForegroundColor Cyan
