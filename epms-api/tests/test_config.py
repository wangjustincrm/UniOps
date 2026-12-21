"""Company Config endpoint tests."""
import pytest

CONFIG_URL = "/api/v1/config"


# ── GET config ───────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_get_config_returns_defaults(admin_client):
    """First GET creates the singleton row with sensible defaults."""
    r = await admin_client.get(CONFIG_URL)
    assert r.status_code == 200
    data = r.json()
    assert data["name"] == "EPMS"
    assert data["default_currency"] == "CAD"
    assert "CAD" in data["enabled_currencies"]
    assert data["mfa_enabled"] is True
    assert data["password_expiry_days"] == 90
    # Sub-configs should be present
    assert "escalation_threshold_cad" in data["workflow_config"]
    assert "pr" in data["workflow_defs"]
    assert len(data["workflow_defs"]["pr"]) == 3
    assert len(data["workflow_defs"]["po"]) == 2
    assert len(data["workflow_defs"]["pa"]) == 2
    assert data["module_taglines"] == {}


@pytest.mark.asyncio
async def test_get_config_unauthenticated(client):
    r = await client.get(CONFIG_URL)
    assert r.status_code == 403


# ── PATCH config ─────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_update_basic_info(admin_client):
    r = await admin_client.patch(CONFIG_URL, json={
        "name": "Acme Corp",
        "tagline": "Building tomorrow",
        "delivery_address": "123 Main St, Toronto, ON",
    })
    assert r.status_code == 200
    data = r.json()
    assert data["name"] == "Acme Corp"
    assert data["tagline"] == "Building tomorrow"
    assert data["delivery_address"] == "123 Main St, Toronto, ON"


@pytest.mark.asyncio
async def test_update_currency_settings(admin_client):
    r = await admin_client.patch(CONFIG_URL, json={
        "default_currency": "USD",
        "enabled_currencies": ["CAD", "USD"],
    })
    assert r.status_code == 200
    data = r.json()
    assert data["default_currency"] == "USD"
    assert data["enabled_currencies"] == ["CAD", "USD"]


@pytest.mark.asyncio
async def test_update_security_settings(admin_client):
    r = await admin_client.patch(CONFIG_URL, json={
        "mfa_enabled": False,
        "password_expiry_days": 60,
    })
    assert r.status_code == 200
    data = r.json()
    assert data["mfa_enabled"] is False
    assert data["password_expiry_days"] == 60


@pytest.mark.asyncio
async def test_blank_clears_expiry_logo_and_tagline(admin_client):
    """ISS-0420: blank Password Expiry means never (PWD-002), Remove logo removes
    it, an emptied tagline stays empty (§5.2). Other fields sent as null are
    still ignored, and a field not sent is left alone."""
    await admin_client.patch(CONFIG_URL, json={
        "name": "Clear Corp", "tagline": "Old line", "password_expiry_days": 45,
        "logo_data_url": "data:image/png;base64,AAAA", "logo_file_name": "logo.png",
    })
    r = await admin_client.patch(CONFIG_URL, json={
        "password_expiry_days": None, "logo_data_url": None, "logo_file_name": None,
        "tagline": "", "name": None,
    })
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["password_expiry_days"] is None
    assert data["logo_data_url"] is None
    assert data["logo_file_name"] is None
    assert data["tagline"] == ""
    assert data["name"] == "Clear Corp"          # null on a required field: ignored

    r = await admin_client.patch(CONFIG_URL, json={"mfa_enabled": True})
    assert r.json()["password_expiry_days"] is None   # not sent: unchanged


@pytest.mark.asyncio
async def test_update_workflow_config(admin_client):
    # over_budget_mode lives on BudgetAdminConfig — see test_update_budget_admin_config.
    r = await admin_client.patch(CONFIG_URL, json={
        "workflow_config": {
            "escalation_threshold_cad": 80000,
            "po_low_value_bypass_enabled": True,
            "po_low_value_bypass_cad": 3000,
            "approval_reminder_days": 1,
            "approval_auto_escalation_days": 3,
            "consolidate_gm_opm_approval": False,
        }
    })
    assert r.status_code == 200
    wf = r.json()["workflow_config"]
    assert wf["escalation_threshold_cad"] == 80000
    assert wf["po_low_value_bypass_enabled"] is True
    assert wf["consolidate_gm_opm_approval"] is False


