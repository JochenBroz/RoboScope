#!/usr/bin/env bash
# Dev-Setup für RoboScope (Laptop-Entwicklung).
set -euo pipefail

cd "$(dirname "$0")/.."

if command -v uv >/dev/null 2>&1; then
    uv sync --extra dev
else
    python3 -m venv .venv
    source .venv/bin/activate
    pip install -e ".[dev]"
fi

if [ ! -f config/telescopes.yaml ]; then
    cp config/telescopes.example.yaml config/telescopes.yaml
    echo "config/telescopes.yaml angelegt – bitte Standortdaten eintragen."
fi

echo "Setup fertig. Backend starten mit:"
echo "  uvicorn backend.app.main:app --reload"
