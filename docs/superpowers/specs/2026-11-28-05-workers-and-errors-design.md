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
- Since chunk 4 the queue is `ScanQueue` (`app/scan_queue.py`), one job at a time in one task, shared by `ScrapeService` and `OverwatchService`: `submit(job=, target_id=)` returns the number of scans ahead (shown as `ScrapeStarted.scans_ahead` in `Scrape queued behind N scan(s)`, and in the answer to 🔄 as `, behind K other scan(s)`), `has_target(target_id=)` answers whether a target's scan waits or runs (`OverwatchService.request_scan` asks it and raises `ScanAlreadyQueuedError`, which 🔄 answers with `... already has a scan queued or running.`), `close()` cancels the running job and drops the waiting ones at shutdown, for good: a later `submit` raises `RuntimeError`, so that a command still running then starts no new task. The pool has to keep that. A target scan is `TargetScanService.scan_stored_target(target_id=, kind=, page_limit=)`; a `/scrape` is a job with no target id. With three workers "scans ahead" needs a new meaning or goes. A waiting entry (`QueuedScan`) holds only the job and the target id: no label, kind or page limit, which `/workers running` needs for its `queued` lines. Tests and scenarios find the queue's task by its name (`SCAN_QUEUE_TASK_NAME`; `wait_for_scans_to_end` in the scenario harness, the waits in `tests/app`), so the pool needs its own way to be waited for.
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
- Since chunk 4 `kind` and `status` are plain `String(16)` columns read through the `StrEnum`s `ScanKind` and `ScanStatus` (`db/models/scan.py`), with no database constraint: new statuses need enum members, no migration. Chunk 4's statuses: `running`, `finished`, `partial` (a list page failed after one was read), `failed` (no list page read, or an unexpected exception). `scans.target_id` is already nullable. A target scan commits each ad in its own session but writes `stats` only when it completes (`ScanCounts` keeps the totals in memory), and a scan cancelled at shutdown stays `running`, which the startup rule above turns into `interrupted`. A queued scan whose target was removed before it started is skipped with no `scans` row. A target scan posts nothing to the channel when it ends (owner, 2026-12-12), so `/workers history` is the first place outside the log where the owner sees its result. `/overwatch list` takes its last scan from the latest `finished_at` of any status; whether an `interrupted` row gets a `finished_at` decides whether it shows there. Without any the list says `not finished yet`, also while the first scan is running.

### Errors

```
errors  id (uuid), scan_id (nullable), error_type, message, stack_trace, created_at
```

- Every exception caught inside a scan, and every unexpected exception at a command's edge, is saved. The UUID is logged with the error and listed in the worker's finish line.
- `stack_trace` is the full chain as `handle_error` renders it, with the traceback. `handle_error` only logs today, so split its rendering into a function in `configs` that returns the text, and have `handle_error` use it.
- Saving goes through an error service in `app`; cogs call it at the command edge. If the save itself fails (database down), the error is logged to the console and nothing is raised.
- Since chunk 2 the command edge has two more places. `target_error_reply` is the one point where `/scrape` logs a `FilterFormError` or an unexpected error, from the command and from the Start button alike. (Since chunk 4 it lives in `discord_bot/formatting.py` and `/overwatch add` uses it too; `OverwatchListView.on_error` answers its buttons' errors, with `handle_error` and `Something went wrong. See the log.`, as a follow-up when the press was already answered.) Component and modal callbacks of `FilterPrompt` (and of this chunk's views) have no handler of their own; an exception there reaches only discord.py's default logging, so views get an `on_error` that saves it.
- Since chunk 3 one exception is caught below the scan: `SslvScraper.to_product` catches a mapping function that raises, logs it through `handle_error` and returns the product generic. It reaches no error row and no count. That is accepted: it means a bug in a mapper, the row is kept, and from chunk 7 the log line is in the database. (Call.) Typing also runs outside any scan, when a target's CSV is built (chunk 4); an exception there is a command-edge error with no scan.
- The error count in the stats is the number of rows for that scan. (Since chunk 4 `stats.errors` in the `scans` row is a list of one-line error texts, and the finish line logs its length. The rows written before this chunk keep that list and have no error rows.)
- Where an exception is caught inside a scan since chunk 4, each a place to save an error: `read_listing` (a failed list page, both kinds of scan), `TargetScanService`'s detail fetch and its catch around the whole scan, `ScrapeService`'s per-ad catch (fetch and typing), its result posting, and `ScanQueue`'s catch around a job. Outside any scan: `OverwatchService.build_csv` catches per stored row that cannot be typed (logged, the row left out).

### `/workers running`

```
Running scans
────────────────────────────────
Video card                                    (links to ss.lv)
electronics / computers / completing-pc / video
Filters: Cena: max 300
Deep scan · fetching details 12/85 · 4m 12s
Pages 3/3 · New 9 · Seen 41 · Snapshots 10
[2 errors]
────────────────────────────────
`rtx 3060` in all of ss.lv
/scrape · queued
────────────────────────────────
[Refresh]
```

