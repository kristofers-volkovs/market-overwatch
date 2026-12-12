# ss.lv Site

How www.ss.lv behaves, as observed. Each section carries its verification date. Everything here was observed directly unless a line says "unknown" or "seen only as a tendency". Markup drifts: re-check selectors against a freshly saved page before changing a parser.

## Data Rules

- Store only ad data (ad ID, URL, category, text, columns, price, region, date). Never store seller names or phone numbers. Never republish.
- The ad text (description) is seller free text and may hold a phone number or name the seller typed. It is stored as written, never extracted into a contact field.
- Never fetch phone numbers. HTML shows only a masked number (`span#ph_td_1`, e.g. `27-78-***`); reveal runs `_show_phone()` JS that loads a script with click coordinates and references reCAPTCHA — bot-protected, personal data.

## Access and Transport (verified 2026-09-30; search 2026-10-03, 2026-11-28)

- No bot protection: no Cloudflare/Akamai/DataDome, no captcha, no tokens. Self-hosted, `server: SS/2021`.
- List pages fetched with no User-Agent, curl default UA and a browser UA returned byte-identical bodies.
- Search with the project's own User-Agent returned the same ad IDs in the same order as with a browser User-Agent (verified 2026-11-28).
- No 429 or 503 observed in about 130 requests spaced 2–3 seconds apart. The rate the site tolerates is unknown and must stay unknown: never probe it.
- Pages are server-rendered UTF-8 HTML. All content in initial HTML; no XHR/JSON data endpoints. Plain HTTP client suffices.
- Sizes: list page ~53 KB raw / ~12 KB gzip; detail page ~39 KB. Request gzip.

## URL Anatomy (verified 2026-09-30)

```
/lv/{category path}/[{region}/{district}/][{period}/][{action}/][pageN.html]
```

- Category path depth varies: `/lv/real-estate/flats/riga/centre/sell/`, `/lv/electronics/computers/completing-pc/video/`.
- Top-level categories: 12, links `a.a1`. Subcategory links `a.a_category`.
- `riga/all/` = all Riga districts. Its rows link to each ad's own district (`/msg/lv/real-estate/flats/riga/sarkandaugava/<id>.html`), never to `riga/all/`: 30 rows of `/lv/real-estate/flats/riga/all/sell/` held 14 districts (verified 2026-12-12). So an ad has one detail URL, and one `category_path`, whichever list shows it. The list's first data column there is `Pagasts` (the district), in place of a district list's street column.
- For real estate the region and district are path segments, in list and detail URLs alike, so a flat's `category_path` is category plus location (`real-estate/flats/riga/teika`). For other categories location is a `*_f/` suffix (`/lv/transport/cars/audi/q2/sell/riga_f/`), robots-disallowed and refused; a car's path is `transport/cars/audi/q2`.

| Action segment | Meaning |
|----------------|---------|
| `sell/` | sell |
| `buy/` | buy |
| `hand_over/` | rent out |
| `remove/` | rent |
| `change/` | exchange |
| `-other/` | various (seen on flats, 2026-11-28) |

Which actions exist depends on the category: video cards offer only all and `sell/` (verified 2026-11-28). There, bare and `sell/` lists were identical (same 3 pages, pages 1 and 3 compared row by row), so `sell/` hid nothing; this says nothing about categories with more deal types.

Period segments: `today/`, `today-2/`, `today-5/`.

Pagination:

- First page = bare path; next pages append `pageN.html`. Usually 30 rows per page, but a small overflow is merged: a 39-row result came back as one page with no nav links (verified 2026-11-28). Never assume 30.
- Nav links `a.navi` with `rel="next"` / `rel="prev"`; the current page is `button.navia`. No nav links = one page.
- Page numbers are windowed: page 1 shows only 1–9, a late page shows `1` and the eight before it. Never read the total from the numbers (verified 2026-11-28).
- Total pages: on page 1, "Iepriekšējie" (`rel="prev"`) wraps to the last page; the `N` in its `pageN.html` href is the total (flats centre: `page30.html`; a search: `page50.html`). On the last page "Nākamie" wraps to page 1.
- Past the last page: a category list redirects to page 1 (verified 2026-09-30); a search returns 200 with no rows and the text "netika atrasts neviens sludinājums" (verified 2026-11-28). No 404 either way. The empty search page still has `tr#head_line` (`Sludinājumi`, `Cena`), so `parse_listing_rows` reads it as a page with no rows, not as a failure (saved page `search_empty.html`, 2026-12-05).
- So a list that shrinks between reading page 1 and requesting page N redirects page N. `SslvScraper.list_pages` takes a redirect on any page after the first as the end of the list (logged at INFO, not an error); a redirect on page 1 is a failure. A filtered list is the exception: a redirect on `.../filter/pageN.html` fails the scan (`filter was lost or the list shrank`), since a lost filter session answers the same way (see Category Filters).

