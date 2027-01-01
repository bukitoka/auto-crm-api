"""Apply one change to many records, through the same service calls as one at a time."""

import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated

from pydantic import BaseModel, Field

from app.core.exceptions import NotFoundError

BulkIds = Annotated[list[uuid.UUID], Field(min_length=1, max_length=100)]


class BulkResult(BaseModel):
    count: int  # records changed; ids that no longer exist (or are not yours) are skipped


async def for_each(ids: list[uuid.UUID], change: Callable[[uuid.UUID], Awaitable[object]]):
    count = 0
    for record_id in dict.fromkeys(ids):
        try:
            await change(record_id)
        except NotFoundError:
            continue
        count += 1
    return BulkResult(count=count)
