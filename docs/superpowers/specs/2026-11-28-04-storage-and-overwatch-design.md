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
