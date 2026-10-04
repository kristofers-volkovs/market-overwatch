# ss.lv Site

How www.ss.lv behaves, as observed. Each section carries its verification date. Items not directly observed are under **Unverified** — check before building on them. Markup drifts: re-check selectors against a freshly saved page before changing a parser.

## Data Rules

- Store only ad data (ad ID, URL, category, text, columns, price, region, date). Never store seller names or phone numbers. Never republish.
- Never fetch phone numbers. HTML shows only a masked number (`span#ph_td_1`, e.g. `27-78-***`); reveal runs `_show_phone()` JS that loads a script with click coordinates and references reCAPTCHA — bot-protected, personal data.

## Access and Transport (verified 2026-09-30; search 2026-10-03)

- No bot protection: no Cloudflare/Akamai/DataDome, no captcha, no tokens. Self-hosted, `server: SS/2021`.
- List pages fetched with no User-Agent, curl default UA and a browser UA returned byte-identical bodies.
- No 429 or 503 observed. Rate limit threshold unknown — never probe it.
- Pages are server-rendered UTF-8 HTML. All content in initial HTML; no XHR/JSON data endpoints. Plain HTTP client suffices.
- Sizes: list page ~53 KB raw / ~12 KB gzip; detail page ~39 KB. Request gzip.

## URL Anatomy (verified 2026-09-30)

```
/lv/{category path}/[{region}/{district}/][{period}/][{action}/][pageN.html]
```

- Category path depth varies: `/lv/real-estate/flats/riga/centre/sell/`, `/lv/electronics/computers/completing-pc/video/`.
- Top-level categories: 12, links `a.a1`. Subcategory links `a.a_category`.
- `riga/all/` = all Riga districts.

| Action segment | Meaning |
|----------------|---------|
| `sell/` | sell |
| `buy/` | buy |
| `hand_over/` | rent out |
| `remove/` | rent |
| `change/` | exchange |

Period segments: `today/`, `today-2/`, `today-5/`.

Pagination:

- First page = bare path; next pages append `pageN.html`. 30 rows per page.
- Nav links `a.navi` with `rel="next"` / `rel="prev"`.
- Request past last page → redirect to page 1, no 404.
- "Iepriekšējie" (previous) on page 1 wraps to last page. Do not detect the end via 404 or `rel="prev"`.

Detail URL: `/msg/lv/{category path}/{slug}.html`. Contains no numeric ad ID.

Language: use `/lv/`. `/en/` is robots-disallowed. Russian-language ads appear under `/lv/` (verified 2026-10-03).

## Search (verified 2026-10-03)

Stateless GET — no cookie, POST or token needed. Cookieless request returned same IDs in same order as browser session.

| Scope | URL |
|-------|-----|
| Site-wide | `/lv/search-result/?q=<words>` |
| Category | `/lv/{category path}/search-result/?q=<words>` |
| Category + deal type | `/lv/{category path}/search-result/sell/?q=<words>` |
| Page N | `pageN.html` before `?q=`: `.../search-result/page10.html?q=Ryzen` |

- 30 rows per page, `a.navi` links, same pagination as lists. No cookie needed for later pages.
- Words space-separated (`q=RTX+3060`). Multiple words = AND, not phrase; words need not be adjacent.
- Diacritics ignored (`spēļu` = `spelu`).
- Matches full ad description, not only the visible row snippet.
- Search form at `/lv/search/` POSTs, then 302s to the GET URL. Use the GET URL directly; form not needed.
- No price field in search. Region search uses `*_f/` paths — robots-disallowed. Period: no URL form known (see Unverified). Filter price, region and age locally.

## List and Search Rows (verified 2026-09-30; search and electronics leaf 2026-10-03)

Same markup on category lists and search results, across categories (checked: flats, cars, dogs, video cards, search).

| Element | Selector / rule |
|---------|-----------------|
| Header row | `tr#head_line` — column names; map cells to header names |
| Ad row | `tr` with id matching `^tr_\d+$`. `tr[id^=tr_]` alone also matches banner rows (`tr_bnr_712`) — skip them |
| Ad ID | Digits in row id `tr_<ID>`. Also in title link id `dm_<ID>` and checkbox `name="mid[]"` value prefix. Not in detail URL |
| Title link | `a.am` (id `dm_<ID>`), href = detail URL |
| Data cells | `td.msga2-o`; cars mileage uses `td.msga2-r` |
| Thumbnail | `a#im<ID>`, image from `i.ss.lv` |
| Search match highlight | `<span class="y">` in text cell |

Columns by page type:

| Page type | Columns |
|-----------|---------|
| Category list (leaf) | Category-specific, from `tr#head_line`. Video cards: Sludinājumi, Marka, Apjoms Mb, Slots, Stāv., Cena (5 `td.msga2-o` per row) |
| Leaf-category search | Same structured columns as the leaf list, plus region line under ad text (e.g. `Rīga`, `Rīgas rajons`) |
| Site-wide search | Checkbox, thumbnail, text cell, one price cell. Categories mixed; labelled in `div.ads_cat_names` (full path site-wide, leaf name in category search) |

