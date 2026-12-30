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
- Page HTML in a log message. (Changed 2026-12-29. Was: also personal data. What a seller typed into their own ad may turn up in an error's text; the owner accepts that and wants no guard against it.)

## Design

### Table

```
logs  id, created_at, level, logger, location, message, traceback (nullable), scan_id (nullable)
```

Indexed on `created_at` and on `scan_id`. `scan_id` is a plain number, not a foreign key. (Call.) Since chunk 5 the row of a scan whose target was removed while it waited is deleted, and `Scan skipped: scan_id=N` is logged after that: with a foreign key that line would make its whole batch fail, and lines already saved would stop the row from being deleted.

- `location` is `filename:lineno` from the record, as the console prints it. `handle_error` sets it to where the exception was raised, not to where it was logged, so it cannot be worked out from `logger`.
- `traceback` is the formatted `exc_info` of a record that has one, else empty. Without it the ERROR record `handle_error` writes for an unexpected exception is saved as the bare text `Trace:`. The `errors` table (chunk 5) does not replace it: it holds only what the application catches and saves itself, not what libraries such as discord.py log. The other way round, the trace of an expected error (a `BaseAppError`) is logged at DEBUG, so it is only in `errors`; the id at the start of the error's first line leads there.

### Writing

- A logging handler added by `build_app` next to the console handler. It takes INFO and above; DEBUG stays console only.
- The handler only puts the record on an in-memory queue and returns. A background task writes the queue to the database in batches, every 2 seconds or every 100 records, using its own session.
- The queue is bounded at 10,000 records. When full, the oldest are dropped and one warning with the dropped count is written afterwards.
- If a batch write fails, the batch is discarded and the failure is printed to the console only.
- `message` and `traceback` go through `storable_text` (`app/storable_text.py`): PostgreSQL refuses NUL characters and lone surrogates, and one such line would lose its whole batch.
- Records from SQLAlchemy's own loggers are not saved, to avoid a write that logs a write.
- A worker sets the current scan id in a context variable when it starts; the handler copies it onto each record. Records outside a scan have no scan id.
- Since chunk 5 the id is made in `ScanRecorder.add`, before the scan starts, and each scan runs in a task of its own (`ScanPool`): a context variable set at the start of `ScanPool.__run` ends with that task and needs no reset. The start, page and finish lines already carry `scan_id=` in their text, and the finish line the ids of the scan's errors. An error's first line opens with the id it is saved under. `Scan refused` is logged before there is a scan and has no id.
- `handle_error` lines logged inside a scan (a failed list page, a failed detail page) get the scan id the same way, so they sit next to the scan's own lines.
- On shutdown the queue is flushed before the engine is disposed. `build_app` closes the scans first (`ScanPool.close()`, which cancels the running ones), then the HTTP client, then the engine: the flush belongs after the scans are closed, so their last lines are saved. A closed pool raises `RuntimeError` for a scan asked for after that (2026-12-28), which the cog saves; a line that comes after the flush is in the console only.

The console output stays as it is.

### Cleaner

- New setting `log_retention_days`, kind `days`, default 90, minimum 1, editable in `/settings`. (Since chunk 6: a `SettingKey`, a `SettingDeclaration` with a new `SettingKind` and a maximum in `app/setting_declarations.py`, and a migration that inserts the default. `SettingsService.load` fails at start when a declared setting has no row. `/settings` lists it without further work, but `test_settings.py` compares the whole text.)
- The cleaner runs once at every start and then every 24 hours while the app is up. (`ScanScheduler.running()` shows how such a loop is started and stopped in `build_app`.) No last-run time is stored; running it more often is harmless.
- It deletes log rows older than the retention and logs how many were removed.

## Tests

- Handler and writer against the real database: batching, scan id from the context, level filter, SQLAlchemy loggers excluded.
- `location` is the raise site for an error logged by `handle_error`; `traceback` is filled for a record with `exc_info` and empty for one without.
- Queue overflow and a failing write, neither raising; a line with a NUL character is saved.
- A waiting scan whose target is removed: its row goes, its `Scan skipped` line is saved.
- Cleaner with a fake clock: deletes only rows past retention.
- No scenario of its own is needed: nothing new shows in Discord but one line of `/settings`, which chunk 6's scenario can check. For the pipeline start with `--no-video 'logs are only in the database'`.

## Owner's check

1. Run a scan, take its id from its start line in the console (`scan_id=`; `/workers history` does not show ids).
2. In `psql`: `select created_at, level, message from logs where scan_id = <id> order by id;` shows the worker's start line, one line per page, and the finish line.
3. `select count(*) from logs where scan_id is null;` shows startup and scheduler lines.
4. `/settings` shows "Log retention: 90d".
5. In `psql`, backdate a few rows: `update logs set created_at = now() - interval '100 days' where id in (...);` then restart. The rows are gone and a log line reports the count.

## Left to the builder

Batch sizes within the limits above, the exact shutdown order in `build_app`, whether the id shown in `/workers history` needs to be added there for step 1.

## As built (2026-12-30)

The code is described in `agent_docs/architecture.md`. What was left open, or differs from the text above (all calls):

- The queue is written every 2 seconds, up to 100 records in one commit, one commit after another until it is empty. Reaching 100 does not start a write by itself: at two seconds the queue would need 5,000 records a second to overflow.
- At the stop what is still queued is written, for at most 5 seconds, so that a database that does not answer cannot keep the application running.
- Docker's stop signal (SIGTERM) used to cancel every task at once, the writer among them. It is now handled as Ctrl+C is, so the last lines are saved.
- The handler turns the record into its row at once, as the console handler formats it at once: what a message was given may have changed by the time it is written.
- The line about a failed write names only the root cause; it has a logger of its own, which is never saved.
- The writer starts once the database is migrated and ends after the scans and the HTTP client are closed. `Database is reachable` and the migration's lines come before it, an error that ends the application after it: those are in the console only.
- The retention may be 1 to 3650 days, typed as `90` or `90d`. A changed one applies at the next cleaning, at the latest a day later.
- The scheduler's loop became `repeated_action`, which the cleaner uses too.
- `/workers history` still shows no scan ids. The owner's check takes them from the `Scan started` lines, which are in `logs` as well.
