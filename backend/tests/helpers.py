"""Small builders for synthetic test data. Nothing here is real cargo."""

import itertools

from app.container_number import check_digit

_serials = itertools.count(1)


def new_container_number(owner: str = "ZZZU") -> str:
    prefix = f"{owner}{next(_serials):06d}"
    return prefix + str(check_digit(prefix))


def create_shipment(client, **overrides) -> dict:
    serial = next(_serials)
    body = {"bill_of_lading": f"TESTBL{serial:06d}", "vessel_name": "MV Synthetic"} | overrides
    response = client.post("/shipments", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def create_container(client, **overrides) -> dict:
    body = {"number": new_container_number(), "size_type": "45G1", "package_count": 10}
    response = client.post("/containers", json=body | overrides)
    assert response.status_code == 201, response.text
    return response.json()


def record(client, number: str, stage: str, event_type: str, at, **extra):
    """Record a stage event.

    An X-ray exit needs an endorsement; tests that do not care about it get a
    clean image ("no_notes"). Pass ``outcome=None`` to send none.
    """
    body = {"stage_code": stage, "event_type": event_type, "occurred_at": at.isoformat()}
    if stage == "xray_scan" and event_type == "exit":
        body["outcome"] = "no_notes"
    return client.post(f"/containers/{number}/events", json=body | extra)


def start_scan(client, number: str, at, *, queued_at=None):
    """Queue for X-ray (at the same moment unless ``queued_at``) and start the scan."""
    queued = record(client, number, "xray_queue", "enter", queued_at or at)
    assert queued.status_code == 201, queued.text
    return record(client, number, "xray_scan", "enter", at)


def set_lane(client, shipment_id: int, lane: str) -> None:
    serial = next(_serials)
    declaration = client.post(
        f"/shipments/{shipment_id}/declarations", json={"number": f"TESTDECL{serial:06d}"}
    ).json()
    response = client.patch(f"/declarations/{declaration['id']}/lane", json={"lane": lane})
    assert response.status_code == 200, response.text
