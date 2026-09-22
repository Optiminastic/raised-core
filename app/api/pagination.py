from typing import Annotated

from fastapi import Query

from app.core.constants import MAX_PAGE_SIZE

FIRST_PAGE = 1

PageNumber = Annotated[int, Query(ge=FIRST_PAGE)]
PageSize = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]
