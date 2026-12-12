# Chunk 3: typed products

Read `2026-11-28-00-overview-design.md` first. Builds on chunks 1 and 2.

## Intent

Turn raw label and value pairs into clean typed values (a number for memory, a number for area) so CSVs are usable for analysis, without ever storing the typed form.

## Goals

- Generic typed product classes in `src/products`.
- One mapping table per scraper, from category to mapping function.
- A fallback class so any category works.
- CSV columns that come from the typed class.

## Non-goals

Storage (chunk 4). Filtering by typed fields. More classes than the two below.

## Anti-goals

- A row dropped or an exception raised because a value did not parse.
- An ss.lv label or `tdo` number referenced outside `src/scrapers/sslv`.
- Anything that would need a migration when a class is added or changed.

## Design

### Classes (`src/products`, Pydantic, frozen)

- `Product`: the common fields (`source`, `source_id`, `url`, `category_path`, `title`, `description`, `price`, `currency`, `scraped_at`, `posted_at`, `location`) and `raw_fields`. `posted_at` (see Mapping) joined this list on 2026-12-12. `location` is a common field (owner, 2026-12-12): the ad's place (`Vieta`), optional text, filled by the scraper's mapper; without it a typed CSV, which has no raw label columns, would lose the place. Two class-level names: `product_type` and `product_category`. `description` is the ad text as the seller wrote it, line breaks kept; it is not parsed in this chunk. `title` is the list row's text, the description's first ~75 characters.
- `GenericProduct(Product)`: `product_type = "generic"`, no extra fields.
- `VideoCard(Product)`: `product_type = "video_card"`, `product_category = "electronics"`. Fields: `brand`, `model`, `memory_mb`, `slot`, `condition`. A memory value too small to be megabytes, such as `16`, is read as gigabytes (owner); the threshold and the factor are left to the builder.
- `Flat(Product)`: `product_type = "flat"`, `product_category = "real_estate"`. Fields: `city`, `district`, `street`, `rooms`, `area_m2`, `floor`, `total_floors`, `series`, `house_type`, `price_per_m2`.

Every typed field is optional. These two are first because their `tdo` numbers are already verified.

### Mapping (`src/scrapers/sslv`)

- One table, the single place that shows what is tracked:

```python
CATEGORY_MAPPERS = {
    "electronics/computers/completing-pc/video": map_video_card,
    "real-estate/flats": map_flat,
}
```

- Lookup is by longest matching prefix of `category_path`. No match gives `GenericProduct`.
- The path looked up is the product's own (`ScrapedProduct.category_path`, from its detail URL), never the target's: a site-wide search target has an empty `category_path` and its products come from many categories (chunk 2). A product found by a search maps the same way as one from a category list, since the mapper reads detail-page fields only.
- A mapping function is pure: it takes a `ScrapedProduct` and returns a typed product. It reads raw fields by `key` (`tdo_127`), never by label.
- Each typed value is parsed on its own. A value that does not parse leaves that field empty; the other fields are unaffected.
- Video card `tdo_127` holds brand and model joined by a space: the first word is the brand, the rest is the model. The model is seller free text (`MSI Rtx 5060 ti`), nearly unique per ad.
- Values are the seller's own entries and can be wrong (an RTX 4080 Super with slot `PCI`) or in mixed units: `Atmiņas apjoms, Mb` (`tdo_41`) held `8000`, `8192` and `16` in the 2026-12-05 run.
- The raw `posted_at` pair (`Datums`) is Latvian local time, `DD.MM.YYYY HH:MM`, no zone; `scraped_at` is UTC. `posted_at` becomes a typed common field of `Product`: an aware date-time, the raw value read as Riga local time (owner).
- Flat `price_per_m2` is computed from price and area; the per-unit text in the price cell is not kept in the raw fields.

### Protocol addition

```python
def to_product(self, *, scraped: ScrapedProduct) -> Product: ...
```

The app holds a registry of scrapers by `source` and calls `to_product` on the one that matches. From chunk 4, rows loaded from the database are turned back into `ScrapedProduct` and go through the same call, which is how old rows pick up a new class.

### CSV

Replaces the chunk 1 column rule:

| Products in the file | Columns |
|----------------------|---------|
| All one typed class | Common fields, then that class's typed fields, by field name |
| All `GenericProduct` | Common fields, then one column per raw label (as chunk 1) |
| A mix of classes | Common fields, then only the columns every product's class has |

The common columns, in order (2026-12-12): `source`, `source_id`, `url`, `category_path`, `title`, `description`, `price`, `currency`, `scraped_at`, `posted_at`, `location`. Every CSV has a `location` column (owner, 2026-12-12).

The owner asked for CSV column names to match what is stored. Typed values are no longer stored, so typed columns use the class field names; raw labels appear only for generic products. (Call, open to change.)

## Tests

- Mapping functions on the saved video card detail fixture and on a new flats detail fixture (one request through the client at build time, contacts and description stripped as `agent_docs/testing.md` says).
- Unparseable values: field empty, product still returned.
- Prefix lookup, including the fallback.
- CSV for the three cases in the table.
- Scenarios: `scenarios/test_scrape.py` and `scenarios/test_scrape_filters.py` check CSV columns by raw label (`Marka`, ...) on the video card pages; they change to the typed columns. The site-wide search scenario becomes the mixed or generic case, depending on its saved pages.

## Owner's check

A category URL shows the filter message first since chunk 2; press Start on it.

1. `/scrape url:<video cards>`: CSV columns are the common ones plus `brand`, `model`, `memory_mb`, `slot`, `condition`; `memory_mb` is a plain number.
2. `/scrape url:<flats riga centre>`: columns include `rooms`, `area_m2`, `floor`, `price_per_m2`.
3. `/scrape url:<a category with no mapping, for example dogs>`: CSV still arrives, with raw label columns.
4. `/scrape search:rtx 3060`: mixed categories, common columns only.
5. `/scrape url:<video cards> search:3060`: one class, so the typed video card columns.

## Left to the builder

Exact parsing rules per field, field types (int, Decimal, str), how the scraper registry is built in `build_app`.
