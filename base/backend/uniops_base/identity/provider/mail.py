"""How the provider sends mail (the e-mailed sign-in code, §5.2; later the reset links): a `Mailer` the hosting
application gives it. The base sends nothing itself and keeps no outbox: a development outbox, if any, is the hosting
application's, linked from the code page through `ProviderSettings.outbox_url`."""
from __future__ import annotations

from typing import Protocol

SIGN_IN_CODE = "sign_in_code"  # the kinds of mail: a development outbox may show these bodies, and no other
PASSWORD_LINK = "password_link"  # a one-time "set your password" link (§5.4), sent by an administrator
FORGOT_PASSWORD = "forgot_password"  # the same link, asked for on the sign-in page ("Forgot password")
EMAIL_CHANGED = "email_changed"  # to the OLD address: it was changed, by whom and when (never the new one)


class Mailer(Protocol):
    async def send(self, to: str, subject: str, text: str, *, kind: str) -> None: ...


__all__ = ["EMAIL_CHANGED", "FORGOT_PASSWORD", "PASSWORD_LINK", "SIGN_IN_CODE", "Mailer"]
