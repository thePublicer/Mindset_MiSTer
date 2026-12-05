<#
.SYNOPSIS
    Sets up Mindset MiSTer FPGA Simulation & Verification on Windows using MSYS2 (UCRT64).
.DESCRIPTION
    Installs Verilator, MinGW-w64 GCC, GNU Make, libpng, pkgconf, Python, pytest, Pillow,
    and cocotb (<2) inside MSYS2 UCRT64 so `.\sim\run_sim.ps1 test` works from PowerShell.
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

Write-Host "==> Installing MSYS2 UCRT64 packages (Verilator, GCC, Make, Python, libpng)..." -ForegroundColor Green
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
    mingw-w64-ucrt-x86_64-python-pip \
    mingw-w64-ucrt-x86_64-python-pillow \
    mingw-w64-ucrt-x86_64-python-pytest \
    mingw-w64-ucrt-x86_64-libpng \
    mingw-w64-ucrt-x86_64-pkgconf

echo "==> Creating Windows UCRT64 virtual environment (.venv-win)..."
python3 -m venv --system-site-packages .venv-win
if [ -x .venv-win/bin/python ]; then
    VENV_PY=.venv-win/bin/python
else
    VENV_PY=.venv-win/Scripts/python.exe
fi
"$VENV_PY" -m pip install --upgrade pip
"$VENV_PY" -m pip install "cocotb<2"
"@
    if ($LASTEXITCODE -ne 0) {
        throw "MSYS2 setup failed with exit code $LASTEXITCODE"
    }
} finally {
    Pop-Location
}

Write-Host ""
Write-Host "Setup complete! Run the simulation & verification suite from PowerShell:" -ForegroundColor Green
Write-Host "  .\sim\run_sim.ps1 test" -ForegroundColor Cyan
Write-Host "Or build and run the standalone simulator:" -ForegroundColor Green
Write-Host "  .\sim\run_sim.ps1 sim" -ForegroundColor Cyan
