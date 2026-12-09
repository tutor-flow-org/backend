# TutorFlow — backend

FastAPI, PostgreSQL, SQLAlchemy async, Alembic. Модульный монолит: `src/tutorflow/modules/{identity,students,groups,scheduling,assignments}`, общие примитивы в src/tutorflow/shared, сборка в src/tutorflow/composition.py, межмодульная координация в src/tutorflow/integrations. Требования — [docs](https://github.com/tutor-flow-org/docs).

Пакет `tutorflow` устанавливается через uv из `src/tutorflow`. Корневой `__init__.py` необходим для uv_build; внутренние каталоги используют namespace-пакеты без пустых `__init__.py`. Публичные проекции остаются в `public.py`, без массовых реэкспортов. Рабочий каталог процесса — каталог развертывания с `alembic.ini` и `migrations/`; Docker устанавливает пакет без editable-режима.

## Запуск и проверка

```sh
uv sync --locked
uv run --locked poe openapi-check
uv run --locked poe check-quick
uv run --locked poe check
```

Полная проверка включает архитектуру, Python-оформление, Ruff, Pyright, OpenAPI и pytest. Интеграционные тесты создают отдельные PostgreSQL-схемы; Docker нужен для временного PostgreSQL. `uv run --locked pytest -q -m br_001` проверяет конкретное правило. `uv run --locked poe format` применяет Ruff и собственные правила пустых строк, не удаляя комментарии и docstring. Все команды определены в `pyproject.toml`; `scripts/check.sh` и `scripts/format.sh` — совместимые обёртки.

Для локального приложения запускай управляемый DEV из [agents](https://github.com/tutor-flow-org/agents), либо настрой PostgreSQL и Mailpit через [ops](https://github.com/tutor-flow-org/ops) и запусти из backend: `uv run --locked alembic upgrade head`, затем `uv run --locked uvicorn tutorflow.main:app`. Передай IDENTITY_DATABASE_URL, IDENTITY_SECRET и остальные настройки из локального окружения; реальные секреты не коммить.

HTTP-схема — openapi.json. При согласованном изменении API обнови её командой `uv run --locked poe openapi`, проверь diff и потребителей. /health — доступность процесса, /ready — готовность БД и схемы.

### Эталон предметного модуля: groups

В `src/tutorflow/modules/groups` доменные правила и проекции находятся в
`domain.py`, таблицы — в `models.py`, запросы — в `repository.py`, сценарии —
в `service.py`, HTTP-контракты и маршруты — в `schemas.py` и `router.py`.
`public.py` оставляет только используемые межмодульные проекции. Сервис
получает фабрику транзакции: `integrations/groups.py` открывает одну async-сессию
для групп и карточек. Сервис использует собственный репозиторий, не ORM;
домен не знает о БД. В остальных областях старые слои сохраняются до
их поэтапной миграции по ADR-016.

### Карта кода

- `src/tutorflow/wiring/` собирает сервисы отдельных областей; `src/tutorflow/composition.py` координирует их, не создавая отдельных транзакций для связанных действий.
- `tests/unit/<модуль>/` — доменные, прикладные и изолированные инфраструктурные проверки; `tests/integration/<модуль>/` — сценарии с PostgreSQL. `tests/unit/system/` и `tests/integration/system/` — общие гарантии.
- Общие фикстуры и тестовый сервер остаются в `tests/`. Для адресного запуска используйте, например, `uv run --locked pytest tests/unit/scheduling`.
- Схемы ошибок RFC 9457 используют общую ссылку в OpenAPI. CI проверяет обратную совместимость через oasdiff; локально: `python3 scripts/check-openapi-compat.py <предыдущая-схема.json>` (oasdiff v1.42.0 в PATH). Совместимость не означает, что допустимо удалять поля или менять права.

Полная команда `uv run --locked poe check` измеряет покрытие ветвей и длительность; отчёт `.artifacts/coverage/backend.json` сохраняется в CI. Быстрый запуск и адресные pytest остаются без инструмента покрытия.
