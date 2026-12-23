"""Synthetic data for the demo: the tables (the migration chains, a disposable database only), the starting roles and
people, and made-up contacts. Deterministic (a fixed random seed), so a screenshot or a test sees the same rows every time.
Run again, it adds only what is missing: it never changes, retires or revokes what was changed on the screens.
Data access (P1.2): contacts opt in once; the starting rules and each contact's owner and unit are seeded that once.
The contacts editor's rules (slice 2: View, Edit, Delete) are seeded once too: only while the role never had one.
Slice 3, seeded once the same way: the Ontario desk (Company › Region, a temporary Quebec cover, Edit from the intranet
only) and the contacts reader's export cap. Slice 4, once: North's and East's regions (a unit attribute), Max Manager
(Toronto's manager, the Team lead role: View "My team") and Rita Regional (East, the Regional viewer role: View
"Company in my unit's region"). Field access (P1.4), once: the contacts reader's Phone hidden, the contacts editor's
Email read-only, and Fay Fields (the Field delegate role: may set levels, grant roles and log in as others; Phone
hidden). The workflow on contacts (components.md §5), once: the contacts editor's Archive criteria, and a few made-up
contacts nobody changed as Leads and Archived. Tasks (docs/design/tasks.md §7): the Contacts manager (Cam), and a task
for each contact without an owner the seed made so (seed_tasks).

    python -m demo_app.seed   (DEMO_DATABASE_URL must name a database ending in _demo or _test)
"""
from __future__ import annotations

import asyncio
import os
import random
from datetime import time, timedelta

from sqlalchemy import func, select, update

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.clock import clock, utc_now
from uniops_base.identity import DataRule, OrgUnit, Role, RolePermission, User, opt_in
from uniops_base.identity.models import ExternalIdentity, FieldAccessLevel, OrgUnitAttribute, OrgUnitManager
from uniops_base.identity.provider import hash_password
from uniops_base.identity.provider.models import Credential
from uniops_base.tasks import OPEN, close_task, open_task
from uniops_base.identity.seed import ensure_org_unit, ensure_role, ensure_user
from uniops_base.tree import add as add_node

from demo_app.contacts.models import Company, Contact, Region
from demo_app.contacts.tasks import NO_OWNER, SAMPLES, needs_owner
from demo_app.contacts.workflow import CONTACT_FLOW
from demo_app.tasks import Task

FIRST = ["Ava", "Ben", "Chloe", "Dev", "Elif", "Farah", "Gus", "Hana", "Ivan", "Jules", "Kai", "Lena", "Milo", "Noor",
         "Omar", "Pia", "Quinn", "Rosa", "Sami", "Tara"]
LAST = ["Abbott", "Brooks", "Chen", "Diaz", "Evans", "Fischer", "Gupta", "Hughes", "Ito", "Jensen", "Kowalski",
        "Lopez", "Moreau", "Nakamura", "Okafor", "Patel", "Rossi", "Silva", "Tanaka", "Weber"]
COMPANIES = ["Northwind Foods", "Bluebird Dairy", "Maple Logistics", "Harbor Retail", "Cedar Packaging", None]
CITIES = ["Toronto", "Montreal", "Vancouver", "Calgary", "Ottawa", "Halifax"]


def contacts(n: int = 120, seed: int = 7) -> list[dict]:
    rnd = random.Random(seed)
    out, seen = [], set()
    while len(out) < n:
        first, last = rnd.choice(FIRST), rnd.choice(LAST)
        email = f"{first}.{last}{rnd.randint(1, 99)}@example.com".lower()
        if email in seen:
            continue
        seen.add(email)
        out.append({"name": f"{first} {last}", "email": email, "phone": f"555-{rnd.randint(100, 999)}-{rnd.randint(1000, 9999)}",
                    "company": rnd.choice(COMPANIES), "city": rnd.choice(CITIES), "active": rnd.random() > 0.15})
    return out


def _disposable(url: str) -> None:
    if not url.rsplit("/", 1)[-1].endswith(("_demo", "_test")):
        raise RuntimeError("seed writes only to a database whose name ends in _demo or _test")


