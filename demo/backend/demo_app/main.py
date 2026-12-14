"""The demo application: its modules listed once; the base builds the rest (uniops_base.app.BaseApp)."""
from __future__ import annotations

import os

from uniops_base.app import BaseApp

from demo_app import dev_identity
from demo_app.contacts import MODULE as CONTACTS
from demo_app.db import AuditRecord

MODULES = [CONTACTS]


def build(database_url: str | None = None) -> BaseApp:
    if os.getenv("DEMO_DEV_IDENTITY") != "1":
        raise RuntimeError("phase 0: the demo runs only with its dev identity (DEMO_DEV_IDENTITY=1), on a dev machine")
    return BaseApp(name="demo", database_url=database_url or os.environ["DEMO_DATABASE_URL"], audit_model=AuditRecord,
                   modules=MODULES, actor=dev_identity.current_actor, grants=dev_identity.grants)


def create_app():
    return build().create()
