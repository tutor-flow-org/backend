FROM ghcr.io/astral-sh/uv:0.12.7 AS uv
FROM python:3.12.14-slim
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev --no-editable
COPY migrations ./migrations
COPY alembic.ini .
CMD ["/app/.venv/bin/uvicorn", "tutorflow.main:app", "--host", "0.0.0.0", "--port", "8000"]