async def create_tables(url: str) -> None:
    """The tables through the migration chains (phase-2 plan gap 1): base, provider, then the demo's, each adopted
    when its tables were made before the chains (create_all + the frozen catch-up list, demo_app/migrations) and then
    upgraded to its head. A disposable database only."""
    _disposable(url)
    from uniops_base.migrations import runner
    from demo_app.migrations import CHAINS
    for o in await asyncio.to_thread(runner.migrate, url, CHAINS):
        print(f"[seed] migrations {o.chain}: {o.action} ({o.before or '-'} -> {o.after})")


ADMIN_KEYS = ("identity.users.read", "identity.users.manage", "identity.users.roles", "identity.users.permissions",
              "identity.users.sign_in", "identity.users.sessions", "identity.roles.read", "identity.roles.manage",
              "identity.org_units.read", "identity.org_units.manage", "identity.org_units.members", "identity.data_rules.read", "identity.data_rules.manage",
              "contacts.read", "contacts.manage", "contacts.status", "contacts.archive", "audit.read", "identity.users.unlock", "identity.users.password_link",
              "identity.provider.read", "identity.provider.rotate", "system.health.read",
              "tasks.read", "tasks.manage", "connections.read", "connections.run", "connections.manage",
              "files.read", "files.content.read", "files.retry", "runs.read")
# Q9: the administrator does NOT hold Login-as; the Impersonator role carries it alone. Nobody can grant that role in
# the screens (R2: granting a role needs every key of it, and no one else holds identity.users.impersonate), so the
# seed gives it to Ivy, an administrator who may also log in as others.
ROLES = {  # key: (label, keys, system, default: given to every new user)
    "admin": ("Administrator", ADMIN_KEYS, True, False),
    "impersonator": ("Impersonator", ("identity.users.read", "identity.users.impersonate"), False, False),
    "contacts_reader": ("Contacts reader", ("contacts.read",), False, True),
    "contacts_editor": ("Contacts editor", ("contacts.read", "contacts.manage", "contacts.status", "contacts.archive"),
                        False, False),
    "ontario_desk": ("Ontario desk", ("contacts.read", "contacts.manage"), False, False),
    "team_lead": ("Team lead", ("contacts.read",), False, False),
    "regional_viewer": ("Regional viewer", ("contacts.read",), False, False),
    # Tasks (docs/design/tasks.md §7): who gives a contact without an owner its owner (contacts/tasks.py)
    "contacts_manager": ("Contacts manager", ("contacts.read", "contacts.manage"), False, False),
    # Connections (docs/design/connections.md §8): sees, tests, runs and changes them; a refused login's task is theirs
    "connections_manager": ("Connections manager", ("connections.read", "connections.run", "connections.manage"),
                            False, False),
    # The file register (docs/design/file-register.md §8): the files, their contents, Read again / Ignore, the runs
    # and the run log; a received file nobody could read is theirs
    "files_clerk": ("Files clerk", ("files.read", "files.content.read", "files.retry", "runs.read"), False, False),
    # P1.4: a lesser administrator who sees Phone hidden (probes 13–15): sets field levels, grants roles, logs in as
    # others — never past what she sees herself
    # The audit log (Q2): the administrator sees the changes of what they can read; every change and the request log
    # are the Auditor's, a person of their own (Ada): not the administrator role's silently, and not mixed into Ivy's
    # Login-as story (logging in as Ava must never reach keys Ivy lacks)
    "auditor": ("Auditor", ("audit.read", "audit.read_all", "audit.export", "audit.requests.read",
                            "audit.security.read"), False, False),
    "field_delegate": ("Field delegate", ("contacts.read", "contacts.manage", "contacts.status", "contacts.archive",  # the
                                          # editor's keys: she grants that role
                                          "identity.users.read",
                                          "identity.users.roles", "identity.users.impersonate", "identity.roles.read",
                                          "identity.data_rules.read", "identity.data_rules.manage"), False, False),
}
PEOPLE = {  # login: (name, roles)
    "ava": ("Ava Admin", ("admin",)),
    "ivy": ("Ivy Impersonator", ("admin", "impersonator")),
    "ada": ("Ada Auditor", ("auditor",)),  # the audit log only: every change and request, no contact of her own
    "ray": ("Ray Reader", ("contacts_reader",)),
    "nia": ("Nia Nobody", ()),
    "tom": ("Tom Toronto", ()),  # no role of his own: the contacts reader comes through North (his unit's parent)
    "eve": ("Eve Editor", ("contacts_editor",)),
    "sam": ("Sam Seasonal", ("ontario_desk",)),  # no unit: his rows are the desk's regions
    "max": ("Max Manager", ("team_lead",)),  # in Toronto, its manager: "My team" is Toronto's people and rows
    "rita": ("Rita Regional", ("regional_viewer",)),  # in East: the companies of East's region (Quebec)
    "fay": ("Fay Fields", ("field_delegate",)),  # P1.4: sees Phone hidden; sets levels, grants, logs in as others
    "cam": ("Cam Contacts", ("contacts_manager",)),  # tasks: the Contacts manager, whose My tasks lists the nobody's
    "dan": ("Dan Connections", ("connections_manager", "files_clerk")),  # connections and the files they bring
}
UNITS = [  # (code, name, parent, roles, members): North carries the contacts reader; Tom is in Toronto, below it;
    # Ray is in East (which gives no role: his contacts reader is his own)
    ("NORTH", "North", None, ("contacts_reader",), ()),
    ("TOR", "Toronto", "NORTH", (), ("tom", "max")),
    ("EAST", "East", None, (), ("ray", "eve", "rita")),
]
UNIT_REGIONS = {"NORTH": "Ontario", "EAST": "Quebec"}  # slice 4 (N1): Toronto takes North's
MY_TEAM = {"any": [{"field": "owner_id", "op": "eq", "value": {"var": "me.user_id"}},
                   {"field": "owner_id", "op": "in", "value": {"var": "me.managed_people"}},
                   {"field": "org_unit_id", "op": "under", "value": {"var": "me.managed_units"}}]}
