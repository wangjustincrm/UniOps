"""Notification rules (phase 2 gap 3, docs/design/notification-rules.md): "when this happens, tell these people".

    ModuleDef(name="contacts", …, notification_events=(CONTACT_DEACTIVATED,))          # events.py
    # and a workflow's own steps, each an event: *workflow_events(CONTACT_FLOW, …) (flow_events.py)
    notifications_module(rule_model=NotificationRule, record_model=Notification,       # models.py: the two tables
                         email=GUARDED_EMAIL, internal_domains=lambda: settings.internal_email_domains,
                         public_url="https://app.example.com", title="Demo")

`email` is an e-mail gateway (uniops_base/email.py) already behind the outbound guard: its two switches decide whether
the company's own addresses and any other may be written to."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from uniops_base.app import ModuleDef
from uniops_base.notifications.engine import ADDRESSES_PER_MAIL, BACKOFF_SECONDS, MAILS_PER_COMMIT, Notifications
from uniops_base.notifications.events import ACTION, NOTIFY, NotificationEvent, Variable, notify
from uniops_base.notifications.models import (
    EMAIL, FAILED, NO_RECIPIENT, QUEUED, SENT, SUPPRESSED, UNCONFIRMED, NotificationMixin, NotificationRuleMixin,
)
from uniops_base.notifications.flow_events import workflow_events
from uniops_base.notifications.service import HISTORY_READ, RULES_MANAGE, RULES_READ, NotificationPermissions, routers


def notifications_module(*, rule_model: type, record_model: type, email: Any,
                         internal_domains: Callable[[], frozenset[str]], public_url: str, title: str,
                         name: str = "notifications", zones: tuple[str, ...] | None = None,
                         backoff: tuple[float, ...] = BACKOFF_SECONDS,
                         mails_per_commit: int = MAILS_PER_COMMIT,
                         addresses_per_mail: int = ADDRESSES_PER_MAIL) -> ModuleDef:
    """`title`: the application's name, before every subject; `zones`: where the keys count from (None: anywhere);
    `mails_per_commit`: how many records of one commit a rule sends a mail of their own for (the rest share one);
    `addresses_per_mail`: the company's addresses in one mail (more: the message goes in parts)."""
    engines: dict[int, Notifications] = {}  # one per application built with this module

    def setup(app: Any) -> None:
        engines[id(app)] = Notifications(app, rule_model=rule_model, record_model=record_model, email=email,
                                         internal_domains=internal_domains, public_url=public_url, title=title,
                                         backoff=backoff, mails_per_commit=mails_per_commit,
                                         addresses_per_mail=addresses_per_mail, directory=app.directory)

    def router(app: Any) -> Any:
        from fastapi import APIRouter
        both = APIRouter()
        for r in routers(engines[id(app)], app.get_uow):
            both.include_router(r)
        return both

    return ModuleDef(name=name, setup=setup, app_routers=(router,), permissions=NotificationPermissions(), zones=zones,
                     needs_directory=True)


__all__ = ["ACTION", "EMAIL", "FAILED", "HISTORY_READ", "NOTIFY", "NO_RECIPIENT", "QUEUED", "RULES_MANAGE", "RULES_READ",
           "SENT", "SUPPRESSED", "UNCONFIRMED", "NotificationEvent", "NotificationMixin", "NotificationPermissions",
           "NotificationRuleMixin", "Notifications", "Variable", "notifications_module", "notify",
           "workflow_events"]
