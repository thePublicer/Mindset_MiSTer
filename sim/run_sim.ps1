<#
.SYNOPSIS
    Runs Mindset MiSTer FPGA simulation & verification Makefile targets on Windows via MSYS2 UCRT64.
.EXAMPLE
    .\sim\run_sim.ps1 test
    .\sim\run_sim.ps1 lint
    .\sim\run_sim.ps1 sim
    .\sim\run_sim.ps1 test-frame
#>
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$MakeArgs
)

$ErrorActionPreference = "Stop"

$Msys2Root = if ($env:MSYS2_ROOT) { $env:MSYS2_ROOT } else { "C:\msys64" }
$BashExe = Join-Path $Msys2Root "usr\bin\bash.exe"
if (-not (Test-Path $BashExe)) {
    Write-Error "MSYS2 not found at '$Msys2Root'. Run .\sim\setup_windows.ps1 first (or set MSYS2_ROOT)."
    exit 1
}

if (-not $MakeArgs -or $MakeArgs.Count -eq 0) {
    $MakeArgs = @("test")
}

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$env:MSYSTEM = "UCRT64"
$env:CHERE_INVOKING = "1"

# Quote arguments safely for bash
$QuotedArgs = ($MakeArgs | ForEach-Object { "'" + ($_ -replace "'", "'\\''") + "'" }) -join " "

Push-Location $RepoRoot
try {
    $Cmd = "if [ -f .venv-win/bin/activate ]; then source .venv-win/bin/activate; elif [ -f .venv-win/Scripts/activate ]; then source .venv-win/Scripts/activate; fi; make -C sim $QuotedArgs"
    & $BashExe -lc $Cmd
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