`/ru/` mirrors `/lv/` one to one: `/ru/{same path}/sell/` returned the same ads in the same order, detail links are `/msg/ru/{same path}/{same slug}.html` (verified 2026-11-28).

Detail URL: `/msg/lv/{category path}/{slug}.html`. Contains no numeric ad ID.

Language: use `/lv/`. `/en/` is robots-disallowed. Russian-language ads appear under `/lv/` (verified 2026-10-03).

## Search (verified 2026-10-03; matching, cap, period, sell 2026-11-28)

Stateless GET — no cookie, POST or token needed. Cookieless request returned same IDs in same order as browser session.

| Scope | URL |
|-------|-----|
| Site-wide | `/lv/search-result/?q=<words>` |
| Category | `/lv/{category path}/search-result/?q=<words>` |
| Site-wide, sell only | `/lv/search-result/sell/?q=<words>` — title "Meklēšanas rezultāti, Pārdod"; rents, services and job ads drop out |
| Category + deal type | `/lv/{category path}/search-result/sell/?q=<words>` |
| Page N | `pageN.html` before `?q=`: `.../search-result/page10.html?q=Ryzen` |

- 30 rows per page, `a.navi` links, same pagination as lists. No cookie needed for later pages.
- Capped at 50 pages (1,500 results): a broad query showed `page50.html` as its last page, page 50 was full, page 51 was empty.
- Words space-separated (`q=RTX+3060`). Multiple words = AND, not phrase; words need not be adjacent.
- Quotes do nothing: `"rtx 12gb"` and `rtx 12gb` returned the same ads in the same order, the words not adjacent in any of them.
- A word matches whole tokens, not substrings, and text is split where letters meet digits: `rtx` matches `Rtx3060` and `Rtx4070Ti`, while `060` and `rtx30` match nothing. So `3070` also finds `3070 Ti` and `Rtx3070`.
- Order follows the ad's date, newest first, not its ID — seen only as a tendency: rows 1, 15 and 30 of one page were dated 22:21, 22:08 and 22:02 the same day, the last with an old ID.
- Diacritics ignored (`spēļu` = `spelu`).
- Matches full ad description, not only the visible row snippet.
- Search form at `/lv/search/` POSTs, then 302s to the GET URL. Use the GET URL directly; form not needed.
- A search result page has a `#filter_frm` with no action and no filter fields (it only wraps the rows). Category filters cannot be applied to a search (verified 2026-11-28).
- No price field in search. Region search uses `*_f/` paths — robots-disallowed.
- Period has no URL form: `/lv/search-result/today-5/?q=...` returns the homepage as a soft 200, and `/lv/{category path}/search-result/today-5/?q=...` returns the category's 5-day list with `q` ignored.
- A search scan gets no filters. Narrowing a search by price, region or age would have to be done locally; not built.

## List and Search Rows (verified 2026-09-30; search and electronics leaf 2026-10-03)

Same markup on category lists and search results, across categories (checked: flats, cars, dogs, video cards, search).

| Element | Selector / rule |
|---------|-----------------|
| Header row | `tr#head_line` — column names; map cells to header names |
| Ad row | `tr` with id matching `^tr_\d+$`. `tr[id^=tr_]` alone also matches banner rows (`tr_bnr_712`; one per saved video and flats list page, 2026-11-29) — skip them, counted as `not_an_ad` |
| Ad ID | Digits in row id `tr_<ID>`. Also in title link id `dm_<ID>` and checkbox `name="mid[]"` value prefix. Not in detail URL |
| Title link | `a.am` (id `dm_<ID>`), href = detail URL. Text may hold inner newlines; the list parser collapses every whitespace run to one space |
| Data cells | `td.msga2-o`; cars mileage uses `td.msga2-r` |
| Thumbnail | `a#im<ID>`, image from `i.ss.lv` |
| Search match highlight | `<span class="y">` in text cell |

