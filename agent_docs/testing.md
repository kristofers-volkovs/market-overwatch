# Testing

## Rules

- `make test` starts `db`, then runs `uv run pytest tests`. Tests run on host.
- Real PostgreSQL always. Never SQLite, never mocked database.
- No test contacts ss.lv or Discord. Ever. ss.lv HTTP faked with `httpx.MockTransport` (in scenarios, `FakeSslvSite`); Discord via mocked `Interaction` or, in scenarios, `FakeDiscordServer`, a local server with its own gateway. `make discord-contract` does contact Discord; it is a command, not a test.
- Mock only boundary Protocols, never internal implementation details.
- Fixtures and tests fully typed; `make check` covers `tests/`, `scenarios/`, `pipeline/` and the root `conftest.py`. pytest-mock factories return `Any`: assign to annotated variable (`mock: AsyncMock = mocker.AsyncMock(spec=...)`) before returning.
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

Row builders in `tests/conftest.py`, for repository and service tests alike, each adding one row through `session` and flushing (typed `Callable[..., Awaitable[...]]`, so mypy does not check their keywords), timestamps `FIXED_NOW`: `add_stored_target` (from a `ScanTarget`, `TARGET` by default), `add_stored_product`, `add_stored_snapshot`, `add_stored_scan` (`target=None` for a scan of no target), `add_stored_error`, `add_stored_read`.

