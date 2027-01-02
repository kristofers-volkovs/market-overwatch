# Market Overwatch: build overview

Agreed with the owner on 2026-11-28. This file holds the chunk order and the decisions that span chunks. Each chunk has its own short design doc, written and approved just before that chunk is built.

## Intent

Track the local secondhand market over time. Scrape ss.lv listings on request and on a schedule, keep price history in PostgreSQL, hand the data back as CSV through Discord. Single user. More stores will be added later, so nothing specific to ss.lv may leave its scraper package.

## Chunks

Every chunk ends with something the owner can do in Discord to see that it works.

| # | Chunk | Owner's check |
|---|-------|---------------|
| 1 | Scrape to CSV: scraper Protocol, ss.lv list and detail parsers, retries, `/scrape url pages`. Built; as built: end of its doc | `/scrape` a category, open the CSV |
| 2 | Filters and search: read the filter form, one-at-a-time filter message, filtered scan, `search` option. Built; as built: end of its doc | `/scrape` with a price maximum, every row is under it |
| 3 | Typed products: typed classes, ss.lv mapping table, typed CSV columns. Built; as built: end of its doc | Same `/scrape`, CSV has typed columns |
| 4 | Storage and overwatch: targets, products, snapshots, reads, scans; `/overwatch add`, `/overwatch list` with buttons for the CSV, a scan now and removal. Built; as built: end of its doc | Add a target, list it, download its CSV, scan again and see only reads written |
| 5 | Workers and errors: pool of 3, live stats, errors with UUIDs, `/workers running`, `/workers history`. Built; as built: end of its doc | Watch two scans, open history, open an error |
| 6 | Cron and settings: settings table, `/settings`, shallow and deep scans, the shallow ones hidden from the history on request. Built; as built: end of its doc | Set the shallow interval to 2 minutes, see scans appear |
| 7 | Logs in DB: log rows with scan id, daily cleaner. Built; as built: end of its doc | Query one scan's logs; lower retention, old rows go |

One chunk is built per session. At the start of a session: read this file and the chunk's doc, compare the doc with the code as it then stands, correct the doc first if an earlier chunk changed something it relies on, then write the implementation plan and build. Implementation plans are written in that session, not ahead of time.

Since 2026-12-28 a chunk ends with the review pipeline (the command `review-pipeline`, see its skill) when the owner asks for it in the task: checks, two reviewers, a merge check with the risks (since 2026-12-30), a video and a pull request. So a chunk needs a branch named after what it changes, and a scenario that shows its commands from the owner's side, which is also what the video records.

Not built now: alerts, price statistics (average, median). Snapshots keep every price, so both can be added without a schema change.

## Decisions that span chunks

Marked (owner) when the owner decided it, (call) when the assistant chose and the owner has not objected.

### Scraping

