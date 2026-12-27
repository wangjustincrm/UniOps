"""A role's people and the access CSV in the demo (security review #6, base identity/role_people.py): the CSV is kept
on the request log with its row count, whoever takes it; one who may not take it is refused and nothing is kept as an
export."""
from __future__ import annotations

import sqlalchemy as sa

from demo_app.db import DemoAuditLog

INTRANET = "10.10.1.5"  # placeholder (scripts/test.sh: NETWORK_ZONES=intranet=10.10.0.0/16)


def as_(login: str) -> dict[str, str]:
    return {"X-Demo-User": login, "X-Demo-Client-IP": INTRANET}


async def test_every_access_export_is_kept_with_its_row_count(http, demo):
    r = await http.get("/identity/access.csv", headers=as_("ray"))
    assert r.status_code == 403                                                                     # deny
    r = await http.get("/identity/access.csv", headers=as_("ava"))
    assert r.status_code == 200, r.text                                                             # admit
    rows = r.content.decode("utf-8-sig").strip().splitlines()[1:]
    async with demo.session_factory() as s:
        kept = list((await s.execute(sa.select(DemoAuditLog).where(DemoAuditLog.url.like("%/identity/access.csv%"))))
                    .scalars())
    assert [(k.user_name, k.http_status, (k.extra or {}).get("export")) for k in kept if k.http_status == 200] == [
        ("Ava Admin", 200, {"list": "identity-access", "rows": len(rows)})]
    assert not any((k.extra or {}).get("export") for k in kept if k.http_status != 200)
