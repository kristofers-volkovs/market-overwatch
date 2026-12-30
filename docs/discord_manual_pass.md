# Manual Pass in the Real Discord Client

The scenarios use the bot through a look-alike of Discord. This pass checks what only the real client can show. It takes the owner about five minutes of clicking, on the web or the desktop app, at the end of a chunk that changes what Discord shows; the two scans take a few more. ss.lv is real here too.

Pictures are in `scenarios/artifacts/`, made by the last `make scenarios`. Names and ads will differ from them; the layout and the bot's texts should not.

**Tell Claude every difference, and also what matched.** Claude records it in `agent_docs/discord_client.md`, then corrects the page to match, and the bot if it needs it.

## Before

1. `make scenarios`, for fresh pictures.
2. If the bot runs under `make prod`, stop it with `make stop`. Two copies of the bot would both answer.
3. `make run-db`, then `make run`.
4. Open a channel where the bot may post. Two CSV messages will stay there.

## 1. The same option again (open question)

Do this first and exactly in this order: another pick in between would hide the answer.

1. Send `/scrape url:https://www.ss.lv/lv/electronics/computers/completing-pc/video/sell/`
2. In "Add filter" pick **Cena**. In the window, type `abc` as Maximum and submit. The bot answers `Cena: whole numbers only`.
3. Does "Add filter" still show Cena?
4. Pick **Cena** again. Does the window open a second time?

| Answer to 4 | What it means |
|-------------|---------------|
| Nothing happens | The look-alike is right. The bot has a bug: a refused price cannot be tried again without picking another filter first. It is fixed as its own work. |
| The window opens | The bot is fine and the look-alike is too strict. One line in `page.js` and one test change. |

If Cena was no longer shown at point 3, say so: the look-alike then has that wrong, and point 4 answers nothing. Claude finds the exact places in `agent_docs/discord_client.md`, "Selects".

Pictures in `test_scrape_with_filters_and_search/`: `01-the-prompt-lists-no-filters-and-offers-the-category-s-fields.png` for the prompt, `02-a-maximum-that-is-no-number-is-refused-the-prompt-unchanged.png` after the refusal. Look at:

- While it reads ss.lv, the bot says `<bot> is thinking…`.
- `<you> used /scrape` stands above the reply, without the options.
- The link has no `<>` around it and no preview below it.
- The select is above one row of three buttons.
- `Only you can see this • Dismiss message` stands under both messages.
- The refusal may carry a line naming the message it answers. The page does not draw one.

## 2. A filtered scrape

1. Close the window if it opened. On the same prompt pick **Stāv.**, then **lietota**. Pick **Cena**, Maximum `300`, submit.
2. Press **Start**. The prompt turns into `Scrape started: …`. The CSV comes in a minute or two; go on with section 3 meanwhile.

Pictures in `test_scrape_with_filters_and_search/`: `03-Stāv-lietota-and-Cena-max-300-show-in-the-prompt.png` before Start, `04-Start-started-text-channel-message-and-CSV-are-filtered.png` at the end. Look at:

- Each filter is on its own line, set in by two spaces.
- After the price is accepted, "Add filter" still shows Cena.
- The channel message has no link preview. Discord may show the first lines of the CSV in it; the page does not.
- If the message lists errors, each line starts with `- `. Discord probably draws them as a list with dots; the page shows the dash as typed. The picture is `test_scrape_to_csv/05-the-summary-and-CSV-arrive-as-a-channel-message.png`. No errors, nothing to check.

## 3. The command menu and a refused link

1. Type `/` and look for the bot's commands, then type on to `/overwatch`. There is no picture of the menu. Expected: `/ping`, `/scrape`, `/overwatch add`, `/overwatch list`, `/workers running`, `/workers history` and `/settings`, each with its description.
2. Pick `/scrape`. Expected: `url`, `search` and `pages` are offered, none of them filled in for you. With `pages` at `99` Discord does not send the command.
3. Send `/scrape url:https://example.com/lv/x/`. The bot answers `Cannot scrape that URL: not an https://www.ss.lv URL`.

Picture: `test_scrape_to_csv/02-a-detail-a-search-and-a-foreign-URL-are-refused-at-once.png`, the last message. Does a preview of ss.lv appear below the refusal? The page marks one there. If it does appear, the bot should put that link in `<>` as it does elsewhere.

## 4. Watch a target, then remove it

This stores a target in your own database, so do not stop before its last step.

