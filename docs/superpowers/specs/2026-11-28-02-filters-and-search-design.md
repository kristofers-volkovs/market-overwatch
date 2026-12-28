# Chunk 2: filters and search

Read `2026-11-28-00-overview-design.md` first. Builds on chunk 1. The filter mechanics are in "Category Filters" in `agent_docs/sslv_site.md`.

## Intent

Let the owner narrow a scrape before it starts, so far fewer pages and detail pages are requested. Add search as a second way to name what to scrape.

## Goals

- `/scrape` accepts `url`, `search`, or both.
- For a category URL, the bot reads that category's filter fields from ss.lv and shows a message where filters are added one at a time.
- A filtered scan that ss.lv itself filters, with a check that the filter really applied.

## Non-goals

Saving targets, typed columns, parallel scans.

## Anti-goals

- A scan that silently returns unfiltered rows when the filter did not apply.
- A cookie that outlives one scan, or is shared between two scans.
- Filter field names such as `topt[8]` handled or interpreted outside the ss.lv package.

## Design

### Generic filter models (`src/products`)

They live in `products`, not `scrapers`, because the Discord view must read them and `discord_bot` may not import `scrapers`.

- `FilterField`: `key` (opaque to the app), `label`, `kind` (`range_text`, `range_choice`, `choice`, `text`), `choices` (value and label pairs, empty for text kinds).
- `FilterValue`: `key`, `label`, and whichever of `minimum`, `maximum`, `value` apply, plus `display` (the text shown to the owner, for example `max 300` or `Asus`).
- `ScanTarget` gains `search` (search words or empty) and `filters` (list of `FilterValue`).

### Protocol changes

```python
def resolve_target(self, *, url: str | None, search: str | None) -> ScanTarget: ...
async def describe_filters(self, *, target: ScanTarget) -> list[FilterField]: ...
def with_filters(self, *, target: ScanTarget, filters: Sequence[FilterValue]) -> ScanTarget: ...
```

`describe_filters` returns an empty list when the target cannot be filtered.

### ss.lv targets

| Input | Scan |
|-------|------|
| `url` only | Category list, filters offered |
| `url` and `search` | Search inside that category, `.../search-result/sell/?q=`, no filters |
| `search` only | Site-wide search, `/lv/search-result/sell/?q=`, no filters |

- Search results are not filtered by ss.lv, so no filter message is shown for them.
- Site-wide search mixes categories. Each product's `category_path` already comes from its detail URL (`/msg/lv/{category path}/{slug}.html`), as in chunk 1.
- A search page past the last one is an empty 200, not a redirect; treat it as the end of the results. Searches stop at 50 pages on ss.lv's side, above the 20-page cap.
- Search matches whole tokens and ignores quotes (see "Search" in `sslv_site.md`); the search words are passed through as typed.
- `resolve_target` today refuses query strings and `search`/`search-result` segments in a pasted URL; that stays, search comes only through the `search` option.

### Reading the form

`describe_filters` fetches the category page (one cookieless request) and reads the controls of `#filter_frm` whose name is `topt[N]`, `topt[N][min]`, `topt[N][max]` or `opt[N]`. Named fields become `FilterField`s by the shapes in `sslv_site.md`. The `sid` select, the row checkboxes (`mid[]`) and every unnamed select (mode, region, section) are ignored. (Corrected 2026-12-05. Was: parses `#filter_tbl` only. The flats street select `opt[11]` sits below that table, in `div.filter_second_line_dv`, so it would have been lost.)

### Filtered scan

`SslvClient` gains a session: a context manager that owns one cookie jar, shares the same gate and retries, and is closed when the scan's listing ends. The session's cookies are kept apart from the shared HTTP client and sent explicitly on the session's own requests: `fetch` clears the shared client's cookies after every request, and from chunk 5 other scans' requests run in between a session's pages. A scan's own detail fetches come after all its list pages, so the session is closed before them. Inside it:

1. GET `.../filter/`, expect a redirect (this starts the session; a POST without it stores nothing).
2. POST every form field, empty for unused ones, expect a redirect to `.../filter/`.
3. GET `.../filter/`, expect 200.
4. Compare the values echoed in the form with what was sent. Any difference fails the scan with an error.
5. Later pages: `.../filter/pageN.html` in the same session.

Detail pages are still fetched cookieless through `fetch`.

A redirect in step 3 means the filter was not stored: fail the scan, do not fall back to unfiltered.

### Discord flow

With a scrape already running, `/scrape` is refused at once, before any filter message, as in chunk 1 (owner). (Changed in chunk 4: nothing is refused. The filter message is shown while a scan runs, its one form request passing the same gate, and the scrape waits in the queue after Start.)

After `/scrape url:...` passes chunk 1's channel permission check, the bot defers and asks an `app` service for the filter fields (the service calls `describe_filters`). If that fails, the reply is a short error and nothing starts. Otherwise it shows an ephemeral message:

```
Filters for electronics/computers/completing-pc/video (sell), 1 page
  Cena: max 300
  Stāv.: lietota
[Add filter ▾]   [Clear]  [Start]  [Cancel]
```

Picking a field in "Add filter":

| Field kind | Input |
|------------|-------|
| `range_text` | Popup with two inputs, min and max; either may be empty; must be numbers |
| `text` | Popup with one input |
| `choice`, up to 25 options | A dropdown replaces the message until one is chosen |
| `choice`, more than 25 options (flats street has 115) | Popup with one input; matched against option labels ignoring case and diacritics; exactly one match is accepted, otherwise the reply lists up to 10 close options |
| `range_choice` (flats rooms) | Two dropdowns, min and max |

- Dropdown inputs have a "Back" button that returns to the filter message unchanged. A dropdown choice applies as soon as it is picked; the two range dropdowns apply on a "Set" button.
- The matching of typed text against a long option list is done by the `app` service, not in the view.
- ss.lv forms seen so far have well under 25 fields. If one has more, "Add filter" offers the first 25 and a warning is logged.
- Setting a field again replaces its value. "Clear" removes all.
- "Start" with no filters runs the plain chunk 1 scan.
- The message stops working after 15 minutes without use; the owner runs the command again.
- The filter message is one reusable component: chunk 4 uses it for `/overwatch add` with a different final button. (As built in chunk 4: `FilterPrompt` takes `pages` as optional and an `already_confirmed_reply`; both commands reach it through `confirm_or_prompt_for_filters` (`discord_bot/filter_view.py`) and reply to errors through `target_error_reply` (`discord_bot/formatting.py`).)
- The result message's summary line lists the applied filters or the search words.

## Tests

- Form parser on the saved video card and flats list pages (text range, select range, small select, 115-option select).
- Filter session with `httpx.MockTransport`: happy path, POST without `sid`, echo mismatch, redirect on the filtered GET, jar gone after the scan.
- Target resolution for the three input shapes.
- Service: long-choice matching (case, diacritics, no match, several matches).
- Discord: the view's state changes per field kind, and the failed-form reply.

## Owner's check

1. `/scrape url:<video cards>`: the filter message appears with Cena, Marka, Modelis, Apjoms, Slots, Stāv.
2. Add `Cena max 300` and `Stāv. lietota`, press Start. Every CSV row has price at or under 300 and condition `lietota`.
3. `/scrape url:<flats riga centre>`, add a street by typing part of its name.
4. `/scrape search:rtx 3060`: no filter message, CSV has rows from mixed categories.
5. `/scrape url:<video cards> search:3060`: CSV rows are video cards only.

## Left to the builder

Class layout of the Discord view, wording, how the session object is exposed on the client Protocol.

## As built (2026-12-05)

Where the build departed from this doc. Detail: `agent_docs/`.