MY_UNITS_REGION = {"field": "company.region_id", "op": "under", "value": {"var": "me.unit_attr.region"}}
REGIONS = [("Canada", None), ("Ontario", "Canada"), ("Toronto", "Ontario"), ("Ottawa", "Ontario"),
           ("Quebec", "Canada"), ("Montreal", "Quebec")]
COMPANY_REGION = {"Northwind Foods": "Toronto", "Bluebird Dairy": "Ottawa", "Maple Logistics": "Montreal",
                  "Harbor Retail": "Quebec", "Cedar Packaging": "Ontario"}
# Data access (P1.2), seeded once when contacts opt in (every role with contacts.read gets All first, then):
OWN_OR_MY_UNITS = {"any": [{"field": "owner_id", "op": "eq", "value": {"var": "me.user_id"}},
                           {"field": "org_unit_id", "op": "under", "value": {"var": "me.org_units"}}]}
UNDER_THE_GIVING_UNIT = {"field": "org_unit_id", "op": "under", "value": {"var": "source.org_unit"}}
# who owns contact i (by id) and where it is filed: a fixed pattern, so the counts are the same on every seed
OWNERS = ["ray", "tom", "ava", None, None, None]
# The contacts editor (slice 2): View own-or-my-unit; Edit only while the contact is enabled (judged by the stored
# row: a disabled contact cannot be changed, but Edit itself never disables); Delete None (Deactivate is a
# removal: refused); Export Same as View (no rule).
WHILE_ACTIVE = {"field": "active", "op": "eq", "value": True}
# Slice 3: the Ontario desk sees the contacts of Ontario's companies (a related field), plus Quebec's for one week
# after the seed (a window); it edits enabled ones, from the intranet only (zones); deletes none. The contacts reader
# exports at most 50 rows (Ray's 40 export; Tom's 60 are refused: narrow the filter).
DESK_WEEK = 7
READER_EXPORT_CAP = 50


def company_region_under(region_id: int) -> dict:
    return {"field": "company.region_id", "op": "under", "value": [region_id]}
FILED = ["EAST", "TOR", "NORTH", None, None]


