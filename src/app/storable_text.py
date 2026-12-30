"""Makes any text one that PostgreSQL stores."""


def storable_text(text: str) -> str:
    """The text without what PostgreSQL refuses: NUL characters and lone surrogates."""
    encodable = text.encode("utf-8", errors="backslashreplace").decode("utf-8")
    return encodable.replace("\x00", "\\x00")