- Row text truncated: video-card list ~74–76 chars cut mid-word, no ellipsis; site-wide search ~95 chars. Full text only on detail page.
- Video-card "Marka" cell: brand and second line split by `<br>`; second line is seller free text (`3070`, `Rtx`, `Suprim x`) — not a reliable model field.

## Detail Page (verified 2026-09-30)

| Field | Selector |
|-------|----------|
| Attribute table | `table.options_list`; label `td.ads_opt_name`, value `td.ads_opt#tdo_N` |
| Price | `#tdo_8` |
| Ad text | `#msg_div_msg` |
| Date | `td.msg_footer`, text `Datums: 30.09.2026 20:27` |
| Views | `#show_cnt_stat` |
| Coordinates | gmap link `onclick`, `c=<lat>, <lon>, <zoom>` |
| Ad ID | `onclick="af('58034844','lv')"` |

Flats `tdo_N`: `20` city, `856` district, `11` street, `1` rooms, `3` area, `4` floor, `6` series, `2` house type, `1734` amenities. Other categories use other `N`; read labels from `td.ads_opt_name`.

## Prices (verified 2026-09-30)

| Where | Format |
|-------|--------|
| List / search row | `429,000  €` — comma thousands, two spaces before `€` |
| Detail `#tdo_8` | `429 000 € (3 698.28 €/m²)` — space thousands, per-unit price in parentheses |

Normalise both to one numeric value.

## Ad Identity and Bumping (verified 2026-10-03)

- Category lists show newest first.
- Old ads get re-dated and return to the top of the list with their old ID (e.g. ID 56021162 on top among 58,14x,xxx IDs).
- Ad ID is not a proxy for age. Position on page 1 does not mean new — new = ID not seen before.

## Soft 200s and Redirects (verified 2026-10-03)

- Wrong URLs often return 200 with unrelated content: `rss/page2.html` → site homepage (`text/html`); `search-result/rss/?q=...` → HTML search results; `filter/rss/` → unfiltered feed.
- Never trust status code alone. Check `Content-Type` and that the page has the expected structure (`tr#head_line`).
- Past-last-page → redirect to page 1 (see Pagination).

## Sessions and Cookies (verified 2026-09-30; leak behaviour 2026-10-03)

- Cookies: `PHPSESSID` (HttpOnly), `LG=lv`; `sid` appears after a filter POST.
- Each cookieless request starts a new `PHPSESSID`.
- Category filters (form `#filter_frm`, POST to `.../filter/` → 302 → GET `.../filter/` with no query string) live only in the session. Same `/filter/` URL without the cookie returns unfiltered results; GET `/filter/` with no stored filter → 302 to the unfiltered category.
- Search form region choice produces `*_f/` paths (robots-disallowed). Search form period appears session-held (see Unverified).
- Session-held filters silently apply to later requests on the same cookie.
- Therefore: send every request without cookies. Every needed path (category lists, search, detail) is stateless.

## robots.txt (verified 2026-09-30 and 2026-10-03)

Allowed: category paths, `/lv/search/`, `/lv/search-result/` (with category, `sell/` and `pageN.html`), `/msg/lv/...`, `/rss/`, `/filter/`.

Disallowed — never request:

| Pattern | What |
|---------|------|
| `/*/fDgSeF4*.html` | Sort links ("datums", "Cena"); opaque tokens, `rel="nofollow"` — sort locally |
| `/*/riga_f/` and other `*_f/` | Region filter paths |
| `/*/photo/` | Album view |
| `/en/` | English site |
| `/go/`, `/c/`, `/*/eur/`, `/*/ls/`, `/*/frame/`, `/w_inc/chk.php` | Misc |

## RSS (verified 2026-10-03) — not used

Exists per category at every level (`{category path}/rss/`), RSS 2.0, 20 newest items, parents aggregate children. Items have no `guid` and no ad ID; no paging (`?limit=`/`page2.html` ignored or soft-200); ignores session filters; no feed for search results. Search and list pages cover everything RSS would.

## Unverified

- Search results capped at 50 pages (1,500 results): one query stopped at page 50 with a full page.
- Search result order is newest first: looks so, not proven.
- Search with non-browser User-Agent: untested (list pages were tested with curl UA and none).
- Search period has no URL form: inferred, not proven.
- Single search term is substring or token match: `q=3070` also returned `3070 Ti` ads.
- Quoted phrase search: `"RTX 3060"` gave the same results as unquoted; effect of quotes unknown.
- Region line under ad text on plain category lists (not `search-result/`): probably absent (video-card list has only the 5 data cells).
- URL produced by the "Rajons" dropdown on a category page: `riga_f/` (disallowed) or plain `riga/`.
- What re-dates an ad (edit, paid raise, renewal): unknown.
- `/ru/` paths mirror `/lv/` paths one to one: assumed, not tested.
- robots.txt disallow list above may be incomplete (part of the sort-link list was lost). Re-read `https://www.ss.lv/robots.txt` before adding a new URL shape.
- Request rate the site tolerates: unknown.
