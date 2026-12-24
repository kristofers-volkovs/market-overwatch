# Scenario tests: proof of concept

Stands apart from the numbered build chunks. Can be built before or after any of them.

**Changed 2026-12-24:** the Discord half of this document is replaced by `2026-12-24-discord-look-alike-design.md`. The bot now connects over a gateway, and a browser at a look-alike page takes the place of `invoke`, `click`, `choose` and `submit_modal`. That covers "Fake Discord REST server", "Invoking a command", the login without a gateway under "Booting the application", and `Gateway latency: unknown`. The scenario database, the ss.lv fake and one function of numbered steps per scenario are still as described here. How to write a scenario today: "Scenario Tests" in `agent_docs/testing.md`.

## Intent

Unit tests call a cog callback with a mocked `Interaction` and a mocked service. Nothing checks the whole wired application: composition root, migrations at start, command registration, command routing, the real service against a real database, and the payload the bot sends back. Scenario tests do that. A scenario is a short list of steps; each step performs one action the way Discord would and then checks the reply and the state.

The proof of concept delivers the harness and one scenario, `/ping`.

## Goals

- A harness that boots the real application from `build_app()` on its own database, with no connection to Discord.
- A way to invoke a slash command by name and options and get back what the bot replied.
- One scenario, `/ping`, passing.
- A scenario reads as numbered steps; a failure names the step that failed.
- `make scenarios` runs them. `make test` does not.

## Non-goals

- Scenarios for commands that do not exist yet.
- Buttons, select menus, modals, autocomplete, deferred replies and follow-ups. The harness should not make them hard to add, but none are built now. (Changed 2026-12-06 in chunk 2: the harness handles deferred replies, edits of the original response, button clicks, select choices and modal submits, and `FakeSslvSite` plays the ss.lv filter session. Autocomplete and follow-ups are still not built. How to use them: "Scenario Tests" in `agent_docs/testing.md`.) (Chunk 4: `invoke` takes a subcommand as `"overwatch add"`, `message_sent` reads the components of a message a reply sent, and `wait_for_scans_to_end` waits for the scan queue, since a scan of a target posts nothing to wait for. Follow-ups are still not built, so the texts `/overwatch list` sends as follow-ups are covered by unit tests only.)
- ss.lv in scenarios. Not part of this work. (Changed 2026-11-29 in chunk 1: scenarios fake ss.lv with `FakeSslvSite`, serving saved pages through `build_app`'s `sslv_transport` seam. Was: later scenarios fetch live ss.lv and check the shape of the result (owner's decision).)
- Testing the gateway connection, the real token, or how Discord renders a message. Those stay with the owner's manual check.

## Anti-goals

- Any request reaching the real Discord API from a scenario run.
- Test-only code, endpoints or settings added to `src/`.
- The development database (`market_overwatch`) or the unit-test database (`market_overwatch_test`) touched by a scenario run.
- A scenario that passes because the harness skipped part of the real path (for example calling the cog callback directly).

## Approaches

| Approach | What it is | Trade-off |
|----------|-----------|-----------|
| A. In-process harness (chosen) | Real `build_app()` in the pytest process. Bot's outbound HTTP goes to a local fake Discord REST server. Inbound interactions are handed to the bot through the same function the gateway calls. | Uses one private discord.py entry point. Does not cover the gateway connection. |
| B. Full fake Discord | As A, plus a fake gateway websocket, application run as a separate process. | Several times the work, brittle, and the extra coverage is discord.py's own connection code. |
| C. Test endpoint in the application | An HTTP endpoint in `src/` that runs a command. | Test code in production, and it bypasses command routing and option parsing. |

The owner picked A.

## Design

### Where it lives

`scenarios/`, a top-level package beside `tests/`, with a `harness/` package beside the scenario files. It never imports from `tests`. Its fixtures (`scenario_settings`, `app`) are in `scenarios/harness/fixtures.py`, registered as a plugin by the repository-root `conftest.py`, which also holds `settings` and `head_revision`, shared with `tests/`. `make check` covers it. The harness's own tests are `tests/scenarios/test_harness.py` and run with `make test`.

Selected by path, no marker: `make scenarios` runs `uv run pytest scenarios`, `make test` runs `uv run pytest tests`. Both start the database first.

### Booting the application

Per scenario:

