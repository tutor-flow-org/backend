#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")/.."
case "${1:-write}" in
    write) exec uv run --locked poe format ;;
    check) exec uv run --locked poe format-check ;;
    *) printf 'Использование: scripts/format.sh [write|check]\n' >&2; exit 2 ;;
esac