async def seed_identity(app) -> None:
    async with app.uow_factory(SYSTEM_ACTOR, reason="seed") as uow:
        for key, (label, keys, system, default) in ROLES.items():
            role = await ensure_role(uow.session, app.permissions, key, keys, label=label, system=system,
                                     default=default)
            # A key new in the code (P1.2's identity.data_rules.*) reaches a role made before it: added once, only
            # where it was never granted (a key revoked on the screens stays revoked). Nobody could give it otherwise.
            ever = set((await uow.session.execute(select(RolePermission.permission_key)
                                                  .where(RolePermission.role_ref == role.id))).scalars())
            uow.session.add_all(RolePermission(role_ref=role.id, permission_key=k) for k in keys if k not in ever)
        for login, (name, roles) in PEOPLE.items():
            await ensure_user(uow.session, login, name, email=f"{login}@example.com", roles=roles)
        for code, name, parent, roles, members in UNITS:
            await ensure_org_unit(uow.session, code, name, parent=parent, roles=roles, members=members)
        await uow.commit()


async def seed_sign_in(app, issuer: str, passwords: dict[str, str] | None = None) -> int:
    """Each seeded person bound to the subject the demo's provider signs them in as (their user_id), at this issuer;
    once per (issuer, subject), never by e-mail. With `passwords` (dev.sh's users.txt), a seeded person with no
    password gets theirs: once (a password changed later is kept). Returns how many bindings were added."""
    added = 0
    async with app.uow_factory(SYSTEM_ACTOR, reason="seed") as uow:
        s = uow.session
        bound = set((await s.execute(select(ExternalIdentity.subject)
                                     .where(ExternalIdentity.issuer == issuer))).scalars())
        people = dict((await s.execute(select(User.login, User.user_id).where(User.login.in_(PEOPLE)))).all())
        for login in PEOPLE:
            if login in people and str(people[login]) not in bound:
                s.add(ExternalIdentity(user_id=people[login], issuer=issuer, subject=str(people[login]),
                                       created_at=utc_now()))
                added += 1
        if passwords:
            have = set((await s.execute(select(Credential.user_id))).scalars())
            for login, password in passwords.items():
                if login in people and people[login] not in have:
                    hashed = await asyncio.to_thread(hash_password, password)  # bcrypt: off the event loop
                    s.add(Credential(user_id=people[login], password_hash=hashed, changed_at=utc_now()))
        await uow.commit()
    return added


async def seed_companies(app) -> None:
    """The region tree and the companies (when missing), and each contact's company by its name."""
    async with app.uow_factory(SYSTEM_ACTOR, reason="seed") as uow:
        s = uow.session
        if await s.scalar(select(func.count()).select_from(Region)) == 0:
            made: dict[str, int] = {}
            for name, parent in REGIONS:
                node = await add_node(s, Region(name=name, kind="region"), made.get(parent))
                made[name] = node.id
            for company, region in COMPANY_REGION.items():
                s.add(Company(name=company, region_id=made[region]))
            await s.flush()
        companies = dict((await s.execute(select(Company.name, Company.id))).all())
        for name, cid in companies.items():
            await s.execute(update(Contact).where(Contact.company == name, Contact.company_id.is_(None))
                            .values(company_id=cid).execution_options(synchronize_session=False))
        await uow.commit()


