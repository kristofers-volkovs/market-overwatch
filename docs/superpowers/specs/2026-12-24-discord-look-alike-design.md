# Scenario tests through a Discord look-alike

Stands apart from the numbered build chunks. Replaces the Discord half of `2026-11-28-scenario-tests-design.md`; its ss.lv fake, scenario database and step layout stay.

## Intent

The owner is not happy with how Discord is mocked in the scenario tests: interactions are handed to the bot through a private discord.py function, the fake accepts any payload, and nobody sees the result. Scenarios should come as close as possible to using the bot in the real Discord client, and leave screenshots Claude can look at to verify that everything works as expected.

## Goals

- The bot connects to the fake over a gateway websocket and receives every interaction through it.
- A scenario acts as the owner does: a real browser types commands, clicks buttons, picks options, fills modals and reads the page.
- The fake refuses what Discord refuses: over-long texts, bad components, late or repeated replies.
- Every step leaves a screenshot.
- `make discord-contract` compares the fake's rules with real Discord.
- A written manual pass covers what only the real client can show.

## Non-goals

- Copying Discord's look exactly. No Discord fonts, icons or code are taken.
- Pixel comparison of screenshots. Claude and the owner look at them; assertions stay on text and state.
- Discord features no scenario needs: threads, embeds, autocomplete, other select types, components v2.
- New scenarios for the bot. The five existing ones move; later chunks add theirs.
- Project Phoenix, the unofficial Rust client, as the front end. The fake server would allow it later; whether it supports modals and ephemeral replies is unconfirmed.
- Changing `src/`. Bugs the scenarios or the manual pass find are fixed as their own work.

## Anti-goals

- Any script or agent driving a real Discord user account. Discord forbids it and may terminate the account.
- `make scenarios` or `make test` contacting Discord or ss.lv.
- Test-only code or settings in `src/`.
- The look-alike guessing silently: a route, component type or callback type it does not know fails the scenario.

## Approaches

| Approach | Trade-off |
|----------|-----------|
| A. Local look-alike, clicked by a real browser, rules checked against real Discord | Offline, fast, safe. The page is our reading of Discord, so it can be wrong about client behaviour. |
| B. A, plus a manual pass in the real client (chosen) | Covers what A can be wrong about. Costs the owner a few minutes per chunk. |
| C. Script the real web client | Closest, but risks the account, is slow, and breaks when Discord changes its page. |

The owner picked B on 2026-12-24. A second bot cannot replace the user in any of them: bots cannot invoke commands, and almost every reply is ephemeral.

## What the prototype showed

A throwaway prototype (2026-12-23, not kept in the repository) ran the real application this way:

- discord.py 2.7.1 connects to a local gateway when `discord.gateway.DiscordWebSocket.DEFAULT_GATEWAY` is replaced, beside `discord.http.Route.BASE` as today. Plain JSON text frames are enough; HELLO, heartbeat ACK, READY and GUILD_CREATE bring it up in about 0.3 s.
- `/ping`, a filtered `/scrape` to its CSV, and `/overwatch` add, list and the remove prompt took about 5 s, 2 s of it starting the browser.
- 14 invalid messages were sent to real Discord. The fake's answer matched on 12, and on all 14 after two corrections. What Discord answered is below.
- A 100-character button label and a `/ping` answering after 3.3 s were both caught.
- Two real messages (the filter prompt, the target list) were accepted. Discord returned the content unchanged. It adds an `id` to each component and leaves out `disabled: false` and `required`.

Discord's answers of 2026-12-23, all status 400. All but the last are code `50035`, "Invalid Form Body", with the error at the field named:

| Broken rule | Error at | Error code |
|-------------|----------|------------|
| Content over 2000 | `content` | `BASE_TYPE_MAX_LENGTH` |
| More than 5 rows | `components` | `BASE_TYPE_MAX_LENGTH` |
| 0 or more than 5 components in a row | the row's `components` | `BASE_TYPE_BAD_LENGTH` |
| Button label over 80 | `label` | `BASE_TYPE_MAX_LENGTH` |
| Custom id over 100 | `custom_id` | `BASE_TYPE_BAD_LENGTH` |
| Custom id used twice | the second `custom_id` | `COMPONENT_CUSTOM_ID_DUPLICATED` |
| 0 or more than 25 options | `options` | `BASE_TYPE_BAD_LENGTH` |
| Select placeholder over 150 | `placeholder` | `BASE_TYPE_MAX_LENGTH` |
| Option label over 100 | the option's `label` | `BASE_TYPE_BAD_LENGTH` |
| Option value used twice | the second option itself | `COMPONENT_OPTION_VALUE_DUPLICATED` |
| Empty or only whitespace, no file | none | code `50006`, "Cannot send an empty message" |

## Design

### Fake Discord server

`FakeDiscordServer` stays the one server, and gains:

