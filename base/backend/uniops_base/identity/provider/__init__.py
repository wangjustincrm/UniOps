"""UniOps's own OpenID provider (docs/design/identity-provider.md): `IdentityProvider` hosts it in a BaseApp.
Importing this package registers its tables on the identity metadata.

Its libraries are the `provider` extra (requirements-provider.txt): a module that only signs in through it does not
install them, and importing this package there says what to install instead of a bare ModuleNotFoundError."""
try:
    import authlib  # noqa: F401
    import bcrypt  # noqa: F401
    import joserfc  # noqa: F401
except ModuleNotFoundError as e:
    raise ImportError(f"the identity provider needs {e.name}, which is not installed: install uniops-base[provider] "
                      "(base/backend/requirements-provider.txt)") from None

from uniops_base.identity.provider.admin import (PROVIDER_READ, PROVIDER_ROTATE, USERS_PASSWORD_LINK, USERS_UNLOCK,
                                               with_provider)
from uniops_base.identity.provider.crypto import SigningKey, SigningKeyError, hash_password, secret_hash
from uniops_base.identity.provider.endpoints import IDP_COOKIE, IdentityProvider, ProviderSettings
from uniops_base.identity.provider.limits import ProviderLimits
from uniops_base.identity.provider.mail import EMAIL_CHANGED, FORGOT_PASSWORD, PASSWORD_LINK, SIGN_IN_CODE, Mailer
from uniops_base.identity.provider.second_step import EMAIL_CODE
from uniops_base.identity.provider.oauth import ProviderClient, S256Only

__all__ = ["PROVIDER_READ", "PROVIDER_ROTATE", "EMAIL_CHANGED", "EMAIL_CODE", "FORGOT_PASSWORD", "IDP_COOKIE", "PASSWORD_LINK", "SIGN_IN_CODE", "USERS_PASSWORD_LINK", "USERS_UNLOCK", "IdentityProvider", "Mailer", "ProviderClient",
           "ProviderLimits", "ProviderSettings", "S256Only", "SigningKey", "SigningKeyError", "hash_password",
           "secret_hash", "with_provider"]
