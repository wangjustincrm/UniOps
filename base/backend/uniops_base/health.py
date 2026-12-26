"""Health (phase 2 gap 11, from the first module's Health with no business checks): what an administrator looks at
when something seems wrong, in one read.

Each check is PASSED, WARNING or FAILED, or NOT_APPLICABLE when the app has no such thing (no outbox, no scheduled
jobs): that one never counts toward the result. The worst check decides.

- **PDF**: whether Chinese text prints (the bound document renderer's status; no font is a WARNING). Not applicable
  without a renderer (documents.use_renderer).
- **Data scope**: statements on scoped records that ran with no data scope (data_filter.MISSING, WARN mode) and Core
  statements that bypassed a person's rules (data_filter.CORE_BYPASS), with their top call sites. Each is a WARNING.
- **Data rules** (P1.2 §5.2, §6): live rules naming something no longer offered (they deny: "Broken"), and blocks
  expired more than `expired_days` ago that nobody retired. Each is a WARNING. Off with `data_rules=False` (an app
  without identity).
- **Background tasks** (jobs.SEEN): a task that failed is a WARNING, shown by its exception's TYPE only.
- **Outgoing sends** (an `OutboxRecordMixin` model, when the app gives one): failed, or waiting longer than
  `backlog_minutes`: a WARNING; refused by the write guard is said.
- **Scheduled jobs** (a `RunRecordMixin` model, when the app gives one): a job RUNNING twice at once or with no
  heartbeat for `stale_minutes` is FAILED; a job whose last run failed is a WARNING. Beside the checks, the five
  latest runs (`last_runs`: the error's words, as the run keeps them).
- **Connections** (a `ConnectionMixin` model, when the app gives one; gap 11): a login refused (latched) or an active
  connection overdue (automatic runs on) is a WARNING; every automatic run paused is said, not counted.
- **Record files** (`record_files=True`, an app whose records take a person's files): no virus scanner set is a
  WARNING (uploaded files are not scanned: Health must not say every check passed); a scanner set is PASSED
  (record-files.md §12.6).
- **Files** (a `FileRecordMixin` model, when the app gives one): a received file FAILED, or PENDING for longer than
  `pending_minutes`, or a sent file FAILED or SUPPRESSED, is a WARNING.

Beside the checks, what the server runs with: the features and the switches as on/off, the NAMES of the secret
variables that are set (security_log.secrets_set), and each logger's level now. Never a value of the environment, never
an error message. Read with `system.health.read`; who holds it is the application's (its seed or its screens).
"""
from __future__ import annotations

import os
from collections import Counter
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

from fastapi import Depends
from pydantic import BaseModel
from sqlalchemy import func, select

from uniops_base import jobs
from uniops_base.app import ModuleDef
from uniops_base.authorization import requires
from uniops_base.clock import clock
from uniops_base.data_filter import CORE_BYPASS, MISSING
from uniops_base.log_levels import effective as levels_now
from uniops_base.options import LoggingOptions, options
from uniops_base.permissions import PermissionDefinitionProvider
from uniops_base.records import record_type_of
from uniops_base.routes import Router
from uniops_base.security_log import NOT_SECRETS, SECRET_PATTERNS, SecurityLog, secrets_set
from uniops_base.services import Service

HEALTH_READ = "system.health.read"
PASSED, WARNING, FAILED, NOT_APPLICABLE = "PASSED", "WARNING", "FAILED", "NOT_APPLICABLE"
_RANK = {PASSED: 0, WARNING: 1, FAILED: 2}
NO_OUTBOX, NO_JOBS = "This app has no outbox", "This app has no scheduled jobs"


def moment(t: datetime) -> str:
    """A time in a check's words as the page says its other times, in the business zone: "Dec 18, 2026, 6:56 a.m."."""
    b = clock().to_business(t)
    return f"{b:%b} {b.day}, {b.year}, {b.hour % 12 or 12}:{b:%M} {'a.m.' if b.hour < 12 else 'p.m.'}"