1. Send `/overwatch add url:https://www.ss.lv/lv/electronics/computers/completing-pc/video/sell/`. Pick **Stāv.**, **lietota**, then **Cena** with Maximum `50`: a low price keeps the scan short. Press **Add**. If the bot answers `That target is already watched.`, look at it in `/overwatch list`: it is either yours or left from an earlier pass that was not finished. Left over: go on with it at point 2. Yours: add one with another price instead.
2. Wait for the scan. `/overwatch list` shows the target with **Last scan:** `not finished yet` until it is done; send it again after a minute or two. A new target is the last one, so with more than five it is on the last page.
3. Press **CSV** below the target. The list stays as it is and a CSV arrives in the channel. If no ad matched, the list says **Saved ads:** 0 and the bot answers that it has no saved ads yet instead; that is right too.
4. Press 🗑️ below it, then **Keep it**: the list is there again.
5. Press 🗑️ again. Check that the question names the filters `Stāv.: lietota, Cena: max 50`, then press the red **Stop watching**. The target is gone from the list. What the scan stored stays in the database, hidden.

Pictures in `test_overwatch_target/`: `04-overwatch-list-shows-the-target-with-its-scan-and-products.png`, `09-the-stop-icon-asks-first.png`, `10-confirmed-after-Keep-it-the-list-empties-the-rows-stay.png`, and `test_overwatch_list_of_many/02-the-list-shows-five-targets-each-with-its-buttons.png`. Look at:

- The list is one box with a coloured left edge, a line between the targets, and each target's three buttons side by side below its text.
- The target's name is a larger, blue link to ss.lv, with the category in small grey text below it. No preview of the link appears.
- The last scan is a full date with the time, in your time zone.
- The box of the question has a red edge, and its **Stop watching** button is red.

## 5. The scans and an error

1. Send `/scrape` with the link of section 1 and `pages:5`, press **Start**, then send `/workers running`. Press **Refresh** a few times: the numbers rise in the same message.
2. Stop the network for a minute, for example by turning Wi-Fi off, then turn it on again. **Refresh** until the scan has a button with its number of errors. Retries come first, so this takes about a minute.
3. Press that button. A second message lists the errors.
4. Press **View**, then **Back**, then **Back** again. The second message is gone, the first still there.
5. Once the scan is done, `/workers history` shows it at the top.

Pictures in `test_workers/`. Look at:

- The trace is in a grey box, or in an attached file when it is long. After **Back** the file is gone.
- The second **Back** really removes a message that only you can see (nobody has checked that yet).

## 6. A setting

1. Send `/settings`. Pick **Shallow scan interval**: a window opens with `1h` in it. Type `soon` and submit. The bot answers `Shallow scan interval: give a time such as 90m, 2h or 1d.` in a message of its own.
2. "Edit setting" is empty again. Pick the same setting once more, type `2h` and submit: the box shows `2h`.
3. Pick it again, then close the window without submitting. Does "Edit setting" still show the setting, and does the window open when you pick it again? Nobody has checked; if nothing happens, send `/settings` again.
4. Set it back to `1h`.

Pictures in `test_settings/`.

## 7. An optional select (open question)

Nobody knows what Discord does here, and the look-alike refuses to guess, so there are no pictures of it. `test_scrape_typed_columns/01-rooms-from-2-to-4-are-picked-in-two-selects.png` shows the prompt after two plain picks and **Set**.

1. Send `/scrape url:https://www.ss.lv/lv/real-estate/flats/riga/centre/sell/`
2. In "Add filter" pick **Istabas**. Two selects take its place: `Istabas: minimum` and `Istabas: maximum`.
3. In the first pick **2**, then open it and pick **2** again. Does it still show 2, or `Istabas: minimum` as at the start?
4. Press **Set**, which shows what the bot was told. Does it add `Istabas: min 2`, or answer `Istabas: give a minimum, a maximum or both`?
5. After that answer press **Back**. Then press **Cancel**.

| 3 | 4 | What it means |
|---|---|---------------|
| Empty again | `give a minimum, a maximum or both` | Discord clears the select and sends that nothing is picked. The bot is fine; the look-alike learns to do the same. |
| Still 2 | `Istabas: min 2` | The second pick changes nothing. The bot is fine; the look-alike's refusal becomes the plain rule. |
| Empty again | `Istabas: min 2` | Discord clears the select without telling the bot, which then sets a filter you no longer see. The bot has to work around that. |

Anything else, such as an error under the message: write down what you saw.

## 8. When the bot does not answer

Only once the target is removed and nothing is being scanned. There are no pictures.

1. Send `/scrape` with the link of section 1. Pick **Cena** and leave the window open.
2. Stop `make run` with Ctrl+C.
3. Submit the window with Maximum `300`. The page keeps it open and writes `Something went wrong. Try again.`
4. Close the window and press **Clear**. The page writes `This interaction failed` under the message.
5. Send `/ping`. The page writes `The application did not respond` in place of a reply.

Then start the bot again the way it ran before.
