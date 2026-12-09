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
