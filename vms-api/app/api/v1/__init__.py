from fastapi import APIRouter

from app.api.v1 import (
    admin, area_rules, audit, badge, check_in, dashboard, features, health, health_decl, invitations,
    public, reports, visitors, visits,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(visitors.router)
api_router.include_router(visits.router)
api_router.include_router(badge.visit_badge_router)
api_router.include_router(badge.template_router)
api_router.include_router(dashboard.router)
api_router.include_router(audit.router)
api_router.include_router(health_decl.visit_health_router)
api_router.include_router(health_decl.template_router)
api_router.include_router(health_decl.declarations_router)
api_router.include_router(admin.router)
api_router.include_router(reports.router)
api_router.include_router(area_rules.router)
api_router.include_router(features.router)
api_router.include_router(invitations.router)
api_router.include_router(check_in.router)
# No login: the registration form (app/api/v1/public.py) and the visitor's
# own QR code page (app/api/v1/check_in.py) only.
api_router.include_router(public.router)
api_router.include_router(check_in.public_router)
