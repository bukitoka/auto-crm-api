"""Periodic jobs that run inside the API process."""

import asyncio
import logging
from collections.abc import Awaitable, Callable

logger = logging.getLogger(__name__)


def run_every(seconds: float, job: Callable[[], Awaitable[object]]) -> asyncio.Task[None]:
    """Run `job` every `seconds` until cancelled; a failing run is logged and tried again."""

    async def loop() -> None:
        while True:
            await asyncio.sleep(seconds)
            try:
                await job()
            except Exception:
                logger.exception("Background job %r failed", job)

    return asyncio.create_task(loop())
