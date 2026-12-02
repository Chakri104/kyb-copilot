.PHONY: install dev test test-unit lint typecheck check up down db migrate

install:
	python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"

dev:
	.venv/bin/uvicorn kyb_copilot.api.main:app --reload

test:
	.venv/bin/pytest -q

test-unit:
	.venv/bin/pytest -q -m "not integration"

db:
	docker compose up -d db

migrate:
	.venv/bin/python -m kyb_copilot.db migrate

lint:
	.venv/bin/ruff check . && .venv/bin/ruff format --check .

typecheck:
	.venv/bin/mypy src

check: lint typecheck test

up:
	docker compose up --build

down:
	docker compose down
