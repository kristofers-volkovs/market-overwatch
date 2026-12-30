# Chunk 6: cron and settings

Read `2026-11-28-00-overview-design.md` first. Builds on chunks 1 to 5.

## Intent

Make overwatch run by itself: a quick look at every target each hour, a full pass each day, with both intervals changeable from Discord.

## Goals

- A settings table, loaded at start, editable through `/settings`.
- A scheduler that queues shallow and deep scans for every active target.
- `/workers history` can hide the shallow scans.

## Non-goals

Alerts. Per-target intervals. Logs in the database (chunk 7).

## Anti-goals

- A scan repeated or skipped because the app restarted.
- A burst of scans after a long downtime: one overdue scan per target, not one per missed interval.
- A setting that needs a restart to take effect.

## Design

### Settings

```
settings  key, value, updated_at
```

| Key | Default | Meaning |
|-----|---------|---------|
| `shallow_scan_interval_minutes` | 60 | Gap between shallow scans of a target |
| `deep_scan_interval_minutes` | 1440 | Gap between deep scans of a target |

- Each setting is declared once in code: key, display name, kind (`duration`, stored as minutes; chunk 7 adds `days`), default, minimum. The kind decides how a value is parsed and shown. `/settings` lists exactly the declared settings.
- The migration inserts the defaults. A settings service loads all rows at start, keeps them in memory, and on an edit writes the row and updates memory together.
- Values are validated on edit: whole minutes, at least 1; deep must be longer than shallow.
- These are separate from `Settings` in `configs`, which stays for environment values.

### `/settings`

```
Settings
  Shallow scan interval: 1h
  Deep scan interval: 24h
[Edit setting ▾]
```

(Since chunk 5 `BoxView` (`discord_bot/box_view.py`) is the base of every list: it answers and saves errors, and `replace_with` redraws. Use it here too, with the select in an action row. The popup is a modal and needs its own `on_error` that calls `answer_unexpected_error`, as `FieldModal` in `filter_view.py` has.)

Picking a setting opens a popup with its current value. Input accepts `90m`, `2h`, `1d` or a bare number of minutes. On success the message is redrawn; on a bad value a short error is shown and nothing changes.

### Scheduler (`src/app`)

A loop started by `build_app` that wakes every 30 seconds. For each target that is not deleted:

1. Find the start time of its latest deep scan and of its latest scan of any kind, ignoring `interrupted` ones.
2. Deep is due when there is no deep scan, or the latest deep scan started at least the deep interval ago.
3. Shallow is due when the latest scan of any kind started at least the shallow interval ago.
4. Deep due: queue a deep scan (20 pages). Otherwise shallow due: queue a shallow scan (1 page). When both are due only the deep scan runs, which is the collision rule.
5. A target already queued or running is skipped: the scheduler asks the pool first and logs nothing for it.

What chunk 5 left to build on:

- **Asking for a scan:** `ScanPool.submit(ScanRequest(...))` with target, target id, kind, page limit and `work`, which for a stored target is `TargetScanService.scan_stored_target`. `OverwatchService.__queue_deep_scan` does this for Add and 🔄, always `deep` with `MAX_PAGES` (20, `app/listing.py`), so the scheduler needs the same with a kind and a page limit.
- **Targets:** `OverwatchTargetRepository.list_active` gives those not deleted, oldest first; `scan_target_from_stored` turns one into a `ScanTarget`.
- **Already busy:** `ScanPool.has_target` answers whether a target has a scan waiting or running. A press of 🔄 can still come between that question and `submit`, which then raises `ScanAlreadyQueuedError`: treat it as the skip of step 5, not as an error.
- **Start times:** a `scans` row has `started_at` once its scan has started. A waiting scan has none, and an `interrupted` one may have none. The start-time query is new; `ScanRepository.last_finished_at_by_target` serves only the list's last scan.
- **Removed targets:** a queued scan whose target is removed before its turn deletes its own row again.
- **Restart:** `ScanRecorder.interrupt_unended()` runs in `build_app` before the services are built. The scheduler starts after it.

Rules:

