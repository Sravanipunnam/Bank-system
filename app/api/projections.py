from fastapi import APIRouter

from app.db.connection import get_pool
from app.projections.projector import ProjectionService
from app.services.event_store import EventStore

router = APIRouter(prefix="/api/projections", tags=["projections"])


@router.post("/rebuild", status_code=202)
async def rebuild_projections():
    pool = await get_pool()
    event_store = EventStore(pool)
    projector = ProjectionService(pool)

    all_events = await event_store.get_all_events_ordered()
    await projector.rebuild_all(all_events)

    return {"message": "Projection rebuild initiated."}


@router.get("/status")
async def projection_status():
    pool = await get_pool()
    projector = ProjectionService(pool)
    return await projector.get_status()
