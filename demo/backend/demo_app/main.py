"""The demo application: its modules listed once; the base builds the rest (uniops_base.app.BaseApp). Who the person
is comes from the dev sign-in (P1.3: OIDC); what they may do from the base's identity (roles and grants in the
database).

Network zones (P1.1b §10): NETWORK_ZONES / TRUSTED_PROXIES / EDGE_ADDRESSES from the environment (dev.sh and
scripts/test.sh set placeholders; nothing real is written here). The identity screens count only from the zone named
"intranet": without it configured, nobody can administer (the start says so)."""
from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import replace

from uniops_base import identity
from uniops_base.audit_log import audit_log_module
from uniops_base.auditing import use_store
from uniops_base.auditing.sql_store import SqlAuditingStore
from uniops_base.app import BaseApp
from uniops_base.network import ZoneResolver

from demo_app.contacts import MODULE as CONTACTS
from demo_app.db import AuditRecord, DemoAuditLog, DemoAuditLogAction
from demo_app.dev_identity import DevSignIn, demo_client_ip

# identity administered only from the intranet (a module floor: every identity key)
MODULES = [replace(identity.MODULE, zones=("intranet",)), CONTACTS,
           # the audit log's lists (Requests tab, slice 1) over the demo's own tables
           audit_log_module(log_model=DemoAuditLog, action_model=DemoAuditLogAction, change_model=AuditRecord)]


def build(database_url: str | None = None, environ: Mapping[str, str] | None = None) -> BaseApp:
    env = os.environ if environ is None else environ
    if env.get("DEMO_DEV_IDENTITY") != "1":
        raise RuntimeError("phase 1: the demo runs only with its dev sign-in (DEMO_DEV_IDENTITY=1), on a dev machine")
    sign_in = DevSignIn()
    network = ZoneResolver.from_env(env, peer_override=demo_client_ip)  # the fake address: dev mode only
    app = BaseApp(name="demo", database_url=database_url or env["DEMO_DATABASE_URL"], audit_model=AuditRecord,
                  modules=MODULES, actor=sign_in.current_actor, grants=identity.grants, network=network,
                  environ=env)  # IDENTITY_IMPERSONATION (Login-as) from the same environment: on only where it says
    sign_in.bind(app.session_factory)
    use_store(SqlAuditingStore(app.session_factory, DemoAuditLog, DemoAuditLogAction))  # the request log, saved
    return app


def create_app():
    return build().create()