@pytest.mark.asyncio
async def test_update_workflow_defs(admin_client):
    r = await admin_client.patch(CONFIG_URL, json={
        "workflow_defs": {
            "pr": [
                {"id": "pr-step-0", "label": "Dept Manager", "role": "dept_manager"},
                {"id": "pr-step-1", "label": "Finance Manager", "role": "finance_manager"},
            ],
            "po": [
                {"id": "po-step-0", "label": "Procurement Manager", "role": "procurement_manager"},
            ],
            "pa": [
                {"id": "pa-step-0", "label": "Finance BP", "role": "finance_bp"},
                {"id": "pa-step-1", "label": "Finance Manager", "role": "finance_manager"},
            ],
        }
    })
    assert r.status_code == 200
    defs = r.json()["workflow_defs"]
    assert len(defs["pr"]) == 2
    assert len(defs["po"]) == 1


@pytest.mark.asyncio
async def test_update_sla_configs(admin_client):
    r = await admin_client.patch(CONFIG_URL, json={
        "service_gr_sla": {"reminder_days": 2, "manager_escalation_days": 4},
        "gr_notification_sla": {"reminder_days": 1, "manager_escalation_days": 2},
        "collection_config": {"collection_required": False, "reminder_days": 1,
                              "manager_escalation_days": 3, "fm_alert_days": 5},
    })
    assert r.status_code == 200
    data = r.json()
    assert data["service_gr_sla"]["reminder_days"] == 2
    assert data["collection_config"]["collection_required"] is False


@pytest.mark.asyncio
async def test_update_config_non_admin_forbidden(finance_client):
    r = await finance_client.patch(CONFIG_URL, json={"name": "Hacker"})
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_partial_update_preserves_other_fields(admin_client):
    """PATCH with one field should not wipe other config fields."""
    # Ensure config exists with known state
    await admin_client.patch(CONFIG_URL, json={"name": "PreserveTest Corp"})

    # Only update tagline
    r = await admin_client.patch(CONFIG_URL, json={"tagline": "New tagline"})
    assert r.status_code == 200
    data = r.json()
    assert data["name"] == "PreserveTest Corp"   # still preserved
    assert data["tagline"] == "New tagline"


@pytest.mark.asyncio
@pytest.mark.parametrize("field,label", [
    ("name", "Company name is required."),
    ("delivery_address", "Delivery address is required."),
])
@pytest.mark.parametrize("blank", ["", "   "])
async def test_blank_name_or_delivery_address_refused(admin_client, field, label, blank):
    """ISS-0431: both are required (PORTAL §5.2, EPMS PO-007); blank is refused, nothing saved."""
    await admin_client.patch(CONFIG_URL, json={"name": "Keep Corp", "delivery_address": "1 Keep St"})
    r = await admin_client.patch(CONFIG_URL, json={field: blank})
    assert r.status_code == 422
    assert label in r.text
    data = (await admin_client.patch(CONFIG_URL, json={"tagline": "t"})).json()
    assert data["name"] == "Keep Corp"
    assert data["delivery_address"] == "1 Keep St"


# ── Per-module taglines ──────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_update_module_taglines_round_trips(admin_client):
    r = await admin_client.patch(CONFIG_URL, json={
        "tagline": "Unified Operations Hub",
        "module_taglines": {"epms": "Procurement", "oa": "Office Automation", "vms": "Visitor Management"},
    })
    assert r.status_code == 200
    data = r.json()
    assert data["tagline"] == "Unified Operations Hub"
    assert data["module_taglines"]["epms"] == "Procurement"
    assert data["module_taglines"]["oa"] == "Office Automation"
    assert data["module_taglines"]["vms"] == "Visitor Management"


BRANDING_URL = "/api/v1/config/public/branding"


@pytest.mark.asyncio
async def test_branding_no_module_returns_portal_tagline(admin_client, client):
    await admin_client.patch(CONFIG_URL, json={
        "tagline": "Portal Hub",
        "module_taglines": {"epms": "Procurement"},
    })
    r = await client.get(BRANDING_URL)
    assert r.status_code == 200
    assert r.json()["tagline"] == "Portal Hub"


@pytest.mark.asyncio
async def test_branding_module_returns_mapped_tagline(admin_client, client):
    await admin_client.patch(CONFIG_URL, json={
        "tagline": "Portal Hub",
        "module_taglines": {"epms": "Procurement"},
    })
    r = await client.get(BRANDING_URL, params={"module": "epms"})
    assert r.status_code == 200
    body = r.json()
    assert body["tagline"] == "Procurement"
    assert body["module"] == "epms"


@pytest.mark.asyncio
async def test_branding_blank_module_falls_back_to_portal(admin_client, client):
    await admin_client.patch(CONFIG_URL, json={
        "tagline": "Portal Hub",
        "module_taglines": {"epms": "Procurement"},
    })
    # oa has no entry → falls back to Portal tagline
    r = await client.get(BRANDING_URL, params={"module": "oa"})
    assert r.status_code == 200
    assert r.json()["tagline"] == "Portal Hub"


