# Chunk 4: storage and overwatch

Read `2026-11-28-00-overview-design.md` first. Builds on chunks 1 to 3.

## Intent

Start keeping history. The owner names what to watch; each scan of it records what was seen and stores a new snapshot only when something changed.

## Goals

- Tables for targets, products, snapshots, reads and scans.
- `/overwatch add` and `/overwatch list` with Scan now, Remove and Download CSV.
- Scans of a target that write to the database, started by hand in this chunk (on add). The schedule is chunk 6.

## Non-goals

The schedule, settings, the worker pool, error storage, `/workers`. `/scrape` keeps writing nothing.

## Anti-goals

- A snapshot row rewritten after it was inserted.
- A new snapshot when nothing visible changed.
- A detail page fetched for a product that is known and unchanged.
- Product type or typed values in any column.

## Design

### Tables

```
overwatch_targets  id, source, category_path, display_url, search, filters (json),
                   payload (json), created_at, is_deleted, deleted_at
products           id, source, source_id, url, category_path, first_seen_at
                   unique (source, source_id)
snapshots          id, product_id, title, description, price, currency,
                   raw_fields (json), row_fields (json), created_at
reads              id, product_id, snapshot_id, scan_id, read_at
scans              id, target_id (nullable), kind (shallow|deep|manual), status
                   (running|finished|partial|failed), stats (json),
                   started_at, finished_at
```

- `payload` and `filters` are the `ScanTarget` parts, stored as given and handed back to the scraper unchanged. As built in chunk 2: `payload` is `{"list_url": ...}`, `search` is the search words with whitespace collapsed (empty without search), `filters` is a list of `FilterValue` (`key`, `label`, `minimum`, `maximum`, `value`, `display`). `category_path` is empty for a site-wide search.
- A stored filter is not checked when the target is loaded. The filtered scan reads the category's form again on every scan and refuses a key or option that is no longer in it, so a target whose filter ss.lv dropped fails every scan with an error line and reads nothing; there is no unfiltered fallback. The owner removes the target and adds it again.
- `raw_fields` is the detail page pairs, `row_fields` the list row pairs, both exactly as scraped. `posted_at` and `location`, typed common fields of `Product` since chunk 3, are read from `raw_fields` by the mapper, so they need no column. `description` is the detail page's ad text as the seller wrote it.
- `title` is the list row's text, the description's first ~75 characters. `row_fields` hold the row's data cells only, not that text.
- A product's `category_path` is its own detail URL's path, not the target's. For real estate it carries the location (`real-estate/flats/riga/teika`); the type is found by prefix (`real-estate/flats`, chunk 3), so the location does not affect it. An ad has the same path whichever list shows it (verified 2026-12-12, `sslv_site.md` "URL Anatomy").
- Targets may overlap (`flats/riga/all` and `flats/riga/teika`): the product is one row by `(source, source_id)` with reads from both targets' scans. Their rows have different columns (`Pagasts` in the `riga/all` list), which the label-set rule under "Scan of a target" covers: only a price change makes a snapshot across the two.
- Repositories follow `agent_docs/conventions.md`; this chunk adds `BaseRepository`.

### Scan of a target

As in chunk 1, all list pages are read first, then each row is handled:

| Case | Action |
|------|--------|
| No product with this `(source, source_id)` | Fetch detail, insert product, snapshot, read |
| Product exists, row unchanged against the latest snapshot | Insert read pointing at that snapshot |
| Product exists, row changed | Fetch detail, insert new snapshot, insert read pointing at it |

"Changed" is decided like this, because the same product can appear in rows of different shapes (a category list, a category search, a site-wide search have different columns and cut the text at different lengths):

- The row's labels are the same set as the latest snapshot's `row_fields` labels: changed when the price or any value differs.
- The label sets differ: changed only when the price differs.
- A change of the description or of `title` alone is not a change (owner): no new snapshot.
- If the detail fetch for a changed product fails: insert a read pointing at the old snapshot, count the error.
- If the detail fetch for a new product fails: nothing is inserted for it, count the error; the next scan tries again.
- Commit after every ad (owner): a crash loses at most the ad being handled.
- Stats gain: new products, seen products, snapshots written, detail pages fetched.
- A scan of a target stores the `ScrapedProduct` as scraped and does not call `to_product`: typing happens only when a CSV is built. `/scrape` keeps typing each ad as it is fetched (chunk 3).
- A `scans` row is inserted at start (`running`) and completed at the end. Kind is `deep` in this chunk.
- Filter failures (chunk 2: `filter was not stored`, `filter did not apply: ...`, `filter was lost or the list shrank`) arrive as an exception from the listing, like any failed list page: the rows of the pages already read are handled, the scan is `partial`. When the first page fails this way no row was read; whether that scan is `partial` or `failed` is left to the builder.
- A filtered list has the same columns as the plain list of its category, so adding or changing nothing but a filter never changes the row shape.

