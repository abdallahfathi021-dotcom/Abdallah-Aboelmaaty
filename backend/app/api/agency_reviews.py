from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.agency_reviews import (
    AgencyReviewError,
    container_reviews,
    record_decision,
    record_sample,
)
from app.api.containers import get_container_or_404
from app.api.deps import AgencyRecorder, SessionDep
from app.models import Agency, AgencyReview, Container
from app.schemas import AgencyDecisionCreate, AgencyOut, AgencyReviewCreate, AgencyReviewOut

router = APIRouter(tags=["agency reviews"])


@router.get("/agencies", response_model=list[AgencyOut])
def list_agencies(session: SessionDep) -> list[Agency]:
    return list(session.scalars(select(Agency).order_by(Agency.id)))


@router.get("/agency-reviews", response_model=list[AgencyReviewOut])
def list_reviews(
    session: SessionDep,
    status_: Literal["pending", "decided", "all"] = Query(default="pending", alias="status"),
    agency: str | None = Query(default=None, description="Agency code"),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> list[AgencyReview]:
    """Reviews across all containers, oldest sample first. Pending ones by default."""
    query = (
        select(AgencyReview)
        .options(
            selectinload(AgencyReview.container),
            selectinload(AgencyReview.agency),
            selectinload(AgencyReview.sampled_by),
            selectinload(AgencyReview.decided_by),
        )
        .order_by(AgencyReview.sampled_at, AgencyReview.id)
    )
    if status_ == "pending":
        query = query.where(AgencyReview.decided_at.is_(None))
    elif status_ == "decided":
        query = query.where(AgencyReview.decided_at.is_not(None))
    if agency is not None:
        agency_id = session.scalar(select(Agency.id).where(Agency.code == agency))
        if agency_id is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "agency not found")
        query = query.where(AgencyReview.agency_id == agency_id)
    return list(session.scalars(query.limit(limit).offset(offset)))


@router.get("/containers/{number}/agency-reviews", response_model=list[AgencyReviewOut])
def list_container_reviews(number: str, session: SessionDep) -> list[AgencyReview]:
    """Every agency review of a container, oldest sample first."""
    return container_reviews(session, get_container_or_404(session, number).id)


@router.post(
    "/containers/{number}/agency-reviews",
    response_model=AgencyReviewOut,
    status_code=status.HTTP_201_CREATED,
)
def draw_sample(
    number: str, body: AgencyReviewCreate, session: SessionDep, user: AgencyRecorder
) -> AgencyReview:
    """Record that an agency drew its sample, which starts its review.

    Agencies review in parallel, and may sample before the container enters
    ``agency_review``, for example during physical inspection. Customs release
    is refused until each of them has decided.
    """
    container = get_container_or_404(session, number)
    # The same lock as recording a stage event, so that a sample and the
    # entry into release cannot pass each other's checks.
    session.execute(select(Container.id).where(Container.id == container.id).with_for_update())
    agency = session.scalar(select(Agency).where(Agency.code == body.agency_code))
    if agency is None:
        raise HTTPException(422, f"unknown agency '{body.agency_code}'")
    try:
        review = record_sample(
            session,
            container,
            agency,
            sampled_at=body.sampled_at,
            notes=body.notes,
            user=user,
            now=datetime.now(UTC),
        )
    except AgencyReviewError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
    session.commit()
    session.refresh(review)
    return review


@router.post("/agency-reviews/{review_id}/decision", response_model=AgencyReviewOut)
def decide(
    review_id: int, body: AgencyDecisionCreate, session: SessionDep, user: AgencyRecorder
) -> AgencyReview:
    """Record the agency's decision, which ends its review."""
    review = session.scalar(
        select(AgencyReview).where(AgencyReview.id == review_id).with_for_update()
    )
    if review is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "agency review not found")
    try:
        record_decision(
            review,
            decision=body.decision,
            decided_at=body.decided_at,
            notes=body.notes,
            user=user,
            now=datetime.now(UTC),
        )
    except AgencyReviewError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
    session.commit()
    session.refresh(review)
    return review
