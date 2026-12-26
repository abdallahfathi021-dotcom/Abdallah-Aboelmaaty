from fastapi import FastAPI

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
from app.config import get_settings


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title=settings.app_name, version="0.1.0")
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(reference.router)
    app.include_router(shipments.router)
    app.include_router(containers.router)
    app.include_router(holds.router)
    app.include_router(agency_reviews.router)
    app.include_router(boards.router)
    app.include_router(alerts.router)
    app.include_router(kpis.router)
    app.include_router(users.router)
    return app


app = create_app()
