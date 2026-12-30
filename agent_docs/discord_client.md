# Discord Client

How the real Discord client behaves, as the look-alike page of the scenario tests imitates it. The page is our reading of Discord: a passing scenario proves nothing about a row that is only assumed.

| Status | Means |
|--------|-------|
| **confirmed** | seen in the real client, or in what real Discord answers; date and how are given |
| **documented** | `docs.discord.com/developers` says so; the page is named, read 2026-12-24 |
| **ASSUMED** | neither; nobody has checked it |
| **UNKNOWN** | not even assumed: a scenario that needs it fails |

Nothing is confirmed in the real client yet; the owner's pass through `docs/discord_manual_pass.md` is what confirms or corrects these rows. Found a difference in the real client: correct the row, then the page to match, and the bot if it needs it, in one piece of work.

Where: `page.js` and `page.css` are in `scenarios/harness/discord/page/`, `look_alike.py`, `server.py`, `state.py` and `owner.py` one level up.

## Selects

| Behaviour | Status | Where |
|-----------|--------|-------|
| The same option picked again: the client sends nothing, so the bot never learns of it. `choose` raises `Discord sends nothing when the shown option is picked again` | ASSUMED, the strict reading | `drawOptions` in `page.js` |
| The same after `This interaction failed`: under this strict reading the option that failed cannot be picked again either, only another one first | ASSUMED, follows from the row above | `drawOptions` in `page.js` |
| The shown option of an optional select (`min_values` 0, the minimum and maximum of a range) picked again: not supported. Discord may clear the select and send no values; nobody has seen it. The page sends nothing, and `choose` raises `picking the shown option of an optional select again is not supported` | UNKNOWN | `OPTIONAL_SELECT_PICKED_AGAIN` in `owner.py` |
| A select keeps showing the picked option after a modal it opened is submitted, refused or cancelled, and after an edit that keeps its `custom_id` | ASSUMED | `pickedValues` in `page.js` |
| What it shows is remembered in the client only, by message and `custom_id`: an edit that brings a new `custom_id` starts it empty | ASSUMED; a web search supports only that the choice is kept in the client and not at Discord | `pickedValues` in `page.js` |
| An option sent with `default` is shown until another is picked | ASSUMED | `drawSelect` in `page.js` |

**The owner's check of the first row and of "keeps showing":** in real Discord, `/scrape` a category, pick Cena, submit `abc`, pick Cena again.

- Nothing happens, and the select still showed Cena: the first row is confirmed. The bot then has a bug, since a refused price cannot be tried again that way.
- The price window opens again: Discord does send it. In `drawOptions` change `if (option === shown) return;` to `if (option === shown && select.min_values === 0) return;`, and turn step 3 of `test_modals` in `scenarios/test_look_alike.py` round; no other test fails (tried 2026-12-24). Do not remove the line: it also stops the optional selects, which stay UNKNOWN. `SAME_OPTION_PICKED` in `owner.py` and the line on it in `testing.md` "Writing one" then go. So does the row "The same after `This interaction failed`", which follows from the first.
- `/settings` does not depend on the answer after a submit: it draws its select anew, with a new `custom_id`, also when the value was refused. After a closed window it does.
- Cena still shown after the refusal confirms "keeps showing" for a refused modal only. For an edit that keeps the `custom_id`, look at section 2 of the pass, where Cena is shown after the accepted price. A cancelled modal stays ASSUMED until someone looks at one: split the row when you record it. Cena not shown: that row is wrong, and the pick that followed says nothing about the first row.

**The owner's check of the optional select:** section 7 of `docs/discord_manual_pass.md`; its table says what each answer means.

## Replies

| Behaviour | Status | Where |
|-----------|--------|-------|
| The bot has 3 seconds to answer | documented: `interactions/receiving-and-responding` | `FakeDiscordServer` |
| A command not answered in time shows `The application did not respond` | text ASSUMED | `COMMAND_FAILURE` in `page.js` |
| A button or select not answered in time shows `This interaction failed` under its message, until the next try | text and place ASSUMED | `COMPONENT_FAILURE` in `page.js` |
| A modal not answered in time stays open with `Something went wrong. Try again.` | ASSUMED | `MODAL_FAILURE` in `page.js` |
| A deferred reply shows a loading state | documented: `interactions/receiving-and-responding` (callback type 5) | `drawBody` in `page.js` |
| Its text is `<bot> is thinking…` | ASSUMED | `drawBody` in `page.js` |
| A press acknowledged with callback type 6 shows no loading state | documented: `interactions/receiving-and-responding` | nothing is drawn |
| Only the owner sees an ephemeral message | documented: `resources/message` (Message Flags) | the page has one reader |
| It is tinted, with `Only you can see this • Dismiss message` under it | ASSUMED | `drawEphemeralNote` in `page.js` |
| `<owner> used /command` stands over a command's first reply, without the options | ASSUMED | `drawCommandLine` in `page.js` |
| A modal covers the page: nothing else can be clicked | ASSUMED | `.backdrop` in `page.css`, `close_open_lists` in `owner.py` |
| A press acknowledged with type 6, then `DELETE @original`: the message with the button is gone, an ephemeral one too | documented: `interactions/receiving-and-responding` (Delete Original Interaction Response); for an ephemeral message ASSUMED | `__delete_original` in `server.py` |
| A follow-up is a message of its own, ephemeral when sent so | documented: `interactions/receiving-and-responding` (Create Followup Message) | `drawEntry` in `page.js` |

