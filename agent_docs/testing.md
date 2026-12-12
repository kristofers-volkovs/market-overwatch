# Testing

## Rules

- `make test` starts `db`, then runs `uv run pytest tests`. Tests run on host.
- Real PostgreSQL always. Never SQLite, never mocked database.
- No test contacts ss.lv or Discord. Ever. ss.lv HTTP faked with `httpx.MockTransport` (in scenarios, `FakeSslvSite`); Discord via mocked `Interaction` or, in scenarios, `FakeDiscordServer`; no gateway.
- Mock only boundary Protocols, never internal implementation details.
- Fixtures and tests fully typed; `make check` covers `tests/`, `scenarios/` and the root `conftest.py`. pytest-mock factories return `Any`: assign to annotated variable (`mock: AsyncMock = mocker.AsyncMock(spec=...)`) before returning.
- `pytest-asyncio` in auto mode, session-scoped loop: write `async def test_...`, no marker needed.

## Database Fixtures

`settings` and `head_revision` in the repository-root `conftest.py` (shared with `scenarios/`), the rest in `tests/conftest.py`:

| Fixture | Scope | Provides |
|---------|-------|----------|
| `settings` | session | `Settings(_env_file=None, ...)` from explicit values; only PostgreSQL host/port/user/password read from env/`.env`. Dummy Discord token — never a real one |
| `engine` | session | Drops leftover `market_overwatch_test`, creates it, async engine on it (`NullPool`), runs real migrations via `run_migrations`. At end: dispose engine, DROP database |
| `head_revision` | session | Alembic head revision id (`str`) read from migration scripts on disk |
| `connection` | function | One `AsyncConnection` with outer transaction begun; rolled back and closed after test |
| `session_factory` | function | `async_sessionmaker` bound to one connection inside an outer transaction — what services receive |
| `session` | function | `AsyncSession` from same factory, for direct repository/SQL use |

Row builders in `tests/conftest.py`, for repository and service tests alike, each adding one row through `session` and flushing (typed `Callable[..., Awaitable[...]]`, so mypy does not check their keywords), timestamps `FIXED_NOW`: `add_stored_target` (from a `ScanTarget`, `TARGET` by default), `add_stored_product`, `add_stored_snapshot`, `add_stored_scan` (`target=None` for a scan of no target), `add_stored_read`.

- Test database is `market_overwatch_test`. Development database never touched.
- Migrations exercised on every run — no `create_all`. `tests/db/test_run_migrations.py` checks they match the models (`compare_metadata` against `Base.metadata`).
- PostgreSQL unreachable → fixture fails telling reader to run `make run-db`.

## Isolation Contract

Per test: open connection, begin outer transaction, build `async_sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)`. After test: roll back outer transaction, close connection.

- Service code may call `commit()` freely — only releases a savepoint; nothing persists past the test.
- Tests may run in any order; no test sees another's rows.
- Never open sessions or connections that bypass these fixtures.

## Boundary Fakes

| Boundary | Fake |
|----------|------|
| ss.lv HTTP | `httpx.AsyncClient(transport=httpx.MockTransport(handler))` passed into real `SslvClient` (`tests/scrapers/sslv/`). Sleep and clock injected — tests never really sleep, retry waits included. Filtered scans: `FakeFilterSite` in `test_filtered_scan.py` plays the GET, POST, GET steps |
| `SslvClientProtocol` in scraper tests | `mocker.AsyncMock(spec=SslvClientProtocol)` returning saved pages |
| `ScraperProtocol`, `ScrapeNotifierProtocol` in service tests | `scraper_mock` (its `to_product` gives a `GenericProduct`, `product_class` gives `GenericProduct`), `notifier_mock` fixtures in `tests/app/conftest.py`; `scraper_registry` is a real `ScraperRegistry` on `scraper_mock`; `target_resolver` and `scan_queue` are real |
| Services built in `tests/app/conftest.py` | `scrape_service`; `target_scan_service` on real repositories and a fixed clock; `overwatch_service` on real repositories, the real queue and `target_scan_service_mock` (`AsyncMock(spec=TargetScanService)`, scans nothing) |
| Protocol deps in service tests | `mocker.AsyncMock(spec=<Protocol>)` (pytest-mock) |
| Database in service tests | Real — `session_factory` fixture |
| Discord | Call cog command callback directly with mocked `Interaction` (`tests/discord_bot/conftest.py`: `interaction`, and `new_interaction` building more of them; text channel, bot permissions to post) and mocked service returning fixed DTO (`overwatch_service_mock` there for `/overwatch`); the filter view's and the list view's callbacks likewise (`test_filter_view.py`, `test_overwatch_view.py`), a view's error path by calling its `on_error` directly; scenarios use `FakeDiscordServer` |

