from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app import container_number
from app.api.deps import SessionDep
from app.models import Container, Shipment
from app.schemas import ContainerCreate, ContainerOut

router = APIRouter(tags=["containers"])


def get_container_or_404(session: SessionDep, number: str) -> Container:
    number = container_number.normalize(number)
    container = session.scalar(select(Container).where(Container.number == number))
    if container is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "container not found")
    return container


@router.post("/containers", response_model=ContainerOut, status_code=status.HTTP_201_CREATED)
def create_container(body: ContainerCreate, session: SessionDep) -> Container:
    if body.shipment_id is not None and session.get(Shipment, body.shipment_id) is None:
        raise HTTPException(422, "shipment does not exist")
    container = Container(**body.model_dump())
    session.add(container)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "container already registered") from None
    return container


@router.get("/containers", response_model=list[ContainerOut])
def list_containers(
    session: SessionDep,
    shipment_id: int | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[Container]:
    query = select(Container).order_by(Container.id).limit(limit).offset(offset)
    if shipment_id is not None:
        query = query.where(Container.shipment_id == shipment_id)
    return list(session.scalars(query))


@router.get("/containers/{number}", response_model=ContainerOut)
def get_container(number: str, session: SessionDep) -> Container:
    return get_container_or_404(session, number)
