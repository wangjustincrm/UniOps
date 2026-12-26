"""Notification rules and their history over HTTP (design §3.2, §3.3, §3.5). A rule's steps are steps.py's.

Keys: `notifications.rules.read`, `notifications.rules.manage` under it, `notifications.history.read`. An external
address is shown masked everywhere (the list, the history, the audit log); only who may manage rules reveals it. The
history never holds an internal address (people by name) or a message's text."""
from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import replace
from datetime import datetime
from typing import Annotated, Any

from fastapi import Depends, Query
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import String, cast, or_, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm.attributes import set_committed_value

from uniops_base.authorization import authorize, may, requires
from uniops_base.crud_router import resource_router
from uniops_base.data_filter import integrity
from uniops_base.data_rules import fields_named, fields_of, tree_type, why_not
from uniops_base.errors import BusinessError, InvalidInput, NotFound
from uniops_base.field_access import hidden, plan_of, whole_value_only
# identity's field rules and names (what a person may see, people's names in the explainer): still identity's (D4b)
from uniops_base.identity.data_rules import DataRuleService, Words, unseen_fields
from uniops_base.notifications.engine import Notifications
from uniops_base.notifications.events import BEFORE, MANAGERS, NotificationEvent
from uniops_base.notifications.models import CHANNELS, EMAIL, STATUSES
from uniops_base.notifications.recipients import Person, addresses, check_addresses, unmasked
from uniops_base.notifications.steps import (
    ACTION, ACTION_KINDS, CHECK, TASK_ACTION, VARIABLES, actions_of, check_steps, external_text, externals, flows, given, stuck,
    walk, with_externals, without_externals,
)
from uniops_base.permissions import PermissionDefinitionProvider
from uniops_base.query import FilterRule
from uniops_base.repository import Repository
from uniops_base.resource import Resource
from uniops_base.routes import Router
from uniops_base.records import RecordType
from uniops_base.sensitive import MaskedRead, declare
from uniops_base.sentences import email_words, notification_sentence, one_line, task_words
from uniops_base.services import CrudService, ReadOnlyService
from uniops_base.views import Preset
from uniops_base.workflow import workflows

RULES_READ = "notifications.rules.read"
RULES_MANAGE = "notifications.rules.manage"
HISTORY_READ = "notifications.history.read"
MAX_RECORDS = 20  # the records Try offers at a time
MAX_PEOPLE = 50  # the picker's page: it asks again (?q=) as the person types

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class NotificationPermissions(PermissionDefinitionProvider):
    def define(self, ctx):
        g = ctx.group("notifications", "Notifications")
        g.add(RULES_READ, "View the notification rules: who is told of what (external addresses masked)", sort=1) \
            .child(RULES_MANAGE, "Change the notification rules, see their external addresses and send a test", sort=2)
        g.add(HISTORY_READ, "View the notification history: who was told, when, and whether it was sent", sort=3)


class RuleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event: str
    name: Name
    steps: dict[str, Any]  # steps.py: a problem is said with its step's id, not as a field of the request


class RuleUpdate(BaseModel):
    """The event is never changed: another event is another rule."""
    model_config = ConfigDict(extra="forbid")
    name: Name = None  # type: ignore[assignment]
    steps: dict[str, Any] = None  # type: ignore[assignment]
    active: bool = None  # type: ignore[assignment]


class RecipientRead(BaseModel):
    kind: str  # user | role | record
    id: str
    label: str
    active: bool = True


class RuleRead(MaskedRead):
    id: int
    event: str
    event_label: str
    offered: bool  # the event is still declared: a rule of one that is not does nothing
    name: str
    steps: Any  # the external addresses in it are masked
    recipients: list[RecipientRead] = []  # everyone its actions name, for their labels
    sentence: str = ""
    # what its checks ask about, named, with the names of the values they use (not of every person or unit)
    fields: list[dict[str, Any]] = []
    active: bool
    version: int
    last_test_at: datetime | None = None
    last_test_status: str | None = None
    last_test_detail: str | None = None
    created_at: datetime
    updated_at: datetime | None


