"""Printing a contact in the demo (docs/design/record-pdf.md §8, Q4): "Print / PDF" on a contact. What the page holds is
what the person may see (Ray: no phone line; everyone: the phone masked, the reveal key too); who may print (the
contact's read and Ray's own-or-my-unit rule: 404 outside it; no key: 403); one audit action and one History line per
print; the real renderer's PDF and its document information; the renderer bound at the composition root, Health saying
so; reportlab nowhere in demo_app. Each refusal has its admission beside it."""
from __future__ import annotations

import ast
import json
import pathlib
import re

import pytest
import sqlalchemy as sa

from uniops_base import documents
from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.documents import texts
from uniops_base.documents.fake import FakeRenderer

from demo_app.contacts.models import Contact
from demo_app.db import AuditRecord, DemoAuditLog, DemoAuditLogAction

INTRANET = "10.10.1.5"  # placeholder (scripts/test.sh: NETWORK_ZONES=intranet=10.10.0.0/16)


def as_(login: str) -> dict[str, str]:
    return {"X-Demo-User": login, "X-Demo-Client-IP": INTRANET}


def code(r) -> str:
    return r.json()["error"]["code"]


async def ids(http, login: str) -> set[int]:
    r = await http.get("/contacts?page_size=200", headers=as_(login))
    assert r.status_code == 200, r.text
    return {c["id"] for c in r.json()["items"]}


async def stored(demo, cid: int) -> Contact:
    async with demo.uow_factory(SYSTEM_ACTOR) as uow:
        return await uow.session.get(Contact, cid)


@pytest.fixture
def fake(http):  # after the app is built: main.py binds the real renderer, this test's fake replaces it
    real = documents.renderer()
    r = FakeRenderer()
    documents.use_renderer(r)
    yield r
    documents.use_renderer(real)


def everything(doc) -> str:
    return "\n".join(texts(doc))


async def test_cam_prints_a_contact_he_sees_its_phone_masked_and_the_name_in_the_file_name(http, demo, fake):
    cid = min(await ids(http, "cam"))
    c = await stored(demo, cid)
    r = await http.post(f"/contacts/{cid}/print.pdf", headers=as_("cam"))
    assert r.status_code == 200, r.text
    assert r.headers["content-disposition"].startswith("attachment;")
    assert r.headers["content-security-policy"] == "default-src 'none'; sandbox"
    part = re.sub(r"[^\w.\-]+", "_", c.name).strip("._-")
    assert f'filename="Contact-{cid}-{part}.pdf"' in r.headers["content-disposition"]
    doc = fake.last
    text = everything(doc)
    assert doc.title == "Contact" and doc.number == str(cid)
    assert c.name in text and c.email in text
    assert c.phone not in text and f"••• ••• {re.sub(r'[^0-9]', '', c.phone)[-4:]}" in text   # Q4: masked, the reveal key too
    facts = dict(doc.facts)
    assert facts["Status"] in ("Lead", "Active", "Archived") and facts["Printed"].endswith("by Cam Contacts")


async def test_ray_s_page_has_no_phone_line_and_a_contact_outside_his_rule_is_404(http, demo, fake):
    rays = await ids(http, "ray")
    mine, other = min(rays), min((await ids(http, "cam")) - rays)
    r = await http.post(f"/contacts/{other}/print.pdf", headers=as_("ray"))
    assert r.status_code == 404 and code(r) == "entity.not_found" and fake.documents == []   # deny
    r = await http.post(f"/contacts/{mine}/print.pdf", headers=as_("ray"))
    assert r.status_code == 200                                                             # admit: his own
    c = await stored(demo, mine)
    text = everything(fake.last)
    digits = re.sub(r"[^0-9]", "", c.phone)
    assert c.phone not in text and digits[-4:] not in text and "•••" not in text            # hidden: no line at all
    assert c.email in text and c.name in text
    r = await http.post(f"/contacts/{mine}/print.pdf", headers=as_("nia"))                 # no contacts key
    assert r.status_code == 403 and code(r) == "auth.forbidden"


