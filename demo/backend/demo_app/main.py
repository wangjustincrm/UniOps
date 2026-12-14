"""The demo application: its modules listed once; the base builds the rest (uniops_base.app.BaseApp). Who the person
is comes from the dev sign-in (P1.3: OIDC); what they may do from the base's identity (roles and grants in the
database)."""
from __future__ import annotations

import os

from uniops_base import identity
from uniops_base.app import BaseApp

from demo_app.contacts import MODULE as CONTACTS
from demo_app.db import AuditRecord
from demo_app.dev_identity import DevSignIn

MODULES = [identity.MODULE, CONTACTS]


def build(database_url: str | None = None) -> BaseApp:
    if os.getenv("DEMO_DEV_IDENTITY") != "1":
        raise RuntimeError("phase 1: the demo runs only with its dev sign-in (DEMO_DEV_IDENTITY=1), on a dev machine")
    sign_in = DevSignIn()
    app = BaseApp(name="demo", database_url=database_url or os.environ["DEMO_DATABASE_URL"], audit_model=AuditRecord,
                  modules=MODULES, actor=sign_in.current_actor, grants=identity.grants)
    sign_in.bind(app.session_factory)
    return app


def create_app():
    return build().create()
