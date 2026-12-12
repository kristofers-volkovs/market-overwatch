# Architecture

## Packages

All under `src/`.

| Package | Responsibility |
|---------|---------------|
| `__main__` | Entry point `main()`: `configure_logging`, build `Settings`, run event loop, top-level error guard |
| `composition` | Composition root `build_app()`: wires everything, owns resource lifetimes |
| `configs` | Configuration and the like, set up once and used throughout: `Settings`, `configure_logging`, `BaseAppError` and helpers. Imports nothing from `src` |
| `db` | PostgreSQL: engine + session factory, migrations, ORM models (`db/models/`), repositories (`db/repositories/`) |
| `products` | Source-neutral Pydantic models every scraper produces: `ListingRow`, `RawField`, `ScrapedProduct`; filter models `FilterField`, `FilterChoice`, `FilterKind`, `FilterValue` (`products/filters.py`; a filter `key` is opaque above the scraper); typed products `Product` (common fields, `posted_at` and `location` among them, plus `raw_fields`; `typed_field_names()`), `GenericProduct` (fallback), `VideoCard`, `Flat` (`products/typed.py`; every typed field optional, no source format). Imports nothing from `src` |
| `scrapers` | One subpackage per source site, plus what they share: `ScraperProtocol` (`to_product` types a `ScrapedProduct` by its own category), `ScanTarget` (with `search` and `filters`), `ListingPage` (`scrapers/protocols.py`), `ScraperError` |
| `scrapers/sslv` | ss.lv boundary: `SslvClient` (rate-gated, retrying fetch, cookieless; `session()` gives one filtered scan's listing its own cookies), pure parsers (`list_parser`, `detail_parser`, `prices`, `filter_form`: fields, POST data, echo check), URL rules (`urls`: a pasted list URL resolves to its category's `sell/` list, search words to a `search-result/sell/?q=` URL; robots-disallowed and malformed shapes are refused, see `sslv_site.md` "robots.txt"), the one scheme, host and origin (`origin`), the mapping to typed products (`product_mapping`: `CATEGORY_MAPPERS`, category path to pure mapping function, longest whole-segment prefix of the product's own `category_path`, `map_generic` without a match; raw fields read by key, never by label), `SslvScraper` implementing `ScraperProtocol` (`to_product`: a mapping function that raises is logged and the product comes back generic). The only place that knows field names (`topt[8]`), `tdo_N` keys, `q`, `search-result` and `filter/` |
| `app` | Use cases. Only layer coordinating others. Owns sessions and commits. `StatusService`; `ScrapeService` (`describe_filters` for the filter message; one background scrape at a time, every list page read before any detail page, each ad fetched once per scrape with a repeat counted under the skip reason `duplicate`, then typed through `ScraperRegistry`, CSV via `csv_export`, result handed to a `ScrapeNotifierProtocol`); `ScraperRegistry` (`scraper_registry.py`: scrapers by `source`, `to_product` on the one that made the product, `UnknownSourceError` for none); `csv_export` (common columns, then raw label columns when every product is generic, else only the typed fields every class present has, so a generic product in a mix leaves common columns only); `filter_input` (the owner's filter input to `FilterValue`s, typed text matched against long option lists). Returns Pydantic DTOs (`app/dto.py`) |
| `discord_bot` | Discord surface: `build_bot`, cogs in `discord_bot/cogs/` (`/ping`, `/scrape`), the filter message `FilterPrompt` (`filter_view.py`), `ChannelNotifier` posting scrape results, message helpers (`formatting.py`). Calls injected services, formats DTOs |

Never rename `discord_bot` to `discord` — shadows the library.

## Dependency Tree

```
__main__     ->  composition  ->  everything
discord_bot  ->  app, products, configs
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
3. `build_http_client` (`httpx.AsyncClient`: User-Agent, gzip, `follow_redirects=False`, timeout) → `SslvClient` → `SslvScraper` → `ScraperRegistry` (that one scraper)
4. `ChannelNotifier` (unbound; `OverwatchBot` binds it to itself)
5. Services: `StatusService`, `ScrapeService` (scraper, scraper registry, notifier, request delay)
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

- Boundary dependencies injected into constructors typed as Protocols: `ScrapeService` takes `ScraperProtocol` and `ScrapeNotifierProtocol` (and the concrete `ScraperRegistry`, which holds `ScraperProtocol`s); `SslvScraper` takes `SslvClientProtocol`; repositories likewise.
- `session_factory` is concrete `async_sessionmaker[AsyncSession]`, not a Protocol.
- All constructor args keyword-only. Stored as double-underscore attributes.
- Services built once, in `build_app`. Cogs receive services as keyword-only constructor args; never build their own, never import `composition`.
- Clocks a test must control are constructor args with real defaults (`ScrapeService(now=..., monotonic=...)`, `SslvClient(sleep=..., clock=...)`).
- Pure parsing/mapping functions imported directly, never injected.

## Schema-First Boundaries

- **ss.lv → `scrapers/sslv`:** raw HTML never leaves `scrapers/sslv`; parser-local models `ParsedListing` and `ParsedDetail` stay inside it.
- **`scrapers` → `app`:** `ListingPage` (with `ListingRow`s), `ScanTarget`, `ScrapedProduct`, a typed `Product` from `to_product`; parsers return Pydantic models or primitives (`parse_price` returns a `NamedTuple`, `parse_total_pages` an `int`). Errors cross as `ScraperError` (`SslvError` is a subclass); `app` catches `ScraperError`, never `SslvError`. Around the list read and each detail fetch and its typing `ScrapeService` catches any `Exception` (`UnknownSourceError` included): one odd page becomes an error line (`Type: text`), not a failed scrape. Conversion to ORM objects (when added) happens in `app` (only layer seeing both `scrapers` and `db`).
- **Repository boundary:** ORM objects + `AsyncSession` → PostgreSQL rows; session opened per operation by service.
- **`app` → `discord_bot`:** Pydantic DTOs from `app/dto.py` (`StatusReport`, `ScrapeStarted`, `ScanStats`, `CsvFile`, `FilterForm`, `ChoiceMatch`). Errors cross as `src.app.exceptions` (`InvalidScrapeTargetError`, `ScrapeAlreadyRunningError`, `FilterFormError`, `FilterInputError`). ORM objects and sessions never leave `app`; of the `products` models only the filter models cross (`FilterField` inside `FilterForm`, `FilterValue` back into `start_scrape`), because the filter message reads them and `discord_bot` may not import `scrapers`. `ScrapedProduct`, `Product` and `ListingRow` never leave `app`.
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
- `/scrape` takes `url`, `search` (both optional, at least one) and `pages`. After the permission check it defers (ephemeral) and asks `ScrapeService.describe_filters`; a running scrape is refused there, before any filter message. A bad target replies `Cannot scrape that URL: {reason}` (`Cannot scrape that: {reason}` without a url); a form that cannot be read (a category page without `#filter_frm` included) replies `Could not read the filters for that category. See the log.` and starts nothing. If Start fails because the scraper refuses the picked filters (`FilterFormError` from `start_scrape`), the message is edited to `Could not apply those filters. See the log.` instead; both are logged. A search, or a category whose form has no filter fields, has no filters (`describe_filters` gives `[]`) and starts at once; any other category edits the deferred reply into the filter message.
- Filter message (`FilterPrompt`, a `discord.ui.View`, 15 min timeout): "Add filter" select (first 25 fields, warning logged above that), Clear, a confirm button whose label and `on_confirm` callback the caller passes (`/scrape`: Start), Cancel. Per field kind: `range_text` a min/max modal; `text`, and `choice` with more than 25 options, a one-input modal (matched by `filter_input.match_choice`); `choice` a dropdown view with Back; `range_choice` two dropdowns with Set and Back, each offering only the first 25 options (warning logged). Bad input (`FilterInputError`, text starting with the field label) is a separate ephemeral reply; the message is unchanged. Setting a field again replaces it.
- Background results are channel messages, not interaction replies: `/scrape` replies at once with `ScrapeStarted`; `ChannelNotifier` later posts the summary (and the CSV attachment, if any products) in the channel the command came from, or a failure line when the service's own code failed. If posting the summary with its CSV fails, the service logs it and posts the summary once more without the file, with `csv_attach_failed=True` adding the line `The CSV could not be attached. See the log.`; a failed post is never reported as a failed scrape.
- Channel posts and the started text sent by a button are sent with `suppress_embeds=True`. A deferred reply is edited with `edit_original_response`, which cannot suppress embeds, so every ss.lv URL in the ephemeral replies is wrapped in `<...>` (`link_without_preview`) on both paths. A target URL is cut to `MAX_TARGET_URL_LENGTH` by `shorten` (`discord_bot/formatting.py`), and the search words and the joined filter lines each to `MAX_SEARCH_OR_FILTERS_LENGTH` (`search_and_filter_parts`, shared by the started text and the summary), so the message stays under 2000 characters.
- Slash commands sync to `DISCORD_GUILD_ID` when set (instant), globally otherwise.

## Change-Placement Guide

| Change | Where it goes |
|--------|--------------|
| New ss.lv page type / parser | Pure function module in `scrapers/sslv/` returning `products` models or a parser-local Pydantic model; saved page in `tests/scrapers/sslv/fixtures/`. Read `sslv_site.md` first |
| New ss.lv fetch behaviour | `SslvClient` in `scrapers/sslv/client.py`; update `SslvClientProtocol` (`SslvSessionProtocol` for session requests). What the scraper fetches and in what order: `SslvScraper` in `scrapers/sslv/scraper.py` |
| New filter field kind | `FilterKind` in `products/filters.py`; ss.lv shape to kind in `scrapers/sslv/filter_form.py` (read, POST data, echo); input rules in `app/filter_input.py`; its input component in `FilterPrompt.field_picked` (`discord_bot/filter_view.py`) |
| New store / source site | Subpackage `scrapers/<store>/` with a class implementing `ScraperProtocol` (its own mapping table for `to_product`) and its errors subclassing `ScraperError`; produces `products` models; wired in `build_app` and added to the `ScraperRegistry`. `ScrapeService` scans with exactly one scraper, the registry serves only `to_product`; choosing a scraper per URL does not exist (see Not Decided) |
| New shared product field | Raw: `ScrapedProduct` in `products/models.py`. Typed: `Product` in `products/typed.py`, filled by every scraper's mapping (`common_fields` in `scrapers/sslv/product_mapping.py`), and a CSV column in `COMMON_COLUMNS` (`app/csv_export.py`) |
| New typed product class | `Product` subclass in `products/typed.py` (class-level `product_type`, `product_category`; every field optional), exported from `products`; no migration |
| New tracked category | Mapping function and a `CATEGORY_MAPPERS` row in `scrapers/sslv/product_mapping.py`; its `tdo_N` keys in `sslv_site.md`; a saved detail page for its tests |
| New ORM model + migration | New module in `db/models/`, import it in `db/models/__init__.py`, then `make migrations title="..."`; review generated file |
| New repository | Module in `db/repositories/`, extend `BaseRepository[T]` (add `base.py` with first repository), Protocol in `db/repositories/protocols.py` |
| New service | Module in `app/`; Protocols + `session_factory` keyword-only; DTOs in `app/dto.py`; wire in `build_app` |
| New slash command / cog | Command on existing cog or new module in `discord_bot/cogs/`, registered in `OverwatchBot.setup_hook` (`discord_bot/bot.py`); calls a service |
| New view (message with components) | Module in `discord_bot/`, like `filter_view.py`; state in the view, rules and matching in an `app` module; a reused view takes its final action as a callback (`FilterPrompt(on_confirm=...)`) |
| New runtime config knob | Field on `Settings` in `configs/settings.py` + `.env.template` (+ compose `environment:` if host and container differ) |
| New outbound Discord message | Protocol in `app/protocols.py`, implemented in `discord_bot` (like `ChannelNotifier`), injected into service by `build_app` |
| New error type | `BaseAppError` subclass in owning package's `exceptions.py` |
| New wiring step | `build_app` in `composition.py`, wrapped in `error_context` |
| New scheduled job / crawl loop | Not decided; ask the owner |

## Not Decided

Ask the owner before adding any of: alert rules, multi-store routing (choosing a scraper per URL).

Not built yet but decided in `docs/superpowers/specs/` (build from the chunk's spec, do not ask again): database schema (chunk 4), scheduler and scan cadence and depth (chunk 6). Raw HTML is never stored (overview).
