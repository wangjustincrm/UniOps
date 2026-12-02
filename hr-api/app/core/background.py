"""Tracked background tasks: no bare asyncio.create_task (project rule; the
full story is in epms-api/app/core/background.py).

A task nobody holds may be garbage-collected mid-flight, and one never
awaited at shutdown leaves its DB session open inside a transaction.
spawn() keeps a strong reference until the task ends and logs an escaped
error; drain() cancels what is left and awaits it, so every
`async with AsyncSessionLocal()` unwinds and returns its connection.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from typing import Any

logger = logging.getLogger(__name__)

_BACKGROUND: set[asyncio.Task] = set()


def _on_done(task: asyncio.Task) -> None:
    _BACKGROUND.discard(task)
    if not task.cancelled() and task.exception() is not None:
        logger.error("Background task %s failed: %s", task.get_name(), task.exception())


def spawn(coro: Coroutine[Any, Any, Any], *, name: str | None = None) -> asyncio.Task:
    task = asyncio.create_task(coro, name=name)
    _BACKGROUND.add(task)
    task.add_done_callback(_on_done)
    return task


def pending_count() -> int:
    return sum(1 for t in _BACKGROUND if not t.done())


async def drain(timeout: float = 0) -> int:
    """Wait up to `timeout` seconds, then cancel the rest and await them.
    The sweep loop never ends by itself, so the app drains with timeout=0."""
    pending = [t for t in _BACKGROUND if not t.done()]
    if not pending:
        return 0
    still = set(pending)
    if timeout > 0:
        _, still = await asyncio.wait(pending, timeout=timeout)
    for task in still:
        task.cancel()
    if still:
        await asyncio.gather(*still, return_exceptions=True)
    return len(pending)
