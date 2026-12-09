#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")/.."
uv run --locked python scripts/format-python.py "${1:-write}"