async def seed_data_access(app) -> bool:
    """Contacts opt in to data access, once (P1.2 §3.2: every role with contacts.read gets All on Read); then, that
    same once, the demo's starting rules and who owns which contact. Run again, nothing changes."""
    async with app.uow_factory(SYSTEM_ACTOR, reason="seed") as uow:
        s = uow.session
        if not await opt_in(s, "contacts.contact"):
            return False
        reader = await s.scalar(select(Role).where(Role.key == "contacts_reader"))
        north = await s.scalar(select(OrgUnit).where(OrgUnit.code == "NORTH"))
        now = utc_now()
        await s.execute(update(DataRule).where(DataRule.role_ref == reader.id, DataRule.revoked_at.is_(None))
                        .values(revoked_at=now, revoked_by_name="SYSTEM").execution_options(synchronize_session=False))
        s.add(DataRule(role_ref=reader.id, record_type="contacts.contact", action="read", mode="conditions",
                       condition=OWN_OR_MY_UNITS, label="Own rows, or my unit and below"))
        s.add(DataRule(org_unit_ref=north.id, record_type="contacts.contact", action="read", mode="conditions",
                       condition=UNDER_THE_GIVING_UNIT, label="Filed to North or below"))
        people = dict((await s.execute(select(User.login, User.user_id))).all())
        units = dict((await s.execute(select(OrgUnit.code, OrgUnit.id))).all())
        ids = (await s.execute(select(Contact.id).where(Contact.owner_id.is_(None), Contact.org_unit_id.is_(None))
                               .order_by(Contact.id))).scalars().all()
        for i, cid in enumerate(ids):
            owner, unit = OWNERS[i % len(OWNERS)], FILED[i % len(FILED)]
            await s.execute(update(Contact).where(Contact.id == cid).values(
                owner_id=people.get(owner), org_unit_id=units.get(unit)).execution_options(synchronize_session=False))
        await uow.commit()
    return True


async def seed_editor_rules(app) -> bool:
    """The contacts editor's starting rules, once: only while that role never had a rule for an action other than
    View (one changed or revoked on the screens is never put back). Its View rule (All from the opt-in, or none on a
    demo database opted in before the role existed) becomes own-or-my-unit that same once."""
    async with app.uow_factory(SYSTEM_ACTOR, reason="seed") as uow:
        s = uow.session
        editor = await s.scalar(select(Role).where(Role.key == "contacts_editor"))
        if editor is None or await s.scalar(select(func.count()).select_from(DataRule)
                                            .where(DataRule.role_ref == editor.id, DataRule.action != "read")):
            return False
        t = "contacts.contact"
        await s.execute(update(DataRule).where(DataRule.role_ref == editor.id, DataRule.revoked_at.is_(None))
                        .values(revoked_at=utc_now(), revoked_by_name="SYSTEM")
                        .execution_options(synchronize_session=False))
        s.add_all([
            DataRule(role_ref=editor.id, record_type=t, action="read", mode="conditions", condition=OWN_OR_MY_UNITS,
                     label="Own rows, or my unit and below"),
            DataRule(role_ref=editor.id, record_type=t, action="write", mode="conditions", condition=WHILE_ACTIVE,
                     label="While Enabled"),
            DataRule(role_ref=editor.id, record_type=t, action="delete", mode="none"),
        ])
        await uow.commit()
    return True


async def _never_had(s, role, action_other_than_read: bool = True) -> bool:
    q = select(func.count()).select_from(DataRule).where(DataRule.role_ref == role.id)
    if action_other_than_read:
        q = q.where(DataRule.action != "read")
    return not await s.scalar(q)


async def seed_desk_rules(app) -> bool:
    """The Ontario desk's starting rules, once (while the role never had a rule for an action other than View)."""
    async with app.uow_factory(SYSTEM_ACTOR, reason="seed") as uow:
        s = uow.session
        desk = await s.scalar(select(Role).where(Role.key == "ontario_desk"))
        if desk is None or not await _never_had(s, desk):
            return False
        regions = dict((await s.execute(select(Region.name, Region.id))).all())
        await s.execute(update(DataRule).where(DataRule.role_ref == desk.id, DataRule.revoked_at.is_(None))
                        .values(revoked_at=utc_now(), revoked_by_name="SYSTEM")
                        .execution_options(synchronize_session=False))
        t, today = "contacts.contact", clock().today()
        s.add_all([
            DataRule(role_ref=desk.id, record_type=t, action="read", mode="conditions",
                     condition=company_region_under(regions["Ontario"]), label="Company in Ontario"),
            DataRule(role_ref=desk.id, record_type=t, action="read", mode="conditions",
                     condition=company_region_under(regions["Quebec"]), label="Quebec cover",
                     valid_until=clock().at(today + timedelta(days=DESK_WEEK + 1), time(0))),
            DataRule(role_ref=desk.id, record_type=t, action="write", mode="conditions", condition=WHILE_ACTIVE,
                     zones=["intranet"], label="While Enabled, from the intranet"),
            DataRule(role_ref=desk.id, record_type=t, action="delete", mode="none"),
        ])
        await uow.commit()
    return True