Scans run one at a time. Chunk 1's guard, which refuses a second `/scrape`, becomes a simple queue shared with `/scrape`: a `/scrape` waits behind a running scan instead of being refused (owner). Chunk 5 replaces it with the pool.

As built in chunk 2 the guard is checked twice, in `ScrapeService.describe_filters` (before the filter message) and in `start_scrape` (on Start). Both checks go, with `ScrapeAlreadyRunningError` and its reply. The filter message is then shown while a scan runs; its one form request passes the same gate as the scan's requests. The started reply's "about N min" counts from the scan's start, so a waiting `/scrape` says it is queued instead. The scenario step in `scenarios/test_scrape.py` that expects the refusal changes with it.

### `/overwatch add`

- Options `url`, `search`, as `/scrape`. Same filter message, final button "Add": `FilterPrompt(form=, pages=, confirm_label=, on_confirm=)` from chunk 2. Three things in it are still `/scrape`'s and need loosening: the heading always ends in `, N page(s)` and there is no `pages` option here; a second press of the confirm button answers `Already started.`; and the form comes from `ScrapeService.describe_filters`, which this command needs too.
- A search, and a category whose form has no filter fields, get no filter message (chunk 2): the target is added at once, as `/scrape` starts at once. (Call.)
- A form that cannot be read, or filters the scraper refuses, give chunk 2's short replies and add nothing.
- A target equal to an existing, not deleted one (same source, resolved target, search and filters) is refused. Filters are equal when the same keys carry the same `minimum`, `maximum` and `value`, in any order; `label` and `display` are not compared. (Call.)
- On Add: insert the target, reply with a confirmation, queue a deep scan (20 pages). No CSV is posted for this scan; the confirmation says the data will be under `/overwatch list`.

### `/overwatch list`

(Replaced 2026-12-28: see "Changed 2026-12-28" at the end. The mock-up and the button names below are the first version.)

```
Overwatch targets, page 1/2
1. video_card · electronics · https://www.ss.lv/lv/electronics/.../video/sell/
   Filters: Cena max 300 · Last scan: 2026-11-28 19:40 · Products: 37
2. generic · search "rtx 3060" · no filters · Last scan: never · Products: 0
...
[CSV 1] [CSV 2] [CSV 3] [CSV 4] [CSV 5]
[Scan 1] [Scan 2] [Scan 3] [Scan 4] [Scan 5]
[Remove 1] [Remove 2] [Remove 3] [Remove 4] [Remove 5]
[◀ Prev]  [Next ▶]
```

- 5 targets per page, only targets that are not deleted, oldest first.
- Type and category come from the scraper's mapping for the target's category path (`generic` when unmapped or mixed; a site-wide search has an empty path, so always `generic`). As built in chunk 3 they are the class names `product_type` and `product_category` (`video_card` and `electronics`, `flat` and `real_estate`, `generic` and `other`), and `ScraperProtocol` has only `to_product(scraped=)`: nothing yet answers "which class for this category path" without a product. This chunk adds that to the protocol and to `ScraperRegistry`; ss.lv's `find_mapper(category_path=)` already does the lookup inside its package.
- URL, search words and filters are written as chunk 2 writes them (`link_without_preview`, `search_and_filter_parts` in `discord_bot/formatting.py`); the mock-up above shows the content only.
- "Scan N" queues a deep scan of that target now and says so; refused with a short message if one is already queued or running. (Call: added so a target can be rescanned before the schedule exists in chunk 6; it stays afterwards.)
- "Remove N" asks for confirmation ("Remove" / "Back"), then sets `is_deleted` and `deleted_at`. Products, snapshots, reads and scans stay. A scan in progress finishes.
- "CSV N" posts a separate message with the file: every product that has a read from any scan of that target, latest snapshot each, built through `ScraperRegistry.to_product` (`app`, chunk 3), columns by the chunk 3 rule: typed columns for a target on a mapped category, raw label columns for an unmapped one, common columns only for a search that spans categories. The `ScrapedProduct` rebuilt from a stored row needs a `scraped_at`; it is the snapshot's `created_at`. (Call.) A row whose `source` has no scraper raises `UnknownSourceError`; as in `/scrape` that row is left out and reported, the file still arrives. No products: a short message instead.
- The message stops working after 15 minutes without use.