class HealthPermissions(PermissionDefinitionProvider):
    def define(self, ctx):
        ctx.group("system", "System").add(
            HEALTH_READ, "View the Health page: background tasks, outgoing sends, scheduled jobs, the data filter's "
            "warnings, data rules to fix, log levels and what the server runs with (never a secret's value)", sort=1)


class CheckRead(BaseModel):
    key: str
    label: str
    result: str  # PASSED | WARNING | FAILED | NOT_APPLICABLE
    detail: str
    count: int | None = None


class FactRead(BaseModel):
    name: str
    value: str  # "on" / "off" for a switch, "set" for anything else: never the value itself


class TaskRead(BaseModel):
    name: str
    state: str  # running | finished | failed | cancelled
    started_at: datetime
    ended_at: datetime | None = None
    error_type: str | None = None  # the exception's type only


class LoggerRead(BaseModel):
    logger: str  # "" is the root
    level: str


class LastRunRead(BaseModel):
    id: int
    job: str
    scope: str | None = None
    trigger: str
    status: str
    started_at: datetime
    finished_at: datetime | None = None
    error: str | None = None
    # what `scope` names, in words, where it is known (a connection's name for "connection:7"); else None
    scope_label: str | None = None


class HealthRead(BaseModel):
    result: str
    checked_at: datetime
    app: str
    checks: list[CheckRead]
    features: list[FactRead]
    switches: list[FactRead]
    secrets_set: list[str]
    tasks: list[TaskRead]
    log_levels: list[LoggerRead]
    last_runs: list[LastRunRead] = []


def run_words(error: str | None) -> str | None:
    """A run's error as Health shows it: a connection's words (RunFailed), else the exception's TYPE only."""
    if not error:
        return error
    head, sep, rest = error.partition(": ")
    return rest if head == "RunFailed" and sep else head


def _on(v: Any) -> str:
    return "on" if v is True else "off" if v is False else "set" if v not in (None, "") else "not set"


def rule_action(rule: Any, types: Mapping[str, Any]) -> str:
    """The rule's action as Health says it: a transition by its label."""
    from uniops_base.data_rules import action_words
    rt = types.get(rule.record_type)
    return rule.action if rt is None else action_words(rt, rule.action)


def broken_reason(rule: Any, types: Mapping[str, Any]) -> str | None:
    """Why a stored data rule names something no longer offered (it denies, P1.2 §6), or None. Structural: the record
    type, each field and its operator; never evaluated for a person."""
    from uniops_base.data_rules import fields_of
    rt = types.get(rule.record_type)
    if rt is None:
        return "its record type no longer has data rules"
    if unapplied(rule, rt):
        return "its transition no longer has criteria of its own, so this rule is not applied"
    if rule.mode != "conditions":
        return None
    fields = fields_of(rt)

    def walk(node: Any) -> str | None:
        if not isinstance(node, dict):
            return "a part of it is not a condition"
        for k in ("all", "any"):
            if k in node:
                return next((r for r in map(walk, node[k] or []) if r), None)
        if "not" in node:
            return walk(node["not"])
        name = node.get("field")
        rf = fields.get(name) if isinstance(name, str) else None
        if rf is None:
            return f"the field {name!r} is no longer offered"
        if node.get("op") not in rf.ops:
            return f"{name!r} no longer offers {node.get('op')!r}"
        return None
    return walk(rule.condition)


def unapplied(rule: Any, rt: Any) -> bool:
    """A transition's criteria whose transition no longer takes any: nobody is held to them (the Edit cell alone)."""
    from uniops_base.data_rules import is_move, moves_of
    return is_move(rule.action) and rule.action not in moves_of(rt)