async def seed_reader_export_cap(app) -> bool:
    """The contacts reader's Export: Same as View, at most 50 rows — once (while the role never had an Export rule)."""
    async with app.uow_factory(SYSTEM_ACTOR, reason="seed") as uow:
        s = uow.session
        reader = await s.scalar(select(Role).where(Role.key == "contacts_reader"))
        if reader is None or await s.scalar(select(func.count()).select_from(DataRule).where(
                DataRule.role_ref == reader.id, DataRule.action == "export")):
            return False
        s.add(DataRule(role_ref=reader.id, record_type="contacts.contact", action="export", mode="all",
                       max_rows=READER_EXPORT_CAP, label="Same as View, at most 50"))  # "same" with a cap
        await uow.commit()
    return True


async def seed_team_rules(app) -> bool:
    """Slice 4, once (while neither role ever had a condition): the units' regions, Max as Toronto's manager, the Team
    lead's View "My team" and the Regional viewer's View "Company in my unit's region"."""
    async with app.uow_factory(SYSTEM_ACTOR, reason="seed") as uow:
        s = uow.session
        lead = await s.scalar(select(Role).where(Role.key == "team_lead"))
        regional = await s.scalar(select(Role).where(Role.key == "regional_viewer"))
        if lead is None or regional is None or await s.scalar(select(func.count()).select_from(DataRule).where(
                DataRule.role_ref.in_([lead.id, regional.id]), DataRule.mode == "conditions")):
            return False
        regions = dict((await s.execute(select(Region.name, Region.id))).all())
        units = dict((await s.execute(select(OrgUnit.code, OrgUnit.id))).all())
        for code, region in UNIT_REGIONS.items():
            if not await s.scalar(select(func.count()).select_from(OrgUnitAttribute).where(
                    OrgUnitAttribute.org_unit_ref == units[code], OrgUnitAttribute.name == "region")):
                s.add(OrgUnitAttribute(org_unit_ref=units[code], name="region", value=regions[region]))
        mx = await s.scalar(select(User.id).where(User.login == "max"))
        if not await s.scalar(select(func.count()).select_from(OrgUnitManager).where(OrgUnitManager.user_ref == mx)):
            s.add(OrgUnitManager(org_unit_ref=units["TOR"], user_ref=mx))
        await s.execute(update(DataRule).where(DataRule.role_ref.in_([lead.id, regional.id]),
                                               DataRule.revoked_at.is_(None))
                        .values(revoked_at=utc_now(), revoked_by_name="SYSTEM")
                        .execution_options(synchronize_session=False))
        t = "contacts.contact"
        s.add_all([
            DataRule(role_ref=lead.id, record_type=t, action="read", mode="conditions", condition=MY_TEAM,
                     label="My team"),
            DataRule(role_ref=regional.id, record_type=t, action="read", mode="conditions", condition=MY_UNITS_REGION,
                     label="Company in my unit's region"),
        ])
        await uow.commit()
    return True


# Field access (P1.4), seeded once (while no level was ever set on a contact field): (role, field, level)
FIELD_LEVELS = [("contacts_reader", "phone", "hidden"), ("contacts_editor", "email", "read_only"),
                ("field_delegate", "phone", "hidden")]


async def seed_field_access(app) -> bool:
    """The starting field levels, once (a level changed or cleared on the screens is never put back); and the Field
    delegate's View All, on a demo database opted in before the role existed (the opt-in gave every other reader
    theirs)."""
    async with app.uow_factory(SYSTEM_ACTOR, reason="seed") as uow:
        s = uow.session
        t = "contacts.contact"
        if await s.scalar(select(func.count()).select_from(FieldAccessLevel).where(FieldAccessLevel.record_type == t)):
            return False
        roles = dict((await s.execute(select(Role.key, Role.id))).all())
        s.add_all(FieldAccessLevel(role_ref=roles[key], record_type=t, field=name, level=level)
                  for key, name, level in FIELD_LEVELS)
        delegate = roles["field_delegate"]
        if not await s.scalar(select(func.count()).select_from(DataRule).where(DataRule.role_ref == delegate,
                                                                               DataRule.action == "read")):
            s.add(DataRule(role_ref=delegate, record_type=t, action="read", mode="all"))
        await uow.commit()
    return True


