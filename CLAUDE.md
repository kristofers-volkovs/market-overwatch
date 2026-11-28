# CLAUDE.md

## Project Overview

Market Overwatch: personal ss.lv classifieds watcher. Crawls listings, stores them in PostgreSQL, alerts through a Discord bot. Single user, runs via Docker Compose.

## Stack

Python 3.14, uv, asyncio, discord.py, httpx, SQLAlchemy 2 (async) + asyncpg + Alembic, PostgreSQL 17, pydantic + pydantic-settings, ruff, mypy, import-linter, pytest

## Commands

- `make run-db` — start PostgreSQL in Docker
- `make run` — run app on host (needs `run-db`)
- `make check` — lint-fix + format + type-check on `src/` and `tests/`, import contracts on `src`. Must pass before work done.
- `make test` — run test suite (starts db first)
- `make scenarios` — run whole-application scenario tests against a fake Discord (starts db first)
- `make migrations title="..."` — autogenerate migration; app applies pending migrations at start
- `make prod` — full stack (app + db) in Docker

## Architecture

Package `src` (the `src/` directory is the importable package; run with `python -m src`). Dependency direction, enforced by import-linter: `discord_bot` → `app` → `db` | `sslv` → `configs`.
Composition root: `src.composition.build_app()` — async context-managed factory wiring engine, migrations, sessions, ss.lv client, services, bot.
Entry point: `src.__main__.main()` — builds `Settings`, configures logging, runs the wired application, top-level error guard.
`app` is the only layer coordinating others. `discord_bot` sees only services and their DTOs.

## Agent Docs

Read all relevant agent docs before non-trivial work:

- `agent_docs/architecture.md` — packages, dependency rules, wiring, Protocols, where a change goes
- `agent_docs/conventions.md` — before writing code: models, settings, storage, repositories, exceptions, logging, style
- `agent_docs/testing.md` — before writing or changing tests
- `agent_docs/sslv_site.md` — before anything that fetches or parses ss.lv
