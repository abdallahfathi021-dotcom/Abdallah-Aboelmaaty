from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from app.api.deps import CurrentUser, RecorderUser, SessionDep
from app.models import ContactRole, Declaration, Shipment, ShipmentContact, UserRole
from app.schemas import (
    DeclarationCreate,
    DeclarationLaneUpdate,
    DeclarationOut,
    ShipmentContactIn,
    ShipmentContactOut,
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


@router.get("/shipments/{shipment_id}/contacts", response_model=list[ShipmentContactOut])
def list_shipment_contacts(
    shipment_id: int, session: SessionDep, user: CurrentUser
) -> list[ShipmentContact]:
    """The shipment's broker and importer. Unlike the shipment, needs a login."""
    get_shipment_or_404(session, shipment_id)
    query = select(ShipmentContact).where(ShipmentContact.shipment_id == shipment_id)
    return list(session.scalars(query.order_by(ShipmentContact.role)))


@router.put("/shipments/{shipment_id}/contacts/{role}", response_model=ShipmentContactOut)
def set_shipment_contact(
    shipment_id: int,
    role: ContactRole,
    body: ShipmentContactIn,
    session: SessionDep,
    user: RecorderUser,
) -> ShipmentContact:
    """Record or replace the broker or importer to warn before free storage ends."""
    get_shipment_or_404(session, shipment_id)
    values = body.model_dump()
    contact = session.scalars(
        insert(ShipmentContact)
        .values(shipment_id=shipment_id, role=role, **values)
        .on_conflict_do_update(index_elements=["shipment_id", "role"], set_=values)
        .returning(ShipmentContact),
        execution_options={"populate_existing": True},
    ).one()
    session.commit()
    return contact


@router.delete("/shipments/{shipment_id}/contacts/{role}", status_code=status.HTTP_204_NO_CONTENT)
def delete_shipment_contact(
    shipment_id: int, role: ContactRole, session: SessionDep, user: RecorderUser
) -> Response:
    """Delete a contact for good. An alert email still waiting for them is not sent."""
    contact = session.scalar(
        select(ShipmentContact).where(
            ShipmentContact.shipment_id == shipment_id, ShipmentContact.role == role
        )
    )
    if contact is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "contact not found")
    session.delete(contact)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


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
