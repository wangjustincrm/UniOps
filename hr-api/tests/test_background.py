"""The sweep runs as a tracked task and is drained at shutdown (no bare create_task)."""
import asyncio

import pytest

from app.core import background

pytestmark = pytest.mark.asyncio


async def test_spawn_holds_the_task_and_drain_cancels_and_awaits_it():
    unwound = asyncio.Event()

    async def forever():
        try:
            await asyncio.sleep(3600)
        finally:
            unwound.set()                      # the `async with` of a real loop would close here

    task = background.spawn(forever(), name="test-forever")
    await asyncio.sleep(0)
    assert background.pending_count() == 1
    assert await background.drain() == 1
    assert task.cancelled() and unwound.is_set() and background.pending_count() == 0
    assert await background.drain() == 0      # nothing left: safe to call again


async def test_a_finished_task_is_let_go():
    async def quick():
        return 1
    task = background.spawn(quick())
    assert await task == 1
    await asyncio.sleep(0)
    assert background.pending_count() == 0 and await background.drain() == 0