## Text

| Behaviour | Status | Where |
|-----------|--------|-------|
| A bare link gets a preview; the page marks it `Link preview: <url>` | ASSUMED | `drawPreviewMarks` in `page.js` |
| A link in `<>` gets none and is shown without the brackets | ASSUMED | `MARKS` in `page.js` |
| No link gets one when the message has the flag `SUPPRESS_EMBEDS` | documented: `resources/message` (Message Flags) | `drawBody` in `page.js` |
| Spaces at the start of a line are kept (the filter lines of `/scrape`) | ASSUMED | `.content` in `page.css` |
| Spaces and line breaks around the whole text are cut off | confirmed 2026-12-24: Discord's API answered so to `make discord-contract` | `stored_content` in `state.py` |
| `<t:N>` and `<t:N:f>` show a long date and a short time in the reader's zone | documented: `reference` (Message Formatting) | `drawTimestamp` in `page.js` |
| Bold, italic, underline, strikethrough and inline code; where exactly each starts and ends | ASSUMED | `MARKS` in `page.js` |
| Markup such as `<b>` is shown as typed | ASSUMED of Discord, held by tests here | `drawText` in `page.js` |

## Layouts

A message with the flag `IS_COMPONENTS_V2`, as `/overwatch list` and `/workers` send.

| Behaviour | Status | Where |
|-----------|--------|-------|
| It has no `content`, and the flag cannot be taken away by an edit | documented: `components/using-message-components` | `check_layout` in `rules.py` |
| At most 40 components and 4000 characters of text | documented: `components/reference`; that nested components count is ASSUMED | `check_layout` in `rules.py` |
| Discord accepts the bot's list, question and empty list, and stores them as sent | confirmed 2026-12-28: Discord's API answered so to `make discord-contract` | `stored_components` in `state.py` |
| Headings (`##`, `###`), small text (`-#`) and `[text](url)` in a text | documented: `components/reference`; their sizes are ASSUMED | `drawLines`, `MARKS` in `page.js` |
| A file shows where a component of type 13 names it as `attachment://<name>`; an edit that no longer lists it takes it away | documented: `components/reference`, `resources/message`; that Discord accepts such a message confirmed 2026-12-29 by `make discord-contract` | `check_layout` in `rules.py`, `drawAttachment` in `page.js` |
| Every attached file has to be named by a component, and every named one attached; Discord would accept the first and show nothing | ASSUMED, the strict reading | `check_layout` in `rules.py` |
| Three backticks around lines draw them as a block of code, nothing in it as markup | documented: `reference` (Message Formatting); its look is ASSUMED | `drawLines` in `page.js` |
| A button with an emoji and no label is an icon, without a tooltip | ASSUMED; Discord's API accepts it, confirmed 2026-12-28 by `make discord-contract` | `drawButton` in `page.js` |
| Links in a layout get no preview | ASSUMED | `drawComponent` in `page.js` |
| A container is a box with a coloured left edge; its width | ASSUMED | `.container` in `page.css` |

## Commands

| Behaviour | Status | Where |
|-----------|--------|-------|
| Typing `/` lists each command by its full name with its description, subcommands one by one | ASSUMED | `showCommandMenu` in `page.js` |
| Typing on keeps the commands that start with what is typed (Discord may match more loosely, and order them otherwise) | ASSUMED | `showCommandMenu` in `page.js` |
| Required options are there at once, the others are picked from a list | ASSUMED | `showCommandForm` in `page.js` |
| A required option left empty, or a number that is none or out of its range, is not sent. The texts are the page's own | ASSUMED | `optionProblem` in `page.js` |

## Not imitated

Shown as typed or left out, so look at these in the real client:

- Lists (`- ` and `1. ` at the start of a line, which the bot does send), headings and code blocks outside a layout, quotes, spoilers, mentions, emoji names, backslash escapes, and the other timestamp styles.
- The line naming the message that a follow-up, or a reply to a button or select, belongs to.
- The preview of a text file's content in its attachment.
- `Dismiss message`, and typing plain messages.

Anything else the page cannot draw fails the scenario: another component type, an emoji on a select or a server's own emoji on a button, a select of more than one option, command options with choices.
