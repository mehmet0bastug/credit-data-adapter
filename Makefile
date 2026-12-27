.PHONY: up up-llm eval-llm test lint
LLM = LLM_BASE_URL=http://ollama:11434/v1 docker compose --profile llm
up:
	docker compose up --build
up-llm:
	$(LLM) up --build
eval-llm:
	$(LLM) up --detach --wait ollama
	$(LLM) run --rm ollama-model
	$(LLM) run --rm --build --no-deps worker python -m scripts.eval_llm
test:
	docker compose --profile test run --rm --build tests
lint:
	uv run ruff check . && uv run ruff format --check .