Columns by page type:

| Page type | Columns |
|-----------|---------|
| Category list (leaf) | Category-specific, from `tr#head_line`. Video cards: Sludinājumi, Marka, `Apjoms, Mb`, Slots, Stāv., Cena (5 `td.msga2-o` per row) |
| Leaf-category search | Same structured columns as the leaf list |
| Site-wide search | Checkbox, thumbnail, text cell, one price cell. Categories mixed; labelled in `div.ads_cat_names` (full path site-wide, leaf name in category search). `tr#head_line` has two cells, the ad text column and `Cena`, so the list parser reads these rows unchanged, one row field `Cena` (saved page `search_list.html`, 2026-12-05: 16 rows, one banner row, no nav links) |

- Region line `div.ads_region` (e.g. `Rīga`) under the ad text: present on every video card row, list and search alike; absent on flats rows, where the path already names the district (verified 2026-11-28). Treat it as optional.
- Row text truncated: video-card list ~74–76 chars cut mid-word, no ellipsis; site-wide search ~95 chars. Full text only on detail page. This row text is the start of the ad's description; the list parser keeps it as the row `title` (the CSV `title` column), so a title holds whatever the seller typed there.
- Video-card "Marka" cell: brand and second line split by `<br>`; second line is seller free text (`3070`, `Rtx`, `Suprim x`) — not a reliable model field.

## Detail Page (verified 2026-09-30; video card 2026-11-28; flat value cells 2026-12-12)

| Field | Selector |
|-------|----------|
| Attribute table | `table.options_list`; label `td.ads_opt_name`, value `td.ads_opt#tdo_N` |
| Price | `td.ads_price#tdo_8`, label `td.ads_opt_name_big`; its own table, outside `table.options_list` |
| Ad text | own text of `#msg_div_msg` |
| Date | `td.msg_footer`, text `Datums: 30.09.2026 20:27` |
| Views | `#show_cnt_stat` |
| Coordinates | gmap link `onclick`, `c=<lat>, <lon>, <zoom>`; absent on video cards, not universal |
| Ad ID | `onclick="af('58034844','lv')"` on `#add-to-favorites-lnk` |
| Deal type | last part of the h2 breadcrumb (`/ Pārdod`) |
| Location | `td.ads_contacts` in the last row of `table.contacts_table`, label `Vieta:` |

`#msg_div_msg` wraps the ad text, `table.options_list` and the `tdo_8` price table (verified 2026-11-29). Its children in the saved video card: a newline, an empty `div#content_sys_div_msg` (float), the ad text, `<br><br>`, then the options table and the price table; nothing after them. The fixture's description was replaced before it was committed. A live scrape of 82 video-card ads (2026-12-05) confirmed the seller's line breaks arrive as `<br>`; whether the text can hold inline markup is unverified. ss.lv alters the text it serves: a space after commas inside numbers (`6788, 07 EUR`) and changed capitals (`Rtx`, `Gpu`), seen in that scrape's output, not checked against page source. Select the tables and cells directly for fields; never read a field from the div's text.

The description (`read_description` in `detail_parser.py`) is the div's own text, walked child by child:

- Left out: `table` (options and price tables; each counts as a line break), `script`, `style`, `noscript`, `iframe`, `template`, comments, `div#content_sys_div_msg`. Other inline elements contribute their text.
- `<br>` is a line break (`\n`). Raw newlines and tabs in the HTML are layout: every whitespace run within a line becomes one space, each line is trimmed.
- 3+ consecutive line breaks become 2; the whole text is trimmed.
- No `#msg_div_msg` gives an empty description, not a failed ad: the price decides whether a page is usable.

`table.contacts_table` lies outside `#msg_div_msg`, so no contact text reaches the description. The list row's title snippet (see List and Search Rows) is kept apart as the title.