- `describe_filters` returns `[]` for a search target and for a category form with no filter fields; either starts at once, without a filter message. A category page without `#filter_frm` raises, so `/scrape` replies `Could not read the filters for that category. See the log.` and starts nothing; there is no unfiltered fallback.
- The echo is checked on every filtered page, not only the first. A POST whose `Location` is not `.../filter/`, or a redirect on the filtered GET, fails the scan as `filter was not stored`. A redirect on a later filtered page (`.../filter/pageN.html`) fails the scan as `filter was lost or the list shrank`: a lost filter session answers the same way, so it is not taken as the end of the list. Pages already read are kept and the scan is reported partial.
- The POST carries every `topt[...]` / `opt[...]` name of the form, empty for unused ones, without `sid` (ss.lv stores it, verified 2026-12-05).
- The session is `SslvClient.session()`, an async context manager yielding `fetch` and `redirect_location`. Its cookies sit in the session object and go out as a `Cookie` header on its own requests; the block spans the listing generator, so the cookies end with the listing.
- `with_filters` on a search raises; `ScrapeService` reports it as `FilterFormError`. (Since chunk 4 `TargetResolver` (`app/target_resolver.py`) does this for `ScrapeService` and `OverwatchService` alike, and reads the filter form for both.) A `FilterFormError` at Start replies `Could not apply those filters. See the log.`; both filter replies are logged.
- A second press of Start on the same message answers `Already started.` (`Already added.` on `/overwatch add`'s Add, chunk 4.) Blank text typed for a long `choice` field is refused like blank text elsewhere.
- The filter message's first line is `Filters for <{list URL}>, N page(s)`, then `No filters yet.` or one `  {label}: {display}` line per filter (`Cena: max 300`). The view takes the confirm button's label and an `on_confirm` callback, for reuse in chunk 4. (Since chunk 4 the heading ends in `, N page(s)` only when `pages` is given; `/overwatch add` gives none.)
- `range_text` takes whole numbers only and refuses a minimum above the maximum; `range_choice` refuses a minimum whose option comes after the maximum's; refusals are an ephemeral reply starting with the field label (`Cena: whole numbers only`), the message unchanged.
- A `range_choice` field with more than 25 options offers only its first 25 in each dropdown, with a logged warning (not seen on ss.lv).
- Typed text for a long `choice` field: an exact match ignoring case and diacritics wins, else the one option containing it; otherwise up to 10 suggestions: options containing it (`several options match: ...`), else close matches (`no option matches '...'; did you mean: ...`), or `no option matches`.
- Every ss.lv URL in the ephemeral replies is wrapped in `<...>`: the deferred reply is edited with `edit_original_response`, which cannot suppress link previews. The started text names the search words and the filters, as the channel summary does.
- `/scrape` with neither option replies `Cannot scrape that: give a url, search words or both`; with a url, `Cannot scrape that URL: {reason}`. Its description is now "Scrape an ss.lv category or search and post the ads as CSV."
- `discord_bot` imports `products` for the filter models.
- Scenarios: `test_scrape.py` presses Start on each category prompt, and an unserved category now fails at the form read instead of starting; `test_scrape_filters.py` covers a filtered scrape, a filter ss.lv did not apply, and both search shapes. In the filter session the first `filter/` GET carries no cookie; the POST carries `PHPSESSID`, the filtered GET `PHPSESSID` and `sid`.
- Not yet observed live: a filtered list longer than one page, and how ss.lv echoes a typed text field (`topt[24]`). If the echo of a text field differs, that scan fails loudly.
- Renamed 2026-12-24; the text above has the old names. `describe_filters` is `read_filter_fields` on `ScraperProtocol`, and `read_filter_form` on `TargetResolver` and both services. `confirm_or_prompt_for_filters` is `submit_or_prompt_for_filters`, its callback `submit_filters`. `match_choice` with its `ChoiceMatch` is `build_matched_choice_value`, which returns the filter or raises `FilterInputError` naming the options to try. Since 2026-12-28, once Start was pressed, every other button and an open window or dropdown answer `Already started.` too.
