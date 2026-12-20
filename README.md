# TutorFlow — backend

FastAPI, PostgreSQL, SQLAlchemy async, Alembic. Модульный монолит: `src/tutorflow/modules/{identity,students,groups,scheduling,assignments}`, HTTP, БД и наблюдаемость в src/tutorflow/http, database.py и observability, сборка в src/tutorflow/bootstrap.py, межмодульная координация в src/tutorflow/integrations. Требования — [docs](https://github.com/tutor-flow-org/docs).

Пакет `tutorflow` устанавливается через uv из `src/tutorflow`. Корневой `__init__.py` необходим для uv_build; внутренние каталоги используют namespace-пакеты без пустых `__init__.py`. Предметные пакеты groups, identity, students и scheduling объявляют небольшой публичный интерфейс через содержательный `__init__.py` и явный `__all__`. Assignments не имеет внешних предметных потребителей и остаётся namespace-пакетом. Межмодульные импорты разрешены только через объявленный интерфейс; адаптеры сборки имеют отдельную ответственность. Рабочий каталог процесса — каталог развертывания с `alembic.ini` и `migrations/`; Docker устанавливает пакет без editable-режима.

## Самостоятельная запись

В стартовой конфигурации публикации времени, слоты, бронирования, удобные часы участников и варианты времени на выбор закрыты на уровне общего маршрутизатора (HTTP 404). Обычное создание и перенос урока доступны. Контракт OpenAPI и существующие данные сохраняются. Для отдельной проверки отложенного сценария до старта процесса задайте `TUTORFLOW_HTTP_SELF_BOOKING_ENABLED=true`. Включать клиентский интерфейс следует только с поддерживающим сервером.

## Запуск и проверка

```sh
uv sync --locked
uv run --locked poe openapi-check
uv run --locked poe check-quick
uv run --locked poe check
```

Полная проверка включает архитектуру, Python-оформление, Ruff, строгий Pyright для всего src/tutorflow, OpenAPI и pytest. Python 3.15.3 и coverage 7.18.0 задают отдельную базовую линию измерения покрытия. Интеграционные тесты создают отдельные PostgreSQL-схемы; Docker нужен для временного PostgreSQL. `uv run --locked pytest -q -m br_001` проверяет конкретное правило. `uv run --locked poe format` применяет Ruff и собственные правила пустых строк, не удаляя комментарии и docstring. Все команды определены в `pyproject.toml`; `scripts/check.sh` и `scripts/format.sh` — совместимые обёртки.

Для локального приложения запускай управляемый DEV из [agents](https://github.com/tutor-flow-org/agents), либо настрой PostgreSQL и Mailpit через [ops](https://github.com/tutor-flow-org/ops) и запусти из backend: `uv run --locked alembic upgrade head`, затем `uv run --locked uvicorn tutorflow.main:app`. Передай IDENTITY_DATABASE_URL, IDENTITY_SECRET и остальные настройки из локального окружения; реальные секреты не коммить.

HTTP-схема — openapi.json. При согласованном изменении API обнови её командой `uv run --locked poe openapi`, проверь diff и потребителей. /health — доступность процесса, /ready — готовность БД и схемы.

### Эталон предметного модуля: groups

В `src/tutorflow/modules/groups` доменные правила и проекции находятся в
`domain.py`, таблицы — в `models.py`, запросы — в `repository.py`, сценарии —
в `service.py`, HTTP-контракты и маршруты — в `schemas.py` и `router.py`.
`__init__.py` объявляет только используемые межмодульные проекции в `__all__`. Сервис
получает фабрику транзакции: `integrations/groups.py` открывает одну async-сессию
для групп и карточек. Сервис использует собственный репозиторий, не ORM;
домен не знает о БД. В остальных областях старые слои сохраняются до
их поэтапной миграции по ADR-016.

### Карта кода

- `src/tutorflow/wiring/` собирает сервисы отдельных областей; `src/tutorflow/bootstrap.py` координирует их, не создавая отдельных транзакций для связанных действий.
- `tests/unit/<модуль>/` — доменные, прикладные и изолированные инфраструктурные проверки; `tests/integration/<модуль>/` — сценарии с PostgreSQL. `tests/unit/system/` и `tests/integration/system/` — общие гарантии.
- Общие фикстуры и тестовый сервер остаются в `tests/`. Для адресного запуска используйте, например, `uv run --locked pytest tests/unit/scheduling`.
- Схемы ошибок RFC 9457 используют общую ссылку в OpenAPI. CI проверяет обратную совместимость через oasdiff; локально: `python3 scripts/check-openapi-compat.py <предыдущая-схема.json>` (oasdiff v1.42.0 в PATH). Совместимость не означает, что допустимо удалять поля или менять права.

Полная команда `uv run --locked poe check` измеряет покрытие ветвей и длительность; отчёт `.artifacts/coverage/backend.json` сохраняется в CI. Быстрый запуск и адресные pytest остаются без инструмента покрытия.


### Локальные замеры производительности

```sh
uv run --locked poe benchmark --repeats 3 --output .artifacts/benchmark.json
uv run --locked poe benchmark --repeats 3 --postgres --output .artifacts/benchmark-pg.json
```

CPU-замеры используют синтетические данные: 1000 кандидатов расписания,
разное число занятых интервалов (в том числе намеренный худший случай),
валидацию TXT размером 5 МиБ и Argon2. Event-loop lag — максимальная
дополнительная задержка пробного таймера с периодом 5 мс, не latency HTTP.
Режим PostgreSQL создаёт временный Docker-контейнер и схему с миграциями;
при заданном TEST_IDENTITY_DATABASE_URL он отказывается запускаться.
HTTP-запросы идут через ASGITransport с тестовым Inbox, без реальных
отправок почты и SMS. Измеряются серии из 3/30/80 занятий, повторные чтения
и десять одновременных запросов одного преподавателя. Назначения работ
измеряются для 3/30/80 получателей и пяти материалов с общим файлом;
отдельно измеряется создание материала с 3 или 30 коллекциями.

JSON содержит отдельные повторы, SHA, признак незакоммиченных изменений,
версию Python и зависимости. Сравнивать только сопоставимые сценарии и
окружения без параллельной нагрузки. SQL-executions — вызовы событий
SQLAlchemy cursor, не число всех сетевых операций; время checkout —
удержание соединения, не время ожидания блокировки. Замеры не являются
production SLO и не задают произвольных временных порогов CI.