- **A target that cannot be queued must not be tried at every wake.** Since chunk 5 a target whose stored filters cannot be read is refused before it has a `scans` row, so by the rules above it stays due and would save an error every 30 seconds. After a target failed to be queued, keep that in memory and try it again only after the shallow interval. (Call.)
- One target's error does not keep the others from being queued: catch per target, not only per wake.
- Three scans run at once and the rest wait in the order asked for. When many targets are due together, a `/scrape` or 🔄 asked for then waits behind all of them. Accepted; its reply says how many are ahead. (Call.)
- Add and 🔄 write `deep` rows like the schedule's, so pressing 🔄 moves the target's next deep scan a full interval on. (Call: it is a full pass either way.)
- A scheduled scan posts nothing to the channel, like every scan of a target since chunk 4 (owner, 2026-12-12).
- A shallow scan writes reads only for the ads on page 1. An ad further down gets no read from it; that says nothing about whether it is still listed.
- A failed or partial scan counts as done for timing; the target is tried again at the next interval, not immediately. This includes a target whose stored filter ss.lv no longer offers (chunk 4): it fails at every interval until the owner removes it, and each failure is in `/workers history`.
- A shallow scan of a filtered target is four list requests, not one: the form read, the session start, the POST and the filtered page (chunk 2). A plain category or a search is one. At the 2-second request spacing that is about 6 extra seconds per filtered target per hour.
- Because due times come from the `scans` table, a restart continues where it left off, and an overdue target is scanned once.
- The loop reads intervals from the settings service on every wake, so an edit applies within 30 seconds.
- An exception inside one wake is saved as an error (`ErrorService.save`, chunk 5) and the loop continues. An error with no scan is shown nowhere in Discord, only in the log and the `errors` table.

### `/workers history`

With six targets the schedule adds about 140 shallow scans a day, so a failed deep scan is soon many pages back. The owner wants to be able to hide them (2026-12-29).

- A button beside the paging buttons: `Hide shallow scans`, and `Show shallow scans` once they are hidden. It redraws the list from page 1; paging keeps the choice. (Call: the list opens with every scan shown, and the button hides all shallow scans, failed ones too.)
- The button is there also when hiding leaves no scan to list, so that the choice can be taken back. Today an empty list is one line without buttons (`text_only_view`).
- `ScanRepository.count_ended` and `list_ended` need the choice, so that pages stay full. `/workers running` stays as it is.

## Tests

- Due logic as a pure function over (now, latest deep start, latest any start, intervals): each row of the rules above, the collision, the never-scanned target, the interrupted scan.
- Scheduler with a fake clock and a mocked pool: a busy target, `ScanAlreadyQueuedError` from `submit`, a target that cannot be queued (one error, not one per wake, and the others still queued).
- Settings service: load, edit, validation.
- Cog: formatting and the edit popup's parsing.
- History: hidden shallow scans are left out of the pages and their count, paging keeps the choice, a history of only shallow scans can be shown again.
- A scenario `scenarios/test_settings.py`: a refused value, an accepted one, and a scan that starts because of it. It is what the pipeline's video shows. It cannot wait a real minute: give the last scan an older `started_at` by SQL, and make the 30 seconds between wakes something the harness can shorten. The other scenarios must not get scans they did not ask for.

## Owner's check

1. `/settings` shows 1h and 24h.
2. Edit the shallow interval to `2m`. Within a few minutes `/workers history` shows a new `shallow` scan for every target, then another two minutes later.
3. Edit the deep interval to `5m` (shallow still `2m`): a `deep` scan appears, and no shallow scan starts for that target at the same moment.
4. Restart the app: no extra scans fire at startup beyond those that are due.
5. Set deep back to `1d` first, then shallow to `1h` (the other order is refused, deep must stay longer than shallow).
6. `/workers history`: `Hide shallow scans` leaves the deep scans and `/scrape`s; `Show shallow scans` brings the rest back.

## Left to the builder

How the loop is started and cancelled in `build_app` (it must stop before the pool is closed: `submit` on a closed `ScanPool` raises `RuntimeError`), the query shape for latest scan times, wording.

## As built (2026-12-29)

The code is described in `agent_docs/architecture.md`. What was left open, or differs from the text above (all calls):

- A setting has a maximum too, a year: a longer one would not fit its column.
- `settings.value` is a whole number, not text; the kind says what it counts.
- `1440` shows as `24h`, never as days, and an interval that is no whole number of hours in minutes (`90m`).
- Every submit draws the `/settings` message anew, a refused one too. Discord probably sends nothing when the option a select still shows is picked again, and the owner could not have tried the same setting a second time. A window closed without submitting is not covered: section 6 of `docs/discord_manual_pass.md` asks what happens then.
- The scheduler wakes once right at the start, then every 30 seconds. It can find a target between `/overwatch add` storing it and queueing its first scan; that is no failure, Add reports the scan as queued.
- The scheduler's task lives in `ScanScheduler.running()`, a context manager around the `yield` of `build_app`, so it has ended before the pool closes.
- Add, 🔄 and the scheduler ask for a scan through one function, `target_scan_request`.
- A history without its shallow scans and with nothing left says `Only shallow scans have finished so far.` above the button.
