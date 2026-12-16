"""Project endpoints."""
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.deps import CurrentUserPayload, SessionDep, require_roles
from app.crud import project as project_crud
from app.schemas.project import ProjectCreate, ProjectResponse, ProjectUpdate

router = APIRouter(prefix="/projects", tags=["projects"])

# Who maintains projects (ISS-0385, product decision 11/12/2026). The Projects
# page offers Add / Edit to the same roles (epms ProjectsPage ALLOWED_WRITE_ROLES).
# Primary role only, like every require_roles check; there is no permission key.
PROJECT_WRITE_ROLES = ("procurement_officer", "procurement_manager", "system_admin")
WriteDep = Annotated[dict, Depends(require_roles(*PROJECT_WRITE_ROLES))]

# Cancelling a project (and taking it out of Cancelled again) is for the roles
# that had the delete icon (ISS-0411, Cassie 15/12/2026); the page offers the
# Cancel button and the Cancelled option to the same roles (ALLOWED_CANCEL_ROLES).
PROJECT_CANCEL_ROLES = ("procurement_manager", "system_admin")
CANCELLED = "cancelled"


def _check_cancel_right(user: dict, old_status: str | None, new_status: str | None) -> None:
    touches = new_status is not None and new_status != old_status and CANCELLED in (old_status, new_status)
    if touches and user.get("role") not in PROJECT_CANCEL_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only a Procurement Manager or System Admin can cancel a project or reopen a cancelled one.",
        )


@router.get("", response_model=list[ProjectResponse])
async def list_projects(
    db: SessionDep,
    _: CurrentUserPayload,
    status: str | None = Query(default=None),
    search: str | None = Query(default=None),
):
    return await project_crud.get_all(db, status=status, search=search)


@router.post("", response_model=ProjectResponse, status_code=201)
async def create_project(body: ProjectCreate, db: SessionDep, user: WriteDep):
    _check_cancel_right(user, None, body.status)
    if await project_crud.get_by_code(db, body.code):
        raise HTTPException(status_code=409, detail="Project code already exists")
    return await project_crud.create(db, body)


@router.get("/{project_id}", response_model=ProjectResponse)
async def get_project(project_id: uuid.UUID, db: SessionDep, _: CurrentUserPayload):
    project = await project_crud.get_by_id(db, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.patch("/{project_id}", response_model=ProjectResponse)
async def update_project(project_id: uuid.UUID, body: ProjectUpdate, db: SessionDep, user: WriteDep):
    project = await project_crud.get_by_id(db, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    _check_cancel_right(user, project.status, body.status)
    return await project_crud.update(db, project, body)
