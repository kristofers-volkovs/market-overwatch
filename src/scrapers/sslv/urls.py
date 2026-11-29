"""ss.lv URL rules: category list URLs to scan targets, list page and detail URLs."""

import re
from urllib.parse import urlsplit

from src.scrapers.protocols import ScanTarget
from src.scrapers.sslv.exceptions import SslvError
from src.scrapers.sslv.list_parser import SSLV_ORIGIN, SSLV_SOURCE

SSLV_HOST = "www.ss.lv"
LIST_PATH_PREFIX = "/lv/"
DETAIL_PATH_PREFIX = "/msg/lv/"
LIST_URL_KEY = "list_url"
PAGE_FILE = re.compile(r"page\d+\.html")
FILTER_SEGMENT = "filter"
ACTION_SEGMENTS = frozenset({"sell", "buy", "hand_over", "remove", "change", "-other"})
PERIOD_SEGMENTS = frozenset({"today", "today-2", "today-5"})
REFUSED_SEGMENTS = frozenset({"search", "search-result", "rss", "photo", "nophoto"})


def resolve_target(*, url: str) -> ScanTarget:
    """The category a list URL shows, always scanned as its sell/ list."""
    parts = urlsplit(url.strip())
    if parts.scheme != "https" or parts.netloc != SSLV_HOST:
        raise SslvError("not an https://www.ss.lv URL", url=url, retryable=False)
    if parts.query:
        raise SslvError("query strings are not supported", url=url, retryable=False)
    if not parts.path.startswith(LIST_PATH_PREFIX):
        raise SslvError("not a Latvian category list URL", url=url, retryable=False)
    segments = [segment for segment in parts.path.split("/")[2:] if segment]
    # Trailing list modifiers, last first (sslv_site.md "URL Anatomy").
    for is_modifier in (
        PAGE_FILE.fullmatch,
        FILTER_SEGMENT.__eq__,
        ACTION_SEGMENTS.__contains__,
        PERIOD_SEGMENTS.__contains__,
    ):
        if segments and is_modifier(segments[-1]):
            segments.pop()
    if not segments:
        raise SslvError("no category in URL", url=url, retryable=False)
    for segment in segments:
        if (
            segment in REFUSED_SEGMENTS
            or segment.endswith("_f")
            or segment.endswith(".html")
        ):
            raise SslvError(
                f"not a category list URL (segment {segment!r})",
                url=url,
                retryable=False,
            )
    category_path = "/".join(segments)
    display_url = f"{SSLV_ORIGIN}{LIST_PATH_PREFIX}{category_path}/sell/"
    return ScanTarget(
        source=SSLV_SOURCE,
        category_path=category_path,
        display_url=display_url,
        payload={LIST_URL_KEY: display_url},
    )


def list_page_url(*, target: ScanTarget, page_number: int) -> str:
    list_url = target.payload[LIST_URL_KEY]
    return list_url if page_number == 1 else f"{list_url}page{page_number}.html"


def category_path_from_detail_url(*, url: str) -> str:
    """The category segments between /msg/lv/ and the ad file."""
    path = urlsplit(url).path
    segments = [segment for segment in path.split("/") if segment]
    if not path.startswith(DETAIL_PATH_PREFIX) or len(segments) < 4:
        raise SslvError("not an ss.lv detail URL", url=url, retryable=False)
    return "/".join(segments[2:-1])
