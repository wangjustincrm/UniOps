"""The audit log in the demo (audit-log note slice 1): the request log is saved to demo_audit_logs, the Requests list
is the Auditor's (Ivy; not the administrator's silently: Q2), and the three audit tables are append-only."""
from __future__ import annotations

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError

from demo_app.db import AuditRecord, DemoAuditLog

INTRANET = "10.10.1.5"  # placeholder (scripts/test.sh: NETWORK_ZONES=intranet=10.10.0.0/16)


def as_(login: str) -> dict[str, str]:
    return {"X-Demo-User": login, "X-Demo-Client-IP": INTRANET}


async def test_a_write_is_in_the_request_log_and_only_the_auditor_reads_it(http, demo):
    r = await http.post("/contacts", json={"name": "Zed Zulu", "email": "zed@example.com"}, headers=as_("ava"))
    assert r.status_code == 201, r.text
    async with demo.session_factory() as s:
        row = (await s.execute(sa.select(DemoAuditLog).where(DemoAuditLog.http_method == "POST"))).scalar_one()
        change = (await s.execute(sa.select(AuditRecord).where(AuditRecord.audit_log_id == row.id))).scalar_one()
    assert (row.user_name, row.route, row.http_status, row.entity_changes) == ("Ava Admin", "/api/v1/contacts", 201, 1)
    assert change.entity == "contacts"
    for login in ("ava", "ray"):  # deny: the administrator does not hold it (Q2), nor a reader
        assert (await http.get("/audit-logs", headers=as_(login))).status_code == 403, login
    r = await http.get("/audit-logs", headers=as_("ivy"))  # admit: the Auditor
    assert r.status_code == 200  # the write, and the two refused reads above (a failure is always saved)
    assert [(i["user_name"], i["http_status"]) for i in r.json()["items"]] == [
        ("Ray Reader", 403), ("Ava Admin", 403), ("Ava Admin", 201)]
    body = (await http.get(f"/audit-logs/{row.id}/detail", headers=as_("ivy"))).json()
    assert [(c["entity"], c["action"]) for c in body["changes"]] == [("contacts", "create")]


@pytest.mark.parametrize("statement", ["UPDATE demo_audit SET reason = 'x'", "DELETE FROM demo_audit_logs",
                                       "TRUNCATE demo_audit_log_actions"])
async def test_the_audit_tables_are_append_only(http, demo, statement):
    await http.post("/contacts", json={"name": "Zed Zulu"}, headers=as_("ava"))
    with pytest.raises(DBAPIError, match="append-only"):
        async with demo.engine.begin() as c:
            await c.execute(sa.text(statement))
    async with demo.engine.begin() as c:  # admit: a recorded break-glass lets this transaction through
        await c.execute(sa.text("SELECT demo_break_glass('a test', 'test.sh')"))
        await c.execute(sa.text(statement))
