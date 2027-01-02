# AGENTS.md

## Project Overview

Market Overwatch: personal ss.lv classifieds watcher driven by a Discord bot. `/scrape` reads an ss.lv category, narrowed by filters picked in a Discord message, or an ss.lv search, in the background and posts the ads as a CSV in the channel, with typed columns where the category is mapped; it stores no ads. `/overwatch` names targets to watch: each scan of one stores products, snapshots (a new one only when the list row changed) and reads in PostgreSQL, migrated at start; `/overwatch list` scans, removes or gives the CSV of a target. Up to three scans run at once in a pool `/scrape` shares, each with its row in `scans` and its errors saved; `/workers running` and `/workers history` show them. A scheduler queues a shallow scan (page 1) of every target each hour and a deep one each day; `/settings` changes both intervals and how many days the log is kept, which is also saved in `logs` (INFO and above), each line with its scan. Single user, runs via Docker Compose.

## Stack

Python 3.14, uv, asyncio, discord.py, httpx, selectolax, SQLAlchemy 2 (async) + asyncpg + Alembic, PostgreSQL 17, pydantic + pydantic-settings, ruff, mypy, import-linter, pytest, Playwright (scenarios)

## Commands

- `make run-db` — start PostgreSQL in Docker
- `make run` — run app on host (needs `run-db`)
- `make check` — lint-fix + format + type-check on `src/`, `tests/`, `scenarios/` and root `conftest.py`, import contracts on `src`. Must pass before work done.
- `make test` — run test suite in `tests/`, harness tests included (starts db first)
- `make browser` — install Chromium for the scenarios, once
- `make scenarios` — run whole-application scenario tests in `scenarios/`: a browser at a look-alike of Discord (starts db first; never beside `make test`). Look at the screenshots in `scenarios/artifacts/` after touching one.
- `make discord-contract` — run the scenarios, then compare the fake Discord's rules with real Discord; the only check that contacts it
- `review-pipeline` — installed for all projects, reads `review-pipeline.toml`: checks, two reviewers, merge check with risks, video, pull request. Only when the owner asks for the pipeline; read the skill `review-pipeline` first
- `make migrations title="..."` — autogenerate migration; app applies pending migrations at start
- `make prod` — full stack (app + db) in Docker

## Architecture

Package `src` (the `src/` directory is the importable package; run with `python -m src`). Dependency direction, enforced by import-linter: `discord_bot` → `app` → `db` | `scrapers` → `products` → `configs`.
Composition root: `src.composition.build_app()` — async context-managed factory wiring engine, migrations, sessions, ss.lv client and scraper, scan pool, error service, repositories, scrape notifier, services, bot.
Entry point: `src.__main__.main()` — builds `Settings`, configures logging, runs the wired application, top-level error guard.
`app` is the only layer coordinating others. `discord_bot` sees only services and their DTOs.

## Agent Docs

Read all relevant agent docs before non-trivial work:

- `agent_docs/architecture.md` — packages, dependency rules, wiring, Protocols, where a change goes
- `agent_docs/conventions.md` — before writing code: models, settings, storage, repositories, exceptions, logging, style
- `agent_docs/testing.md` — before writing or changing tests
- `agent_docs/ux_guide.md` — before designing or changing anything people see and click, messages and button texts included
- `agent_docs/sslv_site.md` — before anything that fetches or parses ss.lv
- `agent_docs/review_notes.md` — what the review pipeline tells the reviewers about this project; once the bot is in real use, change what it says of users and stored data, what not to raise, and what blocks
- `agent_docs/discord_client.md` — before changing the look-alike page, or relying on how the Discord client behaves
