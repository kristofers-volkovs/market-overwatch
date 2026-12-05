"""ss.lv URL rules: category list URLs and search words to scan targets, list page and detail URLs."""

import re
from urllib.parse import urlencode, urlsplit

from src.scrapers.protocols import ScanTarget
from src.scrapers.sslv.exceptions import SslvError
from src.scrapers.sslv.list_parser import SSLV_ORIGIN, SSLV_SOURCE

SSLV_HOST = "www.ss.lv"
LIST_PATH_PREFIX = "/lv/"
DETAIL_PATH_PREFIX = "/msg/lv/"
LIST_URL_KEY = "list_url"
QUERY_KEY = "query"
QUERY_PARAMETER = "q"
SEARCH_SEGMENT = "search-result"
PAGE_FILE = re.compile(r"page\d+\.html")
FILTER_SEGMENT = "filter"
ACTION_SEGMENTS = frozenset({"sell", "buy", "hand_over", "remove", "change", "-other"})
PERIOD_SEGMENTS = frozenset({"today", "today-2", "today-5"})
# Not lists, or robots-disallowed (sslv_site.md "robots.txt").
REFUSED_SEGMENTS = frozenset(
    {
        "search",
        "search-result",
        "rss",
        "photo",
        "nophoto",
        "contacts",
        "inbox",
        "abuse",
        "reminder",
        "add-confirm",
        "add_confirm",
        "delete",
        "octa",
        "eur",
        "ls",
        "frame",
        "test-frame",
        "stripper",
        "go",
        "c",
    }
)
NEW_STEP_SEGMENT = re.compile(r"new-step-\d+|new_step_\d+")
# Shape of every category segment seen on the site; rules out ".", "..", "%" and case.
CATEGORY_SEGMENT = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def is_list_modifier(*, segment: str) -> bool:
    return (
        PAGE_FILE.fullmatch(segment) is not None
        or segment == FILTER_SEGMENT
        or segment in ACTION_SEGMENTS
        or segment in PERIOD_SEGMENTS
    )


def is_refused_segment(*, segment: str) -> bool:
    return (
        segment in REFUSED_SEGMENTS
        or NEW_STEP_SEGMENT.fullmatch(segment) is not None
        or segment.endswith("_f")
        or segment.endswith(".html")
        # A modifier left after the trailing ones are removed is out of place.
        or is_list_modifier(segment=segment)
    )


def strip_list_modifiers(*, segments: list[str]) -> list[str]:
    """The segments without the trailing page file, filter, action and period."""
    # Last first (sslv_site.md "URL Anatomy").
    remaining = list(segments)
    if remaining and PAGE_FILE.fullmatch(remaining[-1]):
        remaining.pop()
    if remaining and remaining[-1] == FILTER_SEGMENT:
        remaining.pop()
    if remaining and remaining[-1] in ACTION_SEGMENTS:
        remaining.pop()
    if remaining and remaining[-1] in PERIOD_SEGMENTS:
        remaining.pop()
    return remaining


def resolve_category_path(*, url: str) -> str:
    """The category a list URL shows, its trailing list modifiers dropped."""
    parts = urlsplit(url.strip())
    if parts.scheme != "https" or parts.netloc != SSLV_HOST:
        raise SslvError("not an https://www.ss.lv URL", url=url, retryable=False)
    if parts.query:
        raise SslvError("query strings are not supported", url=url, retryable=False)
    if not parts.path.startswith(LIST_PATH_PREFIX):
        raise SslvError("not a Latvian category list URL", url=url, retryable=False)
    segments = strip_list_modifiers(
        segments=[segment for segment in parts.path.split("/")[2:] if segment]
    )
    if not segments:
        raise SslvError("no category in URL", url=url, retryable=False)
    for segment in segments:
        if CATEGORY_SEGMENT.fullmatch(segment) is None or is_refused_segment(
            segment=segment
        ):
            raise SslvError(
                f"not a category list URL (segment {segment!r})",
                url=url,
                retryable=False,
            )
    return "/".join(segments)


def resolve_target(*, url: str | None, query: str | None) -> ScanTarget:
    """A category's sell/ list, or a sell/ search inside it or site-wide (sslv_site.md "Search")."""
    search_words = " ".join((query or "").split())
    category_path = (
        resolve_category_path(url=url) if url is not None and url.strip() else ""
    )
    if not category_path and not search_words:
        raise SslvError("give a url, search words or both", url="", retryable=False)
    category_url = f"{SSLV_ORIGIN}{LIST_PATH_PREFIX}" + (
        f"{category_path}/" if category_path else ""
    )
    if not search_words:
        list_url = f"{category_url}sell/"
        return ScanTarget(
            source=SSLV_SOURCE,
            category_path=category_path,
            display_url=list_url,
            payload={LIST_URL_KEY: list_url},
        )
    payload = {
        LIST_URL_KEY: f"{category_url}{SEARCH_SEGMENT}/sell/",
        QUERY_KEY: search_words,
    }
    return ScanTarget(
        source=SSLV_SOURCE,
        category_path=category_path,
        display_url=page_url_from_payload(payload=payload, page_number=1),
        query=search_words,
        payload=payload,
    )


def list_page_url(*, target: ScanTarget, page_number: int) -> str:
    return page_url_from_payload(payload=target.payload, page_number=page_number)


def filter_page_url(*, target: ScanTarget, page_number: int) -> str:
    """A filtered list page: the list URL plus filter/ (sslv_site.md "Category Filters")."""
    filter_url = f"{target.payload[LIST_URL_KEY]}{FILTER_SEGMENT}/"
    return filter_url if page_number == 1 else f"{filter_url}page{page_number}.html"


def page_url_from_payload(*, payload: dict[str, str], page_number: int) -> str:
    list_url = payload[LIST_URL_KEY]
    page_url = list_url if page_number == 1 else f"{list_url}page{page_number}.html"
    search_words = payload.get(QUERY_KEY)
    # The page file goes before the query string (sslv_site.md "Search").
    if search_words:
        return f"{page_url}?{urlencode({QUERY_PARAMETER: search_words})}"
    return page_url


def category_path_from_detail_url(*, url: str) -> str:
    """The category segments between /msg/lv/ and the ad file."""
    path = urlsplit(url).path
    segments = [segment for segment in path.split("/") if segment]
    if not path.startswith(DETAIL_PATH_PREFIX) or len(segments) < 4:
        raise SslvError("not an ss.lv detail URL", url=url, retryable=False)
    return "/".join(segments[2:-1])
