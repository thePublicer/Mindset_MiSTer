#!/usr/bin/env bash
# Setup script for Mindset MiSTer FPGA Simulation & Verification on macOS
# Supports Apple Silicon (/opt/homebrew) and Intel (/usr/local) Macs via Homebrew.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
VENV_DIR="${REPO_ROOT}/.venv"

if ! command -v brew >/dev/null 2>&1; then
    echo "Error: Homebrew is required on macOS." >&2
    echo "Install it from https://brew.sh/ and re-run this script." >&2
    exit 1
fi

echo "==> Installing Verilator, Python, libpng, SDL2, pkg-config, and ccache via Homebrew..."
brew install verilator python libpng sdl2 pkg-config ccache

# Ensure Homebrew prefix binaries (Apple Silicon / Intel) take precedence
BREW_PREFIX="$(brew --prefix)"
export PATH="${BREW_PREFIX}/bin:${PATH}"

PYTHON_BIN="${BREW_PREFIX}/bin/python3"
if [ ! -x "${PYTHON_BIN}" ]; then
    PYTHON_BIN="$(command -v python3)"
fi

echo "==> Creating Python virtual environment at ${VENV_DIR}..."
"${PYTHON_BIN}" -m venv "${VENV_DIR}"
"${VENV_DIR}/bin/python" -m pip install --upgrade pip
"${VENV_DIR}/bin/python" -m pip install cocotb pytest pillow

echo ""
echo "Setup complete! To run the full simulation & verification suite:"
echo "  source .venv/bin/activate"
echo "  make -C sim test"
