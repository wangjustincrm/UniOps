"""What a user is told when NC cannot be reached (ISS-0420).

A failed NC connection used to reach the screen as the driver's own text
("DPY-6005: cannot connect to database ... [Errno 111] Connection refused").
The raw text still goes to the log and stays on the sync-run row; on screen a
connection failure reads as one plain sentence, and only a System Admin also
sees the driver text behind it. Errors that are not about reaching NC are
left as they are.
"""
from __future__ import annotations

import re

NC_UNREACHABLE = ("NC cannot be reached right now. Try again later, or ask the "
                  "administrator to check the NC connection.")

# python-oracledb / Oracle Net connection failures and plain socket failures.
_UNREACHABLE = re.compile(
    r"DPY-(?:4011|6000|6001|6002|6003|6005)\b|ORA-(?:03113|03135|12170|12514|12541|12543|12545)\b"
    r"|timed out|connection refused|no route to host|name or service not known"
    r"|temporary failure in name resolution|network is unreachable",
    re.IGNORECASE)


def is_unreachable(raw: object) -> bool:
    """True when the error text says NC could not be reached."""
    return raw is not None and bool(_UNREACHABLE.search(str(raw)))


def shown_error(raw: str | None, user: dict | None = None) -> str | None:
    """The error as the screen shows it to `user` (see module docstring)."""
    if raw is None or not is_unreachable(raw):
        return raw
    if user is not None and user.get("role") == "system_admin":
        return f"{NC_UNREACHABLE} Details: {raw}"
    return NC_UNREACHABLE