class NotificationRead(MaskedRead):
    id: int
    at: datetime
    event: str
    event_label: str
    rule_id: int | None
    rule_name: str | None
    step: int | None  # the action of the rule that made it: its number in reading order, as it was then
    channel: str
    record_type: str
    record_id: str | None
    subject: str | None
    people: str | None
    external: str | None
    test: bool
    outcome: str
    detail: str | None
    attempts: int
    sent_at: datetime | None


class EventOption(BaseModel):
    key: str
    label: str
    kind: str
    happens: str
    record_type: str
    record: list[RecipientRead]
    fields: list[dict[str, Any]] = []  # what a check may name, as Data access sends them; for who may change rules


class RoleOption(BaseModel):
    id: int
    label: str


class ActionOption(BaseModel):
    key: str
    label: str


class RuleOptions(BaseModel):
    events: list[EventOption]
    roles: list[RoleOption]
    actions: list[ActionOption]


class PersonOption(BaseModel):
    user_id: uuid.UUID
    name: str


class TryRecord(BaseModel):
    id: str
    name: str
    hint: str | None  # what tells two of one name apart: the number, and its first fields


class TryRecords(BaseModel):
    """`by_name` False: records of this type have no name to search, or not for this person; they are tried by number."""
    by_name: bool
    items: list[TryRecord]


class TryStep(BaseModel):
    """One step the record passes. A check: its answer (None: it can no longer be judged) and the lines that decided.
    An action: who would be told, by name; of the external addresses, how many."""
    node: str
    step: int
    kind: str
    result: bool | None = None
    lines: list[str] = []
    action: str | None = None
    people: list[str] = []
    external: int = 0
    note: str | None = None


class TryResult(BaseModel):
    record: str
    told: bool
    summary: str
    path: list[TryStep]


def came_from(p: Person, as_: list[str]) -> str:
    """"Sam Patel (owner)": a person told, and what the record names them as."""
    return f"{p.name} ({', '.join(dict.fromkeys(as_))})" if as_ else p.name


def _before_field(ev: NotificationEvent) -> list[dict[str, Any]]:
    """"State before", as DataRuleService.describe_fields would send it."""
    rf = ev.rule_fields().get(BEFORE)
    return [] if rf is None else [{
        "name": BEFORE, "label": rf.label, "kind": rf.kind, "tree": None, "role": rf.role, "through": None,
        "currency": None, "help": rf.help, "ops": ["eq", "in"], "variables": [],
        "choices": [{"value": k, "label": lbl} for k, lbl in rf.choices]}]


def _literals(criteria: Any) -> Iterable[tuple[str, list[Any]]]:
    """Each line of the criteria: its field and the plain values it names."""
    for key in ("all", "any"):
        for c in criteria.get(key) or []:
            yield from _literals(c)
    if "not" in criteria:
        yield from _literals(criteria["not"])
    if "field" in criteria:
        v = criteria.get("value")
        yield criteria["field"], [x for x in (v if isinstance(v, list) else [v]) if isinstance(x, (str, int))]


