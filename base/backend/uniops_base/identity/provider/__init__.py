"""UniOps's own OpenID provider (docs/design/identity-provider.md): `IdentityProvider` hosts it in a BaseApp.
Importing this package registers its tables on the identity metadata."""
from uniops_base.identity.provider.crypto import SigningKey, SigningKeyError, hash_password, secret_hash
from uniops_base.identity.provider.endpoints import (IDP_COOKIE, IdentityProvider, LockoutConfig,
                                                     ProviderSessionConfig, ProviderSettings)
from uniops_base.identity.provider.oauth import ProviderClient, S256Only

__all__ = ["IDP_COOKIE", "IdentityProvider", "LockoutConfig", "ProviderClient", "ProviderSessionConfig", "ProviderSettings",
           "S256Only", "SigningKey", "SigningKeyError", "hash_password", "secret_hash"]