- (owner) Filters are applied by ss.lv, not locally, to keep request volume low. A filtered scan uses its own throwaway cookie jar; see "Category Filters" in `agent_docs/sslv_site.md`.
- (owner) Only ads that are for sale and have a price. Page cap is 20.
- (owner) Detail pages are fetched only for products not seen before.
- (owner) A seen product gets a new snapshot when its price or any list-row column changed since the last scan; only then is its detail page fetched again. Edits not visible in the list row go unnoticed. (As built in chunk 4, `row_changed`: a row whose labels are not the set the latest snapshot's row had, as when the same ad is seen through a search or an overlapping target, is compared by price and currency only. Title and description are never compared.)
- (call) Search targets get no filters. Search result pages have no filter form. A search starts at once, with no filter message (chunk 2).
- (call) Any doubt about a filter fails the scan with an error; a scan never falls back to unfiltered rows. A filtered scan reads the category's form again every time and refuses a filter whose field or option is no longer in it, so this also holds for stored targets (chunks 4 and 6). A category page with no filter form is refused before anything starts. (Chunk 2, as built.)
- (call) On a filtered list a redirect on a later page is an error (`filter was lost or the list shrank`), not the end of the list as on a plain list: a lost filter session answers the same way. The pages already read are kept and the scan is partial. (Chunk 2, as built.)
- (owner) Several workers may run at once, but every request goes through one rate gate.
- (call) A scan reads all its list pages before any detail page, so the list cannot shift under it. A list page that fails ends the listing; the rows already read still get their detail pages and the scan is partial. (As built in chunk 4, owner 2026-12-12: a target scan whose listing failed before any page was read is `failed`, not `partial`; detail page errors alone leave it `finished`.)
- (call) A worker is one scan of one target. At most 3 run at once.

### Data

- (owner) Product details are stored exactly as the source gave them: label and value pairs, values untouched, plus the source's field key (`tdo_N` for ss.lv). This blob is never rewritten.
- (owner) Real columns: source, source id, url, category path, title, price, currency, timestamps.
- (owner) Typed product classes live in code only. They are built from the raw pairs on every read. No migration when a class changes. Filtering by typed fields happens in Python.
- (call) Product type and category are not stored. The database keeps the category path; the type comes from the scraper's mapping table at read time. Storing the type would break the rule above.
- (owner) No soft delete on snapshots. Soft delete (`created_at`, `is_deleted`, `deleted_at`) only on overwatch targets.
- (owner) The table that records one scan of one target is `scans`, kind `shallow`, `deep` or `manual`. Reads, errors and logs point at a scan.
- (call) Title and price sit on the snapshot, since sellers edit both. The product row keeps identity only.
- (owner) The full ad description is read and kept as the seller wrote it; it will later be parsed to extract information. (Changed 2026-12-05: the owner overruled the call. Was: (call) The full ad description is not stored. It is free text where sellers type phone numbers and names.)
- (owner) No personal data and no original HTML is stored. (Note 2026-12-05: the description is stored as the seller wrote it, so it may hold a phone number or name the seller typed; nothing from it goes into a contact field, and the contacts table stays unread except its location row.) (Owner, 2026-12-29: what a seller typed into their own ad may also turn up in a saved error or a log line. That is accepted; no guards are built against it.)

### Discord

- (owner) Filters are entered one at a time: a message lists the chosen filters with an "Add filter" dropdown; a range field opens a min/max popup, a choice field opens a dropdown. (As built in chunk 2: a choice field with more than 25 options takes typed text matched against its options, and a range of choices takes two dropdowns. The message is `FilterPrompt`, reused by every command that takes filters.)
- (call) An ss.lv URL in a bot message is wrapped in `<...>` so Discord shows no link preview; search words and filters are written `search rtx 3060` and `filters Cena: max 300, Stāv.: lietota` (`discord_bot/formatting.py`, chunk 2). Later chunks' message mock-ups show content, not this wording.
- (owner) A `/scrape` asked for while scans are running waits in a queue. (As built in chunk 4: `ScanQueue`, one scan at a time, shared by `/scrape` and target scans; chunk 1's refusal is gone. Since chunk 5 `ScanPool`, three at once.)
- (owner) `/workers running` shows only scans that have not finished (running, and waiting in the queue). `/workers history` shows finished scans, 5 per page.
- (call) Scan results are posted as a normal channel message, not as a reply to the command. A 20-page scan takes about 20 minutes and Discord's reply window is 15. (As built in chunk 4, owner 2026-12-12: this holds for `/scrape`'s result and for a target's CSV. A scan of a target posts nothing; it ends in the log, and from chunk 5 in `/workers history`. `/overwatch list` is ephemeral.)
- (owner, 2026-12-28) A list the bot shows is easy to read at a glance: one box, each entry with its own row of buttons right below it, no entry numbers, and buttons the owner can tell apart (`CSV`, 🔄 for a scan, 🗑️ to stop watching) with a line that says what they do. `/overwatch list` is built so (`OverwatchListView`, a `discord.ui.LayoutView`).
- (call, 2026-12-28) Every later list follows it: a layout of at most 40 components and 4000 characters, buttons through `CallbackButton` (`discord_bot/callback_button.py`), and `Page P of Q` with `◀ Previous` / `Next ▶` only when there is more than one page. (As built in chunk 5: `BoxView`, `page_line` and `paging_buttons` in `discord_bot/box_view.py` give all of this. A redraw puts a new view in place of the old one, so the buttons survive an edit Discord refused.)
- (call, as built in chunk 5) Every unexpected error is saved: inside a scan with `ScanRecorder.save_error`, anywhere else with `ErrorService.save`, which logs it too. What a command, view or modal raises is answered and saved by `answer_unexpected_error` (`discord_bot/error_reply.py`).
- (call, 2026-12-28) No message of the bot notifies anybody (`allowed_mentions` of the bot). In a layout, text typed by the owner or taken from a site is drawn as code where it could otherwise turn into a link.
- (owner) Commands answer anyone who can see them. (Changed 2026-12-05: the owner check and `DISCORD_OWNER_ID` were removed. Was: (call) commands answer only the owner.)

### Cron, logs

- (owner) Shallow scan every 1 h (first page), deep scan every 24 h (all pages up to the cap). When both are due, only the deep scan runs. Intervals are rows in the settings table, editable from Discord.
- (call) Due times come from the last finished scan in the database, so a restart neither skips nor repeats a scan. (The chunk 6 doc counts from `started_at`. Since chunk 5 it is empty while a scan waits, and scans cut off by a stop are `interrupted`; those do not count.)
- (call) `/overwatch add` starts a deep scan of the new target at once. (As built in chunk 4: it is queued with kind `deep`, so it counts as the target's first deep scan for chunk 6's due times; so does every press of 🔄 in `/overwatch list`.)
- (owner) Application logs are saved in the database and deleted after 3 months by a daily cleaner.
- (call) Only INFO and above is saved. Scans, errors, products, snapshots and reads are never cleaned.

## Open questions

- Parsing the description for information is in no chunk yet (owner, 2026-12-05: not now). When it is planned: ss.lv alters description text (a space after commas inside numbers, "6788, 07 EUR"; changed capitals, "Rtx"), which matters for reading numbers from it.
