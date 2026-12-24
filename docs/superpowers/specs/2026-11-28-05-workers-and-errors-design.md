# Chunk 5: workers and errors

Read `2026-11-28-00-overview-design.md` first. Builds on chunks 1 to 4.

## Intent

Make scans observable before they start running unattended in chunk 6: what is running now, what ran before, and what went wrong, with the full error one click away.

## Goals

- A pool of 3 workers, all behind the one request gate.
- Live stats per worker, saved to the `scans` row as it goes.
- Every error saved with a UUID and its stack trace.
- `/workers running`, `/workers history`, and the error views.

## Non-goals

The schedule (chunk 6). Application logs in the database (chunk 7).

## Anti-goals

- Two workers on the same target at once.
- A request to ss.lv that does not pass the gate.
- A stack trace or page content posted to Discord without the owner asking for it; page HTML stored anywhere.

## Design

### Pool (`src/app`)

- A coordinator accepts scan requests (a target scan, or a `/scrape`) and runs at most 3 at once; further requests, a `/scrape` included, wait as `queued` (owner). It replaces chunk 4's queue, which already replaced chunk 1's one-scrape guard.
- Since chunk 4 the queue is `ScanQueue` (`app/scan_queue.py`), one job at a time in one task, shared by `ScrapeService` and `OverwatchService`: `submit(job=, target_id=)` returns the number of scans ahead (shown as `ScrapeStarted.scans_ahead` in `Scrape queued behind N scan(s)`, and in "Scan N"'s `, behind K scan(s)`), `has_target(target_id=)` answers whether a target's scan waits or runs (`OverwatchService.request_scan` asks it and raises `ScanAlreadyQueuedError`, replied to "Scan N"), `close()` cancels the running job and drops the waiting ones at shutdown. A target scan is `TargetScanService.scan_stored_target(target_id=, kind=, page_limit=)`; a `/scrape` is a job with no target id. With three workers "scans ahead" needs a new meaning or goes. A waiting entry (`QueuedScan`) holds only the job and the target id: no label, kind or page limit, which `/workers running` needs for its `queued` lines. Tests and scenarios find the queue's task by its name (`SCAN_QUEUE_TASK_NAME`; `wait_for_scans_to_end` in the scenario harness, the waits in `tests/app`), so the pool needs its own way to be waited for.
- A worker is one running scan. A request for a target that is already queued or running is refused and logged.
- Each worker logs its goal at start (target, kind, page limit), one INFO line per finished list page, and its stats and error UUIDs at finish.
- The coordinator can be asked whether a target is queued or running, so callers can check without triggering a refusal. A refused request creates no `scans` row.
- Workers only speed up the work between requests; the gate still spaces every request.
- Filtered scans need nothing new here: each holds its own cookies in its `SslvClient.session()` and sends them only on its own requests, and the client runs one request at a time (chunk 2). With three workers a filtered listing takes up to three times as long, though; how long ss.lv keeps a filter session is not known. A session lost mid-listing fails that scan as `filter was lost or the list shrank`, pages read so far kept.

### Live state

- Each worker keeps its stats in memory with a short status text: `queued`, `listing page 3/7`, `fetching details 12/85`, `finishing`. All list pages come before any detail page (chunk 1), so the detail count runs over the rows of every page read.
- The worker writes its stats and status to its `scans` row after every ad, in the same commit as that ad (owner), and after each list page while listing. At the end it sets the final status and `finished_at`.
- `/scrape` now also gets a `scans` row: kind `manual`, `target_id` empty. (`ScanKind.MANUAL` exists since chunk 4 and is unused until here. `/scrape`'s stats are `ScrapeStats`, a different DTO from a target scan's `TargetScanStats`: `products_fetched` and `partial` against `new_products`, `seen_products`, `snapshots_written`, `details_fetched`. What a manual row's `stats` holds is left to the builder.) Its product data is still not stored. The row is made when the scan is asked for (Start on the filter message, or at once for a search), not when the filter message is shown.
- `scans` gains `label` (what was scanned, in words: URL or search plus filters) so history can show manual scans and scans of removed targets. The parts exist since chunk 2: `target.display_url`, `target.search` and one `Label: display` line per filter (`filter_line`).
- The page total is known only from page 1, and a filtered scan makes three requests before it (form read, session start, POST). The status text for that stretch is left to the builder.
- `scans.status` gains `queued` and `interrupted`. At startup every row still `queued` or `running` is set to `interrupted`.
- Since chunk 4 `kind` and `status` are plain `String(16)` columns read through the `StrEnum`s `ScanKind` and `ScanStatus` (`db/models/scan.py`), with no database constraint: new statuses need enum members, no migration. Chunk 4's statuses: `running`, `finished`, `partial` (a list page failed after one was read), `failed` (no list page read, or an unexpected exception). `scans.target_id` is already nullable. A target scan commits each ad in its own session but writes `stats` only when it completes (`ScanCounts` keeps the totals in memory), and a scan cancelled at shutdown stays `running`, which the startup rule above turns into `interrupted`. A queued scan whose target was removed before it started is skipped with no `scans` row. A target scan posts nothing to the channel when it ends (owner, 2026-12-12), so `/workers history` is the first place outside the log where the owner sees its result. `/overwatch list` takes its last scan from the latest `finished_at` of any status; whether an `interrupted` row gets a `finished_at` decides whether it shows there.

### Errors

```
errors  id (uuid), scan_id (nullable), error_type, message, stack_trace, created_at
```

- Every exception caught inside a scan, and every unexpected exception at a command's edge, is saved. The UUID is logged with the error and listed in the worker's finish line.
- `stack_trace` is the full chain as `handle_error` renders it, with the traceback. `handle_error` only logs today, so split its rendering into a function in `configs` that returns the text, and have `handle_error` use it.
- Saving goes through an error service in `app`; cogs call it at the command edge. If the save itself fails (database down), the error is logged to the console and nothing is raised.
- Since chunk 2 the command edge has two more places. `target_error_reply` is the one point where `/scrape` logs a `FilterFormError` or an unexpected error, from the command and from the Start button alike. (Since chunk 4 it lives in `discord_bot/formatting.py` and `/overwatch add` uses it too; `OverwatchListView.on_error` answers its buttons' errors, with `handle_error` and `Something went wrong. See the log.`) Component and modal callbacks of `FilterPrompt` (and of this chunk's views) have no handler of their own; an exception there reaches only discord.py's default logging, so views get an `on_error` that saves it.
- Since chunk 3 one exception is caught below the scan: `SslvScraper.to_product` catches a mapping function that raises, logs it through `handle_error` and returns the product generic. It reaches no error row and no count. That is accepted: it means a bug in a mapper, the row is kept, and from chunk 7 the log line is in the database. (Call.) Typing also runs outside any scan, when a target's CSV is built (chunk 4); an exception there is a command-edge error with no scan.
- The error count in the stats is the number of rows for that scan. (Since chunk 4 `stats.errors` in the `scans` row is a list of one-line error texts, and the finish line logs its length. The rows written before this chunk keep that list and have no error rows.)
- Where an exception is caught inside a scan since chunk 4, each a place to save an error: `read_listing` (a failed list page, both kinds of scan), `TargetScanService`'s detail fetch and its catch around the whole scan, `ScrapeService`'s per-ad catch (fetch and typing), its result posting, and `ScanQueue`'s catch around a job. Outside any scan: `OverwatchService.build_csv` catches per stored row that cannot be typed (logged, the row left out).

### `/workers running`

```
Running workers, page 1/1
1. deep · video, Cena max 300 · fetching details 12/85
   pages 3/3 · new 9 · seen 41 · snapshots 10 · errors 2 · 4m 12s
2. manual · search "rtx 3060" · queued
[Errors 1] [Errors 2]
[◀ Prev] [Refresh] [Next ▶]
```

- Queued and running scans, 5 per page, from the coordinator's memory. Nothing running: a one-line message.
- "Refresh" redraws the same message.
- Retried requests are not counted per worker (retries happen inside the shared client); each retry is a WARNING log line.

### `/workers history`

Same layout, finished scans from the database, newest first, 5 per page, with final status and finish time.

### Error views

- "Errors N" sends a new message listing that scan's errors, 5 per page: short UUID and message, with "View 1" to "View 5", paging, and "Back".
- "View N" changes that message in place to the error type, message, UUID and stack trace. A trace too long for one message is attached as a text file. It has "Back", which changes the message back to the list.
- "Back" on the list deletes the errors message; the workers message is still above it.
- All these messages are visible only to the user who ran the command and stop working after 15 minutes without use. Any server member who can see `/workers` can run it and open stack traces (no owner check since chunk 1; accepted by the owner).

## Tests

- Coordinator: limit of 3, same-target refusal, a failing worker does not stop the others. `tests/app/test_scan_queue.py` and the queue parts of the service tests are replaced with it.
- Scan rows: updates per page, final statuses, `interrupted` at startup.
- Error saving with the chain and traceback.
- Cogs: formatting, paging, the three-level back navigation, long trace as a file.

## Owner's check

1. Start two long scans (`/scrape ... pages:5` twice with different URLs). `/workers running` shows both progressing; "Refresh" updates the numbers.
2. Start a third and a fourth: the fourth shows `queued`.
3. `/workers history` shows finished scans, newest first.
4. Force an error (for example stop the network briefly once a scan is running). The scan shows an error count; "Errors N" lists it; "View 1" shows the stack trace; "Back" returns to the error list, "Back" again closes it and the workers message is still there. (Changed 2026-12-06. Was: also "or scrape a category with no sell listings". Since chunk 2 a category URL is read for its filter form before any scan exists, so a bad category is likely refused there: an error with no scan.)
5. The UUID in Discord matches the one in the log line.
6. Kill the app during a scan and restart: that scan is `interrupted` in history.

## Left to the builder

How the coordinator is structured, wording. Where the coordinator is closed in `build_app`: `ScanQueue.close()` runs there today, before the HTTP client closes and the engine is disposed.
