FROM python:3.14-slim
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy \
    PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
ARG UV_GROUPS=""
RUN uv sync --locked --no-default-groups $UV_GROUPS
COPY contracts contracts
COPY adapter adapter
COPY api api
RUN useradd --system --uid 10001 app
USER app
