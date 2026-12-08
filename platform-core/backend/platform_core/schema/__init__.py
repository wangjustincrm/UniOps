"""L3.5 Schema (M1 §2.9, DSC §1.15, §3): the `platform` schema's bookkeeping and the migration chains.

One chain for the platform (version table ``public.alembic_version`` for now, beside the M0 evidence tables),
and one chain per business module, each in the module's own schema with its own version table.
"""

from .chains import APP_KEY_RE, Chain, platform_chain
from .models import AppRegistry, PlatformSchemaBase

__all__ = ["APP_KEY_RE", "AppRegistry", "Chain", "PlatformSchemaBase", "platform_chain"]