class Health:
    def __init__(self, uow: Any, app: Any, *, outbox_model: type | None, run_model: type | None, data_rules: bool,
                 backlog_minutes: int, stale_minutes: int, expired_days: int,
                 environ: Mapping[str, str] | None = None, connection_model: type | None = None,
                 file_model: type | None = None, pending_minutes: int = 60, record_files: bool = False) -> None:
        self.uow, self.s, self.app = uow, uow.session, app
        self.record_files = record_files
        self.connection_model, self.file_model, self.pending_minutes = connection_model, file_model, pending_minutes
        self.last_runs: list[LastRunRead] = []
        self.outbox_model, self.run_model, self.data_rules = outbox_model, run_model, data_rules
        self.backlog_minutes, self.stale_minutes, self.expired_days = backlog_minutes, stale_minutes, expired_days
        self.environ = environ
        self.checks: list[CheckRead] = []

    def add(self, key: str, label: str, result: str, detail: str, count: int | None = None) -> None:
        self.checks.append(CheckRead(key=key, label=label, result=result, detail=detail, count=count))

    async def _n(self, stmt: Any) -> int:
        return int((await self.s.execute(stmt)).scalar_one() or 0)

    def pdf(self) -> None:
        from uniops_base.documents import renderer
        bound = renderer()  # the composition root's (record-pdf.md §7): what it says of itself
        if bound is None:
            self.add("pdf", "PDF", NOT_APPLICABLE, "This app makes no PDF (no document renderer is bound)")
            return
        st = bound.status()
        self.add("pdf", "PDF", PASSED if st["ok"] else WARNING,
                 "Chinese text prints (embedded font)" if st["ok"] else
                 "No CJK font: Chinese text will not print. Set PDF_CJK_FONT or install fonts-wqy-zenhei.")

    def data_scope(self) -> None:
        def sites(c: Counter) -> str:
            top = [s for s, _ in c.most_common(3)]
            return f" (at {', '.join(top)})" if top else ""
        n = MISSING.count
        self.add("data_scope", "Data scope", WARNING if n else PASSED,
                 f"{n} statements on scoped records ran with no data scope since the start{sites(MISSING.sites)}"
                 if n else "every statement on scoped records had its data scope", count=n)
        b = sum(CORE_BYPASS.sites.values())
        self.add("core_bypass", "Reads around the data rules", WARNING if b else PASSED,
                 f"{b} Core statements read restricted records with no criterion{sites(CORE_BYPASS.sites)}"
                 if b else "none", count=b)

    async def rules(self, now: datetime) -> None:
        if not self.data_rules:
            return
        from uniops_base.data_rules import rule_types
        from uniops_base.identity.models import DataRule
        live = list((await self.s.execute(select(DataRule).where(DataRule.revoked_at.is_(None))
                                          .order_by(DataRule.id))).scalars())
        types = rule_types()
        broken = [(r, why) for r in live if (why := broken_reason(r, types))]
        denies = all((rt := types.get(r.record_type)) is None or not unapplied(r, rt) for r, _ in broken)
        self.add("broken_rules", "Broken data rules", WARNING if broken else PASSED,
                 "; ".join(f"{r.record_type} · {rule_action(r, types)}: {why}" for r, why in broken[:3])
                 + (f"; and {len(broken) - 3} more" if len(broken) > 3 else "") + (" — they deny until fixed" if denies else "")
                 if broken else "every live rule names what exists", count=len(broken))
        old = now - timedelta(days=self.expired_days)
        expired = [r for r in live if r.valid_until is not None and r.valid_until <= old]
        self.add("expired_rules", f"Data rules expired over {self.expired_days} days ago", WARNING if expired else PASSED,
                 f"{len(expired)} still listed: retire them on the role's Data access tab" if expired else "none",
                 count=len(expired))

    def tasks(self) -> list[TaskRead]:
        seen = sorted(jobs.SEEN.values(), key=lambda t: t.name)
        failed = [t for t in seen if t.state == "failed"]
        if not seen:
            self.add("background", "Background tasks", NOT_APPLICABLE, "No background task started in this process")
        else:
            self.add("background", "Background tasks", WARNING if failed else PASSED,
                     f"failed: {', '.join(f'{t.name} ({t.error_type})' for t in failed)}" if failed
                     else f"{len(seen)} seen, none failed", count=len(failed))
        return [TaskRead(name=t.name, state=t.state, started_at=t.started_at, ended_at=t.ended_at,
                         error_type=t.error_type) for t in seen]

    async def outbox(self, now: datetime) -> None:
        m = self.outbox_model
        if m is None:
            self.add("outbox", "Outgoing sends", NOT_APPLICABLE, NO_OUTBOX)
            return
        from uniops_base.outbox import FAILED as OUT_FAILED, PENDING, SUPPRESSED
        failed = await self._n(select(func.count(m.id)).where(m.status == OUT_FAILED))
        backlog = await self._n(select(func.count(m.id)).where(
            m.status == PENDING, m.created_at < now - timedelta(minutes=self.backlog_minutes)))
        suppressed = await self._n(select(func.count(m.id)).where(m.status == SUPPRESSED))
        self.add("outbox", "Outgoing sends", WARNING if failed or backlog else PASSED,
                 f"{failed} failed, {backlog} waiting longer than {self.backlog_minutes} minutes, "
                 f"{suppressed} refused by the write guard", count=failed + backlog)

    async def runs(self, now: datetime) -> None:
        m = self.run_model
        if m is None:
            self.add("jobs", "Scheduled jobs", NOT_APPLICABLE, NO_JOBS)
            return
        running = list((await self.s.execute(select(m).where(m.status == jobs.RUNNING))).scalars())
        twice = sorted(k for k, n in Counter(f"{r.job}{' · ' + r.scope if r.scope else ''}" for r in running).items()
                       if n > 1)
        stale = [r for r in running if r.heartbeat_at < now - timedelta(minutes=self.stale_minutes)]
        last_id = select(func.max(m.id)).where(m.status != jobs.RUNNING).group_by(m.job, m.scope)
        last = list((await self.s.execute(select(m).where(m.id.in_(last_id)).order_by(m.job))).scalars())
        bad = [r for r in last if r.status == jobs.FAILED]
        ok_at = (await self.s.execute(select(func.max(m.finished_at)).where(
            m.status.in_((jobs.SUCCEEDED, jobs.PARTIAL))))).scalar_one()
        since = f"last successful run {moment(ok_at)}" if ok_at else "no successful run yet"
        if twice:
            self.add("jobs", "Scheduled jobs", FAILED, f"running twice at once: {', '.join(twice)}", count=len(twice))
        elif stale:
            self.add("jobs", "Scheduled jobs", FAILED,
                     f"{stale[0].job} has had no heartbeat since {moment(stale[0].heartbeat_at)}",
                     count=len(stale))
        elif bad:
            self.add("jobs", "Scheduled jobs", WARNING,
                     f"last run failed: {', '.join(r.job for r in bad)}; {since}", count=len(bad))
        else:
            self.add("jobs", "Scheduled jobs", PASSED, f"{len(last)} job{'' if len(last) == 1 else 's'}, none failing; {since}",
                     count=0)
        latest = (await self.s.execute(select(m).order_by(m.started_at.desc(), m.id.desc()).limit(5))).scalars()
        self.last_runs = [LastRunRead.model_validate(r, from_attributes=True) for r in latest]
        for r in self.last_runs:
            r.error = run_words(r.error)
        await self._scope_labels()

    async def _scope_labels(self) -> None:
        """A connection's run is scoped \"connection:<id>\" (connections/scheduler.py): its name instead, in one read,
        the way a task names its record (tasks.Describer): only for a reader who may open connections, and only the
        rows its data rules let it see. The Health key alone shows counts, never a connection's name."""
        m = self.connection_model
        rt = record_type_of(m) if m is not None else None
        key = {r.id: r.scope.split(":", 1)[1] for r in self.last_runs
               if r.scope and r.scope.startswith("connection:") and r.scope.split(":", 1)[1].isdigit()}
        if rt is None or not key:
            return
        from uniops_base.tasks.service import Describer
        names = Describer(self.uow, None)
        if not await names.may_open(rt):
            return
        titles = await names._titles(rt, sorted(set(key.values())))
        for r in self.last_runs:
            got = titles.get(key.get(r.id, ""))
            r.scope_label = got if isinstance(got, str) else None

    async def connections(self, now: datetime) -> None:
        m = self.connection_model
        if m is None:
            return
        from uniops_base.schedule import is_overdue, window_of
        sched = getattr(self.app, "connections", None)
        paused_all = bool(sched is not None and await sched.paused(self.s))
        rows = list((await self.s.execute(select(m).where(m.active.is_(True)))).scalars())
        latched = [r for r in rows if r.auth_failed_at is not None]
        overdue = [] if paused_all else [
            r for r in rows if r.auth_failed_at is None and is_overdue(
                now, next_run_at=r.next_run_at, minutes=r.schedule_minutes, active=True, paused=r.schedule_paused,
                window=window_of(r))]
        said = "; automatic runs are paused for every connection" if paused_all else ""
        parts = [f"{len(latched)} login refused" if latched else "", f"{len(overdue)} overdue" if overdue else ""]
        bad = len(latched) + len(overdue)
        self.add("connections", "Connections", WARNING if bad else PASSED,
                 (", ".join(p for p in parts if p) if bad else f"{len(rows)} active, none needing attention") + said,
                 count=bad)

    async def files(self, now: datetime) -> None:
        m = self.file_model
        if m is None:
            return
        from sqlalchemy import and_, or_
        failed_in = await self._n(select(func.count()).select_from(m).where(m.direction == "IN", m.status == "FAILED"))
        waiting = await self._n(select(func.count()).select_from(m).where(
            m.direction == "IN", m.status == "PENDING", m.created_at < now - timedelta(minutes=self.pending_minutes)))
        out_bad = await self._n(select(func.count()).select_from(m).where(and_(
            m.direction == "OUT", or_(m.status == "FAILED", m.status == "SUPPRESSED"))))
        parts = [f"{failed_in} received not read" if failed_in else "",
                 f"{waiting} received waiting over {self.pending_minutes} min" if waiting else "",
                 f"{out_bad} sent not delivered" if out_bad else ""]
        bad = failed_in + waiting + out_bad
        self.add("files", "Files", WARNING if bad else PASSED, ", ".join(p for p in parts if p) or "none stuck",
                 count=bad)

    def scanning(self) -> None:
        """Record files (record-files.md §12.6): whether uploads are scanned. No scanner is the known v1 gap: a
        WARNING, so Health never says every check passed while uploads go unscanned (amber, never red)."""
        if not self.record_files:
            return
        from uniops_base.record_files.service import scanner
        if scanner() is None:
            self.add("record_files", "Record files", WARNING,
                     "no virus scanner is set: uploaded files are not scanned")
        else:
            self.add("record_files", "Record files", PASSED, "uploaded files are scanned")

    async def unheld(self) -> None:
        """Permissions no active person holds (identity's, permission-keys.md §4): a release added them and nobody has
        given them yet. The count only; the Roles screen names them, for whoever manages roles."""
        if not any(m.name == "identity" for m in self.app.modules):
            self.add("identity.unheld", "Permissions nobody holds", NOT_APPLICABLE, "This app has no identity module")
            return
        from uniops_base.identity.upgrade import unheld_keys
        n = len(await unheld_keys(self.s, self.app.permissions, self.app.feature_on))
        self.add("identity.unheld", "Permissions nobody holds", WARNING if n else PASSED,
                 f"{n} permission{'s' if n != 1 else ''} no role or person holds yet: a release added "
                 f"{'them' if n != 1 else 'it'}. The Roles screen names {'them' if n != 1 else 'it'}."
                 if n else "Every permission has a holder", count=n)

    def facts(self) -> tuple[list[FactRead], list[FactRead], list[str]]:
        features = [FactRead(name=f["name"], value=_on(bool(f["effective"]))) for f in self.app.features.state()]
        log = SecurityLog._current if SecurityLog._current is not None and SecurityLog._current.app is self.app else None
        switches = [FactRead(name=k, value=_on(v)) for k, v in
                    sorted(((log.switches() if log and log.switches else {}) or {}).items())]
        env = self.environ if self.environ is not None else os.environ
        names = secrets_set(env, log.secret_patterns if log else SECRET_PATTERNS,
                            log.not_secrets if log else NOT_SECRETS)
        return features, switches, names

    def loggers(self) -> list[LoggerRead]:
        o = options(LoggingOptions)
        names = ["", self.app.name, "uniops_base", o.request_logger, *o.quiet_loggers]
        return [LoggerRead(logger=n, level=lvl) for n, lvl in levels_now(list(dict.fromkeys(names))).items()]

    async def read(self) -> HealthRead:
        now = clock().now()
        self.pdf()
        self.data_scope()
        await self.rules(now)
        tasks = self.tasks()
        await self.outbox(now)
        await self.runs(now)
        await self.connections(now)
        await self.files(now)
        self.scanning()
        await self.unheld()
        features, switches, names = self.facts()
        counted = [c.result for c in self.checks if c.result != NOT_APPLICABLE]
        return HealthRead(result=max(counted, key=_RANK.__getitem__, default=PASSED), checked_at=now,
                          app=self.app.name, checks=self.checks, features=features, switches=switches,
                          secrets_set=names, tasks=tasks, log_levels=self.loggers(), last_runs=self.last_runs)


