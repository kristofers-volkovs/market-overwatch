# Chunk 1: scrape to CSV

Read `2026-11-28-00-overview-design.md` first. Site behaviour is in `agent_docs/sslv_site.md`.

## Intent

Prove the riskiest part first: fetching and parsing ss.lv. At the end the owner types `/scrape` with a category URL and gets a CSV of the ads in the channel. Nothing is written to the database in this chunk.

## Goals

- A scraper Protocol that the rest of the app uses, with ss.lv as its first implementation.
- List page and detail page parsers for ss.lv.
- Retries on top of the existing rate gate.
- `/scrape url pages`, posting a CSV. (Changed 2026-12-05: the owner check was removed; commands answer anyone who can see them.)

## Non-goals

Filters, search, typed product classes, any database table, the worker pool, live stats in Discord. These are chunks 2 to 5. Build nothing for them beyond what is listed here.

## Anti-goals

- ss.lv labels, selectors, `tdo` numbers or URL rules appearing outside the ss.lv package.
- A row dropped silently. Every skipped row is counted with a reason.
- Personal data (anything in `table.contacts_table` except the location row) leaving the parser. (Changed 2026-12-05: the owner decided the ad description is read and carried to the CSV. Was: "anything in `table.contacts_table` except the location row, or the ad description".)

## Approaches

1. **Vertical slice per chunk (picked).** Each chunk adds one visible ability through Discord. Scraping comes first with a CSV as its only output.
2. Layer by layer (scraping, then DB, then cron, as first planned). Rejected: the database chunk would have nothing the owner could check from Discord.
3. One large design and one build. Rejected: the owner wants to launch and check after every small step.

## Design

### Packages

```
src/products/          new, generic, imports only configs
src/scrapers/          new, holds the Protocol and one package per store
src/scrapers/sslv/     the existing src/sslv moved here
```

Import-linter layers become `discord_bot`, `app`, `db | scrapers`, `products`, `configs`. `discord_bot` stays forbidden from `db` and `scrapers`.

Update every doc the move and the new decisions touch: `CLAUDE.md`, `agent_docs/architecture.md` (packages, dependency tree, change-placement guide, and remove HTML parser library, commands beyond `/ping` and CSV export from "Not Decided"), `agent_docs/conventions.md` and `agent_docs/testing.md` (paths `src/scrapers/sslv`, `tests/scrapers/sslv/fixtures/`).

### Models (`src/products`, Pydantic, frozen)