Parser tests run against saved ss.lv pages in `tests/scrapers/sslv/fixtures/` (`video_list.html`, `flats_list.html`, `video_detail.html`; `flats_detail.html`, one flat in `real-estate/flats/riga/centre`, saved 2026-12-12; `video_list_filtered.html`, price maximum 300 and condition `lietota` echoed, 33 rows; `video_list_filtered_empty.html`, price maximum 1, no rows; `search_list.html`, `search_empty.html`), never live pages; small inline HTML covers edge cases a saved page lacks. Save a fresh page when markup drifts. Before committing a detail page, strip `table.contacts_table` down to its `Vieta:` row, remove the `<script id="contacts_js">` tag (its per-ad URL carries the encoded contact data behind the phone reveal) and replace the ad description (the own text of `#msg_div_msg`) with synthetic text in the same markup (lines split by `<br>`); no real seller text, name or phone in the repository. Saved list pages keep each row's title link as served: the first ~75 characters of the ad's description.

`ScrapeService` and `OverwatchService` queue their scans on `ScanQueue`, which runs them in a background task. Service tests start a scrape, then `await wait_for_notification()` (`tests/app/conftest.py`): the notifier mock sets an event, the wait times out after 1 s, then re-arms. Never sleep a fixed time to wait for a queued scan: await an event the mock sets (`wait_for_notification`, or an `asyncio.Event` in a side effect, as `scan_reached` in `test_overwatch_service.py` sets one when a scan reaches `target_scan_service_mock`), or the queue's task itself, found by its name `SCAN_QUEUE_TASK_NAME`. The `scan_queue` fixture calls `close()` at teardown. `TargetScanService.scan_target` is awaited directly; it does not go through the queue.

## Scenario Tests

Cover what unit tests do not: real `build_app()`, migrations at start, command sync, command routing, real services on a real database, real `SslvClient` and parsers on saved pages, the reply payload, background channel messages.

