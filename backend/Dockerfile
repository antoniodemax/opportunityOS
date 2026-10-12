# Opportunity OS backend image (api, worker and the one-shot migrate step share it).
# Base images are pinned to exact tags; digests (tag@sha256) are pinned below and recorded in docs/PROGRESS.md (T02 evidence).
# Dependencies come only from uv.lock (uv sync --frozen --no-dev). No secrets are baked in:
# every setting arrives through the runtime environment (compose.yaml / host secret store).

FROM ghcr.io/astral-sh/uv:0.12.3@sha256:2d890623d310b57771ce840f0da5eed5fc6d657da05ffaa45d82797b53fa3abc AS uv

FROM python:3.12.13-slim-bookworm@sha256:4766d8b510c428e595d74b9cc5bbb2fae8e26316fffb4adc89908d79aacd58a2 AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3.12 \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project

FROM python:3.12.13-slim-bookworm@sha256:4766d8b510c428e595d74b9cc5bbb2fae8e26316fffb4adc89908d79aacd58a2 AS runtime
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app
COPY --from=build /opt/venv /opt/venv
WORKDIR /app
# Code is owned by root and read-only for the runtime user.
COPY app ./app
# P1-T03: the migrate step runs `alembic upgrade head`; the api reads the shipped head for /readyz.
COPY alembic.ini ./alembic.ini
COPY migrations ./migrations
# P1-T09: policy drafts (hashed by migration 0003) and the common-password list.
COPY data ./data
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
USER app:app
EXPOSE 8000
# No HEALTHCHECK here: the worker and migrate services reuse this image and do not serve HTTP.
# The api healthcheck lives in compose.yaml.
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