# The workflow on contacts, once: whom the contacts editor may archive (inside its Edit cell), and the made-up contacts
# shown as Leads and as Archived
ARCHIVE_ACTION = CONTACT_FLOW.action_of(CONTACT_FLOW.transition("archive"))
OWN_OR_NOBODYS = {"any": [{"field": "owner_id", "op": "eq", "value": {"var": "me.user_id"}},
                          {"field": "owner_id", "op": "is_empty"}]}
LEADS, ARCHIVED = 12, 6


async def seed_workflow(app) -> bool:
    """The contacts editor's Archive criteria (own contacts, or nobody's), once: while the role never had a rule for
    Archive. That same once, among the enabled contacts the seed made and nobody ever changed, the last ones become
    Leads (they were made Active, as the migration makes those of an older demo) and the ones before them are archived
    by the workflow's own step, so their history says it. Changed on a screen: never touched."""
    async with app.uow_factory(SYSTEM_ACTOR, reason="seed") as uow:
        s = uow.session
        editor = await s.scalar(select(Role).where(Role.key == "contacts_editor"))
        if editor is None or await s.scalar(select(func.count()).select_from(DataRule).where(
                DataRule.role_ref == editor.id, DataRule.action == ARCHIVE_ACTION)):
            return False
        s.add(DataRule(role_ref=editor.id, record_type="contacts.contact", action=ARCHIVE_ACTION, mode="conditions",
                       condition=OWN_OR_NOBODYS, label="Own, or nobody's"))
        rows = (await s.execute(select(Contact).where(
            Contact.created_by_name == SYSTEM_ACTOR.name, Contact.updated_at.is_(None), Contact.version == 1,
            Contact.active, Contact.status == "active")
            .order_by(Contact.id.desc()).limit(LEADS + ARCHIVED).with_for_update())).scalars().all()
        for contact in rows[LEADS:]:
            await CONTACT_FLOW.move(uow, contact, "archive", reason="a sample: no longer worked with")
        await s.execute(update(Contact).where(Contact.id.in_([c.id for c in rows[:LEADS]])).values(status="lead")
                        .execution_options(synchronize_session=False))  # there is no step back to Lead: set as seeded
        await uow.commit()
    return True



async def seed_tasks(app) -> int:
    """Tasks (docs/design/tasks.md §7): the Contacts manager's View All, once (a demo database opted in before the role
    existed: the opt-in gave every other reader theirs); then, on every run, what the seed itself changed without a
    change event (the owners seed_data_access sets) put right as the code would: a contact that needs an owner and
    never had a task gets one; an open task whose contact has an owner now is closed. A task done or dismissed is never
    opened again here, and an open one is left as it is (its due date, its assignee). Returns how many were opened."""
    async with app.uow_factory(SYSTEM_ACTOR, reason="seed") as uow:
        s = uow.session
        await opt_in(s, "tasks.task")  # once: the roles with tasks.read see all tasks (data rules apply to the list)
        manager = await s.scalar(select(Role.id).where(Role.key == "contacts_manager"))
        if manager is not None and not await s.scalar(select(func.count()).select_from(DataRule).where(
                DataRule.role_ref == manager, DataRule.action == "read")):
            s.add(DataRule(role_ref=manager, record_type="contacts.contact", action="read", mode="all"))
        had = dict((await s.execute(select(Task.record_id, Task.state).where(Task.kind == NO_OWNER.key)
                                    .order_by(Task.id))).all())  # the last task of each contact
        opened = 0
        for contact in (await s.execute(select(Contact).order_by(Contact.id))).scalars():
            state = had.get(str(contact.id))
            if needs_owner(contact) and state is None:
                open_task(uow, NO_OWNER, contact)
                opened += 1
            elif not needs_owner(contact) and state == OPEN:
                close_task(uow, NO_OWNER, contact)
        await uow.commit()
    return opened

