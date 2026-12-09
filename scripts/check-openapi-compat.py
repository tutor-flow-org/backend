"""Проверка обратной совместимости снимков OpenAPI через oasdiff."""

import argparse
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory


def normalize_legacy(schema):
    definitions = schema.setdefault("components", {}).setdefault("schemas", {})

    for path in schema["paths"].values():
        for operation in path.values():
            if not isinstance(operation, dict):
                continue

            for response in operation.get("responses", {}).values():
                media = response.get("content", {}).get("application/problem+json")

                if media is None:
                    continue

                problem = media["schema"]

                if problem.get("title") != "Problem" or "$defs" not in problem:
                    continue

                nested = problem.pop("$defs")
                items = problem["properties"]["errors"]["items"]

                if items != {"$ref": "#/$defs/InvalidField"}:
                    raise ValueError("Неизвестный формат исторического Problem")

                items["$ref"] = "#/components/schemas/InvalidField"

                for name, value in {**nested, "Problem": problem}.items():
                    if name in definitions and definitions[name] != value:
                        raise ValueError(f"Конфликт определения {name}")

                    definitions[name] = value

                media["schema"] = {"$ref": "#/components/schemas/Problem"}

    return schema


def main():
    parser = argparse.ArgumentParser(description=__doc__)

    parser.add_argument("baseline", type=Path)
    parser.add_argument("--oasdiff", default="oasdiff")
    parser.add_argument("--current", type=Path, default=Path("openapi.json"))

    args = parser.parse_args()

    with TemporaryDirectory() as directory:
        baseline = Path(directory) / "baseline.json"
        schema = normalize_legacy(json.loads(args.baseline.read_text()))

        baseline.write_text(json.dumps(schema, ensure_ascii=False))

        return subprocess.run(
            [args.oasdiff, "breaking", str(baseline), str(args.current), "--fail-on", "ERR"],
            check=False,
        ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
