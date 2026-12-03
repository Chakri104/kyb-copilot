.PHONY: install dev test test-unit lint typecheck check up down db migrate ingest parse index ask report eval eval-agent dashboard judge-check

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

# usage: make ingest C="00445790 12485364"
ingest:
	.venv/bin/python -m kyb_copilot.ingest $(C)

# usage: make parse [C="00445790"]  (no C = all unparsed documents)
parse:
	.venv/bin/python -m kyb_copilot.parse $(C)

# usage: make ask C=00445790 Q="What are the principal risks?"
ask:
	.venv/bin/python -m kyb_copilot.ask $(C) "$(Q)" --sources

# usage: make report C=12485364 [FOCUS="Has ownership changed?"]
report:
	.venv/bin/python -m kyb_copilot.report $(C) $(if $(FOCUS),--focus "$(FOCUS)")

# usage: make index [C="00445790"] [ARGS=--reindex]
index:
	.venv/bin/python -m kyb_copilot.index $(C) $(ARGS)

# usage: make eval [ARGS="--cases fin-01,na-01 --reps 1"]
eval:
	.venv/bin/python -m evals.ask.run --reps 2 $(ARGS)

# usage: make eval-agent [ARGS="--variant v3 --cases bakery-report"]
eval-agent:
	.venv/bin/python -m evals.agent.run --reps 2 $(ARGS)

# Rebuild docs/dashboard.html from saved eval results and traces (no API calls)
dashboard:
	.venv/bin/python -m evals.dashboard

judge-check:
	.venv/bin/python -m evals.ask.judge_check

lint:
	.venv/bin/ruff check . && .venv/bin/ruff format --check .

typecheck:
	.venv/bin/mypy src

check: lint typecheck test

up:
	docker compose up --build

down:
	docker compose down