## Tests

- Repositories against the real database.
- The scan service with a mocked scraper: the three row cases, both failure cases, a second identical scan writing only reads, the same product seen through two row shapes.
- Latest-snapshot query for the CSV, with a product seen by two targets.
- Cogs: list formatting and paging, remove confirmation, duplicate refusal.
- Scenario: the harness drives buttons, selects and modals since chunk 2, and the fake ss.lv plays the filter session, so one scenario can add a filtered target, list it, download its CSV and scan it again, checking the tables with SQL.

## Owner's check

1. `/overwatch add url:<video cards>` with `Cena max 300`. Confirmation appears; the log shows a deep scan.
2. `/overwatch list` shows the target with a last scan time and a product count.
3. "CSV 1" posts the file.
4. Add the same target again: refused.
5. In `psql` note `select count(*) from snapshots;` and `select count(*) from reads;`. Press "Scan 1" and wait for the finish line in the log: it shows the products as seen with no detail fetches (unless an ad changed or appeared meanwhile). Reads grew by about the product count, snapshots did not.
6. Restart the app; `/overwatch list` still shows the target and its counts.
7. "Remove 1", confirm: the target is gone from the list, its rows are still in the database.

## Left to the builder

Index choices, DTO shapes, how a stored target is turned back into a `ScanTarget`, wording.

## As built (2026-12-12)

Where the build departed from this doc, and the builder's calls. Detail: `agent_docs/`.