- (Call, 2026-12-28: the shape follows the redesigned `/overwatch list`, see "Discord" in the overview. Was: numbered lines with the buttons "Errors 1", "Errors 2" stacked below them.) A `discord.ui.LayoutView` with one container; a scan's button stands right below its text, holds that scan's id, and is there only when the scan has errors. With more than one page: `Page P of Q`, `◀ Previous`, `Next ▶`.
- A scan of a target is named as the list names the target: `with_search`, the category path and the filters, cut short. These helpers are in `discord_bot/overwatch_view.py` and take an `OverwatchTargetSummary`, so what both views need moves to a module of its own. The words come from `category_name` (`app/overwatch_service.py`). The `label` column above has to hold enough for this, for a removed target and for a `/scrape` too.
- Queued and running scans, 5 per page, from the coordinator's memory. Nothing running: a one-line message. A message sent as a layout can never take plain text again, so "Refresh" shows that line as a layout too, as the list's `__redraw_list` does.
- "Refresh" redraws the same message. When Discord fails such an edit, the old message stays on the screen while the view already holds the new buttons, and no button works any more. The list has this fault too, reported 2026-12-28 and not fixed. These views redraw more often: put in the new content only after Discord took it, and give the list the same cure.
- Retried requests are not counted per worker (retries happen inside the shared client); each retry is a WARNING log line.

### `/workers history`

Same layout, finished scans from the database, newest first, 5 per page, with final status and finish time (`<t:UNIX:f>`, as in the list).

### Error views

- The errors button sends a new message listing that scan's errors, 5 per page: short UUID and message, each with its own "View" button below it, then paging and "Back".
- "View" changes that message in place to the error type, message, UUID and stack trace. It has "Back", which changes the message back to the list.
- An error message or a trace can hold any text, so both are drawn as code.
- The message is a layout, so all its texts together have 4000 characters. A trace too long for that is attached as a text file. In a layout a file shows only through a component that names it (`discord.ui.File`), and "Back" has to take the attachment away again.
- "Back" on the list deletes the errors message; the workers message is still above it.
- All these messages are visible only to the user who ran the command and stop working after 15 minutes without use. Any server member who can see `/workers` can run it and open stack traces (no owner check since chunk 1; accepted by the owner).

## Tests

- Coordinator: limit of 3, same-target refusal, a failing worker does not stop the others. `tests/app/test_scan_queue.py` and the queue parts of the service tests are replaced with it.
- Scan rows: updates per page, final statuses, `interrupted` at startup.
- Error saving with the chain and traceback.
- Cogs: formatting, paging, the three-level back navigation, long trace as a file.
- A scenario `scenarios/test_workers.py`: two scans, one with an error, through running, history and the error views. It is what the pipeline's video shows. The look-alike draws layouts since 2026-12-28, but no `File` component and no file in a layout (`check_layout` in `rules.py`, `drawComponent` in `page.js`): add both, and send one to real Discord with `make discord-contract`.

## Owner's check

1. Start two long scans (`/scrape ... pages:5` twice with different URLs). `/workers running` shows both progressing; "Refresh" updates the numbers.
2. Start a third and a fourth: the fourth shows `queued`.
3. `/workers history` shows finished scans, newest first.
4. Force an error (for example stop the network briefly once a scan is running). The scan has a button with its number of errors, which lists them; "View" shows the stack trace; "Back" returns to the error list, "Back" again closes it and the workers message is still there. (Changed 2026-12-06. Was: also "or scrape a category with no sell listings". Since chunk 2 a category URL is read for its filter form before any scan exists, so a bad category is likely refused there: an error with no scan.)
5. The UUID in Discord matches the one in the log line.
6. Kill the app during a scan and restart: that scan is `interrupted` in history.

## Left to the builder

How the coordinator is structured, wording. Where the coordinator is closed in `build_app`: `ScanQueue.close()` runs there today, before the HTTP client closes and the engine is disposed.

## As built (2026-12-29)

The code is described in `agent_docs/architecture.md`. Where it differs from the text above, or settles what was left open (all calls):

- The coordinator is `ScanPool` (`app/scan_pool.py`), given a `ScanRequest`. "Scans ahead" is 0 when a scan starts at once, else how many were asked for before it. `/scrape` beside running scans says that it may take longer.
- Two targets that list the same ad are scanned side by side now. The ad is stored by one scan at a time, and a list row seen before the ad's last read is not taken for a change, so an old price never replaces a newer one. For that `reads.read_at` is the time the list page was read; it was the time the ad was stored. The read of such an old row points at the latest snapshot, not at the price it saw, which is stored nowhere.
- When Add stores a target but cannot queue its first scan, it says so.
- `scans.label` is JSON (`ScanLabel`: source, category path, URL, search, filter lines), not one text: the lists name a scan as `/overwatch list` names its target, and the product name comes from the class its category has now. The migration fills it for older rows from their targets.
- `scans.started_at` is empty while a scan waits, and stays so when it never started.
- An `interrupted` row gets the time of the start that found it as `finished_at`, so it has its place in the history. `/overwatch list` leaves interrupted scans out of "Last scan".
- What a scan is doing (`fetching details 12/85`) is kept in its stats as `activity`, so an interrupted scan shows how far it was. `finishing` shows only for a `/scrape`.
- A scan whose target was removed while it waited loses its row again.
- Rows from before this chunk show no errors: their texts are in the old stats, and there is nothing a button could open.
- Traces name files from the project or from `~` on, not from the root of the disk. SQL errors are saved without their values (`hide_parameters`). A database error can still quote a seller's text; the owner accepts that (2026-12-29), no further guard is built.
- An unexpected error of any command, the bot's own `/ping` included, is answered and saved by one handler (`OverwatchBot`).
- A target whose stored filters cannot be read is now refused when its scan is asked for; it was a failed scan before.
- Error rows with no scan are shown nowhere in Discord; the log has them.
