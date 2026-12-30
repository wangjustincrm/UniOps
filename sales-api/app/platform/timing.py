"""Server-Timing (W3C, user 2026-12-29): how long each step of a request took, in the response's `Server-Timing`
header, so a slow page can be measured in the browser's Network tab before anything is changed.

    with timing.step("orders"):          # anywhere under a request: a query, a pass over rows
        rows = await s.execute(q)

`ServerTimingMiddleware` collects the steps of each HTTP request and adds the header (`orders;dur=812.4, ...,
total;dur=1290.0`); a step outside a request (a job, a script) is a no-op unless the caller opens `collect()` itself.
A step run twice is reported twice. Names are reduced to a header token; no value or detail goes into the header.
"""
from __future__ import annotations

import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from starlette.types import ASGIApp, Message, Receive, Scope, Send

_NOT_TOKEN = re.compile(r"[^A-Za-z0-9!#$%&'*+.^_`|~-]")
_current: ContextVar[list[tuple[str, float]] | None] = ContextVar("server_timing", default=None)


def token(name: str) -> str:
    return _NOT_TOKEN.sub("_", name) or "step"


@contextmanager
def collect() -> Iterator[list[tuple[str, float]]]:
    """Collect the steps run inside the block: [(name, ms)], in the order they ended."""
    entries: list[tuple[str, float]] = []
    reset = _current.set(entries)
    try:
        yield entries
    finally:
        _current.reset(reset)


@contextmanager
def step(name: str) -> Iterator[None]:
    """Time the block as `name` when steps are being collected; otherwise only run it."""
    entries = _current.get()
    if entries is None:
        yield
        return
    start = time.perf_counter()
    try:
        yield
    finally:
        entries.append((token(name), (time.perf_counter() - start) * 1000))


def header(entries: list[tuple[str, float]], total_ms: float | None = None) -> str:
    parts = [f"{n};dur={ms:.1f}" for n, ms in entries]
    if total_ms is not None:
        parts.append(f"total;dur={total_ms:.1f}")
    return ", ".join(parts)


class ServerTimingMiddleware:
    """Adds `Server-Timing` to every HTTP response: the steps the request ran, then `total` (to the response's start)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        start = time.perf_counter()
        with collect() as entries:
            async def send_with_timing(message: Message) -> None:
                if message["type"] == "http.response.start":
                    value = header(entries, (time.perf_counter() - start) * 1000)
                    message["headers"] = [*message.get("headers", []), (b"server-timing", value.encode("latin-1"))]
                await send(message)

            await self.app(scope, receive, send_with_timing)
