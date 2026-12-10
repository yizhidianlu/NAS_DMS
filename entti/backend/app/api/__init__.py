from fastapi import APIRouter

from . import cases, meta, missing, stats, videos, portal, schedule_drafts, dashboard

api_router = APIRouter()
api_router.include_router(schedule_drafts.router, tags=['schedule drafts'])
api_router.include_router(meta.router, tags=["meta"])
api_router.include_router(portal.router, tags=['portal'])
api_router.include_router(missing.router, tags=["missing"])
api_router.include_router(cases.router, prefix="/cases", tags=["cases"])
api_router.include_router(videos.router, tags=["videos"])
api_router.include_router(dashboard.router, prefix="/stats", tags=["stats"])
api_router.include_router(stats.router, prefix="/stats", tags=["stats"])

__all__ = ["api_router"]
