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

- A coordinator accepts scan requests (a target scan, or a `/scrape`) and runs at most 3 at once; further requests, a `/scrape` included, wait as `queued` (owner). It replaces chunk 1's one-scrape guard and chunk 4's queue.
- A worker is one running scan. A request for a target that is already queued or running is refused and logged.
- Each worker logs its goal at start (target, kind, page limit), one INFO line per finished list page, and its stats and error UUIDs at finish.
- The coordinator can be asked whether a target is queued or running, so callers can check without triggering a refusal. A refused request creates no `scans` row.
- Workers only speed up the work between requests; the gate still spaces every request.

### Live state

- Each worker keeps its stats in memory with a short status text: `queued`, `listing page 3/7`, `fetching details 12/85`, `finishing`. All list pages come before any detail page (chunk 1), so the detail count runs over the rows of every page read.
- The worker writes its stats and status to its `scans` row after every ad, in the same commit as that ad (owner), and after each list page while listing. At the end it sets the final status and `finished_at`.
- `/scrape` now also gets a `scans` row: kind `manual`, `target_id` empty. Its product data is still not stored.
- `scans` gains `label` (what was scanned, in words: URL or search plus filters) so history can show manual scans and scans of removed targets.
- `scans.status` gains `queued` and `interrupted`. At startup every row still `queued` or `running` is set to `interrupted`.

### Errors

```
errors  id (uuid), scan_id (nullable), error_type, message, stack_trace, created_at
```

- Every exception caught inside a scan, and every unexpected exception at a command's edge, is saved. The UUID is logged with the error and listed in the worker's finish line.
- `stack_trace` is the full chain as `handle_error` renders it, with the traceback. `handle_error` only logs today, so split its rendering into a function in `configs` that returns the text, and have `handle_error` use it.
- Saving goes through an error service in `app`; cogs call it at the command edge. If the save itself fails (database down), the error is logged to the console and nothing is raised.
- The error count in the stats is the number of rows for that scan.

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

- Coordinator: limit of 3, same-target refusal, a failing worker does not stop the others.
- Scan rows: updates per page, final statuses, `interrupted` at startup.
- Error saving with the chain and traceback.
- Cogs: formatting, paging, the three-level back navigation, long trace as a file.

## Owner's check

1. Start two long scans (`/scrape ... pages:5` twice with different URLs). `/workers running` shows both progressing; "Refresh" updates the numbers.
2. Start a third and a fourth: the fourth shows `queued`.
3. `/workers history` shows finished scans, newest first.
4. Force an error (for example stop the network briefly, or scrape a category with no sell listings). The scan shows an error count; "Errors N" lists it; "View 1" shows the stack trace; "Back" returns to the error list, "Back" again closes it and the workers message is still there.
5. The UUID in Discord matches the one in the log line.
6. Kill the app during a scan and restart: that scan is `interrupted` in history.

## Left to the builder

How the coordinator is structured, wording.
