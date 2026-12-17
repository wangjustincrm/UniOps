"""How the provider sends mail (the e-mailed sign-in code, §5.2; later the reset links): a `Mailer` the hosting
application gives it. The base sends nothing itself and keeps no outbox: a development outbox, if any, is the hosting
application's, linked from the code page through `ProviderSettings.outbox_url`."""
from __future__ import annotations

from typing import Protocol

SIGN_IN_CODE = "sign_in_code"  # the kind of mail: an outbox may show this kind's body, and no other


class Mailer(Protocol):
    async def send(self, to: str, subject: str, text: str, *, kind: str) -> None: ...


__all__ = ["SIGN_IN_CODE", "Mailer"]
