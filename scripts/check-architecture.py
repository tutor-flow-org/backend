"""Проверяет границы модулей, направление зависимостей и docstring."""

import ast
import sys
from importlib.util import resolve_name
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "src" / "tutorflow"
MODULES = APP / "modules"
SHARED_AREAS = {"http", "observability"}
BLOCKING_IMPORTS = {
    "sqlalchemy.create_engine",
    "sqlalchemy.orm.Session",
    "sqlalchemy.orm.sessionmaker",
    "smtplib",
    "http.client",
    "requests",
}


# Компактный модуль: сервис использует собственный репозиторий, но не ORM.
# Модели и репозиторий не зависят от HTTP и сервисов.
FLAT_IMPORTS = {
    "domain": {"domain"},
    "public": {"domain", "public"},
    "models": {"domain", "models"},
    "repository": {"domain", "models", "repository", "public"},
    "service": {"domain", "repository", "service", "public"},
    "schemas": {"domain", "service", "schemas", "public"},
    "router": {"domain", "service", "schemas", "router", "public"},
}


# Именованные подобласти не требуют лишних пакетов из одного файла.
# Границы каждого дополнительного адаптера заданы явно.
FLAT_SUBJECTS = {
    "students": {
        "contracts": {"domain", "contracts", "public"},
        "access": {"domain", "contracts", "access"},
        "cards": {"domain", "contracts", "access", "cards"},
        "responsibilities": {"domain", "contracts", "access", "responsibilities"},
        "invitations": {"domain", "contracts", "access", "responsibilities", "invitations"},
        "adults": {"domain", "contracts", "access", "responsibilities", "invitations", "adults"},
        "children": {"domain", "contracts", "access", "responsibilities", "children"},
        "service": {"cards", "responsibilities", "invitations", "adults", "service"},
        "repository": {"domain", "models", "contracts", "repository"},
        "adult_repository": {"domain", "models", "contracts", "repository", "adult_repository"},
        "security": {"domain", "contracts"},
        "settings": {"domain"},
        "schemas": {"domain", "contracts", "schemas"},
        "router": {"domain", "contracts", "service", "schemas", "router"},
        "adult_router": {"domain", "contracts", "service", "schemas"},
        "child_router": {"children", "domain", "schemas"},
        "responsibility_router": {"domain", "contracts", "service", "schemas"},
    },
    "identity": {
        "accounts": {"domain", "public", "service", "registration"},
        "registration": {"domain", "public", "service"},
        "router": FLAT_IMPORTS["router"] | {"registration"},
        "security": {"domain"},
        "delivery": {"domain", "service"},
        "maintenance": {"domain", "models"},
    },
}

ADAPTER_IMPORTS = {
    "models": {"sqlalchemy"},
    "repository": {"sqlalchemy"},
    "security": {"argon2", "email_validator", "pydantic", "pydantic_settings"},
    "delivery": {"aiosmtplib", "httpx", "structlog", "pydantic", "pydantic_settings"},
    "maintenance": {"sqlalchemy", "prometheus_client"},
    "settings": {"pydantic", "pydantic_settings"},
}


def flat_forbidden(parts, owner, layer, module_import, local_module):
    if layer == "domain":
        return parts[0] not in sys.stdlib_module_names and not (
            local_module and parts[3:4] == ["domain"]
        )

    if local_module:
        allowed = FLAT_SUBJECTS.get(owner, {}).get(layer, FLAT_IMPORTS.get(layer, set()))

        return len(parts) < 4 or parts[3] not in allowed

    if module_import:
        return False

    role = (
        "router"
        if layer.endswith("_router")
        else "repository"
        if layer.endswith("_repository")
        else layer
    )

    if parts[0] == "tutorflow":
        if owner == "identity" and role == "security" and parts[:2] == ["tutorflow", "runtime"]:
            return False

        if role in {"models", "repository", "delivery", "maintenance"}:
            return parts[:2] != ["tutorflow", "database"] and parts[:3] != [
                "tutorflow",
                "observability",
                "metrics",
            ]

        if role in {"schemas", "router"}:
            return parts[:2] != ["tutorflow", "http"]

        return True

    if role in ADAPTER_IMPORTS:
        return parts[0] not in sys.stdlib_module_names and parts[0] not in ADAPTER_IMPORTS[role]

    if role in {"schemas", "router"}:
        return parts[0] not in sys.stdlib_module_names and parts[0] not in {
            "fastapi",
            "pydantic",
            "starlette",
        }

    return parts[0] not in sys.stdlib_module_names


