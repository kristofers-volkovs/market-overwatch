# Architecture

## Packages

All under `src/`.

| Package | Responsibility |
|---------|---------------|
| `__main__` | Entry point `main()`: `configure_logging`, build `Settings`, run event loop, top-level error guard |
| `composition` | Composition root `build_app()`: wires everything, owns resource lifetimes |
| `configs` | Configuration and the like, set up once and used throughout: `Settings`, `configure_logging`, `BaseAppError` and helpers. Imports nothing from `src` |
| `db` | PostgreSQL: engine + session factory, migrations, ORM models (`db/models/`), repositories (`db/repositories/`) |
| `sslv` | ss.lv boundary: `SslvClient` (rate-gated, cookieless fetch). Pure parsers go here later |
| `app` | Use cases. Only layer coordinating others. Owns sessions and commits. Returns Pydantic DTOs (`app/dto.py`) |
| `discord_bot` | Discord surface: `build_bot`, cogs in `discord_bot/cogs/`. Calls injected services, formats DTOs |

Never rename `discord_bot` to `discord` — shadows the library.

## Dependency Tree

```
__main__     ->  composition  ->  everything
discord_bot  ->  app, configs
app          ->  db, sslv, configs
db           ->  configs
sslv         ->  configs
configs      ->  (nothing inside src)
```

- `db` and `sslv` never import each other.
- `discord_bot` never imports `db` or `sslv`.
- Only `composition` and `__main__` import from every package.
- Enforced by import-linter contracts (`layers` + `forbidden`) in `pyproject.toml` (`[tool.importlinter]`), run by `make check` and `make lint`. Never weaken the contract to make an import pass; move the code.
- Each package exports public names from `__init__.py` with `__all__`. Import from the package (`from src.sslv import SslvClient`), not inner modules. Exception: `protocols` modules imported by full path (`from src.sslv.protocols import SslvClientProtocol`).

## Composition Root

`src.composition.build_app(*, settings)` — single `@asynccontextmanager` factory. Stages, in order, each wrapped in `error_context("...")`:

1. `build_engine` → `wait_for_database` → `run_migrations` (to head, every start, host and Docker)
2. `build_session_factory` → `async_sessionmaker[AsyncSession]`
3. `httpx.AsyncClient` (User-Agent, gzip, `follow_redirects=False`, timeout) → `SslvClient`
4. Services
5. `build_bot` with the services

Yields `App` (frozen dataclass: `bot`, `settings`, `sslv_client`). On exit closes HTTP client, disposes engine.

No module-level `settings`, service, client or repository singletons. No import-time side effects anywhere.

## Entry Point

`src.__main__.main()` (`make run`, `python -m src`, script `market-overwatch`):

1. `configure_logging(level=BOOTSTRAP_LOGGING_LEVEL)` (`INFO`); build `Settings()` inside `error_context("loading settings")`; `configure_logging(level=settings.LOGGING_LEVEL)`.
2. `asyncio.run(...)` a coroutine that enters `build_app(settings=settings)` and runs the bot.
3. Top-level guard: any `Exception` → `handle_error` + `sys.exit(1)`; `KeyboardInterrupt` exits quietly.

## Dependency Injection

- Boundary dependencies (repositories, `SslvClientProtocol`, future notifier) injected into service constructors typed as Protocols.
- `session_factory` is concrete `async_sessionmaker[AsyncSession]`, not a Protocol.
- All constructor args keyword-only. Stored as double-underscore attributes.
- Services built once, in `build_app`. Cogs receive services as keyword-only constructor args; never build their own, never import `composition`.
- Pure parsing/mapping functions imported directly, never injected.

## Schema-First Boundaries

- **ss.lv → `sslv`:** parsers (later) return Pydantic models; raw HTML never leaves `sslv`.
- **`sslv` → `app`:** Pydantic models or primitives. Conversion to ORM objects happens in `app` (only layer seeing both `sslv` and `db`).
- **Repository boundary:** ORM objects + `AsyncSession` → PostgreSQL rows; session opened per operation by service.
- **`app` → `discord_bot`:** Pydantic DTOs from `app/dto.py` (e.g. `StatusReport`). ORM objects and sessions never leave `app`.
- Primitive values (ad IDs, URLs, counts) may cross any boundary. Cogs pass primitives or request DTOs into service methods.

## Protocol Placement

- **Boundary packages** use a dedicated `protocols.py`, owned by provider: `db/repositories/protocols.py`, `sslv/protocols.py`.
- **Consumer-owned exception:** Protocols for things living above `app` (e.g. a `Notifier` implemented in `discord_bot`) go in `app/protocols.py` — dependency tree forbids `app` importing `discord_bot`.
- **Lightweight utility Protocols** co-locate with their implementation.

## Discord Surface

- Cog command = call service, format DTO, reply. No logic, sessions, ORM, or HTTP in cogs.
- Commands that can fail handle errors at cog edge: any `Exception` → `handle_error`; reply with short ephemeral message. Never send tracebacks or internals to Discord. `/ping` needs none — `StatusService.get_status` never raises.
- Slash commands sync to `DISCORD_GUILD_ID` when set (instant), globally otherwise.

## Change-Placement Guide

| Change | Where it goes |
|--------|--------------|
| New ss.lv page type / parser | Pure function module in `sslv/` + Pydantic row model; saved page in `tests/sslv/fixtures/`. Read `sslv_site.md` first |
| New ss.lv fetch behaviour | `SslvClient` in `sslv/client.py`; update `SslvClientProtocol` |
| New ORM model + migration | New module in `db/models/`, import it in `db/models/__init__.py`, then `make migrations title="..."`; review generated file |
| New repository | Module in `db/repositories/`, extend `BaseRepository[T]` (add `base.py` with first repository), Protocol in `db/repositories/protocols.py` |
| New service | Module in `app/`; Protocols + `session_factory` keyword-only; DTOs in `app/dto.py`; wire in `build_app` |
| New slash command / cog | Command on existing cog or new module in `discord_bot/cogs/`, registered in `OverwatchBot.setup_hook` (`discord_bot/bot.py`); calls a service |
| New runtime config knob | Field on `Settings` in `configs/settings.py` + `.env.template` (+ compose `environment:` if host and container differ) |
| New outbound Discord message | Protocol in `app/protocols.py`, implemented in `discord_bot`, injected into service by `build_app` |
| New error type | `BaseAppError` subclass in owning package's `exceptions.py` |
| New wiring step | `build_app` in `composition.py`, wrapped in `error_context` |
| New scheduled job / crawl loop | Not decided; ask the owner |

## Not Decided

Ask the owner before adding any of: database schema / domain models, HTML parser library, scheduler, crawl cadence and depth, alert rules, Discord commands beyond `/ping`, raw HTML retention, CSV export.
