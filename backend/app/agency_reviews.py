"""Regulatory agency reviews: a sample, then a decision, per agency.

The agencies (GOEIC, food safety, quarantines, ...) work in parallel inside
the ``agency_review`` stage. A sample may be drawn before that stage starts,
for example while the container is open for physical inspection, which the
study recommends. Customs release waits until every agency that drew a sample
has decided, and is refused while an agency's latest decision is a rejection.
"""

from collections.abc import Iterable
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    Agency,
    AgencyDecision,
    AgencyReview,
    Container,
    EventType,
    Stage,
    StageEvent,
    User,
)
from app.transitions import MAX_CLOCK_SKEW, RELEASE_STAGE


class AgencyReviewError(ValueError):
    """The review cannot be recorded this way."""


def container_reviews(session: Session, container_id: int) -> list[AgencyReview]:
    """Every review of a container, in the order the samples were drawn."""
    query = (
        select(AgencyReview)
        .where(AgencyReview.container_id == container_id)
        .options(
            selectinload(AgencyReview.container),
            selectinload(AgencyReview.agency),
            selectinload(AgencyReview.sampled_by),
            selectinload(AgencyReview.decided_by),
        )
        .order_by(AgencyReview.sampled_at, AgencyReview.id)
    )
    return list(session.scalars(query))


def release_blocker(reviews: Iterable[AgencyReview]) -> str | None:
    """Why the agencies do not let the container be released yet, or None.

    ``reviews`` are all reviews of one container, in sampling order. Only the
    latest one of each agency counts, so a rejection can be followed by a new
    sample that is accepted.
    """
    latest = {review.agency.code: review for review in reviews}
    rejected = [c for c, r in latest.items() if r.decision is AgencyDecision.REJECTED]
    if rejected:
        return f"rejected by regulatory agency: {', '.join(sorted(rejected))}"
    pending = [c for c, r in latest.items() if r.is_pending]
    if pending:
        return f"waiting for the decision of regulatory agency: {', '.join(sorted(pending))}"
    return None


def record_sample(
    session: Session,
    container: Container,
    agency: Agency,
    *,
    sampled_at: datetime,
    notes: str | None,
    user: User,
    now: datetime,
) -> AgencyReview:
    """Start ``agency``'s review of ``container``. The caller holds its row lock."""
    if sampled_at > now + MAX_CLOCK_SKEW:
        raise AgencyReviewError("sampling time is in the future")
    released_at = session.scalar(
        select(StageEvent.occurred_at)
        .join(Stage, StageEvent.stage_id == Stage.id)
        .where(
            StageEvent.container_id == container.id,
            StageEvent.event_type == EventType.ENTER,
            Stage.code == RELEASE_STAGE,
        )
        .order_by(StageEvent.occurred_at)
        .limit(1)
    )
    if released_at is not None and sampled_at > released_at:
        raise AgencyReviewError("container has already gone to customs release")
    previous = [r for r in container_reviews(session, container.id) if r.agency_id == agency.id]
    if any(r.is_pending for r in previous):
        raise AgencyReviewError("this agency has already sampled the container and not decided yet")
    if any(r.decided_at > sampled_at for r in previous):
        raise AgencyReviewError("sampling time is earlier than this agency's last decision")
    review = AgencyReview(
        container=container, agency=agency, sampled_at=sampled_at, notes=notes, sampled_by=user
    )
    session.add(review)
    return review


def record_decision(
    review: AgencyReview,
    *,
    decision: AgencyDecision,
    decided_at: datetime,
    notes: str | None,
    user: User,
    now: datetime,
) -> None:
    """End a pending review with the agency's decision."""
    if not review.is_pending:
        raise AgencyReviewError("this review has already been decided")
    if decided_at > now + MAX_CLOCK_SKEW:
        raise AgencyReviewError("decision time is in the future")
    if decided_at < review.sampled_at:
        raise AgencyReviewError("decision is earlier than the sample")
    review.decision = decision
    review.decided_at = decided_at
    review.decided_by = user
    if notes is not None:
        # Keep what was noted with the sample.
        review.notes = f"{review.notes}\n{notes}" if review.notes else notes