def imports(node, package):
    if isinstance(node, ast.Import):
        return [item.name for item in node.names]

    if isinstance(node, ast.ImportFrom):
        module = node.module or ""

        if node.level:
            module = resolve_name("." * node.level + module, package)

        return [f"{module}.{item.name}" for item in node.names]

    return []


def known_flat_layer(owner, layer):
    return layer in FLAT_IMPORTS or layer in FLAT_SUBJECTS.get(owner, {})


def package_exports(source, owner):
    """Читает явный интерфейс без импорта и исполнения продуктового кода."""

    tree = ast.parse(source)
    declarations = [
        node.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "__all__" for target in node.targets)
    ]

    if len(declarations) != 1:
        raise ValueError("нужен один явный __all__")

    names = ast.literal_eval(declarations[0])

    if (
        not isinstance(names, (list, tuple))
        or not names
        or not all(
            isinstance(name, str) and name.isidentifier() and not name.startswith("_")
            for name in names
        )
        or len(set(names)) != len(names)
    ):
        raise ValueError("__all__ должен содержать уникальные публичные имена")

    defined = set()
    package = f"tutorflow.modules.{owner}"

    for node in tree.body:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            defined.add(node.name)
        elif isinstance(node, ast.TypeAlias) and isinstance(node.name, ast.Name):
            defined.add(node.name.id)
        elif isinstance(node, ast.Assign):
            defined.update(target.id for target in node.targets if isinstance(target, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            defined.add(node.target.id)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""

            if node.level:
                module = resolve_name("." * node.level + module, package)

            if module == f"{package}.domain":
                defined.update(
                    item.asname or item.name
                    for item in node.names
                    if item.name != "*" and not item.name.startswith("_")
                )

    if missing := set(names) - defined:
        raise ValueError(f"необъявленные или приватные экспорты: {', '.join(sorted(missing))}")

    return frozenset(names)


def is_forbidden(name, owner, layer, *, flat=False, exports=None):
    if any(name == blocked or name.startswith(f"{blocked}.") for blocked in BLOCKING_IMPORTS):
        return True

    parts = name.split(".")
    module_import = parts[:2] == ["tutorflow", "modules"] and len(parts) >= 3
    local_module = module_import and parts[2] == owner
    target = parts[3:4]
    interface = (exports or {}).get(parts[2]) if module_import else None
    package_symbol = interface is not None and len(parts) == 4 and parts[3] in interface

    if module_import and not local_module and not package_symbol:
        return True

    if package_symbol:
        parts = [*parts[:3], "public", parts[3]]
        target = ["public"]

    if flat:
        if not known_flat_layer(owner, layer):
            return True

        return flat_forbidden(parts, owner, layer, module_import, local_module)

    if layer == "domain":
        return parts[0] not in sys.stdlib_module_names and not (
            local_module and target == ["domain"]
        )

    if layer in ("application", "public"):
        if parts[0] not in sys.stdlib_module_names and parts[0] != "tutorflow":
            return True

        allowed_layers = (["domain"], ["public"])

        if layer == "application":
            allowed_layers += (["application"],)

        if local_module and target not in allowed_layers:
            return True

        if parts[0] == "tutorflow" and not module_import:
            return True

    if (
        layer in ("presentation", "infrastructure")
        and parts[0] == "tutorflow"
        and not module_import
    ):
        if layer == "presentation":
            return parts[:2] != ["tutorflow", "http"]

        if owner == "assignments" and parts[:2] == ["tutorflow", "runtime"]:
            return False

        return parts[:2] != ["tutorflow", "database"] and parts[:3] != [
            "tutorflow",
            "observability",
            "metrics",
        ]

    if layer == "infrastructure" and local_module and target == ["presentation"]:
        return True

    return layer == "presentation" and local_module and target == ["infrastructure"]


def violations(source, path, *, area="modules", exports=None):
    owner = path.parts[0]
    layer = path.parts[1].removesuffix(".py") if len(path.parts) > 1 else ""
    package = (
        ".".join(("tutorflow", *path.parts[:-1]))
        if area == "shared"
        else ".".join(("tutorflow", area, *path.parts[:-1]))
    )

    for node in ast.walk(ast.parse(source, filename=str(path))):
        for name in imports(node, package):
            if area == "shared":
                parts = name.split(".")

                if (
                    parts[0] == "tutorflow"
                    and parts[:2] != ["tutorflow", owner]
                    and not (owner == "observability" and parts[:2] == ["tutorflow", "http"])
                ):
                    yield node.lineno, name
            elif path.name == "__init__.py" and len(path.parts) > 2:
                if name.split(".")[0] not in sys.stdlib_module_names:
                    yield node.lineno, name
            elif is_forbidden(
                name,
                owner,
                "public" if path.name == "__init__.py" else layer,
                flat=len(path.parts) == 2,
                exports=exports,
            ):
                yield node.lineno, name


def blocking_handlers(source):
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.FunctionDef):
            continue

        for decorator in node.decorator_list:
            if (
                isinstance(decorator, ast.Call)
                and isinstance(decorator.func, ast.Attribute)
                and decorator.func.attr
                in {"get", "post", "put", "patch", "delete", "head", "options"}
                and isinstance(decorator.func.value, ast.Name)
                and decorator.func.value.id in {"router", "app", "application"}
            ):
                yield node.lineno, node.name


def main():
    files = sorted(APP.rglob("*.py"))
    errors = []
    exports = {}

    for facade in MODULES.glob("*/__init__.py"):
        try:
            exports[facade.parent.name] = package_exports(
                facade.read_text(encoding="utf-8"), facade.parent.name
            )
        except (ValueError, SyntaxError, ImportError) as error:
            errors.append(f"{facade.relative_to(ROOT)}: {error}")

    for file in files:
        label = file.relative_to(ROOT)
        source = file.read_text(encoding="utf-8")

        for line, name in blocking_handlers(source):
            errors.append(f"{label}:{line}: HTTP-обработчик {name} должен быть async")

        if not ast.get_docstring(ast.parse(source, filename=str(file))):
            errors.append(f"{label}: нужен модульный docstring")

        if file.is_relative_to(MODULES):
            relative = file.relative_to(MODULES)

            if len(relative.parts) == 2 and file.name == "public.py":
                errors.append(f"{label}: публичный интерфейс объявляется в __init__.py")

            if (
                len(relative.parts) == 2
                and file.name != "__init__.py"
                and not known_flat_layer(relative.parts[0], file.stem)
            ):
                errors.append(f"{label}: для предметного файла нужны явные границы импортов")

            for line, name in violations(source, relative, exports=exports):
                errors.append(f"{label}:{line}: недопустимый импорт {name}")

        if file.relative_to(APP).parts[0] in SHARED_AREAS or file == APP / "runtime.py":
            for line, name in violations(source, file.relative_to(APP), area="shared"):
                errors.append(f"{label}:{line}: недопустимый импорт {name}")

    if errors:
        print("\n".join(errors))
    else:
        print(f"Проверка архитектуры: {len(files)} файлов приложения")

    return bool(errors)


if __name__ == "__main__":
    sys.exit(main())
