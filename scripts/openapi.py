"""Проверяет и обновляет детерминированный снимок HTTP-контракта."""

import argparse
import json
from pathlib import Path

from tutorflow.main import app


SNAPSHOT = Path(__file__).resolve().parents[1] / "openapi.json"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)

    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")

    args = parser.parse_args()
    schema = json.dumps(app.openapi(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"

    if args.write:
        SNAPSHOT.write_text(schema, encoding="utf-8")

        return 0

    if not SNAPSHOT.is_file() or SNAPSHOT.read_text(encoding="utf-8") != schema:
        print("OpenAPI: снимок отличается; проверь контракт и используй --write")

        return 1

    print("OpenAPI: снимок актуален")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
