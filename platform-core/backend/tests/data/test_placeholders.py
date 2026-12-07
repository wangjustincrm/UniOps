"""PlaceholderDef {today} (CORE_DESIGN §4.2): the business day of the UoW's one instant."""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

from platform_core.data import TODAY, resolve_placeholders
from platform_core.kernel import BusinessError, FixedClock
from platform_core.records import Condition, Criteria


async def test_today_placeholder_resolves_in_the_business_zone():
    clock = FixedClock(datetime(2026, 1, 6, 3, 0, tzinfo=UTC), "America/Toronto")  # still Jan 5 in Toronto
    uow = SimpleNamespace(now=clock.now(), ctx=SimpleNamespace(clock=clock))
    c = Criteria((Condition("dt", "=", "{today}"),))
    assert await resolve_placeholders(c, uow, {"{today}": TODAY}) == {"{today}": date(2026, 1, 5)}
    with pytest.raises(BusinessError) as e:
        await resolve_placeholders(Criteria((Condition("dt", "=", "{me}"),)), uow, {"{today}": TODAY})
    assert e.value.code == "criteria.placeholder_unknown"
