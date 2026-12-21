"""Notification rules and their history over HTTP (design §3.2, §3.3, §3.5).

Keys: `notifications.rules.read`, `notifications.rules.manage` under it, `notifications.history.read`. An external
address is shown masked everywhere (the list, the history, the audit log); only who may manage rules reveals it. The
history never holds an internal address (people by name) or a message's text."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import Depends, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select

from uniops_base.authorization import requires
from uniops_base.crud_router import resource_router
from uniops_base.data_filter import integrity
from uniops_base.errors import BusinessError, InvalidInput
from uniops_base.identity.models import Role, User
from uniops_base.notifications.engine import Notifications
from uniops_base.notifications.events import NotificationEvent
from uniops_base.notifications.models import CHANNELS, EMAIL, STATUSES
from uniops_base.notifications.recipients import addresses, check_addresses, people
from uniops_base.permissions import PermissionDefinitionProvider
from uniops_base.query import FilterRule
from uniops_base.repository import Repository
from uniops_base.resource import Resource
from uniops_base.routes import Router
from uniops_base.sensitive import MaskedRead, declare, restore
from uniops_base.sentences import notification_sentence
from uniops_base.services import CrudService, ReadOnlyService
from uniops_base.views import Preset

RULES_READ = "notifications.rules.read"
RULES_MANAGE = "notifications.rules.manage"
HISTORY_READ = "notifications.history.read"
MAX_PEOPLE = 500  # the form's picker holds them all; past it, ?q= finds the rest

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
External = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]
Users = Annotated[list[uuid.UUID], Field(max_length=50)]
Roles = Annotated[list[int], Field(max_length=20)]
FromRecord = Annotated[list[str], Field(max_length=20)]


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
    channel: str = EMAIL
    users: Users = []
    roles: Roles = []
    record: FromRecord = []
    external: External | None = None


class RuleUpdate(BaseModel):
    """The event is never changed: another event is another rule."""
    model_config = ConfigDict(extra="forbid")
    name: Name = None  # type: ignore[assignment]
    users: Users = None  # type: ignore[assignment]
    roles: Roles = None  # type: ignore[assignment]
    record: FromRecord = None  # type: ignore[assignment]
    external: External | None = None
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
    channel: str
    external: str | None
    recipients: list[RecipientRead] = []
    sentence: str = ""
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
    record: list[RecipientRead]


class RoleOption(BaseModel):
    id: int
    label: str


class RuleOptions(BaseModel):
    events: list[EventOption]
    roles: list[RoleOption]
    channels: list[str]


class PersonOption(BaseModel):
    user_id: uuid.UUID
    name: str


def routers(engine: Notifications, get_uow: Any) -> list[Any]:
    rule_model, record_model, events = engine.rule_model, engine.record_model, engine.events
    declare(rule_model, {"external": "free_text"}, reveal=RULES_MANAGE)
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
                        "external": "personal data", "last_test_at": "the last test, from the history",
                        "last_test_status": "the last test, from the history",
                        "last_test_detail": "the last test, from the history"}
        search_fields = ("name", "event")
        list_fields = ("name", "event", "channel", "active", "created_at", "updated_at")
        labels = {"event_label": "Event", "event": "Event key", "external": "External addresses",
                  "sentence": "In words", "last_test_at": "Last test", "last_test_status": "Last test result"}
        enums = {"channel": CHANNELS}
        meta_hidden = ("recipients", "last_test_detail")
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
                        name=e.name, channel=e.channel, external=e.external, active=e.active, version=e.version,
                        created_at=e.created_at, updated_at=e.updated_at)

        async def enrich(self, rows: list[Any], entities: list[Any]) -> None:
            r = [e.recipients or {} for e in entities]
            users = await people(self.s, (uuid.UUID(u) for x in r for u in x.get("users", [])))
            ids = {i for x in r for i in x.get("roles", [])}
            roles = {x.id: x for x in (await self.s.execute(select(Role).where(Role.id.in_(ids)))).scalars()} \
                if ids else {}
            h = record_model
            tests = {t.rule_id: t for t in (await self.s.execute(
                select(h.rule_id, h.at, h.outcome, h.detail).distinct(h.rule_id)
                .where(h.test.is_(True), h.rule_id.in_([e.id for e in entities]))
                .order_by(h.rule_id, h.id.desc()))).all()}
            for row, e, x in zip(rows, entities, r, strict=True):
                ev = events.get(e.event)
                offered = ev.people() if ev else {}
                row.recipients = [
                    *(RecipientRead(kind="user", id=u, label=p.name if p else "Unknown user",
                                    active=bool(p and p.active))
                      for u in x.get("users", []) for p in [users.get(uuid.UUID(u))]),
                    *(RecipientRead(kind="role", id=str(i), label=q.label if q else "Unknown role",
                                    active=bool(q and q.active))
                      for i in x.get("roles", []) for q in [roles.get(i)]),
                    *(RecipientRead(kind="record", id=c, label=offered.get(c, f"{c} (no longer offered)"),
                                    active=c in offered) for c in x.get("record", []))]
                row.sentence = notification_sentence({
                    "happens": ev.happens if ev else f"{e.event} happens (no longer offered)",
                    "tell": self._tell(row.recipients, len(addresses(e.external)))})
                if (t := tests.get(e.id)) is not None:
                    row.last_test_at, row.last_test_status, row.last_test_detail = t.at, t.outcome, t.detail

        @staticmethod
        def _tell(found: list[RecipientRead], external: int) -> list[str]:
            """Who, in the sentence: never an external address (the sentence is not masked)."""
            words = {"user": "{}", "role": "everyone with the role {}", "record": "the record's {}"}
            out = [words[r.kind].format(r.label[:1].lower() + r.label[1:] if r.kind == "record" else r.label)
                   + ("" if r.active or r.kind == "record" else " (inactive)") for r in found]
            return out + ([f"{external} external address{'es' if external != 1 else ''}"] if external else [])

        def build(self, values: dict[str, Any]) -> Any:
            return rule_model(event=values["event"], name=values["name"], channel=values["channel"],
                              external=check_addresses(values["external"]),
                              recipients={"users": [str(u) for u in dict.fromkeys(values["users"])],
                                          "roles": list(dict.fromkeys(values["roles"])),
                                          "record": list(dict.fromkeys(values["record"]))})

        async def apply_changes(self, entity: Any, changes: dict[str, Any]) -> None:
            who = {k: [str(v) if k == "users" else v for v in dict.fromkeys(changes.pop(k))]
                   for k in ("users", "roles", "record") if k in changes}
            if who:
                entity.recipients = {**(entity.recipients or {}), **who}
            await super().apply_changes(entity, changes)

        async def validate_create(self, data: RuleCreate) -> None:
            if data.event not in events:
                raise InvalidInput("notification.unknown_event", "pick one of the events offered", {"field": "event"})
            if data.channel not in CHANNELS:
                raise InvalidInput("notification.channel", f"the channel is one of {', '.join(CHANNELS)}",
                                   {"field": "channel"})
            restore(rule_model, {"external": data.external})  # a new rule has nothing masked to give back
            await self._check(events[data.event], data.users, data.roles, data.record, data.external)

        async def before_update(self, entity: Any, changes: dict[str, Any]) -> None:
            if "external" in changes:
                changes["external"] = check_addresses(restore(rule_model, {"external": changes["external"]},
                                                              entity)["external"])
            if not {"users", "roles", "record", "external"} & set(changes) and not changes.get("active"):
                return
            ev = events.get(entity.event)
            if ev is None:
                raise BusinessError("notification.event_gone", "this event is no longer offered: retire the rule")
            now = entity.recipients or {}
            await self._check(ev, changes.get("users", [uuid.UUID(u) for u in now.get("users", [])]),
                              changes.get("roles", now.get("roles", [])), changes.get("record", now.get("record", [])),
                              changes.get("external", entity.external))

        async def _check(self, ev: NotificationEvent, users: list[uuid.UUID], roles: list[int], record: list[str],
                         external: str | None) -> None:
            """Refused when saved: nobody named, an inactive or unknown person or role, a person without an address, a
            person from the record the event does not offer, an address that is not one."""
            found = await people(self.s, users)
            for u in users:
                p = found.get(u)
                if p is None or not p.active:
                    raise InvalidInput("notification.unknown_user",
                                       f"{p.name if p else 'one of the people'} is not an active user", {"field": "users"})
                if not p.email:
                    raise InvalidInput("notification.no_address", f"{p.name} has no e-mail address", {"field": "users"})
            live = set((await self.s.execute(select(Role.id).where(Role.id.in_(roles), Role.active))).scalars()) \
                if roles else set()
            if set(roles) - live:
                raise InvalidInput("notification.unknown_role", "one of the roles is retired or does not exist",
                                   {"field": "roles"})
            if bad := set(record) - set(ev.people()):
                raise InvalidInput("notification.unknown_person", f"this event offers no {', '.join(sorted(bad))}",
                                   {"field": "record"})
            if not (users or roles or record or check_addresses(external)):
                raise InvalidInput("notification.no_recipients", "say who is told: at least one person, role or address",
                                   {"field": "users"})

        @requires(RULES_READ)
        async def options(self) -> RuleOptions:
            roles = (await self.s.execute(select(Role.id, Role.label).where(Role.active).order_by(Role.label))).all()
            return RuleOptions(
                channels=list(CHANNELS), roles=[RoleOption(id=r.id, label=r.label) for r in roles],
                events=[EventOption(key=e.key, label=e.label, kind=e.kind, happens=e.happens,
                                    record=[RecipientRead(kind="record", id=k, label=v) for k, v in e.people().items()])
                        for e in sorted(events.values(), key=lambda e: e.label)])

        @requires(RULES_MANAGE)
        async def people(self, q: str) -> list[PersonOption]:
            """The active people with an address whose name contains `q`: the picker's (never the address)."""
            with integrity(self.s, "a rule may name anyone who is active"):
                rows = await self.s.execute(
                    select(User.user_id, User.display_name)
                    .where(User.active, User.email.is_not(None), User.display_name.icontains(q, autoescape=True))
                    .order_by(User.display_name).limit(MAX_PEOPLE))
            return [PersonOption(user_id=r.user_id, name=r.display_name) for r in rows]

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
            me = (await people(self.s, [self.actor.user_id])).get(self.actor.user_id)
            if me is None or not me.email:
                raise BusinessError("notification.no_address", "you have no e-mail address to send the test to")
            await engine.test(self.s, ev, rule, me)

    class NotificationRepository(Repository):
        model = record_model
        display_only = {"event_label": "the event's name (filter by the event)", "people": "read in the row",
                        "external": "personal data", "detail": "why it was not sent", "record_type": "beside the record"}
        # the subject holds only values declared safe for it; never who was told
        search_fields = ("subject", "rule_name", "event", "record_id")
        list_fields = ("id", "at", "event", "rule_id", "rule_name", "channel", "record_id", "subject", "test",
                       "attempts", "sent_at")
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

    return [resource_router(NotificationRuleService, uow=get_uow, custom=custom),
            resource_router(NotificationService, uow=get_uow)]


__all__ = ["HISTORY_READ", "RULES_MANAGE", "RULES_READ", "NotificationPermissions", "routers"]
