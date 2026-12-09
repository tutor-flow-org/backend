# backend

Общие правила и workflow — ../agents/AGENTS.md.

- Продуктовое поведение — ../docs; HTTP-контракт — openapi.json. Новые требования сначала согласуй.
- Модульный монолит по ../docs/architecture.md; компактный эталон — groups (domain, models, repository, service, schemas, router и содержательный __init__.py с __all__ только для реальных межмодульных потребителей). Старые слои других областей мигрируют поэтапно. Сборка — bootstrap.py, общие транзакции — integrations и wiring; общая ORM-база — database.Base. Не добавляй I/O при импорте. Строгий Pyright для всего src/tutorflow; типизируй JSON-снимки и сохраняй чтение исторических данных; тесты — tests/unit/<модуль> и tests/integration/<модуль>. Сохраняй ADR и гарантии транзакций.
- Права проверяй на сервере для каждого объекта. Не раскрывай контакты, секреты и коды в логах; проверяй конкуренцию и повторы. I/O асинхронный; ограниченные блокирующие вычисления паролей/файлов — runtime.BoundedWorker, их завершением владеет контейнер Services; схему меняй только миграциями.
- Существенные технические решения — [backend-discuss](.agents/skills/backend-discuss/SKILL.md), реализация и TDD — [implement](.agents/skills/implement/SKILL.md).
- Проверки и оформление — `uv run --locked poe check` и `uv run --locked poe format`; команды и профили в [README](README.md).
