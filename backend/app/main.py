from fastapi import Depends, FastAPI

from app.api import (
    agency_reviews,
    alerts,
    auth,
    boards,
    containers,
    health,
    holds,
    kpis,
    reference,
    shipments,
    users,
)
from app.api.deps import get_current_user
from app.config import get_settings


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title=settings.app_name, version="0.1.0")
    app.include_router(health.router)
    app.include_router(auth.router)
    # Everything else needs a login, reading included. It is set here rather than
    # on each endpoint, so a new one cannot be left open by accident.
    signed_in = [Depends(get_current_user)]
    app.include_router(reference.router, dependencies=signed_in)
    app.include_router(shipments.router, dependencies=signed_in)
    app.include_router(containers.router, dependencies=signed_in)
    app.include_router(holds.router, dependencies=signed_in)
    app.include_router(agency_reviews.router, dependencies=signed_in)
    app.include_router(boards.router, dependencies=signed_in)
    app.include_router(alerts.router, dependencies=signed_in)
    app.include_router(kpis.router, dependencies=signed_in)
    app.include_router(users.router, dependencies=signed_in)
    return app


app = create_app()
