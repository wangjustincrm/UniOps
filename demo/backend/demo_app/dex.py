"""The demo's people in Dex (P1.3 slice 2), standard library only: dev.sh runs it on the host to write Dex's static
users, and the seed imports it to bind each person to the subject Dex will sign them in as.

Dex derives a static user's ID-token subject from its `userID` (see `subject`), so a stable userID per login gives a
stable subject, and the seed can bind (issuer, subject) before anyone signs in. Synthetic people only; passwords are
made by dev.sh, kept in .devstack/users.txt and never printed.

    python3 -I demo_app/dex.py users   ->  one line per person: login<TAB>email<TAB>userID
"""
from __future__ import annotations

import ast
import base64
import sys
import uuid
from pathlib import Path

_NAMESPACE = uuid.UUID("5b0f6a52-3c1e-4f3a-9d6e-6a1f0c2b7d11")  # the demo's own: a userID means nothing elsewhere


def user_id(login: str) -> str:
    """The person's Dex `userID`: the same on every stack."""
    return str(uuid.uuid5(_NAMESPACE, login))


def email(login: str) -> str:
    """The email the person signs in with (the seed gives them the same one)."""
    return f"{login}@example.com"


def subject(login: str, connector: str = "local") -> str:
    """Dex's ID-token subject for a static password user: base64url (no padding) of the protobuf
    IDTokenSubject{user_id = 1, conn_id = 2} (platform-core's dex_subject)."""
    uid, conn = user_id(login).encode(), connector.encode()
    raw = b"\x0a" + bytes([len(uid)]) + uid + b"\x12" + bytes([len(conn)]) + conn
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def logins() -> list[str]:
    """The seeded people's logins, read from seed.py's PEOPLE without importing it (dev.sh runs this on the host,
    where the app's dependencies are not installed)."""
    tree = ast.parse(Path(__file__).with_name("seed.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "PEOPLE" for t in node.targets):
            return list(ast.literal_eval(node.value))
    raise LookupError("seed.py has no PEOPLE")


if __name__ == "__main__":
    if sys.argv[1:] != ["users"]:
        print("usage: dex.py users", file=sys.stderr)
        sys.exit(2)
    for login in logins():
        print(f"{login}\t{email(login)}\t{user_id(login)}")