# ── notification_settings shallow merge + shared-mailbox validation ───────────
# The same JSONB is PATCHed by two clients (Portal's notification form and EPMS
# Admin's Role Shared Mailboxes section), each sending only the keys it owns.
# crud.config.update therefore shallow-merges this one field instead of
# replacing it wholesale — see the comment there.

@pytest.fixture
async def _reset_shared_mailboxes(admin_client):
    """Leave role_shared_mailboxes empty so these tests don't leak into others."""
    yield
    await admin_client.patch(CONFIG_URL, json={
        "notification_settings": {"role_shared_mailboxes": {}},
    })


@pytest.mark.asyncio
async def test_partial_notification_settings_update_preserves_shared_mailboxes(
    admin_client, _reset_shared_mailboxes,
):
    """A Portal-style save (only default_channel) must not wipe the mailbox map."""
    r = await admin_client.patch(CONFIG_URL, json={
        "notification_settings": {
            "default_channel": "email_only",
            "role_shared_mailboxes": {"ap_clerk": "ap@example.com"},
        },
    })
    assert r.status_code == 200

    # Portal's form only knows these keys.
    r = await admin_client.patch(CONFIG_URL, json={
        "notification_settings": {"default_channel": "both"},
    })
    assert r.status_code == 200
    ns = r.json()["notification_settings"]
    assert ns["default_channel"] == "both"
    assert ns["role_shared_mailboxes"] == {"ap_clerk": "ap@example.com"}


@pytest.mark.asyncio
async def test_shared_mailbox_map_is_replaced_wholesale_so_removal_works(
    admin_client, _reset_shared_mailboxes,
):
    """The merge is deliberately shallow: sending the full sub-dict replaces it,
    so removing a role through the EPMS UI still removes it."""
    r = await admin_client.patch(CONFIG_URL, json={
        "notification_settings": {
            "role_shared_mailboxes": {
                "ap_clerk": "ap@example.com",
                "finance_bp": "fbp@example.com",
            },
        },
    })
    assert r.status_code == 200
    assert set(r.json()["notification_settings"]["role_shared_mailboxes"]) == {"ap_clerk", "finance_bp"}

    # EPMS UI drops finance_bp and re-submits the whole map.
    r = await admin_client.patch(CONFIG_URL, json={
        "notification_settings": {
            "role_shared_mailboxes": {"ap_clerk": "ap@example.com"},
        },
    })
    assert r.status_code == 200
    mailboxes = r.json()["notification_settings"]["role_shared_mailboxes"]
    assert "finance_bp" not in mailboxes, "removing a role must actually remove it"
    assert mailboxes == {"ap_clerk": "ap@example.com"}


@pytest.mark.asyncio
async def test_invalid_shared_mailbox_address_is_rejected(admin_client, _reset_shared_mailboxes):
    """A malformed address would silently kill that role's notifications (3 failed
    SMTP attempts, no fallback to the per-member fan-out) — reject it at write time."""
    r = await admin_client.patch(CONFIG_URL, json={
        "notification_settings": {
            "role_shared_mailboxes": {"ap_clerk": "not-an-email"},
        },
    })
    assert r.status_code == 422
    assert "ap_clerk" in r.text


@pytest.mark.asyncio
async def test_valid_shared_mailbox_address_is_accepted(admin_client, _reset_shared_mailboxes):
    r = await admin_client.patch(CONFIG_URL, json={
        "notification_settings": {
            "role_shared_mailboxes": {"ap_clerk": "ap@canadaroyalmilk.com"},
        },
    })
    assert r.status_code == 200
    assert r.json()["notification_settings"]["role_shared_mailboxes"] == {
        "ap_clerk": "ap@canadaroyalmilk.com"
    }


# ── Remittance config ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_remittance_config_patches_and_defaults_empty(admin_client):
    got = (await admin_client.get(CONFIG_URL)).json()
    assert got["remittance_config"] == {}

    patched = (await admin_client.patch(CONFIG_URL, json={
        "remittance_config": {
            "enabled": True, "from_email": "ap@crm.test", "from_name": "CRM AP",
            "cc_email": "apbox@crm.test",
        },
    })).json()
    assert patched["remittance_config"]["enabled"] is True
    assert patched["remittance_config"]["from_email"] == "ap@crm.test"


# ── Email template upgrade-in-place (superseded defaults) ───────────────────