1. Drop and create database `market_overwatch_scenario`. Do not migrate it; `build_app()` does that, and the scenario checks that it did.
2. Start the fake Discord REST server on a free localhost port.
3. Point discord.py at it by changing one value, `discord.http.Route.BASE`. The webhook module that sends interaction replies imports the same class, and the harness checks that. Restore it afterwards.
4. Build `Settings` explicitly (no `.env` except the PostgreSQL connection values), with a dummy token and a fixed fake guild id.
5. Enter `build_app(settings=...)` and the bot, then `await bot.login(token)`. Login authenticates against the fake server and runs `setup_hook`, which registers the cog and syncs commands. `bot.start()` and `bot.connect()` are never called, so there is no gateway.
6. On exit: close the bot, leave `build_app`, stop the fake server, drop the database.

No change to `src/` is expected. If one turns out to be needed, stop and ask the owner. (Chunk 1 added one: `build_app`'s `sslv_transport`, passed only by scenarios.)

### Fake Discord REST server

A small `aiohttp.web` application (aiohttp is already installed with discord.py). It answers only what the bot needs:

- current user and application info (login)
- bulk command overwrite for the guild (sync); the response gives each command an id
- interaction callback (the reply)
- a message posted to a channel (chunk 1) and an edit of an interaction's original response (chunk 2)

Every request is recorded: method, path, JSON body. A request to a route the fake does not know is recorded and answered with an error, and the scenario fails with the route named, so a new kind of call is noticed rather than silently accepted.

### Invoking a command

```python
reply = await discord.invoke("ping")
reply = await discord.invoke("search", category="cars", max_price=5000)  # later
```

`invoke` builds the `INTERACTION_CREATE` payload Discord would send (command id from the recorded sync, options, a fixed fake user, guild and channel), hands it to the bot's connection state through `parse_interaction_create`, waits until the fake server has recorded the callback for that interaction, and returns it as a small typed object: `content`, `ephemeral`, and the raw payload for anything else. It fails with a clear message if no reply arrives within a short timeout, or if the command name was never synced.

The harness also exposes the recorded command sync, so a scenario can check command names, descriptions and options.

Since chunk 2 a deferred command's reply is read with `wait_for_original_response`, and a message's components are driven with `click`, `choose` and `submit_modal`, each sent as the interaction Discord would send and each returning the bot's reply.

### Writing a scenario

One scenario is one test function. The docstring lists the steps in prose; the body mirrors them with a `step("...")` block each, so a failure report names the step.

```python
async def test_ping(app: ScenarioApp, head_revision: str) -> None:
    """
    1. Boot the application.
    2. Invoke /ping.
    """
    with step("1. boot: database migrated, /ping registered"):
        ...
    with step("2. /ping replies with health"):
        reply = await app.discord.invoke("ping")
        ...
```

The owner describes a scenario in prose; Claude writes the function, runs `make scenarios`, and reports per step.

State checks go straight to the scenario database with SQL through a session the harness provides. They do not go through application services, so a broken service cannot vouch for itself.

### The ping scenario

1. Boot.
   - `alembic_version` in the scenario database equals `head_revision`.
   - The sync request went to the guild route for the configured guild id and contains exactly the commands the application defines (`ping`; `scrape` since chunk 1; `overwatch` since chunk 4), with their descriptions.
2. Invoke `/ping`.
   - One callback recorded, a message reply, ephemeral.
   - Content has `Pong!`, `Database: reachable`, `Migration revision: <head_revision>`.
   - `Gateway latency: unknown`, which is correct here because there is no gateway.

## Documentation

`agent_docs/testing.md` gets a "Scenario tests" section: what they are, how to run them, how to write one, and that "no test contacts Discord" still holds for them. `CLAUDE.md` gets the `make scenarios` line.

## Owner's check

1. `make scenarios` passes; `make test` passes and does not run the scenario.
2. Break something on purpose (change the `Pong!` text, or remove the cog from `setup_hook`): `make scenarios` fails and names the step.
3. With the real application running through `make run`, run `make scenarios`: the real bot and the development database are unaffected.

## Left to the builder

- Whether the application is booted per scenario function or per file.
- Exact shape of the reply object and the recorded-request log.
- How `invoke` waits for the reply, as long as a command that raises produces a clear failure rather than a bare timeout.
- Start with a short spike to confirm that `login()` without `connect()` and `parse_interaction_create` behave as described on discord.py 2.7.1, before building the rest.