- **Gateway.** The application runs with `bot.start()`. Interactions leave as `INTERACTION_CREATE` events. `parse_interaction_create` is no longer called by the harness.
- **State.** Messages, interactions and synced commands are kept as Discord keeps them, so an edit changes the message the page shows. Ids are real snowflakes of the current time.
- **Rules.** One module holds the limits and answers with Discord's status, error code and field errors. Discord's documentation is the source of every rule, and each names its page. What the documentation leaves out is taken from real Discord's answers and marked **observed**, with the date; what neither settles is marked **assumed**. When the documentation and real Discord disagree, real Discord wins and the difference is noted. An interaction must be answered within 3 seconds and only once; after that `10062` or `40060`.
- **Coverage.** Everything the bot sends today is supported, also what no scenario reaches yet: follow-up messages and a select press that is only acknowledged (callback type 6).
- **Failing the scenario.** A rejected request, a missed deadline or an unknown route fails the scenario at teardown and is listed, unless the scenario said it expects it.

Read on 2026-12-24 at `docs.discord.com/developers`:

| Page | Gives |
|------|-------|
| `components/reference` | Label, placeholder, custom id and option limits; at most 5 buttons in a row; custom ids unique in a message; component `id`s numbered in order when left out |
| `resources/message` | Content up to 2000; which flags a message may set |
| `interactions/receiving-and-responding` | Callback types; flags allowed on a reply; modal title up to 45 and 1 to 5 components; 3 seconds to answer; token valid 15 minutes; `with_response` returns the message for types 4 and 7 only |
| `interactions/application-commands` | Command and option names, descriptions, counts and order |
| `topics/opcodes-and-status-codes`, `reference` | Codes `10062`, `40060`, `50006`, `50035` and the shape of field errors |
| `events/gateway` | Handshake, heartbeats, READY |

It does not give the field error codes in the table above, that a select needs at least one option, that option values may not repeat, which request a late or second reply fails on, whether content is trimmed, or anything about how the client behaves.

### Look-alike page

One static page served by the fake, plain HTML and JavaScript, no build step. It shows the channel: messages, the "used /command" line, "thinking…", "Only you can see this", attachments, buttons, string selects, modals, "The application did not respond" and "This interaction failed". The message box offers the synced commands and their options, as Discord does. Links are shown the way Discord treats them, and a link that would unfurl into a preview is marked.

Every client behaviour the page imitates is listed in `agent_docs/discord_client.md` as **confirmed** (with the date and how) or **assumed**.
One behaviour was to be confirmed by the owner before the page is built (not done, see "Built differently"): picking the same option again in a select that still shows it. In real Discord: `/scrape` a category, pick Cena, submit `abc`, pick Cena again.

- **The price window opens again:** the page does the same.
- **Nothing happens:** the page does nothing either, and the bot has a bug, since a refused price cannot be retried that way. The bot is fixed as its own work before `test_scrape_filters.py` moves, so that scenario passes when it arrives.

### Browser

Playwright for Python (async) with its Chromium, a dev dependency. The browser is installed once with `make browser`; a missing browser fails with that hint. One browser per test run, a fresh page per scenario, fixed window size, locale and time zone.

### Writing a scenario

One test function per scenario, numbered prose steps in the docstring, as today. `app.discord` becomes the owner at the page:

```python
async with app.step("2. a maximum that is no number is refused, the prompt unchanged"):
    await prompt.choose(placeholder="Add filter", option="Cena")
    refused = await app.discord.submit_modal(values={"Maximum": "abc"})
    assert refused.ephemeral
    assert await refused.text() == "Cena: whole numbers only"
```

- What the owner would see is asserted on the page. Exact payloads, CSV bytes and synced commands come from the server; database state from SQL, as today.
- The page waits for what it needs. No fixed sleeps.
- All five existing scenarios move to this and keep what they check. `/ping` now expects a latency in milliseconds instead of `unknown`. `DiscordDriver` and its reply types are removed; no second way to drive the bot remains.

### Screenshots

Each step ends with a screenshot of the page, also when the step fails. They go to `scenarios/artifacts/<scenario>/<NN>-<step title>.png`, are ignored by git, and are replaced by the next run of that scenario. `agent_docs/testing.md` tells Claude to open the screenshots of the scenarios it touched, and to say what it saw, before calling work done.

### Check against real Discord

`make discord-contract` runs `make scenarios`, then talks to real Discord's REST API with the bot token from `.env`. It is a command, not a test, and nothing else runs it.

- **Refusals.** Sends one message per rule that a channel message can break and compares status, code and field errors with the fake. Refused messages never appear. If Discord accepts one, that is a difference: it is deleted and reported.
- **Acceptance.** Sends each distinct message the scenarios recorded, without notification, compares what comes back with the fake's answer, and deletes it at once. It deletes only messages it has just sent, by id.
- **Channel.** `DISCORD_CONTRACT_CHANNEL_ID` in `.env`, read by the command only. Without it the command stops and explains. The owner chose the server's `spam-1` channel (2026-12-24) and allowed the builder to run the command there while building.
- Any difference ends with a non-zero exit and names the rule.