- Live in top-level `scenarios/`, apart from `tests/`; never import from `tests`. `make scenarios` runs `uv run pytest scenarios`; `make test` and plain `uv run pytest` do not collect them.
- Single scenario: `uv run pytest scenarios/test_ping.py` (after `make run-db`).
- Fixtures `scenario_settings` and `app` live in `scenarios/harness/fixtures.py`, registered as a plugin by the root `conftest.py`.
- The harness's own tests live in `tests/scenarios/test_harness.py` and run with `make test`.
- Never contact Discord: discord.py pointed at local `FakeDiscordServer`, `bot.login()` without the gateway.
- ss.lv is faked by `FakeSslvSite` (`harness/fake_sslv.py`), handed to `build_app` through its `sslv_transport` seam; the real `SslvClient`, `SslvScraper` and parsers run on top. `app.sslv.serve(url=, html=)`, `serve_prefix(url_prefix=, html=)`, `fail(url=, status_code=)`; `pause()` / `resume()` hold every request; `app.sslv.requests` records each request on arrival. `serve_filter(list_url=, html=)` plays `sslv_site.md` "Category Filters" for that list: `filter/` GET without a session it issued → new `PHPSESSID` and a redirect; a POST is recorded in `app.sslv.filter_posts` and stored only with such a session; then, with a session holding a form for that list, `filter/` answers `html` and `filter/pageN.html` the page served for that URL; any other `filter/` request (no stored form, or an unserved later page, as past ss.lv's last page) redirects to the list. Serving the unfiltered list page there makes the echo check fail. Unserved URLs answer 404. Serve pages from `tests/scrapers/sslv/fixtures/`, read by path through `harness/sslv_pages.py` (`read_fixture`, the video list and detail pages, the filtered list and search pages with their URLs, `fixture_list_rows` reading ad rows without the parser under test, `with_row_price` giving a saved list page with one ad's price changed, `DETAIL_DESCRIPTION` the detail page's description as scraped).
- Database `market_overwatch_scenario`: created and dropped per scenario, migrated by `build_app` itself.
- One test function per scenario. Docstring lists numbered prose steps; body has one `with step("..."):` block per step, so a failure names the step.
- Invoke with `app.discord.invoke(name, **options)` (as `USER_ID` from `harness/ids.py`; a name with a space, `"overwatch add"`, invokes that subcommand of a command group, refused with the synced subcommands named when there is none) → `Reply` (`type`, `content`, `ephemeral`, `payload`, `interaction_token`). Reply types are named in `harness/driver.py` (`MESSAGE_REPLY` 4, `DEFERRED_REPLY` 5, `UPDATE_MESSAGE_REPLY` 7, `MODAL_REPLY` 9). `/scrape` and `/overwatch add` defer (type 5): read what the reply became — filter prompt, refusal, started or added text — with `await app.discord.wait_for_original_response(reply=)` → `BotMessage` (`id`, `content`, `components`), as last edited: content or components an edit leaves out are kept, as Discord keeps them. `harness/scrape_command.py` holds `invoke_scrape` (both steps at once), the shared `/scrape` texts and CSV filenames (`SEARCH_CSV_FILENAME`), the expected CSV column lists (`COMMON_COLUMNS`, `VIDEO_CARD_COLUMNS`), `csv_rows` and `csv_header`. `harness/overwatch_command.py` holds `invoke_overwatch_add`, `invoke_overwatch_list`, the shared `/overwatch` texts, `table_counts` (rows of each table `/overwatch` writes); `harness/filter_prompt.py` the filter picks both commands share (`set_price_maximum`, to `PRICE_MAXIMUM`, `set_condition_used`, `add_price_and_condition`). Scenarios import shared helpers from `harness/`, never from each other.
- A type 4 reply that sends a new message with components (`/overwatch list`): `app.discord.message_sent(reply=)` → `BotMessage` to click on.
- Components: `click(message=, label=)`, `choose(message=, placeholder=, value=)` (value, else label), `submit_modal(message=, modal=, values=)` (one value per input, `modal` the type 9 reply that opened it); each → `Reply`. A type 7 reply edits the message in place: `message_from(reply=, previous=)` gives the message after it. Before a click the driver waits for every earlier interaction handler to finish: the fake answers before the bot reads the answer, and discord.py stores a sent view or modal only after reading it, so an immediate click would reach no view. Never click while a handler is held by a paused `FakeSslvSite`. The bot has View Channel, Send Messages and Attach Files in the scenario channel (`BOT_CHANNEL_PERMISSIONS` in `harness/driver.py`). Synced commands: `app.discord.registered_commands`. All bot requests: `app.server.requests`.
- Channel messages (the notifier's posts): `await app.discord.wait_for_channel_message()` → `ChannelMessage` (`content`, `files`: filename → bytes), the next one not yet returned; times out with a `ScenarioHarnessError`. `app.discord.channel_messages_posted`: how many the bot has posted in the scenario channel.
- `await app.wait_for_scans_to_end()` waits for the scan queue's task (`SCAN_QUEUE_TASK_NAME`, 5 s at most): after a scrape's channel message, since the fake records the message before the bot's send returns, and after an Add or `Scan N` before checking the tables, since a target scan posts nothing to wait for.
- Check state by SQL through `app.session_factory`, never through services.
- Bot uses a new Discord route → add it to `FakeDiscordServer`. Unknown routes fail the scenario.
- `Gateway latency` is always `unknown` (no gateway).
- `FakeDiscordServer` accepts any payload; a passing scenario does not prove Discord would accept it (length limits, embed shape, double responses).
- `invoke` returns at the first reply; an error raised after replying is not awaited. Work continuing after the reply is observed through the original response, later component replies and channel messages.

## Layout

Mirrors `src/`:

| Dir | Covers |
|-----|--------|
| `tests/configs/` | settings, exceptions |
| `tests/db/` | migrations, session isolation, models, repositories |
| `tests/products/` | product models |
| `tests/scrapers/sslv/` | client, parsers, URL rules, scraper; `fixtures/` for saved HTML |
| `tests/app/` | services, scan queue, listing, row comparison, stored rows (own `conftest.py` for services and scraper mocks) |
| `tests/discord_bot/` | cog callbacks, filter view, list view, notifier |
| `tests/scenarios/` | tests of the scenario harness (`test_harness.py`) |

Every test directory has `__init__.py`.

Scenarios sit outside `tests/`: `scenarios/test_*.py`, with `scenarios/harness/` holding the fake Discord, the fake ss.lv (`fake_sslv.py`), the driver, the scenario fixtures and the shared scenario helpers (`sslv_pages.py`, `scrape_command.py`, `overwatch_command.py`, `filter_prompt.py`).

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
- Client: each required `SslvClient` behaviour (URL guard, spacing, cookieless, status/content-type/redirect handling, retries).
- Scraper: `SslvScraper` over a mocked `SslvClientProtocol` serving saved pages: which URLs, in what order, page cap, a redirect after page 1 as the end of the list (on a filtered list, as a failure).
