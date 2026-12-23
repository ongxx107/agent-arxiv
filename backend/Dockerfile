# syntax=docker/dockerfile:1

# ---- deps: production dependencies only -----------------------------------
FROM python:3.13-slim AS deps

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/opt/venv/bin:$PATH" \
    FASTEMBED_CACHE_PATH=/opt/models

COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /bin/uv

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

# ---- dev: adds pytest + ruff; source is bind-mounted by compose -----------
FROM deps AS dev
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen
CMD ["pytest", "-q"]

# ---- runtime: self-contained image for api / worker / migrate -------------
FROM deps AS runtime

# Bake the embedding model in so the first search does not wait on a download
# and the containers run without outbound network access.
ARG EMBEDDING_MODEL=BAAI/bge-small-en-v1.5
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('${EMBEDDING_MODEL}')"

COPY alembic.ini ./
COPY alembic ./alembic
COPY seed ./seed
COPY app ./app

RUN useradd --create-home --uid 1000 app && chown -R app:app /opt/models
USER app

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
