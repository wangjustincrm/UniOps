"""L3.5 Schema (M1 §2.9, DSC §1.15, §3): the `platform` schema's bookkeeping and the migration chains.

One chain for the platform (schema `platform`, version table ``platform.alembic_version``) and one chain per
business module, each in the module's own schema with its own version table. Nothing lives in ``public``.
"""

from .chains import APP_KEY_RE, Chain, platform_chain
from .models import AppRegistry

__all__ = ["APP_KEY_RE", "AppRegistry", "Chain", "platform_chain"]
