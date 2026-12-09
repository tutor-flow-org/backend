#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")/.."
case "${1:-all}" in
    --quick) exec uv run --locked poe check-quick ;;
    all) exec uv run --locked poe check ;;
    *) printf 'Использование: scripts/check.sh [--quick]\n' >&2; exit 2 ;;
esac
