"""Central /api/v1 router aggregating all versioned API endpoints."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1.alerts import router as alerts_router
from app.api.v1.auth import router as auth_router
from app.api.v1.cockpit import router as cockpit_router
from app.api.v1.cs import router as cs_router
from app.api.v1.health import router as health_router
from app.api.v1.inventory_orders import router as inventory_orders_router
from app.api.v1.listings import router as listings_router
from app.api.v1.live_schedules import router as live_schedules_router
from app.api.v1.ops_insight_progress import router as ops_insight_progress_router
from app.api.v1.procurement import router as procurement_router
from app.api.v1.products import router as products_router
from app.api.v1.reports import router as reports_router
from app.api.v1.risk_compliance import router as risk_compliance_router
from app.api.v1.samples import router as samples_router
from app.api.v1.suppliers import router as suppliers_router
from app.api.v1.visual_packages import router as visual_packages_router

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(health_router)
api_v1_router.include_router(auth_router)
api_v1_router.include_router(cockpit_router)
api_v1_router.include_router(alerts_router)
api_v1_router.include_router(products_router)
api_v1_router.include_router(live_schedules_router)
api_v1_router.include_router(suppliers_router)
api_v1_router.include_router(samples_router)
api_v1_router.include_router(visual_packages_router)
api_v1_router.include_router(listings_router)
api_v1_router.include_router(risk_compliance_router)
api_v1_router.include_router(inventory_orders_router)
api_v1_router.include_router(ops_insight_progress_router)
api_v1_router.include_router(procurement_router)
api_v1_router.include_router(cs_router)
api_v1_router.include_router(reports_router)
