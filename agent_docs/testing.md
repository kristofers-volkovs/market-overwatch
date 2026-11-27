# Testing

## Rules

- `make test` starts `db`, then runs `uv run pytest`. Tests run on host.
- Real PostgreSQL always. Never SQLite, never mocked database.
- No test contacts ss.lv or Discord. Ever. ss.lv HTTP faked with `httpx.MockTransport`; Discord via mocked `Interaction`, no gateway.
- Mock only boundary Protocols, never internal implementation details.
- Fixtures and tests fully typed; `make check` covers `tests/`. pytest-mock factories return `Any`: assign to annotated variable (`mock: AsyncMock = mocker.AsyncMock(spec=...)`) before returning.
- `pytest-asyncio` in auto mode, session-scoped loop: write `async def test_...`, no marker needed.

## Database Fixtures

In `tests/conftest.py`:

| Fixture | Scope | Provides |
|---------|-------|----------|
| `settings` | session | `Settings(_env_file=None, ...)` from explicit values; only PostgreSQL host/port/user/password read from env/`.env`. Dummy Discord token — never a real one |
| `engine` | session | Drops leftover `market_overwatch_test`, creates it, async engine on it (`NullPool`), runs real migrations via `run_migrations`. At end: dispose engine, DROP database |
| `head_revision` | session | Alembic head revision id (`str`) read from migration scripts on disk |
| `connection` | function | One `AsyncConnection` with outer transaction begun; rolled back and closed after test |
| `session_factory` | function | `async_sessionmaker` bound to one connection inside an outer transaction — what services receive |
| `session` | function | `AsyncSession` from same factory, for direct repository/SQL use |

- Test database is `market_overwatch_test`. Development database never touched.
- Migrations exercised on every run — no `create_all`.
- PostgreSQL unreachable → fixture fails telling reader to run `make run-db`.

## Isolation Contract

Per test: open connection, begin outer transaction, build `async_sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)`. After test: roll back outer transaction, close connection.

- Service code may call `commit()` freely — only releases a savepoint; nothing persists past the test.
- Tests may run in any order; no test sees another's rows.
- Never open sessions or connections that bypass these fixtures.

## Boundary Fakes

| Boundary | Fake |
|----------|------|
| ss.lv HTTP | `httpx.AsyncClient(transport=httpx.MockTransport(handler))` passed into real `SslvClient` (`tests/sslv/`). Sleep injected/patched — tests never really sleep |
| Protocol deps in service tests | `mocker.AsyncMock(spec=<Protocol>)` (pytest-mock) |
| Database in service tests | Real — `session_factory` fixture |
| Discord | Call cog command callback directly with mocked `Interaction` and mocked service returning fixed DTO |

Parser tests (later) run against saved ss.lv pages in `tests/sslv/fixtures/`, never live pages. Save a fresh page when markup drifts.

## Layout

Mirrors `src/`:

| Dir | Covers |
|-----|--------|
| `tests/configs/` | settings, exceptions |
| `tests/db/` | migrations, session isolation, repositories |
| `tests/sslv/` | client, parsers; `fixtures/` for saved HTML |
| `tests/app/` | services (own `conftest.py` for service builders) |
| `tests/discord_bot/` | cog callbacks |

Every test directory has `__init__.py`.

## Naming

- File: `test_<function_or_method>.py` (`test_fetch.py`, `test_get_status.py`)
- Class: `Test<Thing>`
- Method: `test_<behaviour>` (`test_rejects_non_sslv_url`)

## Shared Builders

Shared builders are fixtures in nearest `conftest.py` — never copy-pasted `make_service` helpers across files. Service fixture takes `session_factory` plus `AsyncMock(spec=...)` boundary fixtures.

## What To Test

- Pure functions (parsers, mappers): input → output, edge cases from real saved pages.
- Services: behaviour through real database + mocked boundary Protocols.
- Repositories: against real database via `session`.
- Cogs: formatting of DTO into reply; error reply path once a command can fail.
- Client: each required `SslvClient` behaviour (URL guard, spacing, cookieless, status/content-type/redirect handling).
