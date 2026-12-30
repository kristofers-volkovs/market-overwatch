PYTHON_PATHS := src tests scenarios pipeline conftest.py

.PHONY: run run-db stop-db check lint test browser scenarios review-pipeline discord-contract migrations build prod stop

MIGRATION_VERSIONS := src/db/migrations/versions

run:
	uv run python -m src

run-db:
	docker compose up -d --wait db

stop-db:
	docker compose stop db

check:
	uv run ruff check $(PYTHON_PATHS) --fix
	uv run ruff format $(PYTHON_PATHS)
	uv run mypy
	uv run lint-imports

lint:
	uv run ruff format --check $(PYTHON_PATHS)
	uv run ruff check $(PYTHON_PATHS)
	uv run mypy
	uv run lint-imports

test: run-db
	uv run pytest tests

browser:
	uv run playwright install chromium

scenarios: run-db
	uv run pytest scenarios

review-pipeline:
	uv run python -m pipeline

# The artifacts are emptied: messages of a renamed scenario would be sent too.
discord-contract:
	uv run python -m scenarios.discord_contract --check-settings
	rm -rf scenarios/artifacts
	$(MAKE) scenarios
	uv run python -m scenarios.discord_contract

migrations: run-db
	@test -n "$(title)" || { echo 'title is required: make migrations title="add listings table"' >&2; exit 1; }
	uv run alembic upgrade head
	uv run alembic revision --autogenerate --rev-id "$$(ls $(MIGRATION_VERSIONS) | awk -F_ '/^[0-9][0-9][0-9][0-9]_/ { n = $$1 + 0; if (n > max) max = n } END { printf "%04d", max + 1 }')" -m "$(title)"

build:
	docker compose build

prod:
	docker compose up -d --build

stop:
	docker compose down
