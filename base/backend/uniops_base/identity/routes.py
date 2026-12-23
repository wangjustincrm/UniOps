"""The grant routes beside the users' and roles' list routes (those come from their services' `resource`)."""
from __future__ import annotations

from typing import Any

from fastapi import Depends, Request

from uniops_base.identity.schemas import (
    DataExplain,
    SetManager,
    UnitAttributeValue,
    AddMember,
    ApplyStartingSet,
    ChangePermissions,
    DataCell,
    DataPreview,
    GrantRole,
    Impersonate,
    ImpersonationEnded,
    ImpersonationMine,
    ImpersonationRead,
    ImpersonationStarted,
    JoinOrgUnit,
    PermissionGroupOut,
    NetworkInfo,
    Unheld,
    OrgUnitMembers,
    OrgUnitRoles,
    RoleAccessChange,
    RoleClone,
    RolePermissions,
    RoleRead,
    RoleZone,
    StartingSet,
    UnitAccessChange,
    UserOrgUnits,
    UserPermissions,
    UserRoles,
)
from uniops_base.identity.data_rules import DataRuleService
from uniops_base.identity.role_access import RoleAccessService, app_entities
from uniops_base.identity.impersonation import ImpersonationService
from uniops_base.identity.services import GrantService
from uniops_base.identity.starting_set import StartingSetService, roles_to_offer
from uniops_base.identity.org_units import OrgUnitTree
from uniops_base.routes import Router
from uniops_base.tree_api import tree_router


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

    @r.get("/unheld", response_model=Unheld)
    async def unheld(u: Any = Depends(get_uow)):  # noqa: B008
        """Keys nobody holds and roles nobody has: what a release added and an administrator has not given yet."""
        out = await svc(u).unheld()  # behind identity.roles.manage
        offer = await roles_to_offer(u.session, definitions, feature_on, app.starting_roles)
        return {**out, "keys": [{**k, "offer": offer.get(k["key"], [])} for k in out["keys"]]}

    def starting(u: Any) -> StartingSetService:
        return StartingSetService(u, definitions, app.starting_roles, feature_on)

    @r.get("/roles/{id}/starting-set", response_model=StartingSet)
    async def role_starting_set(id: int, u: Any = Depends(get_uow)):  # noqa: B008
        """The keys the code declares for this role and the role lacks (docs/design/permission-keys.md §4)."""
        return await starting(u).starting_set(id)

    @r.post("/roles/{id}/starting-set", response_model=StartingSet)
    async def apply_starting_set(id: int, data: ApplyStartingSet, u: Any = Depends(get_uow)):  # noqa: B008
        """Apply the starting set: only this role's declared keys pass without being held; audited, security event."""
        return await starting(u).apply(id, data)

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

    # ── organization units: members and roles (the tree itself: org_units_router) ──
    @r.get("/org-units/{id}/members", response_model=OrgUnitMembers)
    async def org_unit_members(id: int, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).org_unit_members(id)

    @r.post("/org-units/{id}/members", response_model=OrgUnitMembers)
    async def add_org_unit_member(id: int, data: AddMember, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).add_org_unit_member(id, data)

    @r.post("/org-units/{id}/members/{grant_id}/revoke", response_model=OrgUnitMembers)
    async def remove_org_unit_member(id: int, grant_id: int, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).remove_org_unit_member(id, grant_id)

    @r.put("/org-units/{id}/members/{grant_id}/manager", response_model=OrgUnitMembers)
    async def set_org_unit_manager(id: int, grant_id: int, data: SetManager, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).set_org_unit_manager(id, grant_id, data)

    # ── a unit's typed attributes (P1.2 N1) ──
    @r.get("/unit-attributes")
    async def unit_attribute_types(u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).unit_attribute_types()

    @r.get("/org-units/{id}/attributes")
    async def org_unit_attributes(id: int, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).org_unit_attributes(id)

    @r.put("/org-units/{id}/attributes/{name}")
    async def set_org_unit_attribute(id: int, name: str, data: UnitAttributeValue,
                                     u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).set_org_unit_attribute(id, name, data)

    @r.get("/org-units/{id}/roles", response_model=OrgUnitRoles)
    async def org_unit_roles(id: int, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).org_unit_roles(id)

    @r.post("/org-units/{id}/roles", response_model=OrgUnitRoles)
    async def add_org_unit_role(id: int, data: GrantRole, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).add_org_unit_role(id, data)

    @r.post("/org-units/{id}/roles/{grant_id}/revoke", response_model=OrgUnitRoles)
    async def remove_org_unit_role(id: int, grant_id: int, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).remove_org_unit_role(id, grant_id)

    @r.get("/users/{id}/org-units", response_model=UserOrgUnits)
    async def user_org_units(id: int, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).user_org_units(id)

    @r.post("/users/{id}/org-units", response_model=UserOrgUnits)
    async def join_org_unit(id: int, data: JoinOrgUnit, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).join_org_unit(id, data)

    @r.post("/users/{id}/org-units/{grant_id}/revoke", response_model=UserOrgUnits)
    async def leave_org_unit(id: int, grant_id: int, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).leave_org_unit(id, grant_id)

    return r