Flats `tdo_N`: `20` city, `856` district, `11` street, `1` rooms, `3` area, `4` floor, `6` series, `2` house type, `1734` amenities. Other categories use other `N`; read labels from `td.ads_opt_name`.

Flat value cells, one ad in `real-estate/flats/riga/centre` (2026-12-12, saved as `flats_detail.html`); the text is what `read_options` returns:

| Cell | Text | Notes |
|------|------|-------|
| `tdo_20` city | `Rīga` | wrapped in `<b>` |
| `tdo_856` district | `centrs` | wrapped in `<b>`, lower case |
| `tdo_11` street | `Kungu 25  [ Karte ]` | street in `<b>`, then `<span class="td15">[<a class="ads_opt_link_map">Karte</a>]</span>`: the map link text arrives in the raw value, with spaces inside the brackets and two before them. The link's `onclick` carries the coordinates |
| `tdo_1` rooms | `4` | plain number |
| `tdo_3` area | `113 m²` | number, a space, the unit |
| `tdo_4` floor | `5/5/lifts` | floor, total floors, then `lifts` when the house has one; the list row shows `5/5` |
| `tdo_6` series | `Jaun.` | |
| `tdo_2` house type | `Paneļu - ķieģeļu` | |
| `tdo_8` price | `326 830 € (2 892.30 €/m²)` | the per-unit part is not kept; the list row had `Cena, m2` `2,892 €` |

This ad had no `tdo_1734` row. Its contacts table had a `WWW:` row (a `/go/` redirect link) besides phone, e-mail and `Vieta:`. Area with decimals, a floor without a total and a street without a map link were not observed.

Video cards `tdo_N`: `127` brand and model joined by a space (list row splits them with `<br>`; no separate model row), `41` memory Mb, `131` slot, `352` condition. List columns map to the same numbers.

Personal data, never parse or store: everything in `table.contacts_table` except the `Vieta:` row — `#ph_td_N`, `#phone_td_N`, `#ptd2_N`, `#phdivz_N`, `#phtd`, `#phtd2`, `#send-mail`, `#emtd`, `#mail_tr`.

## Prices (verified 2026-09-30; cell shapes 2026-11-28)

| Where | Format |
|-------|--------|
| List / search row | `429,000  €` — comma thousands, two spaces before `€` |
| Detail `#tdo_8` | `429 000 € (3 698.28 €/m²)` — space thousands, per-unit price in parentheses; video cards plain `290 €` |

Normalise both to one numeric value.

List price cell is markup, not plain text (verified 2026-11-28): `<span class="green bold">1,725</span>  €`; highlighted rows wrap every cell in `<b>`. Flats have an extra `Cena, m2` column (`974 €`, no span). Take the cell's text, never match on the span.

Price cell shapes seen in list and search rows:

| Shape | Where |
|-------|-------|
| `290  €`, `1,725  €` | Normal sell rows |
| `46.03 €` | Decimals use a dot |
| `1.10 €/m²`, `320 €/t.`, `€/mēn.`, `€/dienā` | Unit suffix: per area, per tonne, per month, per day. `€/t.` was seen in a site-wide `sell/` search |
| `pērku` | Every row of a `buy/` list |
| `maiņai` | Exchange rows without a price |
| `63,000  €<br>maiņai` | Price plus exchange |
| `-` | No price (site-wide search); buy and change rows also use `-` for empty data cells |

No `sell/` category list page seen so far had a row without a number in its price cell (about 250 rows of video cards and flats).

## Ad Identity and Bumping (verified 2026-10-03)

- Category lists show newest first.
- Old ads get re-dated and return to the top of the list with their old ID (e.g. ID 56021162 on top among 58,14x,xxx IDs).
- Ad ID is not a proxy for age. Position on page 1 does not mean new — new = ID not seen before.
- What causes a re-date (an edit, a paid raise, a renewal) is unknown and cannot be seen from outside. The rules page (`/lv/rules/`) only says the placement term is chosen by the poster, 1 day to 8 weeks (read 2026-11-28).

## Soft 200s and Redirects (verified 2026-10-03)

