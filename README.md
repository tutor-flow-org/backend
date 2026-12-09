# TutorFlow — backend

FastAPI, PostgreSQL, SQLAlchemy async, Alembic. Модульный монолит: `app/modules/{identity,students,groups,scheduling,assignments}`, общие примитивы в app/shared, сборка в app/composition.py, межмодульная координация в app/integrations. Требования — [docs](https://github.com/tutor-flow-org/docs).

## Запуск и проверка

```sh
uv sync --locked
uv run --locked python -m scripts.openapi --check
scripts/check.sh --quick
scripts/check.sh
```

Полная проверка включает архитектуру, Python-оформление, Ruff, Pyright, OpenAPI и pytest. Интеграционные тесты создают отдельные PostgreSQL-схемы; Docker нужен для временного PostgreSQL. `uv run --locked pytest -q -m br_001` проверяет конкретное правило. `scripts/format.sh` применяет проектное Python-оформление.

Для локального приложения запускай управляемый DEV из [agents](https://github.com/tutor-flow-org/agents), либо настрой PostgreSQL и Mailpit через [ops](https://github.com/tutor-flow-org/ops) и запусти из backend: `uv run --locked alembic upgrade head`, затем `uv run --locked uvicorn app.main:app`. Передай IDENTITY_DATABASE_URL, IDENTITY_SECRET и остальные настройки из локального окружения; реальные секреты не коммить.

HTTP-схема — openapi.json. При согласованном изменении API обнови её командой `uv run --locked python -m scripts.openapi --write`, проверь diff и потребителей. /health — доступность процесса, /ready — готовность БД и схемы.
