from datetime import UTC, datetime
from typing import Annotated

from pydantic import BaseModel, PlainSerializer

UTC_OFFSET_SUFFIX = "+00:00"
UTC_DESIGNATOR = "Z"


def _serialize_utc(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace(UTC_OFFSET_SUFFIX, UTC_DESIGNATOR)


UtcDateTime = Annotated[
    datetime, PlainSerializer(_serialize_utc, return_type=str, when_used="json")
]


class Page[ItemT](BaseModel):
    items: list[ItemT]
    total: int
    page: int
    page_size: int