@pytest.mark.asyncio
async def test_stale_default_email_template_is_upgraded(admin_client, test_engine):
    """A stored template that still equals the *previous* default verbatim
    gets rewritten to the current default on next access (this is how the
    match_review_request copy rewrite reaches already-seeded DBs)."""
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
    from app.crud.config import (
        get_or_create, _DEFAULT_EMAIL_TEMPLATES, _SUPERSEDED_EMAIL_TEMPLATE_DEFAULTS,
    )

    # Ensure the singleton row exists.
    await admin_client.get(CONFIG_URL)

    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        cfg = await get_or_create(db)
        cfg.email_templates = {
            **cfg.email_templates,
            "match_review_request": _SUPERSEDED_EMAIL_TEMPLATE_DEFAULTS["match_review_request"],
        }
        from sqlalchemy.orm.attributes import flag_modified
        flag_modified(cfg, "email_templates")
        await db.commit()

    async with factory() as db:
        cfg = await get_or_create(db)
        assert cfg.email_templates["match_review_request"] == _DEFAULT_EMAIL_TEMPLATES["match_review_request"]


@pytest.mark.asyncio
async def test_customised_email_template_is_not_overwritten(admin_client, test_engine):
    """A stored template that does NOT match the previous default verbatim
    was edited by a customer and must survive get_or_create untouched, even
    though its key also appears in _SUPERSEDED_EMAIL_TEMPLATE_DEFAULTS."""
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
    from sqlalchemy.orm.attributes import flag_modified
    from app.crud.config import get_or_create

    await admin_client.get(CONFIG_URL)

    custom_template = {
        "subject": "Custom subject — please look at this invoice",
        "body": "This company wrote its own wording for this email.",
    }
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        cfg = await get_or_create(db)
        cfg.email_templates = {**cfg.email_templates, "match_review_request": custom_template}
        flag_modified(cfg, "email_templates")
        await db.commit()

    async with factory() as db:
        cfg = await get_or_create(db)
        assert cfg.email_templates["match_review_request"] == custom_template


# ── Budget Config save → in-flight over-budget PRs re-aligned ───────────────
# 2026-10-16 (ISS-0006): Budget Config moved fm_only → allow and five PRs stayed
# parked on the Finance Manager. A Budget Config save now asks approval-api to
# waive the over-budget steps the looser mode no longer requires.

@pytest.mark.asyncio
async def test_budget_config_save_triggers_over_budget_resync(admin_client, monkeypatch):
    from app.services import approval_client
    calls = []

    async def fake(bearer_token):
        calls.append(bearer_token)
        return {"resynced": [{"number": "PR-1"}, {"number": "PR-2"}], "errors": []}

    monkeypatch.setattr(approval_client, "resync_over_budget", fake)
    r = await admin_client.patch(CONFIG_URL, json={
        "budget_admin_config": {"over_budget_mode": "allow"}})
    assert r.status_code == 200
    assert len(calls) == 1 and calls[0]
    assert r.json()["over_budget_resync"].startswith("ok: 2 ")


@pytest.mark.asyncio
async def test_budget_config_save_survives_engine_outage(admin_client, monkeypatch):
    from app.services import approval_client

    async def down(bearer_token):
        raise RuntimeError("resync-over-budget 503: unavailable")

    monkeypatch.setattr(approval_client, "resync_over_budget", down)
    r = await admin_client.patch(CONFIG_URL, json={
        "budget_admin_config": {"over_budget_mode": "fm_only"}})
    assert r.status_code == 200
    assert r.json()["budget_admin_config"]["over_budget_mode"] == "fm_only"
    assert r.json()["over_budget_resync"].startswith("failed: ")


@pytest.mark.asyncio
async def test_other_config_saves_do_not_resync(admin_client, monkeypatch):
    from app.services import approval_client
    calls = []

    async def fake(bearer_token):
        calls.append(1)
        return {"resynced": []}

    monkeypatch.setattr(approval_client, "resync_over_budget", fake)
    r = await admin_client.patch(CONFIG_URL, json={"tagline": "x"})
    assert r.status_code == 200
    assert calls == [] and r.json()["over_budget_resync"] is None


@pytest.mark.asyncio
async def test_default_theme_round_trips_and_reaches_public_branding(admin_client, client):
    r = await admin_client.get(CONFIG_URL)
    assert r.status_code == 200
    assert r.json()["default_theme"] == "uniops"
    assert (await client.get(BRANDING_URL)).json()["default_theme"] == "uniops"

    r = await admin_client.patch(CONFIG_URL, json={"default_theme": "crm"})
    assert r.status_code == 200, r.text
    assert r.json()["default_theme"] == "crm"
    # anonymous: the web apps apply it before sign-in
    assert (await client.get(BRANDING_URL)).json()["default_theme"] == "crm"

    await admin_client.patch(CONFIG_URL, json={"default_theme": "uniops"})


@pytest.mark.asyncio
async def test_default_theme_must_be_an_id(admin_client):
    for bad in ("CRM", "crm theme", "", "x" * 33, "<b>"):
        r = await admin_client.patch(CONFIG_URL, json={"default_theme": bad})
        assert r.status_code == 422, bad
    assert (await admin_client.get(CONFIG_URL)).json()["default_theme"] == "uniops"