- Owner decisions (2026-12-12): `/overwatch list` is ephemeral; "CSV N" posts the file as a normal channel message, like `/scrape`'s CSV. A target scan ends in the log only: no channel message for a scan started by Add or "Scan N". A scan whose listing failed before any page was read is `failed`; `partial` means a list page failed after at least one was read; detail page errors alone leave it `finished`, errors counted.
- Tables (migration `0002`): ORM models `OverwatchTarget`, `StoredProduct` (table `products`; the name avoids `products.Product`), `Snapshot`, `Read`, `Scan`. `ScanKind` and `ScanStatus` are `StrEnum`s in `db/models/scan.py`, stored as `String(16)` with no database constraint, since chunk 5 adds statuses. Integer identity keys; every timestamp `DateTime(timezone=True)`, set from the service's clock; JSON columns `JSONB`. `price` is `Numeric` without precision or scale, so `100` comes back as `100` and the CSV cell equals `/scrape`'s. `raw_fields` and `row_fields` are lists of `RawField.model_dump()` (`key`, `label`, `value`), `filters` a list of `FilterValue.model_dump()`, `stats` is `TargetScanStats` as JSON (`pages_read`, `rows_seen`, `new_products`, `seen_products`, `snapshots_written`, `details_fetched`, `skipped_rows`, `errors`, `elapsed_seconds`).
- Indexes: unique `(source, source_id)` on `products`; `(product_id, id)` on `snapshots`; `(scan_id)` and `(product_id)` on `reads`; `(target_id, id)` on `scans`. The latest snapshot of a product is the one with the highest `id`.
- Repositories (`db/repositories/`): `BaseRepository` gives `add` and `get_by_id`; no repository has a method that changes a snapshot. `mark_deleted` raises `StorageError` on a deleted target, `complete` on a scan that is not `running`.
- A snapshot takes title, price, currency and `row_fields` from the list row, description and `raw_fields` from the detail page. A product's `category_path` is the scraped product's own.
- A stored target becomes a `ScanTarget` straight from its columns (`scan_target_from_row`, filters validated as `FilterValue`s), with no scraper call.
- Equal targets (`is_same_target`): same `source`, `payload`, `search`, and the same set of `(key, minimum, maximum, value)` over the filters, compared in Python over the targets not deleted. A deleted equal target does not block adding. The reply is `That target is already watched.`
- Row comparison (`row_changed`, `app/row_change.py`): price or currency differs: changed. Otherwise, when the row's label set equals the snapshot's: changed when the sorted `(label, value)` pairs differ (so a label twice compares as pairs). Otherwise unchanged. `key` and `title` are never compared. A product stored without a snapshot is handled as changed.
- One read per product per scan: a row seen again on a later page of the same scan is skipped as `duplicate`, as in chunk 1. The list-reading loop of `ScrapeService` became `read_listing` (`app/listing.py`), shared by both scans.
- Queue: `ScanQueue` (`app/scan_queue.py`) holds jobs in memory and runs them one at a time in one task named `scan-queue`, which ends when the queue is empty. A job that raises is logged with `handle_error` and the next job runs. `close()` cancels the running job and drops the waiting ones; `build_app` calls it on exit, before the HTTP client closes. `submit` returns the number of scans ahead (`ScrapeStarted.scans_ahead`, and `request_scan`'s answer for "Scan N"), `has_target(target_id=)` whether a scan of that target waits or runs. A `/scrape` job carries no target id.
- The one-scrape guard, `ScrapeAlreadyRunningError` and its reply are gone. The filter message is shown while a scan runs. A queued `/scrape` replies `Scrape queued behind N scan(s): ..., P page(s). The CSV will be posted in this channel when its turn comes.`, without the time estimate.
- Target scans: `TargetScanService.scan_target(target_id=, kind=, page_limit=)`; Add and "Scan N" queue `kind=deep`, `page_limit=MAX_PAGES` (20, `app/listing.py`). The Add confirmation reads `Target added: {target}. A deep scan of up to 20 pages is queued; its data will be under /overwatch list.` and does not name the scans ahead. A queued scan whose target was removed before it started is skipped with an INFO line and no `scans` row; a scan already running finishes. An unexpected exception inside a scan (a bug, the database gone) is logged with `handle_error` and the `scans` row completed as `failed` with the stats so far, best effort in a fresh session; a completion that fails itself is logged and leaves the row `running`. Cancellation is not caught: a scan cancelled at shutdown leaves its row `running` (chunk 5's `interrupted` at startup covers it).
- `/overwatch add` uses `TargetResolver` (`app/target_resolver.py`: url and search to a `ScanTarget`, and the filter form), which both services share; `ScrapeService.describe_filters` and `OverwatchService.describe_filters` both delegate to it. `FilterPrompt` takes `pages` as optional (the heading has no page count without it) and an `already_confirmed_reply` (`Already added.`). Both commands reply to errors through `target_error_reply` (`discord_bot/formatting.py`), so a bad target reads `/scrape`'s `Cannot scrape that URL: ...`; both share the tail after reading the form (`confirm_or_prompt_for_filters`, `discord_bot/filter_view.py`).
- List: 5 targets a page, two lines each; numbering runs through the whole list (page 2 shows 6 to 10 and buttons `CSV 6`). Buttons act on the target id the view holds for that number, so a shifted list cannot hit the wrong target; one removed since answers `That target was removed.` Last scan is the latest `finished_at` over the target's scans, any status, shown as Discord's `<t:UNIX:f>` (the reader's own time zone); Products is the number of distinct products with a read from any scan of the target. URL, search and filters are cut to 120, 50 and 80 characters so 5 targets stay under 2000. An empty list replies `No overwatch targets. Add one with /overwatch add.`
- Type lookup: `ScraperProtocol.product_class(*, category_path: str) -> type[Product]`, and `ScraperRegistry.product_class(source=, category_path=)`; the list asks it with the target's `category_path`. A site-wide search has an empty path, so it is `generic`; a search inside a mapped category keeps that category's class.
- "Scan N" replies `Deep scan of target N queued.` (`, behind K scan(s)` when others are ahead), or `Target N already has a scan queued or running.` "Remove N" turns the message into a confirmation with Remove and Back; after Remove the list is redrawn, the page clamped.
- "CSV N" checks the bot's posting permissions first (`missing_posting_permissions_reply`, `discord_bot/permissions.py`), redraws the list to answer the press, then posts `Overwatch CSV, target N: {target} | products C` with the file in the channel. Rows are ordered by product id; filename stem `{source}-{last path segment or "search"}-overwatch-{YYYYmmdd-HHMMSS}`. A row that cannot be typed is logged and left out, with the line `R row(s) could not be built. See the log.`; no row left gives the ephemeral followup `Target N has no products yet.` A failed press is answered by `OverwatchListView.on_error`, as an ephemeral followup when the press was already answered (after the redraw).
- Scenarios: `scenarios/test_overwatch.py` adds a filtered target, refuses it again, lists it, downloads its CSV, rescans it (reads only), rescans after a price change (one detail page, one snapshot), runs a `/scrape` that writes nothing, and removes the target, checking the tables by SQL. `scenarios/test_scrape.py` now queues a second `/scrape` behind the first instead of expecting a refusal. The harness invokes subcommands (`invoke("overwatch add", ...)`) and reads a sent message's components (`message_sent`); `wait_for_scans_to_end` replaced `wait_for_scrape_to_end`.

## Changed 2026-12-28

By pull requests 1 (review of this chunk) and 2 (the list). Where this section and the text above disagree, this section holds. Detail: "Discord Surface" in `agent_docs/architecture.md`.

- **The list (owner):** the first version was hard to read, its buttons stood in three stacked rows, and nobody could tell what "1" was. Now it is one box; each target has its own buttons right below its text: `CSV`, 🔄 (scan now) and 🗑️ (stop watching), and a line at the end says what they do. There are no target numbers. A target is named after its product class, or its category path when it has none, with the search words before it. `Page P of Q`, `◀ Previous` and `Next ▶` show only with more than one page.
- **It is a layout** (`discord.ui.LayoutView`): components only, without `content`, at most 40 components and 4000 characters. The caps are now 100 characters for the search words, 80 for the category and 200 for the filters, and a URL over 250 is not linked.
- **Texts:** 🔄 answers `Scan of {name} ({category path}; {filters}) queued.`, with `, behind K other scan(s)` when there are any, or `... already has a scan queued or running.` 🗑️ asks `Stop watching this target?` with `Stop watching` and `Keep it`. The CSV message begins `Overwatch CSV: {target}`, without a number.
- **`OverwatchTargetSummary`** has `category_name` and `category_path` in place of `number`, `product_type` and `product_category`.
- **Renamed, most of it on 2026-12-24:** `OverwatchTargetPage.page` is `page_number`, `TargetCsv.rows_left_out` is `products_left_out`, `scan_target` is `scan_stored_target`, `scan_target_from_row` is `scan_target_from_stored`, `ScanStats` is `ScrapeStats`; the names around the filter form are at the end of the chunk 2 doc. `filter_lines`, `filters_log_text` and `search_log_text` moved to `app/target_text.py`; both CSVs are built by `build_products_csv`.
- **`ScanQueue.close()` is final:** `submit` raises `RuntimeError` afterwards.
- **`OverwatchTargetRepository.get_active`** gives a target that is not deleted, or `None`.
- **Open, reported and not fixed:** after a Discord edit that failed, the list's buttons do nothing until the command is sent again (fixed in chunk 5). A filter typed as free text can still be drawn as a link in the list, the filter message and the CSV's description.

## Changed in chunk 5 (2026-12-29)

Where this section and the text above disagree, this section holds. Detail: "As built" in the chunk 5 doc.

- `ScanQueue` is gone. `ScanPool` (`app/scan_pool.py`) runs three scans at once and is given a `ScanRequest`; `close()` is final there too.
- A `scans` row exists from the moment a scan is asked for (`queued`), and is deleted again when the target was removed before its turn. `started_at` can be empty. `stats` is `ScanStats`: `error_count` in place of the list `errors`, plus `activity` and `page_count`. The errors themselves are in the table `errors`.
- `TargetScanService.scan_stored_target` takes the `ActiveScan` and only does the work; `ScanRecorder` writes the row, the errors and the start and finish lines.
- `reads.read_at` and `products.first_seen_at` are the time the list page was read, not the time the ad was stored. A changed list row seen before the ad's last read gives no snapshot.
- "Last scan" in the list leaves `interrupted` scans out.
- `target_error_reply` is in `discord_bot/error_reply.py`, and the tail both commands share is `submit_or_prompt_for_filters`.
