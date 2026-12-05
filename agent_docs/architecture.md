# Architecture

## Packages

All under `src/`.

| Package | Responsibility |
|---------|---------------|
| `__main__` | Entry point `main()`: `configure_logging`, build `Settings`, run event loop, top-level error guard |
| `composition` | Composition root `build_app()`: wires everything, owns resource lifetimes |
| `configs` | Configuration and the like, set up once and used throughout: `Settings`, `configure_logging`, `BaseAppError` and helpers. Imports nothing from `src` |
| `db` | PostgreSQL: engine + session factory, migrations, ORM models (`db/models/`), repositories (`db/repositories/`) |
| `products` | Source-neutral Pydantic models every scraper produces: `ListingRow`, `RawField`, `ScrapedProduct`. Imports nothing from `src` |
| `scrapers` | One subpackage per source site, plus what they share: `ScraperProtocol`, `ScanTarget`, `ListingPage` (`scrapers/protocols.py`), `ScraperError` |
| `scrapers/sslv` | ss.lv boundary: `SslvClient` (rate-gated, cookieless, retrying fetch), pure parsers (`list_parser`, `detail_parser`, `prices`), URL rules (`urls`: a pasted list URL resolves to its category's `sell/` list; robots-disallowed and malformed shapes are refused, see `sslv_site.md` "robots.txt"), `SslvScraper` implementing `ScraperProtocol` |
| `app` | Use cases. Only layer coordinating others. Owns sessions and commits. `StatusService`; `ScrapeService` (one background scrape at a time, every list page read before any detail page, each ad fetched once per scrape with a repeat counted under the skip reason `duplicate`, CSV via `csv_export`, result handed to a `ScrapeNotifierProtocol`). Returns Pydantic DTOs (`app/dto.py`) |
| `discord_bot` | Discord surface: `build_bot`, cogs in `discord_bot/cogs/` (`/ping`, `/scrape`), `ChannelNotifier` posting scrape results, message helpers (`formatting.py`). Calls injected services, formats DTOs |

Never rename `discord_bot` to `discord` — shadows the library.

## Dependency Tree

```
__main__     ->  composition  ->  everything
discord_bot  ->  app, configs
app          ->  db, scrapers, products, configs
db           ->  configs
scrapers     ->  products, configs
products     ->  (nothing inside src)
configs      ->  (nothing inside src)
```

- `db` and `scrapers` never import each other.
- `discord_bot` never imports `db` or `scrapers`.
- `products` sits below `db` and `scrapers`; it imports nothing from `src`.
- Only `composition` and `__main__` import from every package.
- Enforced by import-linter contracts (`layers` + `forbidden`) in `pyproject.toml` (`[tool.importlinter]`), run by `make check` and `make lint`. Never weaken the contract to make an import pass; move the code.
- Each package exports public names from `__init__.py` with `__all__`. Import from the package (`from src.scrapers.sslv import SslvClient`), not inner modules. Exception: `protocols` modules imported by full path (`from src.scrapers.protocols import ScraperProtocol`).

## Composition Root

`src.composition.build_app(*, settings, sslv_transport=None)` — single `@asynccontextmanager` factory. Stages, in order, each wrapped in `error_context("...")`:

1. `build_engine` → `wait_for_database` → `run_migrations` (to head, every start, host and Docker)
2. `build_session_factory` → `async_sessionmaker[AsyncSession]`
3. `build_http_client` (`httpx.AsyncClient`: User-Agent, gzip, `follow_redirects=False`, timeout) → `SslvClient` → `SslvScraper`
4. `ChannelNotifier` (unbound; `OverwatchBot` binds it to itself)
5. Services: `StatusService`, `ScrapeService` (scraper, notifier, request delay)
6. `build_bot` with the services, the notifier and `DISCORD_GUILD_ID`

`sslv_transport` replaces the network under the HTTP client; only scenarios pass it.

Yields `App` (frozen dataclass: `bot`, `settings`, `sslv_client`). On exit: `ScrapeService.close()` (cancels a running scrape before the HTTP client goes), closes HTTP client, disposes engine.

No module-level `settings`, service, client or repository singletons. No import-time side effects anywhere.

## Entry Point

`src.__main__.main()` (`make run`, `python -m src`, script `market-overwatch`):

1. `configure_logging(level=BOOTSTRAP_LOGGING_LEVEL)` (`INFO`); build `Settings()` inside `error_context("loading settings")`; `configure_logging(level=settings.LOGGING_LEVEL)`.
2. `asyncio.run(...)` a coroutine that enters `build_app(settings=settings)` and runs the bot.
3. Top-level guard: any `Exception` → `handle_error` + `sys.exit(1)`; `KeyboardInterrupt` exits quietly.

## Dependency Injection

- Boundary dependencies injected into constructors typed as Protocols: `ScrapeService` takes `ScraperProtocol` and `ScrapeNotifierProtocol`; `SslvScraper` takes `SslvClientProtocol`; repositories likewise.
- `session_factory` is concrete `async_sessionmaker[AsyncSession]`, not a Protocol.
- All constructor args keyword-only. Stored as double-underscore attributes.
- Services built once, in `build_app`. Cogs receive services as keyword-only constructor args; never build their own, never import `composition`.
- Clocks a test must control are constructor args with real defaults (`ScrapeService(now=..., monotonic=...)`, `SslvClient(sleep=..., clock=...)`).
- Pure parsing/mapping functions imported directly, never injected.

## Schema-First Boundaries

- **ss.lv → `scrapers/sslv`:** raw HTML never leaves `scrapers/sslv`; parser-local models `ParsedListing` and `ParsedDetail` stay inside it.
- **`scrapers` → `app`:** `ListingPage` (with `ListingRow`s), `ScanTarget`, `ScrapedProduct`; parsers return Pydantic models or primitives (`parse_price` returns a `NamedTuple`, `parse_total_pages` an `int`). Errors cross as `ScraperError` (`SslvError` is a subclass); `app` catches `ScraperError`, never `SslvError`. Around the list read and each detail fetch `ScrapeService` catches any `Exception`: one odd page becomes an error line (`Type: text`), not a failed scrape. Conversion to ORM objects (when added) happens in `app` (only layer seeing both `scrapers` and `db`).
- **Repository boundary:** ORM objects + `AsyncSession` → PostgreSQL rows; session opened per operation by service.
- **`app` → `discord_bot`:** Pydantic DTOs from `app/dto.py` (`StatusReport`, `ScrapeStarted`, `ScanStats`, `CsvFile`). Errors cross as `src.app.exceptions` (`InvalidScrapeUrlError`, `ScrapeAlreadyRunningError`). ORM objects, sessions and `products` models never leave `app`.
- Primitive values (ad IDs, URLs, counts) may cross any boundary. Cogs pass primitives or request DTOs into service methods.

## Protocol Placement

- **Boundary packages** use a dedicated `protocols.py`, owned by provider: `db/repositories/protocols.py`, `scrapers/protocols.py` (`ScraperProtocol`), `scrapers/sslv/protocols.py` (`SslvClientProtocol`).
- **Consumer-owned exception:** Protocols for things living above `app` go in `app/protocols.py` — dependency tree forbids `app` importing `discord_bot`. `ScrapeNotifierProtocol` there is implemented by `discord_bot.ChannelNotifier`.
- **Lightweight utility Protocols** co-locate with their implementation.

## Discord Surface

- Cog command = call service, format DTO, reply. No logic, sessions, ORM, or HTTP in cogs.
- Commands answer anyone who can see them; there is no user check. Who can see them is set in Discord (`DISCORD_GUILD_ID`, Public Bot off).
- `/scrape` first checks the bot's permissions in the channel (`interaction.app_permissions`): Send Messages (Send Messages in Threads when the channel is a thread) and Attach Files. If any is missing it replies ephemerally `I cannot post the CSV here: missing permission {names}.` and starts nothing; the interaction reply itself needs no permission, the later channel post does. Only then the service.
- Commands that can fail handle errors at cog edge: known `src.app.exceptions` get their own short message; any other `Exception` → `handle_error` and a generic one. Replies ephemeral. Never send tracebacks or internals to Discord. `/ping` needs none — `StatusService.get_status` never raises.
- Background results are channel messages, not interaction replies: `/scrape` replies at once with `ScrapeStarted`; `ChannelNotifier` later posts the summary (and the CSV attachment, if any products) in the channel the command came from, or a failure line when the service's own code failed. If posting the summary with its CSV fails, the service logs it and posts the summary once more without the file, with `csv_attach_failed=True` adding the line `The CSV could not be attached. See the log.`; a failed post is never reported as a failed scrape.
- Messages naming a URL (the started reply, channel posts) are sent with `suppress_embeds=True`; a target URL is cut to `MAX_TARGET_URL_LENGTH` by `shorten` (`discord_bot/formatting.py`) so the message stays under 2000 characters.
- Slash commands sync to `DISCORD_GUILD_ID` when set (instant), globally otherwise.

## Change-Placement Guide

| Change | Where it goes |
|--------|--------------|
| New ss.lv page type / parser | Pure function module in `scrapers/sslv/` returning `products` models or a parser-local Pydantic model; saved page in `tests/scrapers/sslv/fixtures/`. Read `sslv_site.md` first |
| New ss.lv fetch behaviour | `SslvClient` in `scrapers/sslv/client.py`; update `SslvClientProtocol`. What the scraper fetches and in what order: `SslvScraper` in `scrapers/sslv/scraper.py` |
| New store / source site | Subpackage `scrapers/<store>/` with a class implementing `ScraperProtocol` and its errors subclassing `ScraperError`; produces `products` models; wired in `build_app`. `ScrapeService` takes exactly one scraper; choosing a scraper per URL does not exist (see Not Decided) |
| New shared product field | `products/models.py`; every scraper fills it |
| New ORM model + migration | New module in `db/models/`, import it in `db/models/__init__.py`, then `make migrations title="..."`; review generated file |
| New repository | Module in `db/repositories/`, extend `BaseRepository[T]` (add `base.py` with first repository), Protocol in `db/repositories/protocols.py` |
| New service | Module in `app/`; Protocols + `session_factory` keyword-only; DTOs in `app/dto.py`; wire in `build_app` |
| New slash command / cog | Command on existing cog or new module in `discord_bot/cogs/`, registered in `OverwatchBot.setup_hook` (`discord_bot/bot.py`); calls a service |
| New runtime config knob | Field on `Settings` in `configs/settings.py` + `.env.template` (+ compose `environment:` if host and container differ) |
| New outbound Discord message | Protocol in `app/protocols.py`, implemented in `discord_bot` (like `ChannelNotifier`), injected into service by `build_app` |
| New error type | `BaseAppError` subclass in owning package's `exceptions.py` |
| New wiring step | `build_app` in `composition.py`, wrapped in `error_context` |
| New scheduled job / crawl loop | Not decided; ask the owner |

## Not Decided

Ask the owner before adding any of: alert rules, multi-store routing (choosing a scraper per URL).

Not built yet but decided in `docs/superpowers/specs/` (build from the chunk's spec, do not ask again): database schema and domain models (chunks 3 and 4), scheduler and scan cadence and depth (chunk 6). Raw HTML is never stored (overview).
