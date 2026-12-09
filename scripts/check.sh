#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")/.."
case "${1:-all}" in
    --quick|all) ;;
    *) printf 'Использование: scripts/check.sh [--quick]\n' >&2; exit 2 ;;
esac
uv run --locked ruff check app migrations tests scripts
uv run --locked pyright
uv run --locked python scripts/check-architecture.py
uv run --locked python scripts/format-python.py check
uv run --locked python -m scripts.openapi --check
uv run --locked python -m unittest discover -s scripts -p 'test_*.py'
if [ "${1:-all}" = --quick ]; then
    uv run --locked pytest -q tests/unit/system/test_health.py tests/unit/system/test_architecture.py
else
    uv run --locked pytest -q --durations=12 --cov --cov-report=term:skip-covered --cov-report=json:.artifacts/coverage/backend.json
fi
