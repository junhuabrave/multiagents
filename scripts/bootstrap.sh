#!/usr/bin/env bash
# Bootstrap the cowork integration platform dev environment.
# Idempotent — safe to re-run.
set -euo pipefail

cd "$(dirname "$0")/.."

PYTHON=${PYTHON:-python3.11}

if ! command -v "${PYTHON}" >/dev/null 2>&1; then
  echo "ERROR: ${PYTHON} not found. Install Python 3.11+ first."
  echo "       On macOS:  brew install python@3.11"
  echo "       On Ubuntu: apt-get install python3.11 python3.11-venv"
  exit 1
fi

if [[ ! -d .venv ]]; then
  echo ">> Creating virtualenv in .venv/"
  "${PYTHON}" -m venv .venv
else
  echo ">> .venv/ already exists — reusing"
fi

# shellcheck disable=SC1091
source .venv/bin/activate

echo ">> Upgrading pip"
pip install --upgrade pip setuptools wheel >/dev/null

echo ">> Installing project + dev dependencies"
pip install -e ".[dev]"

if [[ ! -f .env ]]; then
  echo ">> Creating .env from .env.example (fill in ANTHROPIC_API_KEY)"
  cp .env.example .env
else
  echo ">> .env already exists — leaving untouched"
fi

echo ""
echo "=============================================="
echo "  Bootstrap complete."
echo ""
echo "  Next steps:"
echo "    1. Edit .env and set ANTHROPIC_API_KEY"
echo "    2. make stack-up          # start Temporal + Postgres + MinIO"
echo "    3. make lint-skills       # validate the shipped skills"
echo "    4. make test              # run the test suite"
echo "    5. code .                 # open in VSCode"
echo "=============================================="
