# backend

Общие правила и workflow — ../agents/AGENTS.md.

- Продуктовое поведение — ../docs; HTTP-контракт — openapi.json. Новые требования сначала согласуй.
- Модульный монолит: domain, application, infrastructure, presentation; публичные контракты модулей в public.py, межмодульная координация в src/tutorflow/integrations. Сборка по областям — src/tutorflow/wiring; тесты — tests/unit/<модуль> и tests/integration/<модуль>. Identity — ориентир; сохраняй ADR и существующие гарантии транзакций.
- Права проверяй на сервере для каждого объекта. Не раскрывай контакты, секреты и коды в логах; проверяй конкуренцию и повторы. I/O асинхронный; схему меняй только миграциями.
- Существенные технические решения — [backend-discuss](.agents/skills/backend-discuss/SKILL.md), реализация и TDD — [implement](.agents/skills/implement/SKILL.md).
- Проверки и оформление — `uv run --locked poe check` и `uv run --locked poe format`; команды и профили в [README](README.md).
