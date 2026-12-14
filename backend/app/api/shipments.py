from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.deps import CurrentUser, RecorderUser, SessionDep
from app.models import Declaration, Shipment, UserRole
from app.schemas import (
    DeclarationCreate,
    DeclarationLaneUpdate,
    DeclarationOut,
    ShipmentCreate,
    ShipmentOut,
)

router = APIRouter(tags=["shipments"])

RISK_DEPARTMENT = "customs_risk"


def get_shipment_or_404(session: SessionDep, shipment_id: int) -> Shipment:
    shipment = session.get(Shipment, shipment_id)
    if shipment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "shipment not found")
    return shipment


@router.post("/shipments", response_model=ShipmentOut, status_code=status.HTTP_201_CREATED)
def create_shipment(body: ShipmentCreate, session: SessionDep, user: RecorderUser) -> Shipment:
    shipment = Shipment(**body.model_dump())
    session.add(shipment)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "a shipment with this bill of lading or ACID exists"
        ) from None
    return shipment


@router.get("/shipments/{shipment_id}", response_model=ShipmentOut)
def get_shipment(shipment_id: int, session: SessionDep) -> Shipment:
    return get_shipment_or_404(session, shipment_id)


@router.post(
    "/shipments/{shipment_id}/declarations",
    response_model=DeclarationOut,
    status_code=status.HTTP_201_CREATED,
)
def create_declaration(
    shipment_id: int, body: DeclarationCreate, session: SessionDep, user: RecorderUser
) -> Declaration:
    get_shipment_or_404(session, shipment_id)
    declaration = Declaration(shipment_id=shipment_id, **body.model_dump())
    session.add(declaration)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "a declaration with this number exists"
        ) from None
    return declaration


@router.get("/shipments/{shipment_id}/declarations", response_model=list[DeclarationOut])
def list_declarations(shipment_id: int, session: SessionDep) -> list[Declaration]:
    get_shipment_or_404(session, shipment_id)
    query = select(Declaration).where(Declaration.shipment_id == shipment_id)
    return list(session.scalars(query.order_by(Declaration.id)))


@router.patch("/declarations/{declaration_id}/lane", response_model=DeclarationOut)
def set_declaration_lane(
    declaration_id: int, body: DeclarationLaneUpdate, session: SessionDep, user: CurrentUser
) -> Declaration:
    """Record the lane chosen by risk management (green, blue, yellow or red).

    Only customs risk management (or an admin) may set it, since the lane
    decides whether the container goes through inspection and X-ray.
    """
    if not (
        user.role is UserRole.ADMIN
        or (user.role is UserRole.DEPARTMENT and user.department_code == RISK_DEPARTMENT)
    ):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, f"only {RISK_DEPARTMENT} or an admin may set the lane"
        )
    declaration = session.get(Declaration, declaration_id)
    if declaration is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "declaration not found")
    declaration.lane = body.lane
    session.commit()
    return declaration
