from tests.helpers import create_shipment


def test_create_and_get_shipment(client):
    shipment = create_shipment(client, acid="TESTACID0001", vessel_name="MV Example")
    fetched = client.get(f"/shipments/{shipment['id']}").json()
    assert fetched["acid"] == "TESTACID0001"
    assert fetched["vessel_name"] == "MV Example"


def test_duplicate_bill_of_lading_conflicts(client):
    create_shipment(client, bill_of_lading="TESTBL-DUP")
    response = client.post("/shipments", json={"bill_of_lading": "TESTBL-DUP"})
    assert response.status_code == 409


def test_arrival_times_must_include_a_timezone(client):
    response = client.post(
        "/shipments",
        json={"bill_of_lading": "TESTBL-TZ", "expected_arrival_at": "2026-01-01T10:00:00"},
    )
    assert response.status_code == 422


def test_unknown_shipment_is_404(client):
    assert client.get("/shipments/999999").status_code == 404


def test_declaration_lifecycle(client):
    shipment = create_shipment(client)
    response = client.post(
        f"/shipments/{shipment['id']}/declarations",
        json={
            "number": "TESTDECL-1",
            "hs_code": "8471.30",
            "declared_value": "1500.00",
            "currency": "USD",
        },
    )
    assert response.status_code == 201, response.text
    declaration = response.json()
    assert declaration["lane"] is None

    response = client.patch(f"/declarations/{declaration['id']}/lane", json={"lane": "red"})
    assert response.status_code == 200
    assert response.json()["lane"] == "red"

    listed = client.get(f"/shipments/{shipment['id']}/declarations").json()
    assert [d["number"] for d in listed] == ["TESTDECL-1"]


def test_unknown_lane_is_rejected(client):
    shipment = create_shipment(client)
    declaration = client.post(
        f"/shipments/{shipment['id']}/declarations", json={"number": "TESTDECL-2"}
    ).json()
    response = client.patch(f"/declarations/{declaration['id']}/lane", json={"lane": "purple"})
    assert response.status_code == 422


def test_negative_declared_value_is_rejected(client):
    shipment = create_shipment(client)
    response = client.post(
        f"/shipments/{shipment['id']}/declarations",
        json={"number": "TESTDECL-3", "declared_value": "-1"},
    )
    assert response.status_code == 422
