"""From an event to its mails (design §3.1-§3.4). Inside the transaction, just before COMMIT: the event's active rules
are read, their people found and the messages written to the history as QUEUED. After the commit held
(`uow.on_committed`; a rolled-back change tells nobody) one background task sends them and writes each one's outcome.

- Two messages at most per rule: the company's own addresses together (`send_internal`), any other address in a mail of
  its own (`send_external`), so an outsider never reads the staff's addresses and the external switch stops only that
  one. A person several rules of one event name is told once, by the first of them.
- A mail the server did not take is tried again, 3 times in all; once it took it, never. The guard's refusal is
  SUPPRESSED. There is no outbox table behind this: a server that stops while a mail waits does not send it later,
  and the history then says UNCONFIRMED (models.py).
- A broken event (its `values` raises, say) never stops the business change: what it wrote is undone, the history gets
  a FAILED row and the log the error's type.

What the mail says is what the event declares, the same for everyone the rule names: whether each of them may open the
record is not asked (the link asks)."""
from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select, update

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.clock import clock
from uniops_base.data_filter import integrity
from uniops_base.email import ExternalEmail, is_internal
from uniops_base.events import RecordCreated, RecordUpdated
from uniops_base.guard import Suppressed
from uniops_base.jobs import Background
from uniops_base.notifications.events import (
    CREATED, MANAGERS, UPDATED, NotificationEvent, NotificationRaised, bodies, message, record_url, subject_line,
)
from uniops_base.notifications.models import EMAIL, FAILED, NO_RECIPIENT, QUEUED, SENT, SUPPRESSED
from uniops_base.notifications.recipients import addresses, holders, managers_of, people
from uniops_base.outbox import AcceptedThenFailed, NotAccepted
from uniops_base.uow import Savepoint, on_committed

log = logging.getLogger(__name__)
BACKOFF_SECONDS = (60, 300)  # between the tries of a mail the server did not take
_UNIT = "_notifications"  # session.info: the transaction's _Unit


@dataclass
class _Message:
    row_id: int
    mail: ExternalEmail
    internal: bool
    tries: int = 0


@dataclass
class _Unit:
    """What one transaction has read and raised."""
    transaction: Any
    rules: dict[str, list[Any]] = field(default_factory=dict)
    seen: set[tuple[str, str]] = field(default_factory=set)  # one record written twice is one event