async def test_each_print_is_one_audit_action_and_one_history_line_without_values(http, demo, fake):
    cid = min(await ids(http, "cam"))
    c = await stored(demo, cid)
    for _ in range(2):
        assert (await http.post(f"/contacts/{cid}/print.pdf", headers=as_("cam"))).status_code == 200
    async with demo.session_factory() as s:
        extras = (await s.execute(sa.select(DemoAuditLog.user_name, DemoAuditLog.extra)
                                  .join(DemoAuditLogAction, DemoAuditLogAction.audit_log_id == DemoAuditLog.id)
                                  .where(DemoAuditLogAction.method_name == "record_printed"))).all()
        lines = (await s.execute(sa.select(AuditRecord.user_name, AuditRecord.after)
                                 .where(AuditRecord.action == "print", AuditRecord.entity_id == str(cid)))).all()
    assert len(extras) == 2 and extras[0][0] == "Cam Contacts"
    assert extras[0][1]["record_print"] == {"record_type": "contacts.contact", "id": cid, "document": "Contact",
                                            "pages": 1, "bytes": len(fake.data), "renderer": "Fake"}
    assert lines == [("Cam Contacts", {"document": "Contact"})] * 2
    for v in (c.name, c.email, c.phone):
        assert v not in json.dumps([e for _, e in extras]) and v not in json.dumps([a for _, a in lines])
    h = (await http.get(f"/contacts/{cid}/audit", headers=as_("cam"))).json()
    assert [e["action"] for e in h][:2] == ["print", "print"] and h[0]["after"] == {"document": "Contact"}
    # the next print lists them as "Printed (Contact)", never a value
    await http.post(f"/contacts/{cid}/print.pdf", headers=as_("cam"))
    assert "Printed (Contact)" in everything(fake.last)


async def test_the_real_renderer_draws_a_pdf_that_names_only_the_document_and_the_app(http, demo):
    rays = await ids(http, "ray")
    cid = min(rays)
    c = await stored(demo, cid)
    r = await http.post(f"/contacts/{cid}/print.pdf", headers=as_("ray"))
    assert r.status_code == 200 and r.content.startswith(b"%PDF-")
    info = {k.decode(): v.decode("latin-1") for k, v in
            re.findall(rb"/(Title|Author|Subject|Creator|Keywords) \(((?:[^()\\]|\\.)*)\)", r.content)}
    assert info["Title"] == "Contact" and info["Subject"] == "Contact"
    assert info["Author"] == "UniOps Demo" and info["Creator"] == "UniOps Demo" and info.get("Keywords", "") == ""
    assert all(v not in json.dumps(info) for v in (c.name, c.email, c.phone))


async def test_health_says_the_bound_renderer_prints_chinese(http):
    body = (await http.get("/system/health", headers=as_("ava"))).json()
    pdf = next(x for x in body["checks"] if x["key"] == "pdf")
    assert (pdf["result"], pdf["detail"]) == ("PASSED", "Chinese text prints (embedded font)")


def test_demo_app_never_imports_reportlab_and_only_main_binds_the_adapter():
    root = pathlib.Path(__file__).resolve().parents[1] / "demo_app"
    layout, adapter = set(), set()
    for f in root.rglob("*.py"):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            names = ([a.name for a in node.names] if isinstance(node, ast.Import) else
                     [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
            if isinstance(node, ast.ImportFrom) and node.module == "uniops_base":
                names = [f"uniops_base.{a.name}" for a in node.names]
            rel = f.relative_to(root).as_posix()
            if any(n.split(".")[0] == "reportlab" or n == "uniops_base.pdf" for n in names):
                layout.add(rel)
            if any(n == "uniops_base.documents.reportlab_renderer" for n in names):
                adapter.add(rel)
    assert layout == set() and adapter == {"main.py"}
