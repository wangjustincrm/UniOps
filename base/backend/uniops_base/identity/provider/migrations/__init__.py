"""The provider's migration chain (phase-2 plan gap 1): its sign-in tables (provider/models.py), run after the base
chain and only where the provider is hosted (with_provider). Version table alembic_version_provider."""
from pathlib import Path

import uniops_base.identity.provider.models  # noqa: F401  (the tables, on IdentityBase)
from uniops_base.identity.migrations import PROVIDER_TABLES
from uniops_base.identity.models import IdentityBase
from uniops_base.migrations.chain import Chain

CHAIN = Chain(name="provider", metadata=IdentityBase.metadata,
              versions=str(Path(__file__).resolve().parent / "versions"), prefixes=PROVIDER_TABLES)

__all__ = ["CHAIN"]