class Notifications:
    def __init__(self, app: Any, *, rule_model: type, record_model: type, email: Any,
                 internal_domains: Callable[[], frozenset[str]], public_url: str, title: str,
                 backoff: tuple[float, ...] = BACKOFF_SECONDS) -> None:
        self.app, self.rule_model, self.record_model = app, rule_model, record_model
        self.email, self.internal_domains = email, internal_domains
        self.public_url, self.title, self.backoff = public_url, title, backoff
        self.events: dict[str, NotificationEvent] = {}
        for ev in (e for m in app.modules for e in m.notification_events):
            if ev.key in self.events:
                raise ValueError(f"notification event {ev.key!r} is declared twice")
            self.events[ev.key] = ev
        self.background = Background()
        self._waiting: list[_Message] = []
        app.shutdown.append(self.background.drain)
        handlers = app.uow_factory.handlers
        handlers.on(RecordCreated, self._written)
        handlers.on(RecordUpdated, self._written)
        handlers.on(NotificationRaised, self._raised)

    # ── before the commit ────────────────────────────────────────────────────
    def _unit(self, session: Any) -> _Unit:
        tx = session.sync_session.get_transaction()
        if (unit := session.info.get(_UNIT)) is None or unit.transaction is not tx:
            unit = session.info[_UNIT] = _Unit(tx)
        return unit

    async def _written(self, e: RecordCreated | RecordUpdated, uow: Any) -> None:
        on = CREATED if isinstance(e, RecordCreated) else UPDATED
        for ev in self.events.values():
            if ev.on != on or ev.record_type.key != e.record_type or e.record_id is None:
                continue
            if on == UPDATED and ev.fields and not set(ev.fields) & set(e.fields):
                continue
            await self._apply(uow, ev, e.record_id, None, None)

    async def _raised(self, e: NotificationRaised, uow: Any) -> None:
        if self.events.get(e.event.key) is not e.event:
            raise ValueError(f"notification event {e.event.key!r} is declared by no module of this application")
        await self._apply(uow, e.event, str(getattr(e.record, e.event.record_type.key_field)), e.record, e.values)

    async def _apply(self, uow: Any, ev: NotificationEvent, record_id: str, record: Any,
                     values: Mapping[str, Any] | None) -> None:
        s = uow.session
        with integrity(s, "who is told of a record does not depend on what its writer may see"):
            unit = self._unit(s)
            if ev.key not in unit.rules:
                m = self.rule_model
                unit.rules[ev.key] = list((await s.execute(select(m).where(m.event == ev.key, m.active.is_(True))
                                                           .order_by(m.id))).scalars())
            if not unit.rules[ev.key] or (values is None and (ev.key, record_id) in unit.seen):
                return
            made: list[_Message] = []
            sp = await Savepoint.begin(uow)
            try:
                if record is None:
                    record = await self._load(s, ev, record_id)
                    if ev.when is not None and not ev.when(record):
                        await sp.keep()
                        return
                    values = ev.check_values(ev.values(record))
                told: set[str] = set()
                for rule in unit.rules[ev.key]:
                    made += await self._rule(s, ev, rule, record, record_id, values, told)
                await sp.keep()
            except Exception as err:  # noqa: BLE001 — a notification never stops the change it is about
                await sp.undo()
                made = []
                log.error("notification event %s could not be made: %s", ev.key, type(err).__name__)
                self._row(s, ev, None, record_id, status=FAILED,
                          detail=f"The message could not be made ({type(err).__name__})")
                await s.flush()
            unit.seen.add((ev.key, record_id))
            if made:
                on_committed(s, lambda: self._later(made))

    @staticmethod
    async def _load(s: Any, ev: NotificationEvent, record_id: str) -> Any:
        rt = ev.record_type
        key = {"int": int, "uuid": uuid.UUID, "str": str}[rt.id_type](record_id)
        return (await s.execute(select(rt.model).where(getattr(rt.model, rt.key_field) == key))).scalar_one()

    async def _rule(self, s: Any, ev: NotificationEvent, rule: Any, record: Any, record_id: str,
                    values: Mapping[str, Any], told: set[str]) -> list[_Message]:
        found = await self.reached(s, ev, rule, record)
        outside = addresses(rule.external)
        names = {p.email.lower(): (p.name, p.email) for p in found if p.email}
        names |= {a.lower(): (None, a) for a in outside if a.lower() not in names}
        new = {k: v for k, v in names.items() if k not in told}
        if not new:
            self._row(s, ev, rule, record_id, status=NO_RECIPIENT, detail="Everyone was already told by another rule"
                      if names else "Nobody to tell: no active person with an e-mail address")
            return []
        told |= set(new)
        return await self._write(s, ev, rule, record_id, new, subject_line(f"{self.title}: ", ev, values),
                                 message(ev, values), f"You were told by the notification rule “{rule.name}”.")

    async def reached(self, s: Any, ev: NotificationEvent, rule: Any, record: Any) -> list[Any]:
        """The active people a rule tells about this record, by name."""
        r = rule.recipients or {}
        ids = {uuid.UUID(u) for u in r.get("users", [])} | await holders(s, r.get("roles", []))
        offered = ev.people()
        for source in r.get("record", []):
            who = getattr(record, source.removesuffix(MANAGERS)) if source in offered else None
            if who is not None:
                ids |= await managers_of(s, who) if source.endswith(MANAGERS) else {who}
        return sorted((p for p in (await people(s, ids)).values() if p.active), key=lambda p: (p.name, p.user_id))

    async def _write(self, s: Any, ev: NotificationEvent, rule: Any, record_id: str | None,
                     to: Mapping[str, tuple[str | None, str]], subject: str, paragraphs: list[str], footer: str, *,
                     test: bool = False) -> list[_Message]:
        """The history rows of one rule's mails, and the mails: the company's addresses in one, the others in one."""
        url = record_url(self.public_url, ev, record_id) if record_id is not None else None
        text, html = bodies(paragraphs, url, f"Open in {self.title}", footer)
        domains, out = self.internal_domains(), []
        for internal in (True, False):
            part = [v for v in to.values() if is_internal([v[1]], domains) is internal]
            if not part:
                continue
            row = self._row(s, ev, rule, record_id, status=QUEUED, subject=subject, test=test,
                            people=", ".join(n for n, _ in part if n) or None,
                            external=", ".join(a for n, a in part if not n) or None)
            await s.flush()
            out.append(_Message(row.id, ExternalEmail(to=tuple(a for _, a in part), subject=subject, body_text=text,
                                                      body_html=html), internal))
        return out

    def _row(self, s: Any, ev: NotificationEvent, rule: Any, record_id: str | None, **values: Any) -> Any:
        row = self.record_model(event=ev.key, rule_id=rule.id if rule else None, rule_name=rule.name if rule else None,
                                channel=EMAIL, record_type=ev.record_type.key, record_id=record_id, **values)
        s.add(row)
        return row

    async def test(self, s: Any, ev: NotificationEvent, rule: Any, me: Any) -> None:
        """The rule's mail with sample values, to one person only: whoever asked for it."""
        made = await self._write(
            s, ev, rule, None, {me.email.lower(): (me.name, me.email)},
            subject_line(f"[Test] {self.title}: ", ev, ev.samples()), message(ev, ev.samples()),
            f"This is a test of the notification rule “{rule.name}”, sent only to you. Nothing happened to any record.",
            test=True)
        on_committed(s, lambda: self._later(made))

    # ── after the commit ─────────────────────────────────────────────────────
    def _later(self, messages: list[_Message]) -> None:
        """One task per commit: every message of it is here before the loop runs again."""
        if not self._waiting:
            asyncio.get_running_loop().call_soon(self._start)
        self._waiting += messages

    def _start(self) -> None:
        messages, self._waiting = self._waiting, []
        self.background.spawn(self._send_all(messages), name="notifications")

    async def _send_all(self, waiting: list[_Message]) -> None:
        """One after the other. What the server did not take is tried again after a pause, all of it together."""
        for pause in (*self.backoff, None):
            waiting = [m for m in waiting if not await self._send(m, last=pause is None)]
            if not waiting:
                return
            try:
                await asyncio.wait_for(self.background.stop.wait(), pause)
            except TimeoutError:
                continue
            for m in waiting:
                await self._outcome(m, FAILED, "Not sent: the server stopped before the next try")
            return

    async def _send(self, m: _Message, *, last: bool) -> bool:
        """Whether this message is settled."""
        m.tries += 1
        try:
            await (self.email.send_internal if m.internal else self.email.send_external)(m.mail)
        except NotAccepted:
            if not last:
                return False
            await self._outcome(m, FAILED, f"The mail server did not take it ({m.tries} tries)")
        except Suppressed as e:
            await self._outcome(m, SUPPRESSED, f"Not sent: {e.refused.reason}")
        except AcceptedThenFailed:
            await self._outcome(m, FAILED, "The mail server failed after it took the message: it may have arrived")
        except Exception as e:  # noqa: BLE001 — never an address or a text in the log
            log.error("a notification could not be sent: %s", type(e).__name__)
            await self._outcome(m, FAILED, f"It could not be sent ({type(e).__name__})")
        else:
            await self._outcome(m, SENT, None)
        return True

    async def _outcome(self, m: _Message, status: str, detail: str | None) -> None:
        r = self.record_model
        try:
            async with self.app.uow_factory(SYSTEM_ACTOR) as uow:
                await uow.session.execute(update(r).where(r.id == m.row_id).values(
                    status=status, detail=detail, attempts=m.tries,
                    sent_at=clock().now() if status == SENT else None).execution_options(synchronize_session=False))
                await uow.commit()
        except Exception as e:  # noqa: BLE001 — the mail is what it is: the next one still goes
            log.error("a notification's outcome could not be written: %s", type(e).__name__)


__all__ = ["BACKOFF_SECONDS", "Notifications"]
