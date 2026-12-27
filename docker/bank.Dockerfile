# The bank is another company's system: its image has none of our code.
FROM python:3.14-slim
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy \
    PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY adapter/rust_core/pyproject.toml adapter/rust_core/
RUN uv sync --locked --only-group bank
COPY external_bank external_bank
RUN useradd --system --uid 10001 app && install -d -o app /data
USER app
CMD ["uvicorn", "--factory", "external_bank.main:app_from_env", "--host", "0.0.0.0", "--port", "8001", "--no-access-log"]
