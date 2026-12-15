"""The grant routes beside the users' and roles' list routes (those come from their services' `resource`)."""
from __future__ import annotations

from typing import Any

from fastapi import Depends

from uniops_base.identity.schemas import (
    ChangePermissions,
    GrantRole,
    PermissionGroupOut,
    NetworkInfo,
    RolePermissions,
    RoleRead,
    RoleZone,
    UserPermissions,
    UserRoles,
)
from uniops_base.identity.services import GrantService
from uniops_base.routes import Router


def identity_router(app: Any) -> Router:
    """Built with the application (its permission definitions: the keys a role may hold)."""
    r = Router(prefix="/identity", tags=["identity"])
    get_uow, definitions, feature_on, network = app.get_uow, app.permissions, app.feature_on, app.network

    def svc(u: Any) -> GrantService:
        return GrantService(u, definitions, feature_on, network.names)

    @r.get("/permissions", response_model=list[PermissionGroupOut])
    async def permission_tree(u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).definitions_tree()

    @r.get("/roles/{id}/permissions", response_model=RolePermissions)
    async def role_permissions(id: int, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).role_permissions(id)

    @r.patch("/roles/{id}/permissions", response_model=RolePermissions)
    async def change_role_permissions(id: int, data: ChangePermissions, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).change_role_permissions(id, data)

    @r.patch("/roles/{id}/zone", response_model=RoleRead)
    async def change_role_zone(id: int, data: RoleZone, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).change_role_zone(id, data)

    @r.get("/network", response_model=NetworkInfo)
    async def network_zones(u: Any = Depends(get_uow)):  # noqa: B008
        """The configured zone names (what a role's zone may be), behind the roles' read key."""
        await svc(u).read_roles_key()
        return {"zones": sorted(network.names)}

    @r.get("/users/{id}/permissions", response_model=UserPermissions)
    async def user_permissions(id: int, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).user_permissions(id)

    @r.patch("/users/{id}/permissions", response_model=UserPermissions)
    async def change_user_permissions(id: int, data: ChangePermissions, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).change_user_permissions(id, data)

    @r.post("/users/{id}/permissions/reset", response_model=UserPermissions)
    async def reset_user_permissions(id: int, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).reset_user_permissions(id)

    @r.get("/users/{id}/roles", response_model=UserRoles)
    async def user_roles(id: int, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).user_roles(id)

    @r.post("/users/{id}/roles", response_model=UserRoles)
    async def grant_role(id: int, data: GrantRole, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).grant_role(id, data)

    @r.post("/users/{id}/roles/{grant_id}/revoke", response_model=UserRoles)
    async def revoke_role(id: int, grant_id: int, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).revoke_role(id, grant_id)

    return r
