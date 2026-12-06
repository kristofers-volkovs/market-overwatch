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

- `payload` and `filters` are the `ScanTarget` parts, stored as given and handed back to the scraper unchanged.
- `raw_fields` is the detail page pairs, `row_fields` the list row pairs, both exactly as scraped. `description` is the detail page's ad text as the seller wrote it.
- `title` is the list row's text, the description's first ~75 characters. `row_fields` hold the row's data cells only, not that text.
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
- A `scans` row is inserted at start (`running`) and completed at the end. Kind is `deep` in this chunk.

Scans run one at a time. Chunk 1's guard, which refuses a second `/scrape`, becomes a simple queue shared with `/scrape`: a `/scrape` waits behind a running scan instead of being refused (owner). Chunk 5 replaces it with the pool.

### `/overwatch add`

- Options `url`, `search`, as `/scrape`. Same filter message, final button "Add".
- A target equal to an existing, not deleted one (same source, resolved target, search and filters) is refused.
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
- Type and category come from the scraper's mapping for the target's category path (`generic` when unmapped or mixed).
- "Scan N" queues a deep scan of that target now and says so; refused with a short message if one is already queued or running. (Call: added so a target can be rescanned before the schedule exists in chunk 6; it stays afterwards.)
- "Remove N" asks for confirmation ("Remove" / "Back"), then sets `is_deleted` and `deleted_at`. Products, snapshots, reads and scans stay. A scan in progress finishes.
- "CSV N" posts a separate message with the file: every product that has a read from any scan of that target, latest snapshot each, built through `to_product`, columns by the chunk 3 rule. No products: a short message instead.
- The message stops working after 15 minutes without use.

## Tests

- Repositories against the real database.
- The scan service with a mocked scraper: the three row cases, both failure cases, a second identical scan writing only reads, the same product seen through two row shapes.
- Latest-snapshot query for the CSV, with a product seen by two targets.
- Cogs: list formatting and paging, remove confirmation, duplicate refusal.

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
