"""The base's migration chain (phase-2 plan gap 1): the identity tables, without the provider's (its own chain,
identity/provider/migrations, run only where the provider is hosted). Version table alembic_version_base."""
from pathlib import Path

from uniops_base.identity.models import IdentityBase
from uniops_base.migrations.chain import Chain

PROVIDER_TABLES = ("identity_provider_", "identity_credentials")  # the provider chain's (provider/models.py)

CHAIN = Chain(name="base", metadata=IdentityBase.metadata, versions=str(Path(__file__).resolve().parent / "versions"),
              prefixes=("identity_",), exclude=PROVIDER_TABLES)

__all__ = ["CHAIN", "PROVIDER_TABLES"]
