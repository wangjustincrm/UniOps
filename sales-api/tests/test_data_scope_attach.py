"""Attaching a file whose content is already stored (record_files.attach): the same content is kept once (a unique index
on sha256), so the stored row is found whoever may see it — that look-up decides only "it exists". With a policy that
hides that document, the person is answered with what they sent (their file's name, its size, their note, their own
name) and nothing of the stored row; with nothing hidden, the stored row as their list shows it.

Open for F5.2, before any Document rule: the "ghost link" (record_files.py) — name and note per link."""
from __future__ import annotations

import sqlalchemy as sa

from app.platform import data_filter as df
from tests.conftest import make_token
from tests.test_data_scope_routes import ALL, HideOne
from tests.test_orders import env, shopify_order  # noqa: F401 — a fixture
from tests.test_orders_api import GRANTS, api  # noqa: F401 — api is a fixture

PDF = b"%PDF-1.4\n% the same bytes, twice\n"


async def test_a_duplicate_the_person_may_not_see_is_linked_and_answered_from_what_they_sent(api, monkeypatch):  # noqa: F811
    api.env.shop.orders = [shopify_order(1, 9301), shopify_order(2, 9302)]
    await api.env.pull()
    monkeypatch.setitem(GRANTS, "everything", ALL)
    who = {"Authorization": f"Bearer {make_token('everything')}"}
    async with api.env.factory.session_factory() as s:
        a, b = (await s.execute(sa.text("SELECT id FROM sales_orders ORDER BY id"))).scalars().all()[:2]
    first = await api.post(f"/api/v1/attachments/order/{a}", headers=who, files={"file": ("secret-contract.pdf", PDF)},
                           data={"note": "the hidden note"})
    assert first.status_code == 201, first.text
    stored = first.json()["id"]

    old = df.use_scope_policy(HideOne("sales.document"))
    try:
        r = await api.post(f"/api/v1/attachments/order/{b}", headers=who, files={"file": ("mine.pdf", PDF)},
                           data={"note": "my note"})
    finally:
        df.use_scope_policy(old)
    assert r.status_code == 201, r.text
    got = r.json()
    assert got["id"] == stored  # the same stored content, linked again
    # F5.2, before any Document rule (record_files.py, "ghost link"): this link is not in the person's list and its
    # remove answers 404; a rule that shows documents through their links would show the hidden upload's name and note.
    assert (got["remote_name"], got["note"], got["size"], got["kind"]) == ("mine.pdf", "my note", len(PDF), "ATTACHMENT")
    assert "secret-contract" not in r.text and "hidden note" not in r.text

    # the admission half: nothing hidden, a third record — the stored row, as the record's list shows it
    async with api.env.factory.session_factory() as s:
        await s.execute(sa.text("DELETE FROM sales_document_links WHERE entity_id = :b AND entity_type = 'order'"), {"b": b})
        await s.commit()
    r = await api.post(f"/api/v1/attachments/order/{b}", headers=who, files={"file": ("mine.pdf", PDF)})
    assert r.status_code == 201, r.text
    assert (r.json()["id"], r.json()["remote_name"], r.json()["note"]) == (stored, "secret-contract.pdf", "the hidden note")
