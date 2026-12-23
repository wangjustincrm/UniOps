"""What an upgrade left without holders (docs/design/permission-keys.md §4): a seed only creates, so a new key reaches
nobody and a new role nobody has until an administrator acts. Worked out from the code's definitions and the live
grants, never stored.

- A key **nobody holds**: declared, shown (its features on), and no active person holds it — not from a direct grant,
  a role, or a unit (the same sources as `access.KEY_SOURCES`, from any zone), nor through a broader key that
  includes it (`included_in`).
- A role **nobody has**: active, and no active person gets it — not given to them, nor through an active unit they
  are in (or one above it, the whole chain active).
"""
from __future__ import annotations

from typing import Any, Callable

from sqlalchemy import text

from uniops_base.identity.access import _KEY_SOURCES

_ONE = "WHERE u.user_id = :uid AND u.active\n"
# every active person's keys, from the one definition of where keys come from
_HELD = text("SELECT DISTINCT key FROM (" + _KEY_SOURCES.replace(_ONE, "WHERE u.active\n") + ") s")

_NOBODY_HAS = text("""
SELECT r.id, r.key, r.label, r.system, r.is_default FROM identity_roles r
WHERE r.active
  AND NOT EXISTS (SELECT 1 FROM identity_user_roles ur JOIN identity_users u ON u.id = ur.user_ref AND u.active
                  WHERE ur.role_ref = r.id AND ur.revoked_at IS NULL)
  AND NOT EXISTS (SELECT 1 FROM identity_org_unit_roles our
                  JOIN identity_org_units ou ON ou.id = our.org_unit_ref AND ou.active
                  JOIN identity_org_units mine ON mine.path LIKE ou.path || '%' AND mine.active
                  JOIN identity_org_unit_members m ON m.org_unit_ref = mine.id AND m.revoked_at IS NULL
                  JOIN identity_users u ON u.id = m.user_ref AND u.active
                  WHERE our.role_ref = r.id AND our.revoked_at IS NULL
                    AND NOT EXISTS (SELECT 1 FROM identity_org_units up_
                                    WHERE mine.path LIKE up_.path || '%' AND NOT up_.active))
ORDER BY r.label, r.id
""")
assert _KEY_SOURCES.count(_ONE) == 3


async def held_by_someone(session: Any) -> frozenset[str]:
    """Every key some active person holds a live grant of (any zone)."""
    return frozenset((await session.execute(_HELD)).scalars().all())


async def unheld_keys(session: Any, definitions: Any, feature_on: Callable[[str], bool]) -> list[dict[str, Any]]:
    """The declared, shown keys nobody holds, in the definitions' order, with their group's and parent's words."""
    held = await held_by_someone(session)

    def shown(key: str) -> bool:
        return all(c.requires_feature is None or feature_on(c.requires_feature) for c in definitions.chain(key))

    out = []
    for d in sorted(definitions, key=lambda d: (d.group, d.sort, d.key)):
        if d.key in held or any(b in held for b in d.included_in) or not shown(d.key):
            continue
        parent = definitions.get(d.parent) if d.parent else None
        out.append({"key": d.key, "label": d.label, "group": d.group, "group_label": definitions.ctx.groups[d.group],
                    "parent": d.parent, "parent_label": parent.label if parent else None})
    return out


async def roles_nobody_has(session: Any) -> list[dict[str, Any]]:
    """The active roles no active person gets, directly or through a unit."""
    return [dict(r._mapping) for r in (await session.execute(_NOBODY_HAS)).all()]
