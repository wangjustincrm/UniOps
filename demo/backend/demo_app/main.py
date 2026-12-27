"""The demo application: its modules listed once; the base builds the rest (uniops_base.app.BaseApp). What a person
may do comes from the base's identity (roles and grants in the database); who they are from the sign-in:

- DEMO_SIGN_IN=oidc: the base's server sign-in (uniops_base.identity.sign_in) through UniOps' own provider, hosted
  by the demo itself at ${DEMO_BASE_URL}/idp (demo_app/provider.py: DEMO_OIDC_CLIENT_ID, DEMO_OIDC_CLIENT_SECRET,
  DEMO_IDP_KEY_FILE), and DEMO_SESSION_IDLE_SECONDS / DEMO_SESSION_ABSOLUTE_SECONDS (1800 / 43200). The /auth/* and
  /idp/* routes are mounted at the root (DemoApp.create). dev.sh's default.
- else DEMO_DEV_IDENTITY=1: the X-Demo-User header (dev_identity.py), the tests' and `dev.sh up --header`; GET
  /api/v1/dev/people lists whom the page may pick. Neither set: the app refuses to start.
- X-Demo-Client-IP (the page's "Network (demo)" picker) counts with the dev header, and with the sign-in only when
  DEMO_FAKE_CLIENT_IP=1.
- DEMO_API_DOCS=1: FastAPI's /docs, /redoc and /openapi.json (off by default: they need no sign-in).

Network zones (P1.1b §10): NETWORK_ZONES / TRUSTED_PROXIES / EDGE_ADDRESSES from the environment (dev.sh and
scripts/test.sh set placeholders; nothing real is written here). The identity screens count only from the zone named
"intranet": without it configured, nobody can administer (the start says so)."""
from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import replace
from datetime import timedelta
from typing import Any

import httpx
from fastapi import FastAPI

from uniops_base import identity
from uniops_base.audit_log import audit_log_module
from uniops_base.auditing import use_store
from uniops_base.auditing.sql_store import SqlAuditingStore
from uniops_base.app import BaseApp, ModuleDef
from uniops_base.documents import Company, use_renderer
from uniops_base.documents.reportlab_renderer import ReportLabRenderer
from uniops_base.file_register import files_module
from uniops_base.health import health_module
from uniops_base.identity.oidc import OidcClient, OidcSettings
from uniops_base.identity.provider import IdentityProvider, SigningKey, with_provider
from uniops_base.identity.sign_in import OidcSignIn, SessionConfig
from uniops_base.network import ZoneResolver
from uniops_base.security_log import SecurityLog
from uniops_base.rollup import rollup_router
from uniops_base.table_settings import table_settings_router
from uniops_base.views import views_router

from demo_app.connections import Connection, JobRun, MODULE as CONNECTIONS
from demo_app.contacts.models import Contact
from demo_app.files import REGISTER as FILE_REGISTER, StoredFile
from demo_app.contacts import MODULE as CONTACTS
from demo_app.db import AuditRecord, DemoAuditLog, DemoAuditLogAction, DemoSecurityLog
from demo_app.dev_identity import DevSignIn, demo_client_ip
from demo_app.lists import ContactsByUnit, DemoTableSettings, DemoViews
from demo_app.migrations import DEMO as DEMO_CHAIN
from demo_app.roles import STARTING_ROLES
from demo_app import provider as demo_provider
from demo_app.outbox import DevOutbox
from demo_app.tasks import MODULE as TASKS
from demo_app import samples

# identity administered only from the intranet (a module floor: every identity key), with the provider's Unlock (the
# demo always has the provider's tables; under the dev header nobody is ever locked, so there is just nothing to end)
MODULES = [with_provider(replace(identity.MODULE, zones=("intranet",))), CONTACTS,
           # the audit log's lists (Requests tab, slice 1) over the demo's own tables
           audit_log_module(log_model=DemoAuditLog, action_model=DemoAuditLogAction, change_model=AuditRecord,
                            security_model=DemoSecurityLog),
           # saved views and table settings of the lists (demo_app/lists.py): each read checks the list's own key
           ModuleDef(name="lists", app_routers=(lambda a: views_router(DemoViews, uow=a.get_uow),
                                                lambda a: table_settings_router(DemoTableSettings, uow=a.get_uow),
                                                lambda a: rollup_router(ContactsByUnit, uow=a.get_uow,
                                                                        prefix="/rollups/contacts-by-unit"))),
           # tasks (phase 2 gap 4, demo_app/tasks.py): My tasks for everyone, All tasks for tasks.read; what opens
           # them is the contacts module's (a contact without an owner)
           TASKS,
           # connections (phase 2 gaps 5–6, demo_app/connections.py): SFTP on the in-memory fake only
           CONNECTIONS,
           # the file register, the runs and the run log (phase 2 gap 7, demo_app/files.py): what the partner's runs
           # read, each file linked to the contacts it names
           files_module(register=FILE_REGISTER, run_model=JobRun, link_types=(Contact,),
                        jobs=(("connection", "Connection runs"),), connection_model=Connection),
           # the gallery's samples (demo_app/samples.py): a PDF built from made-up data, no table read
           ModuleDef(name="samples", app_routers=(samples.router,)),
           # Health (phase 2 gap 11): no outbox (that check says so); the scheduled jobs' runs, the connections and
           # the files counted. From the intranet only, as identity's screens: it names the secret variables, call
           # sites and tasks.
           health_module(zones=("intranet",), run_model=JobRun, connection_model=Connection, file_model=StoredFile,
                         record_files=True),
           # the demo's own migration chain (base and provider: identity.MODULE and with_provider): checked at start-up
           ModuleDef(name="demo_tables", chains=(DEMO_CHAIN,)),
           # its starting roles (demo_app/roles.py): what the seed makes and the Roles screen's starting set
           ModuleDef(name="demo_roles", starting_roles=STARTING_ROLES)]


