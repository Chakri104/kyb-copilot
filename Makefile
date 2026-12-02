.PHONY: install dev test lint typecheck check up down

install:
	python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"

dev:
	.venv/bin/uvicorn kyb_copilot.api.main:app --reload

test:
	.venv/bin/pytest -q

lint:
	.venv/bin/ruff check . && .venv/bin/ruff format --check .

typecheck:
	.venv/bin/mypy src

check: lint typecheck test

up:
	docker compose up --build

down:
	docker compose down
