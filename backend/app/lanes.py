from sqlalchemy import ColumnElement, and_, select

from app.models import Container, Declaration, Lane

# When a shipment has several declarations, the strictest lane governs.
_STRICTNESS = [Lane.RED, Lane.YELLOW, Lane.BLUE, Lane.GREEN]


def container_lane(container: Container) -> Lane | None:
    """The lane that applies to a container, or None if not yet assigned."""
    if container.shipment is None:
        return None
    lanes = {d.lane for d in container.shipment.declarations if d.lane is not None}
    for lane in _STRICTNESS:
        if lane in lanes:
            return lane
    return None


def has_lane(shipment_id: ColumnElement[int], lane: Lane) -> ColumnElement[bool]:
    """SQL condition: the shipment's governing lane is ``lane``.

    The SQL counterpart of :func:`container_lane`: the shipment has a
    declaration in ``lane`` and none in a stricter lane.
    """
    stricter = _STRICTNESS[: _STRICTNESS.index(lane)]

    def any_declaration(lanes: list[Lane]) -> ColumnElement[bool]:
        return (
            select(Declaration.id)
            .where(Declaration.shipment_id == shipment_id, Declaration.lane.in_(lanes))
            .exists()
        )

    if not stricter:
        return any_declaration([lane])
    return and_(any_declaration([lane]), ~any_declaration(stricter))