class DemoApp(BaseApp):
    """BaseApp with the sign-in's /auth/* and the provider's /idp/* routes at the root, when the sign-in is OIDC."""
    sign_in: OidcSignIn | None = None
    provider: IdentityProvider | None = None
    _in_process: demo_provider.InProcess | None = None

    def create(self) -> FastAPI:
        api = super().create()
        if self.sign_in is not None:
            self.sign_in.mount(api)
        if self.provider is not None:
            self.provider.mount(api)
            if isinstance(self.provider.settings.mailer, DevOutbox):  # DEV ONLY (DEMO_DEV_OUTBOX=1)
                api.include_router(self.provider.settings.mailer.router(self))
        if self._in_process is not None:
            self._in_process.api = api  # the sign-in reaches the provider through this very application
        return api


# a database older than the code (a column added since, a chain behind its head) refuses to start: `dev.sh up` runs
# the migration chains (demo_app/migrations) before the API starts
SCHEMA_ADVICE = ("Run `bash demo/dev.sh up` again: it runs the migrations. If it still refuses, "
                 "start from empty as the last resort, which also drops every password and record in it: "
                 "`bash demo/dev.sh down`, `docker volume rm udemo-dev-pgdata`, `bash demo/dev.sh up`.")


def oidc_sign_in(env: Mapping[str, str], transport: httpx.AsyncBaseTransport) -> OidcSignIn:
    base_url = demo_provider.base_url(env)
    settings = OidcSettings(issuer=demo_provider.issuer(env), client_id=demo_provider.client_id(env),
                            client_secret=env["DEMO_OIDC_CLIENT_SECRET"], redirect_uri=f"{base_url}/auth/callback",
                            post_logout_redirect_uri=f"{base_url}{demo_provider.SIGNED_OUT_PATH}",
                            password_change_url=f"{demo_provider.issuer(env)}/password/change")
    config = SessionConfig(idle=timedelta(seconds=int(env.get("DEMO_SESSION_IDLE_SECONDS") or 1800)),
                           absolute=timedelta(seconds=int(env.get("DEMO_SESSION_ABSOLUTE_SECONDS") or 43200)))
    return OidcSignIn(OidcClient(settings, transport=transport), base_url=base_url, config=config)


def build(database_url: str | None = None, environ: Mapping[str, str] | None = None, *,
          idp_key: SigningKey | None = None) -> DemoApp:
    """`idp_key`: the tests' signing key (a running demo reads DEMO_IDP_KEY_FILE)."""
    env = os.environ if environ is None else environ
    oidc = env.get("DEMO_SIGN_IN") == "oidc"
    if not oidc and env.get("DEMO_DEV_IDENTITY") != "1":
        raise RuntimeError("the demo signs in through its provider (DEMO_SIGN_IN=oidc) or, on a dev machine, with its "
                           "dev header (DEMO_DEV_IDENTITY=1)")
    in_process = demo_provider.InProcess() if oidc else None
    sign_in: Any = oidc_sign_in(env, in_process) if oidc else DevSignIn()
    # X-Demo-Client-IP (DEV ONLY, §7 of the note): one browser can try the intranet and the outside. With the dev
    # header only, or said so (DEMO_FAKE_CLIENT_IP=1): with the sign-in, anyone could otherwise name their own zone
    # and the address a session keeps
    fake_ip = not oidc or env.get("DEMO_FAKE_CLIENT_IP") == "1"
    network = ZoneResolver.from_env(env, peer_override=demo_client_ip if fake_ip else None)
    # the dev header: its people list, for the page's picker (no sign-in: dev only)
    modules = MODULES if oidc else [*MODULES, ModuleDef(name="dev", app_routers=(lambda _a: sign_in.people_router(),))]
    app = DemoApp(name="demo", database_url=database_url or env["DEMO_DATABASE_URL"], audit_model=AuditRecord,
                  modules=modules, actor=sign_in.current_actor, grants=identity.grants, roles=identity.role_names,
                  network=network, environ=env, schema_advice=SCHEMA_ADVICE,
                  api_docs=env.get("DEMO_API_DOCS") == "1")  # IDENTITY_IMPERSONATION (Login-as) from the same environment: on only where it says
    if oidc:
        sign_in.bind(app)
        app.sign_in = sign_in
        app.provider = demo_provider.provider(env, idp_key, in_process)
        app.provider.bind(app)
        app._in_process = in_process
    else:
        sign_in.bind(app.session_factory)
    use_store(SqlAuditingStore(app.session_factory, DemoAuditLog, DemoAuditLogAction))  # the request log, saved
    # printed documents (record-pdf.md): the one renderer, ReportLab; the demo's name only, no address or logo (Q10)
    use_renderer(ReportLabRenderer(Company("UniOps Demo", []), paper=env.get("DOCUMENT_PAPER", "letter")))
    # the security log (gap 10): refusals, a filter turned off, and at start-up how the demo signs in, whether it
    # takes a pretended address, and which secrets are set (names only)
    # and, with the provider, every number of its sign-in in effect
    limits = {demo_provider.LIMITS_PREFIX + k: v for k, v in app.provider.settings.limits.as_log().items()} \
        if oidc else {}
    SecurityLog(DemoSecurityLog, switches=lambda: {"DEMO_SIGN_IN": "oidc" if oidc else "dev header",
                                                   "DEMO_FAKE_CLIENT_IP": fake_ip,
                                                   **({"DEMO_DEV_OUTBOX": demo_provider.dev_outbox(env)} if oidc
                                                      else {}), **limits}, environ=env).install(app)
    return app


def create_app():
    return build().create()
