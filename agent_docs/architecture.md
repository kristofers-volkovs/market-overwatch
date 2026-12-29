# Architecture

## Packages

All under `src/`.

| Package | Responsibility |
|---------|---------------|
| `__main__` | Entry point `main()`: `configure_logging`, build `Settings`, run event loop, top-level error guard |
| `composition` | Composition root `build_app()`: wires everything, owns resource lifetimes |
| `configs` | Configuration and the like, set up once and used throughout: `Settings`, `configure_logging`, `BaseAppError` and helpers. Imports nothing from `src` |
| `db` | PostgreSQL: engine + session factory, migrations, ORM models (`db/models/`: `OverwatchTarget`, `StoredProduct` (table `products`; the name avoids `products.Product`), `Snapshot`, `Read`, `Scan` with the `StrEnum`s `ScanKind` and `ScanStatus`, stored as plain strings), repositories (`db/repositories/`: one per model on `BaseRepository`, Protocols in `protocols.py`). Stores raw data only: no product type, no typed value |
| `products` | Source-neutral Pydantic models every scraper produces: `ListingRow`, `RawField`, `ScrapedProduct`; filter models `FilterField`, `FilterChoice`, `FilterKind`, `FilterValue` (`products/filters.py`; a filter `key` is opaque above the scraper); typed products `Product` (common fields, `posted_at` and `location` among them, plus `raw_fields`; `typed_field_names()`), `GenericProduct` (fallback), `VideoCard`, `Flat` (`products/typed.py`; every typed field optional, no source format). Imports nothing from `src` |
| `scrapers` | One subpackage per source site, plus what they share: `ScraperProtocol` (`to_product` types a `ScrapedProduct` by its own category; `product_class(category_path=)` names the class it would give, `GenericProduct` when unmapped), `ScanTarget` (with `search` and `filters`), `ListingPage` (`scrapers/protocols.py`), `ScraperError` |
| `scrapers/sslv` | ss.lv boundary: `SpacedRequestSender` (`request_sender.py`: the one gate, spacing and retries of every request), `SslvClient` (fetch through it, cookieless; `session()` gives one filtered scan's listing an `SslvSession` with its own cookies, through the same gate), pure parsers (`list_parser`, `detail_parser`, `prices`, `filter_form`: fields, POST data, echo check), URL rules (`urls`: a pasted list URL resolves to its category's `sell/` list, search words to a `search-result/sell/?q=` URL; robots-disallowed and malformed shapes are refused, see `sslv_site.md` "robots.txt"), the one scheme, host and origin (`origin`), the mapping to typed products (`product_mapping`: `CATEGORY_MAPPINGS`, category path to product class and pure mapping function, longest whole-segment prefix of the product's own `category_path`, `GENERIC_MAPPING` without a match; raw fields read by key, never by label), `SslvScraper` implementing `ScraperProtocol` (`to_product`: a mapping function that raises is logged and the product comes back generic). The only place that knows field names (`topt[8]`), `tdo_N` keys, `q`, `search-result` and `filter/` |
| `app` | Use cases. Only layer coordinating others. Owns sessions and commits. `StatusService`; `ScanPool` (`scan_pool.py`: every scan, `/scrape` and target scans alike; at most `MAX_RUNNING_SCANS` (3) run at once, each a worker task named `SCAN_WORKER_TASK_NAME_PREFIX` + scan id, the others wait in the order asked; `submit(ScanRequest)` stores the row, gives 0 when the scan starts at once, else how many were asked for before it, and raises `ScanAlreadyQueuedError` for a target that has one; `scans` is what has not ended); `ActiveScan` and `ScanRequest` (`active_scan.py`: a scan from request to end, its activity text, counts and errors); `ScanRecorder` (`scan_recorder.py`: the `scans` row from `queued` to its final status, errors of a scan, the start and finish log lines, `interrupt_unended` at start); `ErrorService` (`error_service.py`: `save` logs an error and stores it with its trace under a UUID, never raising; a page of a scan's errors, one in full); `ScanReportService` (`scan_report_service.py`: unended scans from the pool's memory, ended ones from the database, 5 a page); `read_listing` (`listing.py`: up to the scan's page limit, at most `MAX_PAGES`, every list page before any detail page, each ad once per scan with a repeat counted under the skip reason `duplicate`; progress written after every page; a failed page is an error of the scan and ends the read, never raised); `ScanLabel` (`scan_label.py`: what a scan is of, stored in `scans.label`; `describe_label` names it by the product class its category has now); `paging.py` (`page_position`); `TargetResolver` (`target_resolver.py`: url and search to a `ScanTarget` with filters, and the filter form); `ScrapeService` (`read_filter_form` for the filter message; gives the pool the scrape, which stores no ads: `read_listing`, each ad fetched and typed through `ScraperRegistry`, CSV via `csv_export`, result handed to a `ScrapeNotifierProtocol`); `TargetScanService` (`target_scan_service.py`: one scan of one stored target: a read per ad and a snapshot only when `row_changed` (`row_change.py`) says the list row changed; stores the `ScrapedProduct` untyped, commits every ad together with the scan's progress); `OverwatchService` (`overwatch_service.py`: add, list, scan now, remove, and a target's CSV typed from stored snapshots); `ScraperRegistry` (`scraper_registry.py`: scrapers by `source`, `to_product` on the one that made the product, `product_class` by source and category path, `UnknownSourceError` for none); `clock.py` (`utc_now`, the services' default `now`); `stored_rows.py` (`scan_target_from_stored`, `scraped_from_stored`); `csv_export` (`build_products_csv` builds and names both CSVs; common columns, then raw label columns when every product is generic, else only the typed fields every class present has, so a generic product in a mix leaves common columns only); `filter_input` (the owner's filter input to `FilterValue`s, typed text matched against long option lists); `target_text` (a target's `filter_lines`, `filters_log_text` and `search_log_text`). Returns Pydantic DTOs (`app/dto.py`) |
| `discord_bot` | Discord surface: `build_bot`, cogs in `discord_bot/cogs/` (`/ping`, `/scrape`, the `/overwatch` group with `add` and `list`, the `/workers` group with `running` and `history`), the filter message `FilterPrompt` (`filter_view.py`), the button the views use (`callback_button.py`), `BoxView` (`box_view.py`: a layout of one box, its paging and how it is redrawn), the target list `OverwatchListView` and its question (`overwatch_view.py`), the scan lists `ScanListView` (`scan_view.py`), `ErrorListView` and `ErrorDetailsView` (`error_view.py`), how a list names a target (`target_text.py`), the answer to an unexpected error (`error_reply.py`), `ChannelNotifier` posting scrape results, message helpers (`formatting.py`), the posting permission check (`permissions.py`). Calls injected services, formats DTOs |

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
3. `build_http_client` (`httpx.AsyncClient`: User-Agent, gzip, `follow_redirects=False`, timeout) → `SslvClient` → `SslvScraper`
4. `ErrorService` → `ScanRecorder` → `ScanPool` (the one pool every service submits to), then `ScanRecorder.interrupt_unended()`: scans the last run left `queued` or `running` become `interrupted`
5. Services: `ScraperRegistry` (that one scraper), `TargetResolver`, repositories (stateless, one instance each), `TargetScanService`, `OverwatchService`, `StatusService`, `ChannelNotifier` (unbound; `OverwatchBot` binds it to itself), `ScrapeService`, `ScanReportService`
6. `build_bot` with the services, the notifier and `DISCORD_GUILD_ID`

`sslv_transport` replaces the network under the HTTP client; only scenarios pass it.

Yields `App` (frozen dataclass: `bot`, `settings`, `sslv_client`). On exit: `ScanPool.close()` (cancels the running scans and drops the waiting ones before the HTTP client goes), closes HTTP client, disposes engine.

No module-level `settings`, service, client or repository singletons. No import-time side effects anywhere.

## Entry Point

`src.__main__.main()` (`make run`, `python -m src`, script `market-overwatch`):

1. `configure_logging(level=BOOTSTRAP_LOGGING_LEVEL)` (`INFO`); build `Settings()` inside `error_context("loading settings")`; `configure_logging(level=settings.LOGGING_LEVEL)`.
2. `asyncio.run(...)` a coroutine that enters `build_app(settings=settings)` and runs the bot.
3. Top-level guard: any `Exception` → `handle_error` + `sys.exit(1)`; `KeyboardInterrupt` exits quietly.

## Dependency Injection

- Boundary dependencies injected into constructors typed as Protocols: `ScrapeService` takes `ScraperProtocol` and `ScrapeNotifierProtocol` (and the concrete `ScraperRegistry`, which holds `ScraperProtocol`s); `SslvScraper` takes `SslvClientProtocol`; `TargetScanService` and `OverwatchService` take repository Protocols. `ScanPool`, `ScanRecorder`, `ErrorService`, `TargetResolver`, `TargetScanService` (inside `OverwatchService`) are concrete app classes.
- `session_factory` is concrete `async_sessionmaker[AsyncSession]`, not a Protocol.
- All constructor args keyword-only. Stored as double-underscore attributes.
- Services built once, in `build_app`. Cogs receive services as keyword-only constructor args; never build their own, never import `composition`.
- Clocks a test must control are constructor args with real defaults (`ScanRecorder(now=..., monotonic=...)`, `ErrorService(now=...)`, `ScrapeService(now=...)`, `TargetScanService(now=...)`, `OverwatchService(now=...)`, `SslvClient(sleep=..., clock=...)`). Every stored timestamp comes from such a `now`; no server defaults.
- Pure parsing/mapping functions imported directly, never injected.

## Schema-First Boundaries

- **ss.lv → `scrapers/sslv`:** raw HTML never leaves `scrapers/sslv`; parser-local models `ParsedListing` and `ParsedDetail` stay inside it.
- **`scrapers` → `app`:** `ListingPage` (with `ListingRow`s), `ScanTarget`, `ScrapedProduct`, a typed `Product` from `to_product`; parsers return Pydantic models or primitives (`parse_price` returns a `NamedTuple`, `parse_total_pages` an `int`). Errors cross as `ScraperError` (`SslvError` is a subclass); `app` catches `ScraperError`, never `SslvError`. Around the list read (`read_listing`) and each ad, `ScrapeService` (fetch and typing) and `TargetScanService` (fetch; it stores the ad untyped) catch any `Exception` (`UnknownSourceError`, from typing, included): one odd page becomes an error line (`Type: text`), not a failed scan.
- **`scrapers` ↔ `db`, through `app`:** conversion happens in `app`, the only layer seeing both. `TargetScanService` builds `StoredProduct`, `Snapshot` (title, price, currency and `row_fields` from the list row; description and `raw_fields` from the detail page; pairs as `RawField.model_dump()`) and `Read` rows; `OverwatchService` builds the `OverwatchTarget` from the resolved `ScanTarget`. Back the other way, `scan_target_from_stored` turns a stored target into a `ScanTarget` with no scraper call, and `scraped_from_stored` a product with its latest snapshot into a `ScrapedProduct` (`scraped_at` the snapshot's `created_at`) that the CSV types through `ScraperRegistry`.
- **Repository boundary:** ORM objects + `AsyncSession` → PostgreSQL rows; session opened per operation by service.
- **`app` → `discord_bot`:** Pydantic DTOs from `app/dto.py` (`StatusReport`, `ScrapeStarted`, `ScrapeStats`, `CsvFile`, `FilterForm`, `OverwatchTargetAdded`, `OverwatchTargetPage` of `OverwatchTargetSummary`s, `TargetCsv`, `ScanPage` of `ScanSummary`s with a `DescribedTarget` and the `ScanStats` stored in `scans.stats`, `ErrorPage` of `ErrorSummary`s, `ErrorDetails`). The enums `ScanKind` and `ScanStatus` cross too, through `src.app`. Errors cross as `src.app.exceptions` (`InvalidScrapeTargetError`, `FilterFormError`, `FilterInputError`, `DuplicateTargetError`, `TargetNotFoundError`, `ScanAlreadyQueuedError`, `ErrorNotFoundError`). ORM objects and sessions never leave `app`; of the `products` models only the filter models cross (`FilterField` inside `FilterForm`, `FilterValue` back into `start_scrape` and `add_target`), because the filter message reads them and `discord_bot` may not import `scrapers`. `ScrapedProduct`, `Product` and `ListingRow` never leave `app`.
- Primitive values (ad IDs, URLs, counts) may cross any boundary. Cogs pass primitives or request DTOs into service methods.

## Protocol Placement

- **Boundary packages** use a dedicated `protocols.py`, owned by provider: `db/repositories/protocols.py`, `scrapers/protocols.py` (`ScraperProtocol`), `scrapers/sslv/protocols.py` (`SslvClientProtocol`).
- **Consumer-owned exception:** Protocols for things living above `app` go in `app/protocols.py` — dependency tree forbids `app` importing `discord_bot`. `ScrapeNotifierProtocol` there is implemented by `discord_bot.ChannelNotifier`.
- **Lightweight utility Protocols** co-locate with their implementation.

## Discord Surface

- Cog command = call service, format DTO, reply. No logic, sessions, ORM, or HTTP in cogs.
- Commands answer anyone who can see them; there is no user check. Who can see them is set in Discord (`DISCORD_GUILD_ID`, Public Bot off).
- `/scrape` and the list's "CSV" button first check the bot's permissions in the channel (`missing_posting_permissions_reply`, `discord_bot/permissions.py`, reading `interaction.app_permissions`): Send Messages (Send Messages in Threads when the channel is a thread) and Attach Files. If any is missing they reply ephemerally `I cannot post the CSV here: missing permission {names}.` and do nothing else; the interaction reply itself needs no permission, the later channel post does. Only then the service. `/overwatch add` posts nothing in the channel and has no check.
- Commands that can fail handle errors at cog edge: known `src.app.exceptions` get their own short message; any other `Exception` → `ErrorService.save` and a generic one. What a command raises past that reaches the tree's error handler (`OverwatchBot`), what a view or modal raises its `on_error`; both end in `answer_unexpected_error` (`error_reply.py`): saved, and answered `Something went wrong. See the log.`. Replies ephemeral. Never send tracebacks or internals to Discord unasked: only `/workers` shows them, when the owner presses "View".
- `/scrape` takes `url`, `search` (both optional, at least one) and `pages`. After the permission check it defers (ephemeral) and asks `ScrapeService.read_filter_form`; the filter message is shown even while a scan runs. A bad target replies `Cannot scrape that URL: {reason}` (`Cannot scrape that: {reason}` without a url); a form that cannot be read (a category page without `#filter_frm` included) replies `Could not read the filters for that category. See the log.` and starts nothing. If Start fails because the scraper refuses the picked filters (`FilterFormError` from `start_scrape`), the message is edited to `Could not apply those filters. See the log.` instead; both are saved. A search, or a category whose form has no filter fields, has no filters (`FilterForm.fields` is empty) and starts at once; any other category edits the deferred reply into the filter message. The scrape goes to the `ScanPool`: when it starts at once the reply is `Scrape started: ..., N page(s), about M min. ...`, with `, longer while K other scan(s) run` after the time when some do (they share the request spacing; `ScrapeStarted.other_scans_running`); when it has to wait it is `Scrape queued behind K scan(s): ..., N page(s). The CSV will be posted in this channel when its turn comes.`, with no estimate (`ScrapeStarted.scans_ahead`).
- `/overwatch add` takes `url` and `search` (no `pages`), defers (ephemeral) and asks `OverwatchService.read_filter_form`, then works as `/scrape` does with the confirm button "Add": no filters adds at once, else the filter message (`submit_or_prompt_for_filters`, `filter_view.py`, the tail both commands share after reading the form). Added: `Target added: {target}. A deep scan of up to 20 pages is queued; its data will be under /overwatch list.` (20 is `MAX_PAGES`) Both commands reply to errors through `target_error_reply` (`formatting.py`): an equal watched target `That target is already watched.`, the others as `/scrape`'s (a bad target reads `Cannot scrape that URL: ...`). The scan started by Add posts nothing; its result is in `/workers history`.
- `/overwatch list` replies ephemerally with `OverwatchListView` (15 min timeout), a `discord.ui.LayoutView`: the message is components only, without `content`, and cannot go back to plain text. One container: the heading, then 5 targets a page, each with its text and its own row of buttons, then what the buttons do and, with more than one page, `Page P of Q` with `◀ Previous` / `Next ▶`. A target's text (`target_text`): its name, whose category part links to ss.lv (no link for a URL over `MAX_LINKED_URL_LENGTH`), the category path, filters, saved ads, last scan as `<t:UNIX:f>` or `not finished yet`. The name is `category_name` (`scan_label.py`: from the product class, else the path below the top category, or the top category alone; the list shows `all of ss.lv` for an empty one), with a search the words as code, then `in name`. Search, category and filters are cut short to keep 5 targets under the 4000 characters and 40 components of a layout. Each button holds the target it was drawn for (bound with `functools.partial`), so a shifted list cannot hit another target. A failed press is answered `That target was removed.` for a target removed since, else as every unexpected error; as a followup when the press was already answered. No targets: `No overwatch targets. Add one with /overwatch add.`
  - 🔄: `Scan of {name} ({category path}; {filters}) queued.` (`, behind K other scan(s)` when it has to wait); `... already has a scan queued or running.` when the pool has it.
  - 🗑️: the message becomes the question, with the target's text and `Stop watching` / `Keep it`; the first marks it deleted and redraws the list (the page clamped), the second redraws it.
  - `CSV`: redraws the list at once, then posts `Overwatch CSV: {target} | products C` with the file in the channel (plus `R row(s) could not be built. See the log.` when rows were left out); with no products an ephemeral followup `... has no saved ads yet.`, or the `could not be built` line when every row was left out
- `/workers running` and `/workers history` reply ephemerally with `ScanListView`, 5 scans a page: named as the target list names them, then kind, activity and time (`Deep scan · fetching details 12/85 · 4m 12s`, or how and when it ended), then the counts once a page is read (a `/scrape` has only pages and ads). A scan with errors has a button with their number below it. `running` comes from the pool's memory and has "Refresh"; `history` from the database, the last to end first. Nothing to show: one line.
  - The errors button sends `ErrorListView` in a message of its own: type, short id and message of 5 errors a page, each with "View"; "Back" deletes that message. "View" puts `ErrorDetailsView` in its place: message, id, time and trace, the trace as an attached file above `MAX_SHOWN_TRACE_LENGTH`; "Back" there returns to the page of errors. Text of an error is drawn as code.
- A `BoxView` is never changed once shown. A redraw builds another view and puts it in its place (`replace_with`), so the buttons on the screen still work when Discord refuses the edit.
- Filter message (`FilterPrompt`, a `discord.ui.View`, 15 min timeout): "Add filter" select (first 25 fields, warning logged above that), Clear, a confirm button whose label and `submit_filters` callback the caller passes (`/scrape`: Start; `/overwatch add`: Add), Cancel. The heading ends in `, N page(s)` only when the caller passes `pages`; once confirmed, any further press answers the caller's `already_confirmed_reply` (`Already started.`, `Already added.`). Per field kind: `range_text` a min/max modal; `text`, and `choice` with more than 25 options, a one-input modal (matched by `filter_input.build_matched_choice_value`); `choice` a dropdown view with Back; `range_choice` two dropdowns with Set and Back, each offering only the first 25 options (warning logged). Bad input (`FilterInputError`, text starting with the field label) is a separate ephemeral reply, cut to `MAX_MESSAGE_LENGTH`; the message is unchanged. Setting a field again replaces it.
- Background results are channel messages, not interaction replies (a target scan has none): `/scrape` replies at once with `ScrapeStarted`; `ChannelNotifier` later posts the summary (and the CSV attachment, if any products) in the channel the command came from, or a failure line when the service's own code failed. If posting the summary with its CSV fails, the service logs it and posts the summary once more without the file, with `csv_attach_failed=True` adding the line `The CSV could not be attached. See the log.`; a failed post is never reported as a failed scrape.
- No message notifies anybody (`allowed_mentions` of the bot): texts repeat words from ads and searches.
- Channel posts and the started text sent by a button are sent with `suppress_embeds=True`. A deferred reply is edited with `edit_original_response`, which cannot suppress embeds, so every ss.lv URL in the replies of `/scrape` and `/overwatch add` is wrapped in `<...>` (`link_without_preview`) on both paths. A target URL is cut to `MAX_TARGET_URL_LENGTH` by `shorten` (`discord_bot/formatting.py`), and the search words and the joined filter lines each to `MAX_SEARCH_OR_FILTERS_LENGTH` (`search_and_filter_parts`, shared by the started text and the summary; `describe_target` puts the linked URL before them for the started, added and target CSV texts), so the message stays under 2000 characters.
- Slash commands sync to `DISCORD_GUILD_ID` when set (instant), globally otherwise.

## Change-Placement Guide

| Change | Where it goes |
|--------|--------------|
| New ss.lv page type / parser | Pure function module in `scrapers/sslv/` returning `products` models or a parser-local Pydantic model; saved page in `tests/scrapers/sslv/fixtures/`. Read `sslv_site.md` first |
| New ss.lv fetch behaviour | Spacing, retries, refused URLs: `SpacedRequestSender` in `scrapers/sslv/request_sender.py`. Cookies, what a response must be: `SslvClient` and `SslvSession` in `scrapers/sslv/client.py`; update `SslvClientProtocol` (`SslvSessionProtocol` for session requests). What the scraper fetches and in what order: `SslvScraper` in `scrapers/sslv/scraper.py` |
| New filter field kind | `FilterKind` in `products/filters.py`; ss.lv shape to kind in `scrapers/sslv/filter_form.py` (read, POST data, echo); input rules in `app/filter_input.py`; its input component in `FilterPrompt.open_field_input` (`discord_bot/filter_view.py`) |
| New store / source site | Subpackage `scrapers/<store>/` with a class implementing `ScraperProtocol` (its own mapping table for `to_product`) and its errors subclassing `ScraperError`; produces `products` models; wired in `build_app` and added to the `ScraperRegistry`. `ScrapeService`, `TargetResolver` and `TargetScanService` scan with exactly one scraper, the registry serves only `to_product` and `product_class`; choosing a scraper per URL does not exist (see Not Decided) |
| New shared product field | Raw: `ScrapedProduct` in `products/models.py`. Typed: `Product` in `products/typed.py`, filled by every scraper's mapping (`common_fields` in `scrapers/sslv/product_mapping.py`), and a CSV column in `COMMON_COLUMNS` (`app/csv_export.py`) |
| New typed product class | `Product` subclass in `products/typed.py` (class-level `product_type`, `product_category`; every field optional), exported from `products`; no migration |
| New tracked category | Mapping function and a `CATEGORY_MAPPINGS` row (its product class and that function) in `scrapers/sslv/product_mapping.py`; its `tdo_N` keys in `sslv_site.md`; a saved detail page for its tests |
| New ORM model + migration | New module in `db/models/`, import it in `db/models/__init__.py`, then `make migrations title="..."`; review generated file |
| New repository | Module in `db/repositories/`, extend `BaseRepository[T]` (`db/repositories/base.py`), Protocol extending `RepositoryProtocol[T]` in `db/repositories/protocols.py`, exported from `db/repositories/__init__.py` (`BaseRepository` is not: subclasses import it from `.base`) |
| New product, snapshot or read column | ORM model + migration; filled where `TargetScanService` builds the row; a raw value, never a typed one (typing happens when the CSV is built) |
| New scan statistic | `ScanStats` (`app/dto.py`) with a default, as older rows lack it; raised where it happens through `ScanStats.plus`, shown by `counts_line` (`discord_bot/scan_view.py`); stored in `scans.stats`, no migration |
| New place that catches an error | Inside a scan `ScanRecorder.save_error`, else `ErrorService.save`; never `handle_error` alone |
| When a seen product gets a new snapshot | `row_changed` in `app/row_change.py` |
| New kind of background scan | A `ScanRequest` with its `work`, submitted to the shared `ScanPool`; never its own task |
| New service | Module in `app/`; Protocols + `session_factory` keyword-only; DTOs in `app/dto.py`; wire in `build_app` |
| New slash command / cog | Command on existing cog or new module in `discord_bot/cogs/`, registered in `OverwatchBot.setup_hook` (`discord_bot/bot.py`); calls a service |
| New view (message with components) | Module in `discord_bot/`, like `filter_view.py` or, for a list or its details, a `BoxView` like `scan_view.py`; state in the view, a button acting on a stored row holds its id, rules and matching in an `app` module; a reused view takes its final action as a callback (`FilterPrompt(submit_filters=...)`) |
| New runtime config knob | Field on `Settings` in `configs/settings.py` + `.env.template` (+ compose `environment:` if host and container differ) |
| New outbound Discord message | Protocol in `app/protocols.py`, implemented in `discord_bot` (like `ChannelNotifier`), injected into service by `build_app` |
| New error type | `BaseAppError` subclass in owning package's `exceptions.py` |
| New wiring step | `build_app` in `composition.py`, wrapped in `error_context` |
| New scheduled job / crawl loop | Not decided; ask the owner |

## Not Decided

Ask the owner before adding any of: alert rules, multi-store routing (choosing a scraper per URL).

Not built yet but decided in `docs/superpowers/specs/` (build from the chunk's spec, do not ask again): worker pool, error storage and `/workers` (chunk 5), scheduler and scan cadence and depth (chunk 6), logs in the database (chunk 7). Raw HTML is never stored (overview).
