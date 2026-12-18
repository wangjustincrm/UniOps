"""UniOps's own OpenID provider (docs/design/identity-provider.md): `IdentityProvider` hosts it in a BaseApp.
Importing this package registers its tables on the identity metadata."""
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
