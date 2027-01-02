# Market Overwatch

Personal ss.lv classifieds watcher driven by a Discord bot. Its `/scrape` command scrapes an ss.lv category or search on request and posts the ads in the channel as a CSV. Its `/overwatch` command watches categories and searches, keeping what each scan sees in PostgreSQL, and hands a target's ads back as a CSV. Each target is scanned again by itself, every hour and every day.

## What it is

A personal, single-user, non-commercial tool. It watches ss.lv listings, keeps what it finds in PostgreSQL, and talks to its one user through a Discord bot, which is its only interface. The whole thing runs as two containers, the app and its database, under Docker Compose.

## Requirements

- Docker, with Compose v2
- Make
- [uv](https://docs.astral.sh/uv/)

uv installs Python 3.14 itself; no system Python is needed.

## Setup

```bash
cp .env.template .env      # then fill in POSTGRES_PASSWORD and DISCORD_BOT_TOKEN
uv sync
uv run pre-commit install
make run-db
make run
```

## Commands

| Target | Does |
| --- | --- |
| `make run` | Runs the app on the host. Start the database first with `make run-db`. |
| `make run-db` | Starts only PostgreSQL and waits until it is healthy. |
| `make stop-db` | Stops the PostgreSQL container, keeping its data. |
| `make check` | Fixes and formats code, then type-checks and checks import rules. Changes files. |
| `make lint` | The same checks without changing any file. Used by pre-commit. |
| `make test` | Starts PostgreSQL if needed and runs the tests against a throwaway test database. |
| `make browser` | Installs the Chromium that `make scenarios` drives. Needed once. |
| `make scenarios` | Starts PostgreSQL if needed and uses the whole bot through a local look-alike of Discord, in a real browser. Screenshots go to `scenarios/artifacts/`. Do not run it beside `make test`. |
| `make discord-contract` | Runs `make scenarios`, then checks against real Discord that the look-alike refuses and accepts the same messages. Posts to the channel in `DISCORD_CONTRACT_CHANNEL_ID`, whose name must end in `spam-1`, and deletes what it posted. |
| `make migrations title="..."` | Brings the dev database to head, then autogenerates the next numbered revision. |
| `make build` | Builds the Docker images. |
| `make prod` | Builds and starts the full stack (app and database) in the background. |
| `make stop` | Stops and removes the containers. The data volume is kept. |

A finished branch goes through the review pipeline: the command `review-pipeline`, which has a repository of its own and is installed once for all projects. What it runs here is in `review-pipeline.toml`.

## Discord bot

1. Create an application in the [Discord Developer Portal](https://discord.com/developers/applications).
2. On its Bot page, reset the token and copy it into `DISCORD_BOT_TOKEN` in `.env`. No privileged intents are needed.
3. Invite the bot to your server with the OAuth2 URL generator, using the `bot` and `applications.commands` scopes and the Send Messages, Send Messages in Threads and Attach Files permissions. `/scrape` and the "CSV" buttons of `/overwatch list` refuse where the bot lacks the ones it needs to post a CSV: Send Messages (Send Messages in Threads in a thread) and Attach Files.
4. For instant command sync during development, enable Developer Mode in Discord, right-click the server, copy its ID, and set `DISCORD_GUILD_ID` to it in `.env`. Without it, commands sync globally, which can take a while to appear.
5. The bot answers anyone who can see its commands. To keep it to one server, set `DISCORD_GUILD_ID` (commands then exist only there) and turn off Public Bot on the Bot page so no one else can invite it.

## Using `/scrape`

- `/scrape url:<ss.lv category list>` reads the category's filter form and shows a message where filters are added one at a time from "Add filter". Press Start to scrape, with or without filters. The message stops working after 15 minutes without use. ss.lv applies the filters itself; if it did not, the scrape fails with an error instead of returning unfiltered ads.
- `/scrape search:rtx 3060` searches all of ss.lv; `/scrape url:<category> search:3060` searches inside the category. Searches have no filters and start at once.
- `pages` (1 to 20, default 1) caps how many list pages are read. Up to three scans, scrapes and overwatch scans alike, run at once; further ones wait in the order asked, and a scrape that has to wait says behind how many. All of them share the one request ss.lv gets every few seconds, so scans side by side each take longer. The summary and CSV are posted in the channel when it ends. A scrape stores no ads, only that it ran and what went wrong.
- Every CSV starts with `source`, `source_id`, `url`, `category_path`, `title`, `description`, `price`, `currency`, `scraped_at`, `posted_at`, `location`. Video cards add `brand`, `model`, `memory_mb`, `slot`, `condition`; flats add `city`, `district`, `street`, `rooms`, `area_m2`, `floor`, `total_floors`, `series`, `house_type`, `price_per_m2`. A category with no mapping adds one column per ss.lv field label instead. Ads from several kinds at once, as a site-wide search gives, keep only the columns all of them have.

## Using `/overwatch`

- `/overwatch add` takes `url` and `search` as `/scrape` does and shows the same filter message, with Add instead of Start. The target is stored and a scan of up to 20 pages is queued at once (if only that fails, the reply says so: press 🔄 in `/overwatch list`); it posts nothing, its result is in `/workers history`. A target equal to one already watched (same list URL and search words, same filter values in any order) is refused.
- Each scan reads its list pages (up to 20, a shallow scan only the first), then stores each ad: an ad not seen before gets its detail page fetched and is stored with a snapshot; a known ad whose list row is unchanged only gets a read; a changed list row (price or currency, or any cell when the row has the same columns) gets its detail page fetched again and a new snapshot. A change to the title or description alone is not a change, and neither is a row seen before another scan saw the same ad again.
- `/overwatch list` shows the watched targets, 5 a page, with their filters, last scan time and product count, visible only to you. Each target has its own buttons: "CSV" posts its ads in the channel, each with its latest snapshot, typed as in `/scrape`; 🔄 queues another scan of it; 🗑️ asks first, then takes it off the list, keeping its rows in the database. The message stops working after 15 minutes without use.

## Using `/workers`

- `/workers running` shows the scans that run or wait, 5 a page: what each is doing, for how long, and what it has found. "Refresh" brings the message up to date.
- `/workers history` shows the scans that ended, the last one first. A scan that was running when the app stopped is `interrupted`. "Hide shallow scans" leaves out the hourly ones, failed ones included; "Show shallow scans" brings them back.
- A scan with errors has a button with their number, which lists them in a message of its own. "View" shows one in full with its stack trace; "Back" returns, and on the list closes that message. The id shown is the one in the log.
- The messages are visible only to you and stop working after 15 minutes without use. Anyone who can see the command can open the stack traces.

## Scheduled scans and `/settings`

- While the app runs, every watched target gets a shallow scan (its first list page) each hour and a deep scan (up to 20 pages) each day. When both are due only the deep one runs. They post nothing; `/workers history` shows them.
- Times count from the start of the target's last scan, 🔄 and the scan of `/overwatch add` included, as a deep scan. At a start each target gets the one scan it is due for by its earlier scans, however long the app was stopped; a scan the stop cut off (`interrupted`) does not count. A failed scan is not repeated before its next time.
- `/settings` shows both intervals and how long the log is kept. Pick one in "Edit setting" and type `90m`, `2h`, `1d` or a number of minutes for an interval, from 1 minute to a year; it applies within half a minute. The deep interval must stay longer than the shallow one. The log retention is a number of days (`90d`).

## The log

What the app logs to the console it also saves in the `logs` table, except DEBUG lines and those of the database library: time, level, logger, location, message, traceback and the scan the line belongs to. Lines older than the log retention (90 days, see `/settings`) are deleted at every start and once a day. In the console only are lines from before the database is ready or after it is closed, such as an error that ends the app, and lines that could not be written. An error there tells of a failed write, a warning of lines that came faster than they could be written.

To see the lines of one scan, take its id from its `Scan started: scan_id=...` line:

```bash
docker compose exec db sh -c 'psql -U "$POSTGRES_USER" "$POSTGRES_DB"'
```

```sql
select created_at, message from logs where message like 'Scan started%' order by id desc limit 10;
select created_at, level, message from logs where scan_id = 42 order by id;
```

## Migrations

After adding or changing a model, create the next numbered revision from the model changes:

```bash
make migrations title="add listings table"
```

Review the generated file and fix anything autogenerate got wrong, then run `make check`.

There is no separate command to apply migrations: the app brings the database to the latest revision every time it starts, and `make migrations` does the same before generating a new revision.

## Deployment

The app and the database run together under Docker Compose on any machine that has Docker. Copy the repository there, create `.env` as in Setup, then build and start both:

```bash
make prod
```

Both containers restart on their own after a crash or a reboot. The app waits for the database and applies pending migrations at every start, so updating is pulling the new code and running `make prod` again.

Follow the bot's log with:

```bash
docker compose logs -f app
```

Stop and remove the containers with:

```bash
make stop
```

The data is kept in the named volume `market-overwatch_postgres-data` and is there again at the next `make prod`.

Do not run `make run` while the `make prod` stack is up with the same token: two processes would be logged in as the same bot and both would answer.

## Inspecting the database

```bash
docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```
