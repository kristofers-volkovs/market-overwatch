# Chunk 7: logs in the database

Read `2026-11-28-00-overview-design.md` first. Builds on chunks 1 to 6.

## Intent

Keep the application's logs where they can be queried next to the scans they belong to, so a problem from last week can be debugged without the terminal output. Keep them for three months.

## Goals

- Log records saved to a `logs` table, each tied to its scan when it has one.
- A daily cleaner that deletes old log rows.
- Retention editable in `/settings`.

## Non-goals

A Discord view for logs. Cleaning any other table.

## Anti-goals

- Logging that slows or blocks a scan.
- A failure to write logs that crashes the app, or that logs about itself in a loop.
- Personal data or page HTML in a log message. (Since chunk 4 the scan lines carry the target's URL, search words and filters, which is none of these.)

## Design

### Table

```
logs  id, created_at, level, logger, location, message, traceback (nullable), scan_id (nullable)
```

Indexed on `created_at` and on `scan_id`.

- `location` is `filename:lineno` from the record, as the console prints it. `handle_error` sets it to where the exception was raised, not to where it was logged, so it cannot be worked out from `logger`.
- `traceback` is the formatted `exc_info` of a record that has one, else empty. Without it the ERROR record `handle_error` writes for an unexpected exception is saved as the bare text `Trace:`. The `errors` table (chunk 5) does not replace it: it holds only what the application catches and saves itself, not what libraries such as discord.py log.

### Writing

- A logging handler added by `build_app` next to the console handler. It takes INFO and above; DEBUG stays console only.
- The handler only puts the record on an in-memory queue and returns. A background task writes the queue to the database in batches, every 2 seconds or every 100 records, using its own session.
- The queue is bounded at 10,000 records. When full, the oldest are dropped and one warning with the dropped count is written afterwards.
- If a batch write fails, the batch is discarded and the failure is printed to the console only.
- Records from SQLAlchemy's own loggers are not saved, to avoid a write that logs a write.
- A worker sets the current scan id in a context variable when it starts; the handler copies it onto each record. Records outside a scan have no scan id.
- Since chunk 4 the id is made in `TargetScanService.scan_stored_target`, which inserts the `scans` row before its start line; the start and finish lines already carry `scan_id=` in their text. The line saying a queued scan was skipped because its target was removed has no scan. Chunk 4's `ScanQueue` runs every job in one task, so a context variable set by one scan is still set for the next job in that task: whatever runs the scans by then must reset it when a scan ends.
- `handle_error` lines logged inside a scan (a failed list page, a failed detail page) get the scan id the same way, so they sit next to the scan's own lines.
- On shutdown the queue is flushed before the engine is disposed. `build_app` closes the scans first (`ScanQueue.close()` since chunk 4, which cancels the running one), then the HTTP client, then the engine: the flush belongs after the scans are closed, so their last lines are saved. A closed queue raises `RuntimeError` for a scan asked for after that (2026-12-28), which the cog logs; a line that comes after the flush is in the console only.

The console output stays as it is.

### Cleaner

- New setting `log_retention_days`, kind `days`, default 90, minimum 1, editable in `/settings`.
- The cleaner runs once at every start and then every 24 hours while the app is up. No last-run time is stored; running it more often is harmless.
- It deletes log rows older than the retention and logs how many were removed.

## Tests

- Handler and writer against the real database: batching, scan id from the context, level filter, SQLAlchemy loggers excluded.
- `location` is the raise site for an error logged by `handle_error`; `traceback` is filled for a record with `exc_info` and empty for one without.
- Queue overflow and a failing write, neither raising.
- Cleaner with a fake clock: deletes only rows past retention.
- No scenario of its own is needed: nothing new shows in Discord but one line of `/settings`, which chunk 6's scenario can check. For the pipeline start with `--no-video 'logs are only in the database'`.

## Owner's check

1. Run a scan, take its id from `/workers history`.
2. In `psql`: `select created_at, level, message from logs where scan_id = <id> order by id;` shows the worker's start line, one line per page, and the finish line.
3. `select count(*) from logs where scan_id is null;` shows startup and scheduler lines.
4. `/settings` shows "Log retention: 90d".
5. In `psql`, backdate a few rows: `update logs set created_at = now() - interval '100 days' where id in (...);` then restart. The rows are gone and a log line reports the count.

## Left to the builder

Batch sizes within the limits above, the exact shutdown order in `build_app`, whether the id shown in `/workers history` needs to be added there for step 1.
