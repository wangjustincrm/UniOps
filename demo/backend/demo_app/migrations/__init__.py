"""The demo's migrations (phase-2 plan gap 1): the base's chain, the provider's, then the demo's own, in that order
(`python -m uniops_base.migrations upgrade demo_app.migrations:CHAINS`, run by `dev.sh up` through seed.py).

A demo database made before the chains (create_all + the UPGRADE list) is adopted, not recreated: each chain's
`before_adopt` first runs the part of that frozen list for its tables, then the runner compares the tables with the
chain's first revision and stamps it. The list never grows: a change from now on is a revision."""
from dataclasses import replace
from pathlib import Path

from sqlalchemy import text

from demo_app.db import DemoBase
import demo_app.contacts.models  # noqa: F401  (the contacts tables, on DemoBase)
import demo_app.tasks  # noqa: F401  (the task table, on DemoBase)
import demo_app.connections  # noqa: F401  (connections, job runs, settings: on DemoBase)
import demo_app.files  # noqa: F401  (the file register, its links, the run log: on DemoBase)
from uniops_base.identity.migrations import CHAIN as BASE
from uniops_base.identity.provider.migrations import CHAIN as PROVIDER
from uniops_base.migrations.chain import Chain

# The frozen catch-up list of the create_all days (seed.UPGRADE until the chains), per chain
BASE_UPGRADE = [
    # P1.3 slice 4: sign-in accounts became revocable and audited (linked by the seed before: "SYSTEM")
    *(f"ALTER TABLE identity_external_identities ADD COLUMN IF NOT EXISTS {c}" for c in (
        "created_by uuid", "created_by_name varchar(255) NOT NULL DEFAULT 'SYSTEM'", "updated_at timestamptz",
        "updated_by uuid", "updated_by_name varchar(255)", "revoked_at timestamptz", "revoked_by uuid",
        "revoked_by_name varchar(255)", "reason varchar(500)", "revoke_reason varchar(500)")),
    "ALTER TABLE identity_external_identities ALTER COLUMN created_at SET DEFAULT now()",
    # (added with the chains) the column above came with DEFAULT 'SYSTEM' for the rows of the time; create_all never
    # had one, the application always names who: dropped so the table is what base01_identity makes
    "ALTER TABLE identity_external_identities ALTER COLUMN created_by_name DROP DEFAULT",
    "ALTER TABLE identity_external_identities DROP CONSTRAINT IF EXISTS uq_identity_external_identities",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_identity_external_identities_live ON identity_external_identities "
    "(issuer, subject) WHERE revoked_at IS NULL",
    # slice 3: a module session knows its provider session (back-channel logout) and keeps the sign-out hint
    "ALTER TABLE identity_sessions ADD COLUMN IF NOT EXISTS idp_sid varchar(64)",
    "ALTER TABLE identity_sessions ADD COLUMN IF NOT EXISTS id_token text",
    "CREATE INDEX IF NOT EXISTS ix_identity_sessions_idp_sid ON identity_sessions (idp_sid)",
]
PROVIDER_UPGRADE = [
    # identity provider: a code that is used twice ends the session it opened (dbd7b9b25)
    "ALTER TABLE identity_provider_codes ADD COLUMN IF NOT EXISTS reused_at timestamptz",
    # (added with the chains, co's review of f4995f24a) ecbf50af0 gave a lock who unlocked it and why; 271785412 moved
    # that to the audited unlock row and took the columns out of the model, and create_all never drops a column. They
    # were never written (no unlock existed between the two), so they are dropped, but only while every value is
    # empty: a value refuses the adopt, naming them, and nothing is changed (no value is ever dropped silently).
    """DO $$
    BEGIN
        IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema()
                   AND table_name = 'identity_provider_locks' AND column_name = 'unlocked_by') THEN
            IF EXISTS (SELECT 1 FROM identity_provider_locks WHERE unlocked_by IS NOT NULL
                       OR unlocked_by_name IS NOT NULL OR unlock_reason IS NOT NULL) THEN
                RAISE EXCEPTION 'identity_provider_locks has values in unlocked_by, unlocked_by_name or unlock_reason '
                    '(out of the model since 271785412): refusing to drop them; copy them out first';
            END IF;
        END IF;
    END $$""",
    "ALTER TABLE identity_provider_locks DROP COLUMN IF EXISTS unlocked_by, DROP COLUMN IF EXISTS unlocked_by_name, "
    "DROP COLUMN IF EXISTS unlock_reason",
]
DEMO_UPGRADE = [
    "ALTER TABLE contacts ADD COLUMN IF NOT EXISTS owner_id uuid",
    "ALTER TABLE contacts ADD COLUMN IF NOT EXISTS org_unit_id integer",
    "ALTER TABLE contacts ADD COLUMN IF NOT EXISTS company_id integer REFERENCES contact_companies(id)",
    "CREATE INDEX IF NOT EXISTS ix_contacts_owner_id ON contacts (owner_id)",
    "CREATE INDEX IF NOT EXISTS ix_contacts_org_unit_id ON contacts (org_unit_id)",
    "CREATE INDEX IF NOT EXISTS ix_contacts_company_id ON contacts (company_id)",
    "CREATE INDEX IF NOT EXISTS ix_contacts_city ON contacts (city)",
    "CREATE INDEX IF NOT EXISTS ix_contacts_active ON contacts (active)",
    "CREATE INDEX IF NOT EXISTS ix_contacts_created_at ON contacts (created_at)",
]


def _run(statements: list[str], table: str):
    def before_adopt(c) -> None:
        if c.execute(text("SELECT to_regclass(:t)"), {"t": table}).scalar() is not None:
            for s in statements:
                c.execute(text(s))
    return before_adopt


DEMO = Chain(name="demo", metadata=DemoBase.metadata, versions=str(Path(__file__).resolve().parent / "versions"),
             prefixes=("demo_", "contact"))

CHAINS = (replace(BASE, before_adopt=_run(BASE_UPGRADE, "identity_users")),
          replace(PROVIDER, before_adopt=_run(PROVIDER_UPGRADE, "identity_provider_codes")),
          replace(DEMO, before_adopt=_run(DEMO_UPGRADE, "contacts")))

__all__ = ["BASE_UPGRADE", "CHAINS", "DEMO", "DEMO_UPGRADE", "PROVIDER_UPGRADE"]
