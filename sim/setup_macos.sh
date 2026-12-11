#!/usr/bin/env bash
# Setup script for Mindset MiSTer FPGA Simulation & Verification on macOS
# Supports Apple Silicon (/opt/homebrew) and Intel (/usr/local) Macs via Homebrew + pyenv.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
VENV_DIR="${REPO_ROOT}/.venv"
PYTHON_VERSION="${PYTHON_VERSION:-3.14}"

if ! command -v brew >/dev/null 2>&1; then
    echo "Error: Homebrew is required on macOS." >&2
    echo "Install it from https://brew.sh/ and re-run this script." >&2
    exit 1
fi

echo "==> Installing Verilator, pyenv, libpng, SDL2, pkg-config, ccache, and Python build deps via Homebrew..."
brew install verilator pyenv libpng sdl2 pkg-config ccache openssl readline sqlite3 xz zlib

# Ensure Homebrew prefix binaries (Apple Silicon / Intel) take precedence
BREW_PREFIX="$(brew --prefix)"
export PATH="${BREW_PREFIX}/bin:${PATH}"

# Initialize pyenv for this shell session
export PYENV_ROOT="${PYENV_ROOT:-${HOME}/.pyenv}"
export PATH="${PYENV_ROOT}/bin:${PATH}"
eval "$(pyenv init -)"

echo "==> Installing Python ${PYTHON_VERSION} via pyenv (skipped if already installed)..."
pyenv install -s "${PYTHON_VERSION}"

INSTALLED_PY="$(pyenv versions --bare | grep -E "^${PYTHON_VERSION}(\.|$)" | tail -n 1 || true)"
if [ -z "${INSTALLED_PY}" ]; then
    echo "Error: failed to locate installed pyenv Python matching ${PYTHON_VERSION}." >&2
    exit 1
fi

echo "==> Setting repo-local pyenv Python to ${INSTALLED_PY}..."
(cd "${REPO_ROOT}" && pyenv local "${INSTALLED_PY}")

PYTHON_BIN="$(cd "${REPO_ROOT}" && pyenv which python3)"
echo "==> Using Python: $("${PYTHON_BIN}" --version) (${PYTHON_BIN})"

echo "==> Creating Python virtual environment at ${VENV_DIR}..."
"${PYTHON_BIN}" -m venv --clear "${VENV_DIR}"
"${VENV_DIR}/bin/python" -m pip install --upgrade pip
"${VENV_DIR}/bin/python" -m pip install cocotb pytest pillow

echo ""
echo "Setup complete! To run the full simulation & verification suite:"
echo "  source .venv/bin/activate"
echo "  make -C sim test"