def routers(engine: Notifications, get_uow: Any) -> list[Any]:
    rule_model, record_model, events = engine.rule_model, engine.record_model, engine.events
    declare(rule_model, {"external": "free_text", "steps.**.external": "free_text"}, reveal=RULES_MANAGE)
    declare(record_model, {"external": "free_text"}, reveal=RULES_MANAGE)

    class Rule(RuleRead):
        masks = rule_model

    class Notification(NotificationRead):
        masks = record_model

    def event_label(key: str) -> str:
        return events[key].label if key in events else f"{key} (no longer offered)"

    class NotificationRuleRepository(Repository):
        model = rule_model
        display_only = {"event_label": "the event's name (filter by the event)", "sentence": "the rule in words",
                        "offered": "whether its event is still declared", "recipients": "read in the rule",
                        "steps": "read in the rule", "fields": "read in the rule", "last_test_at": "the last test, from the history",
                        "last_test_status": "the last test, from the history",
                        "last_test_detail": "the last test, from the history"}
        search_fields = ("name", "event")
        list_fields = ("name", "event", "active", "created_at", "updated_at")
        labels = {"event_label": "Event", "event": "Event key", "sentence": "In words", "last_test_at": "Last test",
                  "last_test_status": "Last test result"}
        meta_hidden = ("recipients", "steps", "fields", "last_test_detail")
        default_sort = ("event", "name")
        groupable = ("event", "active")
        presets = (Preset("active", "Active", {"filters": [{"field": "active", "op": "eq", "value": "true"}]}),
                   Preset("all", "All"))

    class NotificationRuleService(CrudService):
        repo_cls = NotificationRuleRepository
        read_schema, create_schema, update_schema = Rule, RuleCreate, RuleUpdate
        read_permission, write_permission = RULES_READ, RULES_MANAGE
        # who is told of what: read here, never handed out in bulk
        resource = Resource(path="/notification-rules", tags=("notifications",), history=True, export=False)

        def to_read(self, e: Any) -> Any:
            return Rule(id=e.id, event=e.event, event_label=event_label(e.event), offered=e.event in events,
                        name=e.name, steps=with_externals(e.steps, e.external), active=e.active, version=e.version,
                        created_at=e.created_at, updated_at=e.updated_at)

        async def enrich(self, rows: list[Any], entities: list[Any]) -> None:
            configs = [[n["config"] for n in actions_of(e.steps)] for e in entities]
            users = await engine.directory.people(self.s, (uuid.UUID(u) for x in configs for c in x for u in c.get("users", [])))
            ids = {i for x in configs for c in x for i in c.get("roles", [])}
            roles = await engine.directory.groups(self.s, ids)
            named = await self._named_fields(entities)

            def of(ev: NotificationEvent | None, c: dict[str, Any]) -> list[RecipientRead]:
                offered = ev.people() if ev else {}
                return [
                    *(RecipientRead(kind="user", id=u, label=p.name if p else "Unknown user",
                                    active=bool(p and p.active))
                      for u in c.get("users", []) for p in [users.get(uuid.UUID(u))]),
                    *(RecipientRead(kind="role", id=str(i), label=q.label if q else "Unknown role",
                                    active=bool(q and q.active))
                      for i in c.get("roles", []) for q in [roles.get(i)]),
                    *(RecipientRead(kind="record", id=x, label=offered.get(x, f"{x} (no longer offered)"),
                                    active=x in offered) for x in c.get("record", []))]
            h = record_model
            tests = {t.rule_id: t for t in (await self.s.execute(
                select(h.rule_id, h.at, h.outcome, h.detail).distinct(h.rule_id)
                .where(h.test.is_(True), h.rule_id.in_([e.id for e in entities]))
                .order_by(h.rule_id, h.id.desc()))).all()}
            for row, e, x in zip(rows, entities, configs, strict=True):
                ev, own = events.get(e.event), externals(e.external)
                row.recipients = list({(q.kind, q.id): q for c in x for q in of(ev, c)}.values())

                def said(n: Any, ev: Any = ev, own: Any = own) -> Any:
                    if n is None:
                        return None
                    if n["kind"] == CHECK:
                        return {"criteria": n["criteria"], "then": said(n["then"]), "otherwise": said(n["otherwise"])}
                    tell = self._tell(of(ev, n["config"]), len(addresses(own.get(n["id"]))))
                    does = task_words(tell, n["config"].get("due_days")) if n.get("action") == TASK_ACTION \
                        else email_words(tell)
                    return {"does": does, "next": said(n["next"])}
                words, fields = said(e.steps), named.get(e.event, [])
                row.sentence = notification_sentence(
                    {"happens": ev.happens if ev else f"{e.event} happens (no longer offered)", "steps": words}, fields)
                asked = {f for n in walk(e.steps) if n["kind"] == CHECK for f in fields_named(n["criteria"])}
                row.fields = [f for f in fields if f["name"] in asked]
                if (t := tests.get(e.id)) is not None:
                    row.last_test_at, row.last_test_status, row.last_test_detail = t.at, t.outcome, t.detail

        async def _named_fields(self, entities: list[Any]) -> dict[str, list[dict[str, Any]]]:
            """Per event, its rule fields with the names of the values these rules' checks use (never a whole tree or
            everyone); a node this person may not see keeps its number."""
            named: dict[str, dict[str, set[Any]]] = {}
            for e in entities:
                for n in walk(e.steps):
                    if n["kind"] == CHECK:
                        for name, values in _literals(n["criteria"]):
                            named.setdefault(e.event, {}).setdefault(name, set()).update(values)
            persons: set[uuid.UUID] = set()
            nodes: dict[tuple[str, str], set[int]] = {}
            for key, found in named.items():
                rfs = events[key].rule_fields() if key in events else {}
                for name, values in found.items():
                    if (rf := rfs.get(name)) is not None and rf.kind == "person":
                        persons |= {uuid.UUID(v) for v in values if isinstance(v, str)}
                    elif rf is not None and rf.kind == "tree":
                        nodes.setdefault((key, rf.tree), set()).update(v for v in values if isinstance(v, int))
            names = [{"value": str(p.user_id), "label": p.name} for p in (await engine.directory.people(self.s, persons)).values()]
            trees: dict[tuple[str, str], list[dict[str, Any]]] = {}
            for (key, tree), ids in nodes.items():
                if (t := tree_type(events[key].record_type, tree)) is not None and ids:
                    label = t.model.name if "name" in t.model.__table__.c else t.model.id
                    trees[(key, tree)] = [{"value": i, "label": str(x)} for i, x in (await self.s.execute(
                        select(t.model.id, label).where(t.model.id.in_(ids)))).all()]
            return {key: [{"name": n, "label": rf.label, "kind": rf.kind, "tree": rf.tree,
                           "currency": rf.currency, "ops": sorted(rf.ops),
                           "variables": [{"name": "today", "label": "Today", "many": False, "ops": []}],
                           "choices": names if rf.kind == "person" else trees.get((key, rf.tree), [])
                           if rf.kind == "tree" else [{"value": c, "label": x} for c, x in rf.choices]}
                          for n, rf in events[key].rule_fields().items()]
                    for key in {e.event for e in entities} if key in events}

        @staticmethod
        def _tell(found: list[RecipientRead], external: int) -> list[str]:
            """Who, in the sentence: never an external address (the sentence is not masked)."""
            words = {"user": "{}", "role": "everyone with the role {}", "record": "the record's {}"}
            out = [words[r.kind].format(r.label[:1].lower() + r.label[1:] if r.kind == "record" else r.label)
                   + ("" if r.active or r.kind == "record" else " (inactive)") for r in found]
            return out + ([f"{external} external address{'es' if external != 1 else ''}"] if external else [])

        def build(self, values: dict[str, Any]) -> Any:
            return rule_model(event=values["event"], name=values["name"], **self._checked)

        async def validate_create(self, data: RuleCreate) -> None:
            if data.event not in events:
                raise InvalidInput("notification.unknown_event", "pick one of the events offered", {"field": "event"})
            await self._reads(events[data.event])
            self._checked = await self._check(events[data.event], data.steps, None)

        async def _reads(self, ev: NotificationEvent) -> None:
            """Who writes a rule may read what it is about (#3): the record type's read key and its parents'. A rule
            tells others of records; its author must not be one who could not open them."""
            rt = ev.record_type
            while rt is not None:
                await authorize(self.uow, rt.read)
                rt = rt.model.__record_registry__.get(rt.parent) if rt.parent is not None else None

        async def before_update(self, entity: Any, changes: dict[str, Any]) -> None:
            if "steps" not in changes and not changes.get("active"):
                return
            ev = events.get(entity.event)
            if ev is None:
                raise BusinessError("notification.event_gone", "this event is no longer offered: retire the rule")
            await self._reads(ev)
            steps = changes.get("steps", with_externals(entity.steps, entity.external))
            changes |= await self._check(ev, steps, entity.external)

        async def _check(self, ev: NotificationEvent, steps: Any, was_external: str | None) -> dict[str, Any]:
            """The columns to store. Refused in words, each with its step's id: a check with no criteria or a field
            this person is not offered, an action that tells nobody, an inactive person or role, a person without an
            address, a person from the record the event does not offer, an address that is not one."""
            unseen = unseen_fields(self.s, ev.record_type)
            clean, p = check_steps(steps, {k: v for k, v in ev.rule_fields().items() if k not in unseen})
            acts = [n for n in actions_of(clean) if "action" in n]
            stored = externals(was_external)
            own: dict[str, str | None] = {}
            found = await engine.directory.people(self.s, {uuid.UUID(u) for n in acts for u in n["config"].get("users", [])})
            roles = {i for n in acts for i in n["config"].get("roles", [])}
            live = {g.id for g in (await engine.directory.groups(self.s, roles)).values() if g.active}
            for n in acts:
                id, c = n["id"], n["config"]
                task = n["action"] == TASK_ACTION
                if task and not hasattr(engine.app, "tasks"):
                    p.add(id, "this application has no task list: a rule cannot open a task")
                for k in ("users", "roles", "record"):
                    c[k] = list(dict.fromkeys(c.get(k, [])))
                for u in c["users"]:
                    q = found.get(uuid.UUID(u))
                    if q is None or not q.active:
                        p.add(id, f"{q.name if q else 'one of the people'} is not an active user")
                    elif not q.email and not task:  # a task is in the application: no address needed
                        p.add(id, f"{q.name} has no e-mail address")
                if set(c["roles"]) - live:
                    p.add(id, "one of the roles is retired or does not exist")
                if bad := set(c["record"]) - set(ev.people()):
                    p.add(id, f"this event offers no {', '.join(sorted(bad))}")
                try:
                    own[id] = check_addresses(unmasked(c.get("external"), stored.get(id), stored.values()))
                except InvalidInput as e:
                    p.add(id, e.message)
                    continue
                if any(x["node"] == id for x in p):
                    continue
                if not (c["users"] or c["roles"] or c["record"] or own[id]):
                    p.add(id, "say who is told: at least one person, role or address")
            if p:
                number = {n["id"]: i for i, n in enumerate(walk(clean), 1)}
                said = [f"step {number[x['node']]}: {x['problem']}" if x["node"] in number else x["problem"] for x in p]
                raise InvalidInput("notification.steps", "; ".join(said[:3]) + ("; …" if len(said) > 3 else ""),
                                   {"field": "steps", "problems": list(p)})
            return {"steps": without_externals(clean), "external": external_text(own)}

        @requires(RULES_READ)
        async def options(self) -> RuleOptions:
            roles = await engine.directory.active_groups(self.s)
            offered: dict[str, list[dict[str, Any]]] = {}
            if await may(self.uow, RULES_MANAGE):  # the people and the units a check may name: for who writes one
                every: list[dict[str, Any]] = []
                for rt in {e.record_type.key: e.record_type for e in events.values()}.values():
                    fields = await DataRuleService(self.uow, engine.app.permissions).describe_fields(rt, every)
                    offered[rt.key] = [{**f, "variables": [v for v in f["variables"] if v["name"] in VARIABLES]}
                                       for f in fields]
            return RuleOptions(
                actions=[ActionOption(key=k.key, label=k.label) for k in ACTION_KINDS.values()
                         if k.key != TASK_ACTION or hasattr(engine.app, "tasks")],
                roles=[RoleOption(id=r.id, label=r.label) for r in roles],
                events=[EventOption(key=e.key, label=e.label, kind=e.kind, happens=e.happens,
                                    record_type=e.record_type.key, fields=[*offered[e.record_type.key], *_before_field(e)]
                                    if e.record_type.key in offered else [],
                                    record=[RecipientRead(kind="record", id=k, label=v) for k, v in e.people().items()])
                        for e in sorted(events.values(), key=lambda e: e.label)])

        @requires(RULES_MANAGE)
        async def people(self, q: str) -> list[PersonOption]:
            """The active people with an address whose name contains `q`: the picker's (never the address)."""
            with integrity(self.s, "a rule may name anyone who is active"):
                found = await engine.directory.find_people(self.s, q, limit=MAX_PEOPLE, with_email=True)
            return [PersonOption(user_id=p.user_id, name=p.name) for p in found]

        @requires(RULES_MANAGE)
        async def send_test(self, id: int) -> None:
            """The rule's mail with sample values, to the person asking and nobody else (design §3.3)."""
            rule = await self.repo.get(id)
            ev = events.get(rule.event)
            if ev is None:
                raise BusinessError("notification.event_gone", "this event is no longer offered: retire the rule")
            if self.actor.impersonator_id is not None:
                raise BusinessError("notification.test_in_login_as",
                                    "a test goes to your own address: leave Login-as first")
            kinds = {n.get("action") for n in actions_of(rule.steps)}
            if kinds == {TASK_ACTION}:
                raise BusinessError("notification.test_tasks_only", "This rule only opens tasks: there is no mail to "
                                    "test. Use Try to see who would get the task.")
            me = (await engine.directory.people(self.s, [self.actor.user_id])).get(self.actor.user_id)
            if me is None or not me.email:
                raise BusinessError("notification.no_address", "you have no e-mail address to send the test to")
            await engine.test(self.s, ev, rule, me, tasks=TASK_ACTION in kinds)

        @requires(RULES_MANAGE)
        async def records(self, id: int, q: str) -> TryRecords:
            """The records to try the rule on: those this person may read whose name contains `q`, or whose number it
            is. A name they do not see whole is neither shown nor searched."""
            ev = events.get((await self.repo.get(id)).event)
            if ev is None:
                raise BusinessError("notification.event_gone", "this event is no longer offered: retire the rule")
            rt, m = ev.record_type, ev.record_type.model
            plan = plan_of(self.s, m)
            shut = hidden(plan) | whole_value_only(m, plan) | unseen_fields(self.s, rt, whole=True)
            if rt.title is None or rt.title in shut or not await may(self.uow, rt.read):
                return TryRecords(by_name=False, items=[])
            title, key, q = getattr(m, rt.title), getattr(m, rt.key_field), q.strip()
            number = cast(key, String) == q
            rows = await self.s.execute(select(m).where(or_(title.icontains(q, autoescape=True), number))
                                        .order_by(number.desc(), title, key).limit(MAX_RECORDS))
            tells = [(n, dict(rf.choices)) for n, rf in fields_of(rt).items()
                     if rf.through is None and rf.kind in ("text", "enum") and n != rt.title and n not in shut]
            out = []
            for r in rows.scalars():
                said = [words.get(v, v) for n, words in tells if (v := getattr(r, n))][:2]
                k = getattr(r, rt.key_field)
                out.append(TryRecord(id=str(k), name=getattr(r, rt.title) or f"#{k}", hint=" · ".join([f"#{k}", *said])))
            return TryRecords(by_name=True, items=out)

        @requires(RULES_MANAGE)
        async def try_rule(self, id: int, record: str) -> TryResult:
            """Which way a real record would go through the rule now, and who would be told. It sends nothing and
            writes nothing. Only a record this person may read: any other is not found."""
            rule = await self.repo.get(id)
            ev = events.get(rule.event)
            if ev is None:
                raise BusinessError("notification.event_gone", "this event is no longer offered: retire the rule")
            rt = ev.record_type
            row = await self._record(rt, record)
            before = None
            if ev.step is not None:
                before = self._as_after(ev, row)
            unseen = unseen_fields(self.s, rt, whole=True)
            plan = plan_of(self.s, rt.model)
            shut = hidden(plan) | whole_value_only(rt.model, plan) | unseen
            for n in walk(rule.steps):  # its answer would tell the value (P1.4 §4.9)
                if n["kind"] == CHECK and (names := fields_named(n["criteria"]) & unseen):
                    what = ", ".join(sorted(fields_of(rt)[f].label for f in names))
                    raise BusinessError("notification.unseen_field", f"this rule checks a field you cannot see: {what}")
            [flow], b = await flows(self.s, rt, [rule.steps], [k for k, _ in ev.before])
            path, words, own = flow.path(row, before), Words(self.s, rt, b), externals(rule.external)
            hits = [(row, rule, n) for n, _ in path if n["kind"] == ACTION and not stuck(path)]
            with integrity(self.s, "who a rule tells does not depend on who asks"):
                reached = iter(await engine.reached(self.s, ev, hits))
                came = await self._came_from(ev, row, path, shut)
            out, told = [], set()
            for n, yes in path:
                step = TryStep(node=n["id"], step=flow.order[n["id"]], kind=n["kind"], result=yes)
                out.append(step)
                if n["kind"] == CHECK:
                    if yes is None:
                        step.lines = ["It names something that is no longer there: the rule stops here"]
                        continue
                    asked = n["criteria"]
                    if BEFORE in fields_named(asked):
                        step.lines = [f"State before is {dict(ev.before)[before]}"]
                        asked = given(asked, before)
                    if not isinstance(asked, bool):
                        why = {"not": asked} if yes else asked
                        step.lines += [await words.miss(replace(m, negated=False), row, rt.label)
                                       for m in why_not(why, rt.model, fields_of(rt), b, row)]
                    continue
                step.action = n["action"]
                if stuck(path):
                    step.note = "Nobody is told: a later check can no longer be judged"
                    continue
                if n["action"] == TASK_ACTION:  # one person or role; nobody is e-mailed
                    found = next(reached)
                    if roles := n["config"].get("roles"):
                        g = (await engine.directory.groups(self.s, [roles[0]])).get(roles[0])
                        label = g.label if g is not None and g.active else None
                        step.people = [f"everyone with the role {label}"] if label else []
                    else:
                        step.people = [came_from(p, came.get(n["id"], {}).get(p.user_id, [])) for p in found[:1]]
                    step.note = "Opens a task: nobody is e-mailed" if step.people else \
                        "No task would be opened: nobody to give it to"
                    continue
                who = {p.email.lower(): came_from(p, came.get(n["id"], {}).get(p.user_id, [])) for p in next(reached) if p.email}
                outside = {a.lower() for a in addresses(own.get(n["id"]))} - set(who)
                step.people, step.external = [v for k, v in who.items() if k not in told], len(outside - told)
                if (set(who) | outside) & told:
                    step.note = "Whoever an earlier step told is not told again"
                elif not who and not outside:
                    step.note = "Nobody to tell: no active person with an e-mail address"
                told |= set(who) | outside
            n, key = len(told), getattr(row, rt.key_field)
            name = getattr(row, rt.title) if rt.title is not None and rt.title not in shut else None
            return TryResult(
                record=f"{one_line(str(name))} (#{key})" if name else f"{rt.label} #{key}", told=n > 0, path=out,
                summary=f"If this happened to it now, {n or 'nobody'} "
                        f"{'people' if n > 1 else 'person' if n else ''}".rstrip() + " would be told"
                        + (f" and {t} task{'s' if t > 1 else ''} opened" if (t := sum(
                            1 for x in out if x.action == TASK_ACTION and x.people)) else "")
                        + (". Nothing was sent or opened." if t else ". Nothing was sent."))

        async def _came_from(self, ev: NotificationEvent, row: Any, path: list[Any], shut: set[str]) \
                -> dict[str, dict[uuid.UUID, list[str]]]:
            """Per action: who the record names, and as what ("owner", "owner's managers"), of the fields this person
            sees whole; a person named by a field they do not see stands by name alone."""
            offered = ev.people()
            out: dict[str, dict[uuid.UUID, list[str]]] = {}
            for n, _ in path:
                if n["kind"] != ACTION:
                    continue
                mine = out.setdefault(n["id"], {})
                for x in n["config"].get("record", []):
                    field = x.removesuffix(MANAGERS)
                    if x not in offered or field in shut or (who := getattr(row, field, None)) is None:
                        continue
                    ids = (await engine.directory.managers_of(self.s, [who])).get(who, set()) if x.endswith(MANAGERS) else {who}
                    for i in ids:
                        mine.setdefault(i, []).append(offered[x].lower())
            return out

        def _as_after(self, ev: NotificationEvent, row: Any) -> str:
            """The state this step would leave; `row` then stands as after the step, not as a change to it: nothing
            is written."""
            flow = next(w for w in workflows() if w.name == ev.step[0] and w.model is ev.model)
            t, now = flow.transition(ev.step[1]), getattr(row, flow.field)
            if now not in t.from_:
                raise BusinessError("notification.step_not_open",
                                    f"{t.label} does not apply to it: it is {flow.label_of(now)}")
            set_committed_value(row, flow.field, t.to)
            return now

        async def _record(self, rt: RecordType, record: str) -> Any:
            try:
                key = {"int": int, "uuid": uuid.UUID, "str": str}[rt.id_type](record)
            except ValueError:
                raise NotFound(rt.label, record) from None
            row = None
            if await may(self.uow, rt.read):  # this person's rows only: the data rules are on this read
                try:
                    row = (await self.s.execute(select(rt.model).where(getattr(rt.model, rt.key_field) == key))) \
                        .scalar_one_or_none()
                except DBAPIError:  # a number no column holds
                    raise NotFound(rt.label, record) from None
            if row is None:
                raise NotFound(rt.label, record)
            return row

    class NotificationRepository(Repository):
        model = record_model
        display_only = {"event_label": "the event's name (filter by the event)", "people": "read in the row",
                        "external": "personal data", "detail": "why it was not sent", "record_type": "beside the record"}
        # the subject holds only values declared safe for it; never who was told
        search_fields = ("subject", "rule_name", "event", "record_id")
        list_fields = ("id", "at", "event", "rule_id", "rule_name", "channel", "record_id", "subject", "test",
                       "attempts", "sent_at", "step")
        labels = {"at": "When", "event_label": "Event", "event": "Event key", "rule_name": "Rule",
                  "record_id": "Record", "people": "Told", "external": "External addresses", "outcome": "Outcome",
                  "detail": "Why", "test": "Test"}
        enums = {"channel": CHANNELS, "outcome": STATUSES}
        sortable = {"outcome": record_model.outcome}
        filterable = {"outcome": FilterRule(record_model.outcome)}
        default_sort = ("-id",)
        meta_hidden = ("rule_id",)
        groupable = ("event", "outcome", "test")
        presets = (Preset("all", "All"),
                   Preset("not_sent", "Not sent", {"filters": [{"field": "outcome", "op": "in", "value": [
                       "FAILED", "SUPPRESSED", "NO_RECIPIENT", "UNCONFIRMED"]}]}))

    class NotificationService(ReadOnlyService):
        repo_cls = NotificationRepository
        read_schema = Notification
        read_permission = HISTORY_READ
        # what each person was told: read here, never handed out in bulk
        resource = Resource(path="/notifications", tags=("notifications",), get=False, suggest=False, export=False)

        def to_read(self, e: Any) -> Any:
            return Notification(event_label=event_label(e.event),
                                **{f: getattr(e, f) for f in NotificationRead.model_fields if f != "event_label"})

    custom = Router(prefix="/notification-rules", tags=["notifications"])

    @custom.get("/options", response_model=RuleOptions)
    async def options(u: Any = Depends(get_uow)) -> RuleOptions:  # noqa: B008
        return await NotificationRuleService(u).options()

    @custom.get("/people", response_model=list[PersonOption])
    async def find_people(q: Annotated[str, Query(max_length=100)] = "",
                          u: Any = Depends(get_uow)) -> list[PersonOption]:  # noqa: B008
        return await NotificationRuleService(u).people(q)

    @custom.post("/{id}/test", status_code=204, response_model=None)
    async def send_test(id: int, u: Any = Depends(get_uow)) -> None:  # noqa: B008
        await NotificationRuleService(u).send_test(id)

    @custom.get("/{id}/records", response_model=TryRecords)
    async def records(id: int, q: Annotated[str, Query(max_length=100)] = "",
                      u: Any = Depends(get_uow)) -> TryRecords:  # noqa: B008
        return await NotificationRuleService(u).records(id, q)

    @custom.get("/{id}/try", response_model=TryResult)
    async def try_rule(id: int, record: Annotated[str, Query(max_length=100)],
                       u: Any = Depends(get_uow)) -> TryResult:  # noqa: B008
        return await NotificationRuleService(u).try_rule(id, record)

    return [resource_router(NotificationRuleService, uow=get_uow, custom=custom),
            resource_router(NotificationService, uow=get_uow)]


__all__ = ["HISTORY_READ", "RULES_MANAGE", "RULES_READ", "NotificationPermissions", "routers"]
