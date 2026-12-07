"""spawn and drain (CORE_DESIGN §4.0): supervised background tasks, never a bare create_task."""

from __future__ import annotations

import asyncio
import contextvars
import logging
from collections.abc import Coroutine
from typing import Any

from .context import ExecutionContext, bind_context

log = logging.getLogger("platform.background")


class Background:
    """Owns its in-flight tasks; ``drain`` waits for them on shutdown and cancels stragglers."""

    def __init__(self) -> None:
        self._tasks: set[asyncio.Task[Any]] = set()

    def spawn(self, coro: Coroutine[Any, Any, Any], *, name: str, ctx: ExecutionContext) -> asyncio.Task[Any]:
        if not isinstance(ctx, ExecutionContext):
            coro.close()
            raise TypeError("spawn needs an explicit ExecutionContext")

        async def runner() -> Any:
            with bind_context(ctx):
                return await coro

        # a fresh, empty Context: the task never inherits the caller's UoW, session or context
        task = asyncio.get_running_loop().create_task(runner(), name=name, context=contextvars.Context())
        self._tasks.add(task)
        task.add_done_callback(self._done)
        return task

    def _done(self, task: asyncio.Task[Any]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.error("background task %s failed: %s", task.get_name(), type(task.exception()).__name__)

    @property
    def pending(self) -> int:
        return len(self._tasks)

    async def drain(self, timeout: float = 10.0) -> int:
        """Wait up to ``timeout`` seconds; cancel what is left. Returns the number cancelled."""
        if not self._tasks:
            return 0
        tasks = list(self._tasks)
        done, still = await asyncio.wait(tasks, timeout=timeout)
        for task in still:
            task.cancel()
        if still:
            await asyncio.gather(*still, return_exceptions=True)
        return len(still)


_default = Background()


def spawn(coro: Coroutine[Any, Any, Any], *, name: str, ctx: ExecutionContext) -> asyncio.Task[Any]:
    return _default.spawn(coro, name=name, ctx=ctx)


async def drain(timeout: float = 10.0) -> int:
    return await _default.drain(timeout)