It cannot check modals, reply deadlines or double replies, since these need a real interaction. Those rest on the documentation alone, and are marked so in the rules module.

### Manual pass

`docs/discord_manual_pass.md`, a checklist of about five minutes the owner runs in the real client, web or desktop, at the end of a chunk that changes what Discord shows. The application runs with `make run`, so ss.lv is real too. Claude prepares it: what to type, what to expect, and the matching screenshot. It covers:

1. The command menu and its options.
2. `/scrape` with a price that is refused, then Cena picked again.
3. A filtered `/scrape` to its CSV.
4. `/overwatch add`, `list`, and Remove with Back.
5. Side by side with the screenshots: line breaks, indents, links without previews, button rows.

A difference is recorded in `agent_docs/discord_client.md`. The page is then changed to match, and the bot fixed if it needs it, in one piece of work, so `make scenarios` never stays failing.

## Tests of the harness

Tests that need no page stay in `tests/scenarios/` and run with `make test`, without a browser: boot and cleanup, the ss.lv fake, the rules, the reply deadline, the gateway handshake, message edits. The tests in `test_harness.py` that drive the bot through `app.discord` move to one file in `scenarios/`, keep their throwaway commands, and run with `make scenarios`. They also cover follow-ups and the type 6 acknowledgement.

## Documentation

- `agent_docs/testing.md`: the "Scenario Tests" section rewritten, and "no gateway" removed from "Rules". "No test contacts Discord" stays true; `make discord-contract` is named as the one command that does.
- `CLAUDE.md`: `make browser` and `make discord-contract`.
- `.env.template`: `DISCORD_CONTRACT_CHANNEL_ID`.
- `2026-11-28-scenario-tests-design.md`: a note that its Discord half is replaced by this document.

## Owner's check

1. `make browser`, then `make scenarios` passes with the network off. The screenshots show each step.
2. Raise `MAX_BUTTON_LABEL_LENGTH` and lengthen the Start label past 80 characters: the scenario fails and names the rejected label.
3. `make discord-contract` reports no difference and leaves nothing in the channel.
4. The manual pass, once.

## Built differently

Built 2026-12-24. Where this section and the text above disagree, this section holds.

- **The select check is still open.** The page was built without the owner's answer and takes the strict reading: picking the option a select still shows sends nothing. A scenario that passes that way also passes if Discord turns out to be lenient. The filter scenario therefore picks Stāv. before it picks Cena again. The check is the first item of `docs/discord_manual_pass.md`; `agent_docs/discord_client.md`, "Selects", says what each answer changes. Until then it is unknown whether a refused price can be tried again directly.
- **Picking the shown option of an optional select again** (the range picker's minimum and maximum) is not imitated. It fails the scenario, since nobody has seen what Discord does.
- **Four statuses instead of two** in `agent_docs/discord_client.md`: confirmed, documented, assumed, and unknown, which fails.
- **An edit is checked as the whole message it would leave,** not by its payload alone. That an edit leaving nothing is refused like an empty new message is assumed.
- **Components v2 and voice messages** are flags Discord allows but the fake refuses as unsupported: they bring rules of their own that nobody has written down here. (Changed 2026-12-28: layouts of components v2 are supported, for `/overwatch list`: containers, texts, separators and rows. Other parts, files among them, still fail the scenario. "Layouts" in `agent_docs/discord_client.md`.)
- **A scenario can be recorded** (since 2026-12-28): `--record-video`, used by the review pipeline.
- **Discord cuts spaces and line breaks off both ends of a text,** which the prototype had not shown. Observed 2026-12-24 through `make discord-contract`; the fake does the same. The same runs showed that an empty or over-long option value is answered like such an option label, and that Discord leaves `default: false` out of the options it gives back.
- **A handler that hangs fails the scenario too:** the teardown waits up to 5 seconds for interactions still being handled. The page alone would not show it.
- **`make scenarios` takes about 35 seconds, not under 30.** Every scenario and nearly every test of the page boots the whole application with a fresh database. Tests of the page share boots where they can; saving the rest would cost more harness code than it is worth. The owner has been told.
- **`make discord-contract` guards more than planned.** It asks Discord for the channel's name and posts only if that ends in `spam-1`, the channel the owner approved. A stop (Ctrl+C, SIGTERM, SIGHUP) deletes the message under way before the command ends, and repeated signals are ignored meanwhile. It empties `scenarios/artifacts/` first, so that messages of a renamed scenario are not sent. Files are left out of what it sends.
- **`messages.json`** beside the screenshots holds what the bot sent in a scenario; the command reads its messages from there.

## Left to the builder

- Names and shapes of the page objects, and how the page talks to the server.
- Whether the browser runs per session or per file, as long as the suite stays under about 30 seconds.
- The order of the work, except that the owner's select check comes first, the gateway and the rules come before the page, and scenarios move one at a time with `make scenarios` passing after each. Both drivers may exist until the last one has moved.
