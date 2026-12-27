.PHONY: up test lint
up:
	docker compose up --build
test:
	docker compose --profile test run --rm --build tests
lint:
	uv run ruff check . && uv run ruff format --check .
