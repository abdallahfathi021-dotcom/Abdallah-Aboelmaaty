from app.models import Container, Lane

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
