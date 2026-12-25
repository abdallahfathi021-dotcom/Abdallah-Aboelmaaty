from itertools import combinations

from sqlalchemy import select

from app.lanes import container_lane, governing_lane, has_lane
from app.models import Container, Declaration, Lane, Shipment
from tests.helpers import new_container_number

LANE_SETS = [set(c) for n in range(len(Lane) + 1) for c in combinations(Lane, n)]


def add_container_per_lane_set(session) -> list[Container]:
    containers = []
    for index, lanes in enumerate(LANE_SETS):
        shipment = Shipment(bill_of_lading=f"TESTLANEBL{index:04d}")
        shipment.declarations = [
            Declaration(number=f"TESTLANEDECL{index:04d}{lane}", lane=lane) for lane in lanes
        ]
        # An unassigned declaration never changes the lane.
        shipment.declarations.append(Declaration(number=f"TESTLANEDECL{index:04d}none"))
        container = Container(number=new_container_number(), shipment=shipment)
        session.add(container)
        containers.append(container)
    session.flush()
    return containers


def test_sql_lane_condition_agrees_with_container_lane(session):
    containers = add_container_per_lane_set(session)
    ids = [c.id for c in containers]
    for lane in Lane:
        matched = set(
            session.scalars(
                select(Container.id).where(
                    Container.id.in_(ids), has_lane(Container.shipment_id, lane)
                )
            )
        )
        expected = {c.id for c in containers if container_lane(c) is lane}
        assert matched == expected, lane


def test_sql_governing_lane_agrees_with_container_lane(session):
    containers = add_container_per_lane_set(session)
    lanes = dict(
        session.execute(
            select(Declaration.shipment_id, governing_lane())
            .where(Declaration.shipment_id.in_([c.shipment_id for c in containers]))
            .group_by(Declaration.shipment_id)
        ).all()
    )
    assert lanes == {c.shipment_id: container_lane(c) for c in containers}