- Test database is `market_overwatch_test`. Development database never touched.
- Migrations exercised on every run — no `create_all`. `tests/db/test_run_migrations.py` checks they match the models (`compare_metadata` against `Base.metadata`).
- `scenarios/harness/database.py` makes and drops the throwaway databases of tests and scenarios. It refuses any name that does not end in `_test` or `_scenario`, before it connects.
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
| `ScraperProtocol`, `ScrapeNotifierProtocol` in service tests | `scraper_mock` (its `to_product` gives a `GenericProduct`), `notifier_mock` fixtures in `tests/app/conftest.py`; `scraper_registry` is a real `ScraperRegistry` on `scraper_mock`; `target_resolver` and `scan_pool` are real |
| Services built in `tests/app/conftest.py` | `error_service`, `settings_service` (loaded with the migration's defaults), `scan_recorder` (with `clock`, whose seconds pass only when a test moves them), `scan_pool`, `scan_report_service`, `scrape_service`; `target_scan_service` on real repositories and a fixed clock; `overwatch_service` on real repositories, the real pool and `target_scan_service_mock` (`AsyncMock(spec=TargetScanService)`, scans nothing) |
| Protocol deps in service tests | `mocker.AsyncMock(spec=<Protocol>)` (pytest-mock) |
| Database in service tests | Real — `session_factory` fixture |
| Discord | Call cog command callback directly with mocked `Interaction` (`tests/discord_bot/conftest.py`: `interaction`, and `new_interaction` building more of them; text channel, bot permissions to post) and mocked service returning fixed DTO (`overwatch_service_mock` there for `/overwatch`); the filter view's and the list view's callbacks likewise (`test_filter_view.py`, `test_overwatch_view.py`), a view's error path by calling its `on_error` directly; scenarios use `FakeDiscordServer` |

Parser tests run against saved ss.lv pages in `tests/scrapers/sslv/fixtures/` (`video_list.html`, `flats_list.html`, `video_detail.html`; `flats_detail.html`, one flat in `real-estate/flats/riga/centre`, saved 2026-12-12; `video_list_filtered.html`, price maximum 300 and condition `lietota` echoed, 33 rows; `video_list_filtered_empty.html`, price maximum 1, no rows; `search_list.html`, `search_empty.html`), never live pages; small inline HTML covers edge cases a saved page lacks. Save a fresh page when markup drifts. Before committing a detail page, strip `table.contacts_table` down to its `Vieta:` row, remove the `<script id="contacts_js">` tag (its per-ad URL carries the encoded contact data behind the phone reveal) and replace the ad description (the own text of `#msg_div_msg`) with synthetic text in the same markup (lines split by `<br>`); no real seller text, name or phone in the repository. Saved list pages keep each row's title link as served: the first ~75 characters of the ad's description.

`ScrapeService` and `OverwatchService` give their scans to `ScanPool`, which runs them in background tasks. Service tests start a scrape, then `await wait_for_notification()` (`tests/app/conftest.py`): the notifier mock sets an event, the wait times out after 1 s, then re-arms. Never sleep a fixed time to wait for a scan: await an event the mock sets (`wait_for_notification`, or `scan_reached` in `test_overwatch_service.py`), or `wait_for_scans_to_end()` (`scenarios/harness/scan_workers.py`, for tests and scenarios), which says nothing of how they went: the pool catches what a scan raises, so look at the scan's row and its errors. The `scan_pool` fixture closes the pool at teardown. A target scan is tested through the pool too (`scan` in `test_scan_stored_target.py`).

All sessions of an app test share one connection, so the `session_factory` there gives them one at a time. The test's own `session` stays outside that: do not use it while a scan is writing. A test that asks for scans without looking at their rows overrides `scan_recorder` with `scan_recorder_mock`, which stores nothing.

## Scenario Tests

Cover what unit tests do not: real `build_app()`, migrations at start, command sync, the gateway connection, command routing, real services on a real database, real `SslvClient` and parsers on saved pages, and what the owner sees and clicks. The bot connects to a local fake Discord; a headless Chromium (Playwright) opens the look-alike page that fake serves, and the scenario types, clicks and reads there as the owner does.

**Before calling work done, open the screenshots of every scenario you touched, in `scenarios/artifacts/<test name>/`, and tell the owner what you saw in them.** A passing scenario checks texts and state only; nothing else looks at the page.

### Running

- `make browser` once, to install Chromium. Without it the scenarios fail and say so.
- `make scenarios` runs `uv run pytest scenarios`, about 35 s. A single one: `uv run pytest scenarios/test_ping.py` (after `make run-db`). `make test` and plain `uv run pytest` do not collect them.
- `tests/scenarios/` holds the harness's tests that need no page. They run with `make test`, which never starts a browser. Those that need the page are in `scenarios/test_look_alike.py`.
- `tests/scenarios/` and `scenarios/` share the database `market_overwatch_scenario`, dropped and created anew by every boot: never run the two at the same time, so never `make test` beside `make scenarios`. `uv run pytest tests --ignore=tests/scenarios` may run beside either.
- `make discord-contract` is the one check that contacts Discord. No test runs it. It empties `scenarios/artifacts/`, runs the scenarios, then posts to a real channel over the REST API, without notification: one message for each rule a channel message can break and whose answer `rules.py` knows, and each distinct message the scenarios recorded. It compares Discord's answers with the fake's and deletes at once whatever was accepted. It needs `DISCORD_CONTRACT_CHANNEL_ID` in `.env` and posts only in a channel whose name ends in `spam-1`. A difference ends it with exit code 1: correct `rules.py`, `state.py` or `server.py` with its test and mark it `Observed <date>`. It cannot check modals, reply deadlines or second replies.

### Recording one

`uv run pytest scenarios/test_ping.py --record-video=ping.webm` records that one scenario, slowed down, with each step's title and each action named (`scenarios/harness/video.py`). `make review-pipeline` does this for the pull request. A long scenario takes over a minute this way; keep the file below 10 MB, GitHub's limit.

### Writing one

One test function per scenario in `scenarios/test_*.py`, taking the fixture `app` (`ScenarioApp`: the real application and the page, booted fresh). The docstring lists numbered prose steps; the body has one `async with app.step("1. ..."):` per step, so a failure names its step.

```python
async with app.step("2. a maximum that is no number is refused, the prompt unchanged"):
    await prompt.choose(placeholder="Add filter", option="Cena")
    refused = await app.owner.submit_modal(values={"Maximum": "abc"})
    assert refused.ephemeral
    assert await refused.text() == "Cena: whole numbers only"
```

- Assert on the page what the owner sees; take exact payloads, CSV bytes and synced commands from `app.server`; check state by SQL through `app.session_factory`, never through services.
- No fixed sleeps. Every action waits for the bot's answer and for the page to show it.
- Import shared helpers from `scenarios/harness/`, never from `tests` or from another scenario.

`app.owner` is the owner at the page (`DiscordOwner`, `harness/discord/owner.py`). What cannot be done raises `ScenarioHarnessError` at once and lists what is there.

| Call | Does |
|------|------|
| `command("overwatch add", url=...)` | types the command, a subcommand by its full name; returns the `ShownMessage` it ended up in, a deferred reply once it is filled |
| `command_menu(typed="/")` | the commands offered: name → description |
| `submit_modal(values={label: text})` | fills the open modal and submits it; returns the message answered with |
| `modal_title()` | title of the open modal, `None` without one |
| `next_channel_message()` | the next message the bot sent by itself, each returned once |
| `next_follow_up()` | the next message sent as a follow-up to an interaction, each returned once; one that fills a deferred reply is that reply |

`ShownMessage` is one message; every read gives its latest state.

| Member | Gives |
|--------|-------|
| `await text()` | what the page shows, marks of link previews and attachments included |
| `content`, `ephemeral`, `files` (name → bytes), `id` | what the bot sent, from the server |
| `await wait_until_deleted()` | returns once the bot has deleted it and the page no longer shows it |
| `texts` | the texts of a layout (a message of components only, as `/overwatch list`), from the server; its `content` is empty |
| `callback_type` | how the bot answered the action that returned this message |
| `await buttons()`, `options(placeholder=)`, `has_components()` | the buttons (`ShownButton`: label, disabled; the label of an icon is its emoji), the labels a select offers, whether there are any |
| `click(label=, below=)`, `choose(placeholder=, option=)` | acts; returns the message the bot answered with, or this one when it was edited, only acknowledged, or a modal opened. `below` names a text of a layout when several buttons have the label: only the row right after that text counts |

- An action returns a message whether the bot edited or sent one. Where the bot must edit, say so: `require_edited_in_place(message=, answer=)`, or `click_to_redraw(message=, label=)`, which clicks and also checks that the callback was type 7 (both in `redraw.py`). The returned message's `callback_type` is how the bot answered that action.
- Picking the option a select still shows is an error: Discord is assumed to send nothing then (`discord_client.md` "Selects"). Pick another one first, as `add_price_and_condition` does.
- A scan that sends no channel message (`/overwatch add`, 🔄 in the list): `await app.wait_for_scans_to_end()` before checking the tables. Also after a scrape's channel message, since the page shows it before the scan has ended.
- The scheduler runs in every scenario, waking every 30 s as in real use. It adds nothing by itself: a new target's first scan is asked for at once, and the next is an hour away. A scenario about it overrides the fixture `seconds_between_scheduler_wakes`, moves `scans.started_at` back by SQL and waits for ss.lv to be asked (`hold`), as `test_settings.py` does.
- Shared helpers: `ephemeral_command.py` (`run_ephemeral`, for a command answered at once), `scrape_command.py` (`run_scrape`, texts, CSV columns, `csv_rows`, `csv_header`), `overwatch_command.py` (`run_overwatch_add`, `run_overwatch_list`, `table_counts`), and for both commands `filter_prompt.py` (the filter picks) and `redraw.py` (`click_to_redraw`; `require_redrawn` for an answer you already have).

### Words

One word per thing, in the code, the errors and here:

| Word | Means |
|------|-------|
| **action** | what the owner does at the page: a command, click, pick or submit; named in the error when it fails |
| **interaction** | what an action sends the bot |
| **reply** | the bot's first response to an interaction, due within 3 seconds; `callback_type` is its kind |
| **answer** | the message an action returns: the one the reply made or edited, else the one acted on. In the fake Discord and the contract check: what a request gets back |
| **deferred reply** | a reply that shows "thinking" until the bot fills it |
| **acknowledged** | a click or pick replied to with type 6: nothing changes on the page |
| **follow-up** | a later message for the same interaction |
| **channel message** | one the bot sends by itself, not for an interaction |
| **redraw** | the reply edits the message acted on, at once (type 7) |
| **refusal** | Discord turns a request down |
| **problem** | whatever goes wrong at the fake Discord, refusals included; fails the scenario unless expected |
| **stored** / **recorded** | as Discord has a message after its own changes / noted by the harness for a later check |

### What a scenario leaves

In `scenarios/artifacts/<test name>/`, ignored by git and emptied when that scenario starts again:

- `<NN>-<step title>.png` after every step, also a failed one, with the newest message in view. A step that changes an older message may not show it.
- `messages.json`: every message request the fake accepted with its answer. `make discord-contract` sends these.

### What fails a scenario besides its asserts

- **A problem at the fake Discord:** a request Discord would refuse, an interaction not answered within 3 seconds, a second reply, an unknown route, message field, component or callback type, and whatever the page cannot draw. An action under way fails at once and names it; otherwise the teardown does. A scenario that wants one wraps the action in `with app.server.expecting_problem(match="..."):`, a regular expression; no matching problem is an error too.
- **An error raised in a button, select or modal callback**, before or after it answered: `callback of <view>: <error>`, a problem like those above, so `expecting_problem` takes it too; for an error after the answer, also `await wait_for_handlers()` (`harness/app.py`) inside the block, since the action returns at the answer. Left out are a request Discord refused, which is a problem already, and a view with an `on_error` of its own, as every view of the bot has: there the bot answers the owner, with a follow-up if it had answered before (`next_follow_up()`).
- **An interaction handler still running 5 seconds after the last step.**
- **A bot that stopped by itself.**

An error a command raised is logged by the bot, recorded in `app.command_errors` and added to the text of a failed action. By itself it fails nothing.

### The fakes

- `FakeDiscordServer` (`harness/discord/server.py`): REST routes, gateway, page and state on one local port. discord.py's REST and gateway addresses are patched to it (`harness/discord_py.py`, which holds all that depends on how discord.py works inside), nothing in `src/` knows. `rules.py` holds Discord's limits, each marked documented, observed or assumed; `MessageStore` (`state.py`) creates and edits messages by them. The bot uses a new route or field → add it there; never let the fake guess.
- The page (`harness/discord/page/`) imitates the client. Each behaviour is a row in `discord_client.md` with how sure it is; change both together. What only the real client can show is in `docs/discord_manual_pass.md`, which the owner runs after a chunk that changes what Discord shows.
- `FakeSslvSite` (`harness/fake_sslv.py`), handed to `build_app` through its `sslv_transport` seam; the real `SslvClient`, `SslvScraper` and parsers run on top. `app.sslv.serve(url=, html=)`, `serve_prefix(url_prefix=, html=)`, `fail(url=, status_code=)`; `hold(url=)` stops at one page until its `release()`, `requested` telling that it was asked for; `pause()` / `resume()` hold every request (a command that reads a filter form stays "thinking" meanwhile, and `command` gives up after 10 s); `app.sslv.requests` records each request on arrival, `requested(since=)` gives them as (method, URL). Unserved URLs answer 404.
- `serve_filter(list_url=, html=)` plays `sslv_site.md` "Category Filters" for that list: `filter/` GET without a session it issued → new `PHPSESSID` and a redirect; a POST is recorded in `app.sslv.filter_posts` and stored only with such a session; then, with a session holding a form for that list, `filter/` answers `html` and `filter/pageN.html` the page served for that URL; any other `filter/` request (no stored form, or an unserved later page, as past ss.lv's last page) redirects to the list. Serving the unfiltered list page there makes the echo check fail.
- Pages come from `tests/scrapers/sslv/fixtures/`, read by path through `harness/sslv_pages.py`: `read_fixture`, the video list and detail pages, the filtered list and search pages with their URLs, `fixture_list_rows` (ad rows without the parser under test), `with_row_price` (a saved list page with one ad's price changed), `DETAIL_DESCRIPTION`.

### Testing the harness

Fixtures are in `scenarios/harness/fixtures.py`, a plugin the root `conftest.py` registers: `scenario_settings`, `browser` (one per run), `artifacts_directory`, `seconds_between_scheduler_wakes`, `app`, and `booted_app` (`BootedApp`: everything but the page and steps) for tests without a browser, which talk to the bot with `app.server.interact(...)`. The context managers behind them, `run_booted_app` and `run_scenario_app` (`harness/app.py`), take a shorter deadline. Tests of the harness in `scenarios/` name their steps with `named_step("1. ...")` (`harness/steps.py`), which takes no screenshot, and override `artifacts_directory`, so that their messages never reach `make discord-contract`. A test that needs the bot to do something it does not do gives it to an `/act` command: `sync_cog(bot=app.bot, cog=ActCog(act=...))` (`harness/throwaway_commands.py`).

## Layout

Mirrors `src/`:

| Dir | Covers |
|-----|--------|
| `tests/configs/` | settings, exceptions |
| `tests/db/` | migrations, session isolation, models, repositories |
| `tests/products/` | product models |
| `tests/scrapers/sslv/` | client, parsers, URL rules, scraper; `fixtures/` for saved HTML |
| `tests/app/` | services, scan pool, recorder and scheduler, settings, saved errors, saved log records and their cleaning, listing, row comparison, stored rows (own `conftest.py` for services and scraper mocks) |
| `tests/discord_bot/` | cog callbacks, filter view, list views, error views, settings, notifier |
| `tests/pipeline/` | the review pipeline on a throwaway git repository, reviewers and `gh` faked |
| `tests/scenarios/` | the scenario harness without a browser: boot, steps and ss.lv fake (`test_harness.py`), fake Discord (`test_fake_discord.py`), its rules (`test_discord_rules.py`), `make discord-contract` against a mock (`test_discord_contract.py`) |

Every test directory has `__init__.py`.

Scenarios sit outside `tests/`: `scenarios/test_*.py`, with `scenarios/harness/` holding the fake Discord and its page (`discord/`), the fake ss.lv (`fake_sslv.py`), the boot (`app.py`), the throwaway databases (`database.py`), the patches of discord.py (`discord_py.py`), the browser, the steps, the fixtures and the shared scenario helpers. `scenarios/discord_contract.py` is `make discord-contract`.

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
