# Single-stage image. Small enough for a capstone, simple enough to read.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    POETRY_VERSION=1.8.4 \
    POETRY_VIRTUALENVS_CREATE=false

RUN pip install --no-cache-dir "poetry==${POETRY_VERSION}"

WORKDIR /app

# Dependencies first, so a code change does not re-resolve the whole tree.
COPY pyproject.toml poetry.lock* ./
RUN poetry install --no-root --no-interaction --no-ansi

COPY README.md ./
COPY src/ ./src/
COPY alembic/ ./alembic/
COPY alembic.ini .importlinter ./
RUN poetry install --only-root --no-interaction --no-ansi

EXPOSE 8080
CMD ["uvicorn", "deciguard.main:app", "--host", "0.0.0.0", "--port", "8080"]