# Connections (docs/design/connections.md §8): all three on the in-memory fake (demo_app/connections.py). The partner's
# Test passes; the carrier's secret is never set on the server; the old partner's pinned key is not the fake's.
OTHER_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFakeOldPartnerKeyThatTheFakeNeverShows00000000"
CONNECTIONS = [
    dict(name="Partner SFTP (fake)", secret_name="DEMO_SECRET_CONN_PARTNER", host_key="FAKE", schedule_minutes=5,
         schedule_paused=False, after_read="move", processed_folder="/out/partner/archive"),
    dict(name="Carrier SFTP (fake, no secret)", secret_name="DEMO_SECRET_CONN_CARRIER", host_key="FAKE",
         schedule_minutes=15, schedule_paused=True, inbound_folder="/out/carrier"),
    dict(name="Old partner (key changed)", secret_name="DEMO_SECRET_CONN_PARTNER", host_key=OTHER_KEY,
         schedule_minutes=60, schedule_paused=True, active_from=time(6), active_to=time(22),
         active_days="Mon,Tue,Wed,Thu,Fri"),
]


async def seed_connections(app) -> int:
    """The three connections, each once by name (one changed or removed on the screens is left as it is), and
    automatic runs turned on once (a switch turned off on the screens stays off). Returns how many were added."""
    from uniops_base.connections import PAUSED_KEY
    from demo_app.connections import FAKE_HOST, GATEWAY, READ_FOLDER, Connection, DemoSetting
    fake_key = (await GATEWAY.host_key(None)).line
    GATEWAY.calls.clear()
    added = 0
    async with app.uow_factory(SYSTEM_ACTOR, reason="seed") as uow:
        s = uow.session
        have = set((await s.execute(select(Connection.name))).scalars())
        for c in CONNECTIONS:
            if c["name"] in have:
                continue
            values = {"kind": "SFTP", "host": FAKE_HOST, "username": "demo", "inbound_folder": READ_FOLDER,
                      "processed_folder": None, **c}  # the partner's moves after read: refused (writing is off)
            values["host_key"] = fake_key if values["host_key"] == "FAKE" else values["host_key"]
            s.add(Connection(**values))
            added += 1
        if not await s.scalar(select(func.count()).select_from(DemoSetting).where(DemoSetting.key == PAUSED_KEY)):
            uow.set_reason("automatic runs on: the demo shows its runs")
            s.add(DemoSetting(key=PAUSED_KEY, value=False))
        await uow.commit()
    return added


async def seed(url: str, issuer: str | None = None, passwords: dict[str, str] | None = None) -> int:
    """Tables, the roles and people, then the contacts through the base's unit of work (audited, as SYSTEM): the
    contacts only into an empty table. With the provider's issuer, the people are bound to it (and given
    `passwords`)."""
    from demo_app.main import build
    await create_tables(url)
    app = build(url)
    try:
        await seed_identity(app)
        added = 0
        async with app.uow_factory(SYSTEM_ACTOR, reason=SAMPLES) as uow:  # their tasks: seed_tasks, owners set
            if (await uow.session.scalar(select(func.count()).select_from(Contact))) == 0:
                rows = contacts()
                uow.session.add_all(Contact(**r, status="active") for r in rows)  # some Leads after (seed_workflow)
                await uow.commit()
                added = len(rows)
        await seed_companies(app)
        await seed_data_access(app)
        await seed_editor_rules(app)
        await seed_desk_rules(app)
        await seed_reader_export_cap(app)
        await seed_team_rules(app)
        await seed_field_access(app)
        await seed_workflow(app)
        await seed_tasks(app)
        await seed_connections(app)
        if issuer:
            await seed_sign_in(app, issuer, passwords)
        return added
    finally:
        await app.engine.dispose()


if __name__ == "__main__":
    from demo_app import provider
    env = os.environ
    oidc = env.get("DEMO_SIGN_IN") == "oidc"
    pw = provider.read_passwords(env["DEMO_PASSWORDS_FILE"]) if oidc and env.get("DEMO_PASSWORDS_FILE") else None
    print(f"seeded {asyncio.run(seed(env['DEMO_DATABASE_URL'], provider.issuer(env) if oidc else None, pw))} "
          "contacts")
