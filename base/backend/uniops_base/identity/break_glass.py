"""The recorded way back when nobody can manage access any more (lockout.py refuses every change that would leave that,
but a database can still get there: a restore, a hand-made change). There is no web endpoint: it runs on the server.

    python -m uniops_base.identity.break_glass <package.module:app> --login X --reason "..." [--role admin] [--apply]

`<package.module:app>` is the application (a BaseApp, or a function building one: `my_app.main:build`), for its
database, its security log and its roles. For person X it:
- reactivates them, if they are deactivated;
- gives them the system role `--role` (default `admin`), if they do not hold it;
- gives that role `identity.roles.manage` and `identity.users.roles` again, if someone took them away.
Each change is a normal audited row by "break-glass" with the reason; then one security event `break_glass_admin`
lists exactly what changed (reactivated, role given, keys given back) with the reason. Without `--apply` it is a dry
run: it prints the same list and writes nothing (scripts.py). Nothing to do: it says so and writes nothing.
"""
from __future__ import annotations

import importlib
from typing import Any

from sqlalchemy import select

from uniops_base import correlation, security
from uniops_base.actors import Actor
from uniops_base.identity.lockout import GUARDED
from uniops_base.identity.models import Role, RolePermission, User, UserRole
from uniops_base.scripts import ScriptArgs, script_main
from uniops_base.security import SecurityEvent

BREAK_GLASS = Actor(user_id=None, name="break-glass")


class BreakGlassRefused(Exception):
    """The command cannot do what it is asked (no such person, no such system role, no reason)."""


def load_app(spec: str) -> Any:
    module, _, attr = spec.partition(":")
    target = getattr(importlib.import_module(module), attr or "app")
    from uniops_base.app import BaseApp
    return target if isinstance(target, BaseApp) else target()


async def break_glass(app: Any, login: str, reason: str, *, role_key: str = "admin", apply: bool = False
                      ) -> dict[str, Any]:
    """What it changes for `login` (applied only with `apply`): {"login", "role", "changed": [...]}."""
    if not reason or not reason.strip():
        raise BreakGlassRefused("a reason is required")
    reason = reason.strip()
    async with app.uow_factory(BREAK_GLASS, reason=f"break-glass: {reason}") as uow:
        s = uow.session
        user = await s.scalar(select(User).where(User.login == login).with_for_update())
        if user is None:
            raise BreakGlassRefused(f"no person with login {login!r}")
        role = await s.scalar(select(Role).where(Role.key == role_key).with_for_update())
        if role is None or not role.system or not role.active:
            raise BreakGlassRefused(f"{role_key!r} is not an active system role")
        changed: list[str] = []
        if not user.active:
            changed.append("reactivated")
            user.active = True
        held = (await s.execute(select(UserRole.id).where(UserRole.user_ref == user.id, UserRole.role_ref == role.id,
                                                          UserRole.revoked_at.is_(None)))).first()
        if held is None:
            changed.append(f"role given: {role.key}")
            s.add(UserRole(user_ref=user.id, role_ref=role.id))
        live = set((await s.execute(select(RolePermission.permission_key).where(
            RolePermission.role_ref == role.id, RolePermission.revoked_at.is_(None)))).scalars().all())
        for key in sorted(set(GUARDED) - live):
            changed.append(f"key given back to {role.key}: {key}")
            s.add(RolePermission(role_ref=role.id, permission_key=key))
        out = {"login": login, "role": role.key, "changed": changed}
        if not apply or not changed:
            return out  # the unit ends without a commit: nothing is written
        await uow.commit()
    await security.record(SecurityEvent(action="break_glass_admin", user_name=BREAK_GLASS.name,
                                        correlation_id=correlation.current(),
                                        detail={"login": login, "target_user_id": str(user.user_id), "role": role_key,
                                                "changed": changed, "reason": reason}))
    return out


def main(argv: list[str] | None = None) -> int:
    async def run(args: ScriptArgs) -> dict[str, Any]:
        if not args.positional:
            raise BreakGlassRefused("the application is needed: <package.module:app>")
        login, reason = args.value("login"), args.value("reason")
        if not login:
            raise BreakGlassRefused("--login is needed")
        app = load_app(args.positional[0])
        try:
            return await break_glass(app, login, reason or "", role_key=args.value("role") or "admin",
                                     apply=args.apply)
        finally:
            await app.engine.dispose()

    return script_main(run, takes_values=("login", "reason", "role"), argv=argv)


if __name__ == "__main__":
    main()