- Wrong URLs often return 200 with unrelated content: `rss/page2.html` → site homepage (`text/html`); `search-result/rss/?q=...` → HTML search results; `filter/rss/` → unfiltered feed.
- Never trust status code alone. Check `Content-Type` and that the page has the expected structure (`tr#head_line`).
- Past-last-page: lists redirect to page 1, searches return an empty 200 (see Pagination).
- A period segment in a search URL: homepage, or the category list with the query dropped (see Search).

## Category Filters (verified 2026-11-28)

Form `#filter_frm` on a category list page, `method=post`. Action = the page's own path plus `filter/`, keeping the action segment: `/lv/.../video/sell/filter/`.

- The form wraps the whole result table and nav, so it also holds the row checkboxes (`mid[]`) and nav links (`nav_id`). Filter fields sit in `#filter_tbl` and, below it, in `div.filter_second_line_dv` (flats street `opt[11]`, next to the unnamed navigation selects and `sid`). Pick filter fields by name (`topt[N]`, `topt[N][min]`, `topt[N][max]`, `opt[N]`), not by container (saved flats page, 2026-11-29).
- Field label: the text before the `<br>` in the control's `td.filter_name` (in `#filter_tbl`) or `span.filter_opt_dv` (second line), ending in a colon: `Cena:`, `Apjoms, Mb:`, `Iela:`.
- No hidden inputs. Submit button has no name.

| Field shape | Name | Example |
|-------------|------|---------|
| Range, free text | `topt[N][min]`, `topt[N][max]` | price `topt[8]`, memory `topt[41]`, area `topt[3]` |
| Range, selects | `topt[N][min]`, `topt[N][max]` (both share one `id`) | flats rooms `topt[1]`: 1–6, `Citi` |
| Single text | `topt[N]` | video card model `topt[24]` |
| Single select | `opt[N]`, option values are numeric ids | brand `opt[127]`, series `opt[6]`, street `opt[11]` (115 options) |
| Deal type | `sid` select, option values are URLs | navigates by JS; choose by path segment instead |

- `N` equals the detail page `tdo_N`.
- Selects in the form that are navigation, not filters (values are URLs, no name): Režīms (list / `photo/` album), Rajons, Sadaļa. Period select `#today_cnt_sl` sits outside the form.
- Rajons on flats: plain district paths `/lv/real-estate/flats/riga/<district>/sell/` (allowed). On video cards: `#region_select`, filled by JS from a list inside `/w_inc/js/main.lv.ss.js`; `ch_reg()` builds `{list path}{value}/` and all 30 values are `*_f` names, so every URL it produces is robots-disallowed. Never use it.

Applying a filter needs a cookie jar and three steps:

1. GET `.../filter/` with the empty jar → 302 to the category; this sets `PHPSESSID`. A POST that does not already carry a session cookie is accepted (302) but stores nothing.
2. POST every form field (empty string for unused ones) to `.../filter/` → 302 to `.../filter/`; this sets `sid`.
3. GET `.../filter/` → 200, filtered. Later pages: `.../filter/pageN.html` with the same jar.

- Three requests is the minimum. Reproduced on two fresh jars, 2026-11-28: POST first stored nothing; GET, POST, GET was filtered at once.
- Applied values are echoed in the form: `<input name="topt[8][max]" value="400">`; a select marks the applied option, `<option selected value="6752">` (verified 2026-12-05, saved page `video_list_filtered.html`: price maximum 300 and condition `lietota`, 33 rows, all at or under 300 and `lietota`). Check them before trusting the rows.
- A POST of only the `topt[...]` and `opt[...]` names, without `sid`, is stored (verified 2026-12-05). Its `Location` is a path, not a full URL: `/lv/.../sell/filter/`.
- On a filtered page the `sid` select's chosen option is the `.../sell/filter/` URL, and the form action is unchanged.
- A filter that matches no ad: GET `.../filter/` is still 200 with `tr#head_line`, the echo intact and no ad rows; no "netika atrasts" text (verified 2026-12-05, `video_list_filtered_empty.html`, price maximum 1). So a no-match filter can be told apart from a lost one, which redirects.
- A second POST in the same session replaces the stored filter.
- How a typed text field (`topt[24]`) is echoed is unknown.
- Range maximum is inclusive.
- Filter not stored, or no cookie: GET `.../filter/` → 302 to the unfiltered category. The same holds for `.../filter/pageN.html`, where it cannot be told apart from a list that shrank: `SslvScraper` fails the scan on it, keeping the pages already read.

