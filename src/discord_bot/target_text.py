"""How a list names what is watched or scanned."""

from src.app import DescribedTarget
from src.discord_bot.formatting import as_code, shorten

# Five entries stay under the 4000 characters of a message's texts with these caps, as
# no target has both search words and filters.
MAX_LINKED_URL_LENGTH = 250
MAX_LIST_SEARCH_LENGTH = 100
MAX_LIST_CATEGORY_LENGTH = 80
MAX_LIST_FILTERS_LENGTH = 200


def shortened_category_path(*, target: DescribedTarget) -> str:
    """Where on ss.lv it is: `electronics / computers / pc`."""
    path = target.category_path.replace("/", " / ")
    return shorten(text=path, limit=MAX_LIST_CATEGORY_LENGTH)


def shortened_filters(*, target: DescribedTarget) -> str:
    return shorten(text=", ".join(target.filter_lines), limit=MAX_LIST_FILTERS_LENGTH)


def shortened_category_name(*, target: DescribedTarget) -> str:
    return shorten(
        text=target.category_name or "all of ss.lv", limit=MAX_LIST_CATEGORY_LENGTH
    )


def with_search(*, target: DescribedTarget, category: str) -> str:
    """The category, as it is to be shown, after the search words when there are any."""
    if not target.search:
        return category
    search = shorten(text=target.search, limit=MAX_LIST_SEARCH_LENGTH)
    return f"{as_code(search)} in {category}"


def target_lines(*, target: DescribedTarget) -> list[str]:
    """The linked name, where on ss.lv it is, and its filters."""
    category = shortened_category_name(target=target)
    if len(target.target_url) <= MAX_LINKED_URL_LENGTH:
        category = f"[{category}]({target.target_url})"
    lines = [f"### {with_search(target=target, category=category)}"]
    if target.category_path:
        lines.append(f"-# {shortened_category_path(target=target)}")
    if target.filter_lines:
        lines.append(f"**Filters:** {shortened_filters(target=target)}")
    return lines
