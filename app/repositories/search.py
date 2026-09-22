"""Helpers for text search queries."""

LIKE_ESCAPE_CHARACTER = "\\"


def contains_pattern(value: str) -> str:
    """An ILIKE pattern matching `value` anywhere, with %, _ and the escape taken literally."""
    escaped = (
        value.replace(LIKE_ESCAPE_CHARACTER, LIKE_ESCAPE_CHARACTER * 2)
        .replace("%", f"{LIKE_ESCAPE_CHARACTER}%")
        .replace("_", f"{LIKE_ESCAPE_CHARACTER}_")
    )
    return f"%{escaped}%"
