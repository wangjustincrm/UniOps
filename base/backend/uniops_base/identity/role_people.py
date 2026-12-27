"""A role's people and everyone's access (security review #6, 2026-12-27).

- The role's People tab reads who holds it from `GET /identity/roles/{id}/holders` (role_access.py: directly, or through
  a unit or one below it) and changes it here for several people at once:
  `POST /identity/roles/{id}/people/add` and `/remove` with `{"user_ids": [...]}`.
  Each person goes through GrantService.grant_role / revoke_role, the single grant's own path, in a savepoint of its
  own: every check of one grant applies to each (yourself, a retired role, the R2 escalation, the field and row
  escalations, the last holder of role management) and so does whatever those methods record. One refused person
  is said with the code and words a single grant would give, and the others go on. `identity.users.roles` for the
  whole request (403), as one grant needs; at most MAX_PEOPLE at a time.
- `GET /identity/access.csv`: every active person's keys and where each comes from (person, login, key, how, role,
  unit, counts from), from the same three sources as access.KEY_SOURCES (access.ACCESS_OF_EVERYONE) in one query.
  `identity.users.read` and `identity.roles.read`; each export is noted on the request's audit log with its row count;
  every cell through csv_bytes' formula guard."""
from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from uniops_base.auditing.decorators import audited
from uniops_base.authorization import authorize
from uniops_base.errors import BusinessError, NotFound
from uniops_base.files import FileResult
from uniops_base.identity.access import ACCESS_OF_EVERYONE
from uniops_base.identity.models import Role, UserRole
from uniops_base.identity.permissions import ROLES_READ, USERS_READ, USERS_ROLES
from uniops_base.identity.schemas import GrantRole
from uniops_base.identity.services import GrantService
from uniops_base.routes import Router
from uniops_base.services import Service, csv_bytes
from uniops_base.uow import Savepoint

MAX_PEOPLE = 100
HOW = {"direct": "Direct", "role": "Role", "org_unit": "Unit"}
CSV_HEADER = ("Person", "Login", "Key", "How", "Role", "Unit", "Counts from")


class PeopleChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_ids: Annotated[list[int], Field(min_length=1, max_length=MAX_PEOPLE)]


class PersonResult(BaseModel):
    user_id: int
    status: Literal["done", "refused"]
    code: str | None = None
    message: str | None = None


class PeopleChanged(BaseModel):
    role_id: int
    results: list[PersonResult]
    counts: dict[str, int]


class RolePeopleService(Service):
    def __init__(self, uow: Any, grants: GrantService) -> None:
        super().__init__(uow)
        self.grants = grants

    async def _role(self, role_id: int) -> Role:
        role = (await self.s.execute(select(Role).where(Role.id == role_id))).scalar_one_or_none()
        if role is None:
            raise NotFound("Role", role_id)
        return role

    async def _each(self, role_id: int, ids: list[int], one: Any) -> PeopleChanged:
        """Person by person in id order (two requests lock people in the same order), each in a savepoint."""
        await authorize(self.uow, USERS_ROLES)
        await self._role(role_id)
        out = []
        for uid in sorted(set(ids)):
            sp = await Savepoint.begin(self.uow)
            try:
                await one(uid)
            except BusinessError as e:
                await sp.undo()
                out.append(PersonResult(user_id=uid, status="refused", code=e.code, message=e.message))
                continue
            await sp.keep()
            out.append(PersonResult(user_id=uid, status="done"))
        counts = {k: sum(1 for r in out if r.status == k) for k in ("done", "refused")}
        return PeopleChanged(role_id=role_id, results=out, counts=counts)

    async def add(self, role_id: int, data: PeopleChange) -> PeopleChanged:
        return await self._each(role_id, data.user_ids, lambda uid: self.grants.grant_role(uid, GrantRole(role_id=role_id)))

    async def remove(self, role_id: int, data: PeopleChange) -> PeopleChanged:
        async def one(uid: int) -> None:
            grant = await self.s.scalar(select(UserRole.id).where(
                UserRole.user_ref == uid, UserRole.role_ref == role_id, UserRole.revoked_at.is_(None)))
            if grant is None:
                raise BusinessError("user_role.not_held", "this person does not hold this role directly")
            await self.grants.revoke_role(uid, grant)
        return await self._each(role_id, data.user_ids, one)

    async def access_csv(self) -> bytes:
        await authorize(self.uow, USERS_READ)
        await authorize(self.uow, ROLES_READ)
        rows = (await self.s.execute(ACCESS_OF_EVERYONE)).all()
        from uniops_base.auditing.scope import current_scope
        if (scope := current_scope()) is not None:  # what was taken: how many rows, never a value
            scope.log.extra["export"] = {"list": "identity-access", "rows": len(rows)}
        return csv_bytes(CSV_HEADER, ((r.display_name, r.login, r.key, HOW.get(r.kind, r.kind), r.role_label or "",
                                       r.org_unit_name or "", r.role_zone or "anywhere") for r in rows))


def role_people_router(app: Any) -> Router:
    r = Router(prefix="/identity", tags=["identity"])
    get_uow, definitions, feature_on, network = app.get_uow, app.permissions, app.feature_on, app.network

    def svc(u: Any) -> RolePeopleService:
        return RolePeopleService(u, GrantService(u, definitions, feature_on, network.names))

    @r.post("/roles/{id}/people/add", response_model=PeopleChanged)
    async def add_people(id: int, data: PeopleChange, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).add(id, data)

    @r.post("/roles/{id}/people/remove", response_model=PeopleChanged)
    async def remove_people(id: int, data: PeopleChange, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).remove(id, data)

    @r.get("/access.csv")
    @audited  # who took everyone's access, when, how many rows: always kept, though a GET
    async def access_csv(u: Any = Depends(get_uow)):  # noqa: B008
        return FileResult(await svc(u).access_csv(), "access.csv", media_type="text/csv")

    return r
