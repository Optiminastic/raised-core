from enum import Enum

from sqlalchemy import Dialect, Text
from sqlalchemy.types import TypeDecorator


class TextEnum[EnumT: Enum](TypeDecorator[EnumT]):
    """Stores a Python Enum as TEXT. The table's CHECK constraint lists the allowed values."""

    impl = Text
    cache_ok = True

    def __init__(self, enum_class: type[EnumT]) -> None:
        super().__init__()
        self.enum_class = enum_class

    def process_bind_param(self, value: EnumT | str | None, dialect: Dialect) -> str | None:
        if value is None:
            return None
        return str(self.enum_class(value).value)

    def process_result_value(self, value: str | None, dialect: Dialect) -> EnumT | None:
        if value is None:
            return None
        return self.enum_class(value)