def org_units_router(app: Any) -> Router:
    """The units as a tree, by the base tree API (browse, search, add, rename, move, archive): /identity/org-units."""
    return tree_router(OrgUnitTree, uow=app.get_uow, prefix="/identity/org-units", tags=["identity"])


def impersonation_router(app: Any) -> Router:
    """Login-as (R11/R12): start, "Back to my account", and the sessions' log."""
    r = Router(prefix="/identity", tags=["identity"])
    get_uow = app.get_uow

    @r.post("/users/{id}/impersonate", response_model=ImpersonationStarted)
    async def impersonate(id: int, data: Impersonate, request: Request, u: Any = Depends(get_uow)):  # noqa: B008
        live = getattr(request.state, "sign_in_session", None)  # P1.3: the sign-in session carries it
        return await ImpersonationService(u, app).start(id, data.reason, live.id_hash if live else None)

    @r.post("/impersonation/end", response_model=ImpersonationEnded)
    async def end_impersonation(u: Any = Depends(get_uow)):  # noqa: B008
        return await ImpersonationService(u, app).end()

    @r.get("/impersonation/mine", response_model=ImpersonationMine | None)
    async def my_impersonation(u: Any = Depends(get_uow)):  # noqa: B008
        return await ImpersonationService(u, app).mine()

    @r.get("/impersonations", response_model=list[ImpersonationRead])
    async def impersonations(limit: int = 100, u: Any = Depends(get_uow)):  # noqa: B008
        return await ImpersonationService(u, app).sessions(limit)

    return r


def data_rules_router(app: Any) -> Router:
    """Data access (P1.2): the types the editor is built from, a role's and a unit's cells, setting one, the preview."""
    r = Router(prefix="/identity", tags=["identity"])
    get_uow = app.get_uow

    def svc(u: Any) -> DataRuleService:
        return DataRuleService(u, app.permissions, app.network.names)

    @r.get("/data-rules/types")
    async def data_rule_types(u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).types()

    @r.get("/roles/{id}/data-rules")
    async def role_data_rules(id: int, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).cells("role", id)

    @r.put("/roles/{id}/data-rules/{record_type}/{action}")
    async def set_role_data_rule(id: int, record_type: str, action: str, data: DataCell,
                                 u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).set_cell("role", id, record_type, action, data.mode, data.condition, data.reason,
                                     data.blocks)

    @r.get("/org-units/{id}/data-rules")
    async def org_unit_data_rules(id: int, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).cells("org_unit", id)

    @r.put("/org-units/{id}/data-rules/{record_type}/{action}")
    async def set_org_unit_data_rule(id: int, record_type: str, action: str, data: DataCell,
                                     u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).set_cell("org_unit", id, record_type, action, data.mode, data.condition, data.reason,
                                     data.blocks)

    @r.post("/data-rules/preview")
    async def preview_data_rule(data: DataPreview, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).preview(data.owner, data.owner_id, data.record_type, data.mode, data.condition,
                                    data.for_user, data.action)

    @r.post("/data-rules/explain")
    async def explain_data_rule(data: DataExplain, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).explain(data.user_id, data.record_type, data.record_id, data.action, data.field,
                                    data.zones)

    return r


def role_access_router(app: Any) -> Router:
    """The role screen's one matrix (role-management-ux.md): a role's, a unit's and a person's access in one read; a
    role's or a unit's change in one write; a role's clone."""
    r = Router(prefix="/identity", tags=["identity"])
    get_uow = app.get_uow
    labels = {f.name: f.display_name for m in app.modules for f in m.features}
    cache: dict[str, Any] = {}

    def svc(u: Any) -> RoleAccessService:
        if "entities" not in cache:  # the record types are all imported once the application runs
            cache["entities"] = app_entities(app)
        return RoleAccessService(u, app.permissions, cache["entities"], app.feature_on, app.network.names, labels)

    @r.get("/roles/{id}/access")
    async def role_access(id: int, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).role_access(id)

    @r.patch("/roles/{id}/access")
    async def change_role_access(id: int, data: RoleAccessChange, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).change_role_access(id, data)

    @r.post("/roles/{id}/clone")
    async def clone_role(id: int, data: RoleClone, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).clone_role(id, data)

    @r.get("/org-units/{id}/access")
    async def unit_access(id: int, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).unit_access(id)

    @r.patch("/org-units/{id}/access")
    async def change_unit_access(id: int, data: UnitAccessChange, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).change_unit_access(id, data)

    @r.get("/roles/{id}/holders")
    async def role_holders(id: int, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).holders("role", id)

    @r.get("/org-units/{id}/holders")
    async def unit_holders(id: int, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).holders("org_unit", id)

    @r.get("/users/{id}/access")
    async def user_access(id: int, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).user_access(id)

    return r
