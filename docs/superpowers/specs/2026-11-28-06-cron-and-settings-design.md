# Chunk 6: cron and settings

Read `2026-11-28-00-overview-design.md` first. Builds on chunks 1 to 5.

## Intent

Make overwatch run by itself: a quick look at every target each hour, a full pass each day, with both intervals changeable from Discord.

## Goals

- A settings table, loaded at start, editable through `/settings`.
- A scheduler that queues shallow and deep scans for every active target.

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

(Since 2026-12-28 lists are layouts, see "Discord" in the overview. This message has one select and no buttons per entry, so a plain message does as well; the look-alike draws a select in either. Left to the builder.)

Picking a setting opens a popup with its current value. Input accepts `90m`, `2h`, `1d` or a bare number of minutes. On success the message is redrawn; on a bad value a short error is shown and nothing changes.

### Scheduler (`src/app`)

A loop started by `build_app` that wakes every 30 seconds. For each target that is not deleted:

1. Find the start time of its latest deep scan and of its latest scan of any kind, ignoring `interrupted` ones.
2. Deep is due when there is no deep scan, or the latest deep scan started at least the deep interval ago.
3. Shallow is due when the latest scan of any kind started at least the shallow interval ago.
4. Deep due: queue a deep scan (20 pages). Otherwise shallow due: queue a shallow scan (1 page). When both are due only the deep scan runs, which is the collision rule.
5. A target already queued or running is skipped: the scheduler asks the coordinator first and logs nothing for it.

- Since chunk 5 a scan is asked for with `ScanPool.submit(ScanRequest(...))`: target, target id, kind, page limit and `work`, which for a stored target is `TargetScanService.scan_stored_target` with its `target_id` (see `OverwatchService.__queue_deep_scan`). `ScanPool.has_target` answers whether a target has a scan waiting or running. `ScanKind` already has `shallow` and `deep`; 🔄 in `/overwatch list` and Add queue `deep` with 20 pages. A `scans` row has `started_at` once its scan has started; a waiting scan has none, and an `interrupted` one may have none. `ScanRepository.last_finished_at_by_target` serves the list's last scan (latest finish, interrupted scans left out); the start-time query above is new. A queued scan of a target removed meanwhile is skipped with no `scans` row. `OverwatchTargetRepository.list_active` gives the targets not deleted, oldest first; `get_active` one of them, or `None`. `OverwatchService.request_scan` is the path of 🔄: always `deep`, so the scheduler needs its own way to queue a kind and a page limit. The deep page limit is `MAX_PAGES` (`app/listing.py`).
- Add and 🔄 write `deep` rows like the schedule's, so pressing 🔄 moves the target's next deep scan a full interval on. (Call: it is a full pass either way.)
- A scheduled scan posts nothing to the channel, like every scan of a target since chunk 4 (owner, 2026-12-12).
- A shallow scan writes reads only for the ads on page 1. An ad further down gets no read from it; that says nothing about whether it is still listed.
- A failed or partial scan counts as done for timing; the target is tried again at the next interval, not immediately. This includes a target whose stored filter ss.lv no longer offers (chunk 4): it fails at every interval until the owner removes it, and each failure is in `/workers history`.
- A shallow scan of a filtered target is four list requests, not one: the form read, the session start, the POST and the filtered page (chunk 2). A plain category or a search is one. At the 2-second request spacing that is about 6 extra seconds per filtered target per hour.
- Because due times come from the `scans` table, a restart continues where it left off, and an overdue target is scanned once.
- The loop reads intervals from the settings service on every wake, so an edit applies within 30 seconds.
- An exception inside one wake is saved as an error (`ErrorService.save`, chunk 5) and the loop continues.

## Tests

- Due logic as a pure function over (now, latest deep start, latest any start, intervals): each row of the rules above, the collision, the never-scanned target, the interrupted scan.
- Scheduler with a fake clock and a mocked coordinator.
- Settings service: load, edit, validation.
- Cog: formatting and the edit popup's parsing.
- A scenario `scenarios/test_settings.py`: a refused value, an accepted one, and a scan that starts because of it. It is what the pipeline's video shows.

## Owner's check

1. `/settings` shows 1h and 24h.
2. Edit the shallow interval to `2m`. Within a few minutes `/workers history` shows a new `shallow` scan for every target, then another two minutes later.
3. Edit the deep interval to `5m` (shallow still `2m`): a `deep` scan appears, and no shallow scan starts for that target at the same moment.
4. Restart the app: no extra scans fire at startup beyond those that are due.
5. Set deep back to `1d` first, then shallow to `1h` (the other order is refused, deep must stay longer than shallow).

## Left to the builder

How the loop is started and cancelled in `build_app` (it must stop before the pool is closed: `submit` on a closed `ScanPool` raises `RuntimeError`), the query shape for latest scan times, wording.
