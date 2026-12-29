"""Server-Timing (platform/timing.py): the steps a request ran, in its response header; nothing outside a request."""
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.platform import timing


def test_a_step_outside_a_request_is_only_run():
    ran = []
    with timing.step("alone"):
        ran.append(1)
    assert ran == [1]


def test_steps_are_collected_in_order_with_token_names():
    with timing.collect() as entries:
        with timing.step("a.query"):
            pass
        with timing.step("two words"):
            pass
    assert [n for n, _ in entries] == ["a.query", "two_words"]
    assert all(ms >= 0 for _, ms in entries)
    assert timing.header([("x", 1.25)], 3) == "x;dur=1.2, total;dur=3.0"


async def test_the_middleware_adds_the_header_with_each_step_and_the_total():
    app = FastAPI()
    app.add_middleware(timing.ServerTimingMiddleware)

    @app.get("/work")
    async def work():
        with timing.step("first"):
            pass
        with timing.step("second"):
            pass
        return {"ok": True}

    @app.get("/none")
    async def none():
        return {}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get("/work")
        bare = await c.get("/none")
    names = [p.split(";")[0] for p in r.headers["server-timing"].split(", ")]
    assert names == ["first", "second", "total"]
    assert bare.headers["server-timing"].startswith("total;dur=")  # a request with no step: the total only