def health_module(*, name: str = "health", outbox_model: type | None = None, run_model: type | None = None,
                  data_rules: bool = True, backlog_minutes: int = 30, stale_minutes: int = 30,
                  expired_days: int = 30, environ: Mapping[str, str] | None = None,
                  zones: tuple[str, ...] | None = None, connection_model: type | None = None,
                  file_model: type | None = None, pending_minutes: int = 60, record_files: bool = False) -> ModuleDef:
    """The Health page's read (`GET /system/health`) and its key. `outbox_model` / `run_model`: the app's tables, when
    it has them (without, the check says so and does not count); `data_rules`: the identity module's rules are read;
    `zones`: where the key counts from (None: anywhere; the app decides, e.g. the intranet only, as identity's screens:
    the page names the secret variables, the call sites and the background tasks)."""

    def build(app: Any) -> Router:
        class HealthService(Service):
            @requires(HEALTH_READ)
            async def read(self) -> HealthRead:
                return await Health(self.uow, app, outbox_model=outbox_model, run_model=run_model,
                                    data_rules=data_rules, backlog_minutes=backlog_minutes,
                                    stale_minutes=stale_minutes, expired_days=expired_days, environ=environ,
                                    connection_model=connection_model, file_model=file_model,
                                    pending_minutes=pending_minutes, record_files=record_files).read()

        r = Router(prefix="/system", tags=["system"])

        @r.get("/health", response_model=HealthRead)
        async def health(u: Any = Depends(app.get_uow)) -> HealthRead:  # noqa: B008
            return await HealthService(u).read()

        return r

    return ModuleDef(name=name, app_routers=(build,), permissions=HealthPermissions(), zones=zones)


__all__ = ["FAILED", "HEALTH_READ", "NOT_APPLICABLE", "NO_JOBS", "NO_OUTBOX", "PASSED", "WARNING", "CheckRead",
           "FactRead", "Health", "HealthPermissions", "HealthRead", "LastRunRead", "LoggerRead", "TaskRead", "broken_reason",
           "health_module"]
