# Stage 1: the Rust core as a wheel. The final image contains no compiler.
FROM rust:1-slim AS core
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
WORKDIR /src
COPY adapter/rust_core .
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    --mount=type=cache,target=/src/target \
    --mount=type=cache,target=/root/.cache/uv \
    uv build --wheel --python 3.14 --out-dir /wheels

FROM python:3.14-slim
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy \
    PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY adapter/rust_core/pyproject.toml adapter/rust_core/
ARG UV_GROUPS=""
RUN uv sync --locked --no-default-groups $UV_GROUPS --no-install-package rust-core
COPY --from=core /wheels /wheels
RUN uv pip install --python /opt/venv --no-deps /wheels/*.whl
COPY contracts contracts
COPY adapter adapter
COPY api api
COPY scripts scripts
RUN useradd --system --uid 10001 app && install -d -o app /work
USER app