## Sessions and Cookies (verified 2026-09-30; leak behaviour 2026-10-03; corrected 2026-11-28)

- Cookies: `PHPSESSID` (HttpOnly), `LG=lv`, `sid`. In a filter session the first `/filter/` GET set `PHPSESSID` and `LG`, the POST set `sid`, and the filtered GET set `sid` again (seen 2026-12-05).
- Plain category list GETs set no cookies. Detail pages, search pages and `/filter/` requests set `PHPSESSID` when none is sent. `sid` is set by the first `/filter/` request that arrives with a `PHPSESSID`.
- Category filters live only in the session (see Category Filters).
- Search form region choice produces `*_f/` paths (robots-disallowed). Search form period is session-held; it has no URL form (see Search).
- Session-held filters silently apply to later requests on the same cookie.
- Therefore: send every request without cookies, except a filtered scan, which uses its own throwaway jar for the filter steps and its list pages only. Detail pages and search stay cookieless.

## robots.txt (verified 2026-09-30 and 2026-10-03)

Re-read `https://www.ss.lv/robots.txt` before adding a new URL shape.

`resolve_target` (`scrapers/sslv/urls.py`) refuses a pasted URL with any path segment from the disallowed patterns below (`new-step-N` / `new_step_N` matched for any number), and one with a list modifier (action, period, `filter/`, `pageN.html`) left inside the category path once the trailing modifiers are removed. Every category segment must also be lowercase letters and digits in hyphen-separated groups (`completing-pc`, `krasta-st-area`): the shape of every category segment seen on the site, so `.`, `..`, `%`-escapes and uppercase are refused. `SslvClient` refuses any URL with a `.` or `..` path segment, percent-encoded or not, before a request: a client or server resolving it would leave the path that was checked.

Allowed: `/ru/` (apart from the subpaths below), category paths, `/lv/search/`, `/lv/search-result/` (with category, `sell/` and `pageN.html`), `/msg/lv/...`, `/rss/`, `/filter/` (with `sell/` and `pageN.html`).

Disallowed — never request (full list read 2026-11-28):

| Pattern | What |
|---------|------|
| `/fDgSeF4*.html`, `/fDgTeF4*.html`, `/*/fDgSeF4*.html`, `/*/fDgReF4S.html`, `/*/fTgTeF4...html` | Sort and "show selected" links; opaque tokens — sort locally. Treat any opaque `fD...`/`fT...` token page as off limits (flats map view `fDgQeF4S.html` is one) |
| `/*/<region>_f/` | Region filter paths; 30 explicit names (`riga_f`, `yurmala_f`, `riga_region_f`, ... `lithuania_f`, `estonia_f`) |
| `/photo/`, `/*/photo/`, `/nophoto/`, `/*/nophoto/` | Album view |
| `/en/` | English site |
| `/lv/contacts/`, `/ru/contacts/` | Target of the detail page "send mail" link |
| `/inbox/`, `/*/inbox/`, `/*/abuse/`, `/*/reminder/`, `/*/add-confirm/`, `/*/add_confirm/`, `/lv/*/new-step-N/`, `/lv/*/new_step_N/`, `/lv/delete/`, `/lv/octa/` (and `/ru/` twins) | Account and posting flows |
| `/go/`, `/c/`, `/eur/`, `/*/eur/`, `/ls/`, `/*/ls/`, `/frame/`, `/*/frame/`, `/test-frame/`, `/*/stripper/`, `/*/feedback/63.html`, `/*/feedback/9.html`, `/w_inc/chk.php`, `/w_inc/calc/`, `/w_inc/reklama*.php`, `/w_inc/adsbygoogle.js` | Misc |

## RSS (verified 2026-10-03) — not used

Exists per category at every level (`{category path}/rss/`), RSS 2.0, 20 newest items, parents aggregate children. Items have no `guid` and no ad ID; no paging (`?limit=`/`page2.html` ignored or soft-200); ignores session filters; no feed for search results. Search and list pages cover everything RSS would.