- `RawField`: `key` (the source's own field key, `tdo_127` for ss.lv, may be empty), `label`, `value`. Label and value are the source's text, whitespace-trimmed and nothing else.
- `ListingRow`: `source`, `source_id`, `url`, `title`, `price` (Decimal), `currency`, `row_fields` (list of `RawField` built from the header row and the row's cells).
- `ScrapedProduct`: `source`, `source_id`, `url`, `category_path`, `title`, `price` (Decimal), `currency`, `raw_fields`, `scraped_at`. (Changed 2026-12-05: `description` added after `title`, the detail page's ad text with its line breaks; see "Detail Page" in `sslv_site.md`.)

For ss.lv: `title` is the list row's ad text (the short public headline). `raw_fields` are the detail page attribute pairs in page order, followed by two extra pairs: key `location`, label `Vieta:`, and key `posted_at`, label `Datums:`, values as the page shows them. Price and currency come from the detail page price cell; when it differs from the list row, the detail page wins. A detail page with no number in its price cell is a counted error and yields no product.

`category_path` is the URL path between `/lv/` and the action segment, region and district included: `electronics/computers/completing-pc/video`, `real-estate/flats/riga/centre`. Chunk 3 maps types by path prefix.

### Scraper Protocol (`src/scrapers/protocols.py`)

```python
class ScraperProtocol(Protocol):
    source: str

    def resolve_target(self, *, url: str) -> ScanTarget: ...
    def list_pages(self, *, target: ScanTarget, max_pages: int) -> AsyncIterator[ListingPage]: ...
    async def fetch_product(self, *, row: ListingRow, scraped_at: datetime) -> ScrapedProduct: ...
```

- `ScanTarget` is a generic frozen model in `src/scrapers/protocols.py`: `source`, `category_path`, `display_url`, and `payload` (a string-to-string mapping only the scraper that made it reads). The app stores and passes it, never looks inside `payload`. `ListingPage` lives in the same module.
- `ListingPage` carries the page number, the total page count, the rows, and a count of skipped rows by reason.
- Listing and detail fetching are separate calls on purpose: from chunk 4 the app skips `fetch_product` for products it has already seen. (As built in chunk 4: skipped when the product is known and its list row is unchanged against its latest snapshot.)

`resolve_target` for ss.lv accepts only `https://www.ss.lv/lv/...` category list URLs. It strips `pageN.html`, `filter/` and any period segment (`today/`, `today-2/`, `today-5/`), and replaces or adds the action segment (`sell/`, `buy/`, `hand_over/`, `remove/`, `change/`, `-other/`) so it is always `sell/`. A category with no `sell/` listing shows up as a redirect on the first page and is reported as an error. It raises a non-retryable `SslvError` for anything else (detail URLs, search URLs, other hosts, robots-disallowed shapes).

A page that has no `tr#head_line` (a non-leaf category, a soft 200) is an error, not an empty result.

A row is skipped, and counted, when its id does not match `^tr_\d+$` or its price cell has no number (`pērku`, `maiņai`, `-`). A cell with a number and extra text (`63,000 € maiņai`, `320 €/t.`) is kept with the number as its price; the full cell text stays visible in `row_fields`. The shapes are listed under "Prices" in `sslv_site.md`.

The total page count is read from the "previous" link on page 1, not from the page numbers, which are windowed (see "Pagination" in `sslv_site.md`).

### Fetching

- `SslvClient.fetch` keeps the gate, the cookie clearing and the redirect refusal. It gains retries: on a retryable `SslvError`, up to 3 more attempts with waits of 5, 15 and 45 seconds, each attempt going through the gate. The retry wait happens outside the gate's lock, so other requests proceed meanwhile. The waits use the injected sleep.
- Parsing uses `selectolax` (new dependency). Parsers are pure functions that take HTML text and return models, per `agent_docs/conventions.md`.

### Scrape service (`src/app`)

The service owns the background work, the cog does not. Starting a scrape resolves the target at once (so a bad URL fails in the command), then runs the rest as a task and hands the result to a notifier. The notifier is a Protocol in `src/app/protocols.py`, implemented in `discord_bot`, injected by `build_app`, per the "new outbound Discord message" rule in `architecture.md`. It receives the channel id, the stats and the CSV bytes.

The scrape itself:

1. Iterate `list_pages` up to `min(pages, 20)`.
2. For every row, `fetch_product`.
3. A detail page that still fails after retries: count it, log it, continue. A list page that fails: stop and return what was collected, marked as partial.
4. Return the products and a `ScanStats` DTO (`ScrapeStats` since 2026-12-24): pages read, rows seen, products fetched, rows skipped by reason, error count with a short message per error, elapsed seconds, partial flag.

It logs one line at start (target, page limit) and one at finish (the stats).

One scrape at a time in this chunk. A second `/scrape` while one runs is refused with a short message. The pool arrives in chunk 5. (Changed in chunk 4: the guard and `ScrapeAlreadyRunningError` are gone. A second `/scrape` waits on `ScanQueue` (`app/scan_queue.py`) behind the scans ahead of it and replies `Scrape queued behind N scan(s): ...` without the rough duration. The list-page loop of step 1 is `read_listing` and the cap `MAX_PAGES` (`app/listing.py`), shared with scans of a target. `/scrape` still writes nothing to the database.) (Changed in chunk 5: up to three scans run at once in `ScanPool`, which replaces `ScanQueue`. A `/scrape` has a row in `scans` and saved errors; its ads are still not stored.)

### CSV (`src/app`, pure function)

- Columns: `source`, `source_id`, `url`, `category_path`, `title`, `price`, `currency`, `scraped_at`, then one column per raw field label in first-seen order, trailing colon removed. (Changed 2026-12-05: `description` added directly after `title`, newlines kept inside the quoted cell. Was: the list above.)
- A product that lacks a label gets an empty cell.
- UTF-8. Sent as `.csv`; gzipped to `.csv.gz` only when the plain file is over 8 MB.

Chunk 3 replaces the raw label columns with typed ones. (As built in chunk 3: `posted_at` and `location` joined the common columns; a mapped category has typed columns, raw label columns remain for unmapped categories. See the chunk 3 doc, "CSV".)

### Discord

- No user check. (Changed 2026-12-05: the owner check was removed; commands answer anyone who can see them. Was: a required `DISCORD_OWNER_ID` setting, and every command except `/ping` refused other users.)
- `/scrape url:<category url> pages:<1-20, default 1>`.
  1. Invalid URL: ephemeral error, nothing else happens.
  2. Otherwise an ephemeral reply: started, target, page count, rough duration.
  3. When finished, a normal message in the same channel: one summary line from the stats, with the CSV attached. On a partial result the message says so. With zero products, no file, only the summary.
- Unexpected errors go through `handle_error`; Discord gets a short message, never a traceback.

The bot needs the Send Messages and Attach Files permissions in that channel.

## Tests

- Parser tests run on saved pages in `tests/scrapers/sslv/fixtures/`. Start from the recon pages in the session scratchpad (`scratchpad/recon/`: video card list, video card detail, flats list) if they still exist, otherwise save fresh ones through the client. One detail fixture (video card) is enough for this chunk. Remove `table.contacts_table` contents except the location row before committing a detail page.
- Client retry tests with `httpx.MockTransport` and a fake sleep.
- Service tests with a mocked `ScraperProtocol`.
- CSV tests on hand-built products.
- Cog tests: invalid URL reply, summary formatting. (Changed 2026-12-05: the owner check was removed; commands answer anyone who can see them.)

## Owner's check

1. `make run`. (Changed 2026-12-05: the owner check was removed; commands answer anyone who can see them. Was: put `DISCORD_OWNER_ID` in `.env` first.)
2. `/scrape url:https://www.ss.lv/lv/electronics/computers/completing-pc/video/ pages:1`.
3. About a minute later a message with a CSV appears. It has about 30 rows; each has a price, a url, and the columns `Marka`, `Atmiņas apjoms, Mb`, `Slots`, `Stāvoklis`, `Vieta`, `Datums`. (Since chunk 3 the video card CSV has `brand`, `model`, `memory_mb`, `slot`, `condition` instead, with `posted_at` and `location` among the common columns.)
4. `/scrape` with a detail page URL is refused at once.
5. The log shows the start line and the finish line with the stats.

## Left to the builder

Module names inside the packages, exact DTO field names, wording of Discord messages, how the single-scrape guard is implemented, the order in which `build_app` wires the notifier, the service and the bot.

## As built (2026-12-05)

Where the build departed from this doc. Detail: `chunk-1-summary.md` (repository root) and `agent_docs/`.

- All list pages are read before any detail page. A redirect on a page after the first ends the list (no error). A list page that fails stops listing, but the rows already read still get their detail pages; the result is partial.
- Any exception on one ad is an error line and the scrape goes on; any exception while listing gives a partial result. "Failed unexpectedly" is only for the service's own code. A failed result post is retried once without the CSV (`csv_attach_failed`) and is never a failed scrape.
- A second `/scrape` is refused by a guard on the one running task; there is no queue. (Since chunk 4 there is a queue and no guard; see the note under "Scrape service".)
- URLs: query strings are refused; every category segment must match `[a-z0-9]+(?:-[a-z0-9]+)*`; dot segments are refused by `resolve_target` and again by `SslvClient`.
- No owner check and no `DISCORD_OWNER_ID`. `/scrape` first checks that the bot may post and attach files in the channel.
- The description is read and is a CSV column after `title`. `title` is the list row's link text, the description's first ~75 characters; `row_fields` hold the data cells only, not that text cell. `category_path` comes from the ad's detail URL.
- Skip reasons: `not_an_ad` (banner rows), `no_price`, `column_mismatch`, `duplicate` (an ad repeated on a later page is fetched once).
- `list_pages` returns an `AsyncGenerator`; `SslvError.redirected`; the client clears cookies after every request and runs one request at a time, retry waits outside the gate.
- Scenarios fake ss.lv (`FakeSslvSite`) through `build_app`'s `sslv_transport` seam, and live in a top-level `scenarios/` package.
- Live run on 2026-12-05: 82 video card ads, no errors, detail fetches about 2.0 s apart. Its findings are in the chunk 3 doc and the overview's open questions.
