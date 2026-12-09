from tests.helpers import create_container, create_shipment, new_container_number


def test_register_container_on_a_shipment(client):
    shipment = create_shipment(client)
    container = create_container(client, shipment_id=shipment["id"], seal_number="SEAL-1")
    assert container["shipment_id"] == shipment["id"]
    assert client.get(f"/containers/{container['number']}").json()["seal_number"] == "SEAL-1"


def test_container_number_is_normalized(client):
    number = new_container_number()
    typed = f"{number[:4].lower()} {number[4:10]}-{number[10]}"
    response = client.post("/containers", json={"number": typed})
    assert response.status_code == 201
    assert response.json()["number"] == number
    # Lookups normalize too.
    assert client.get(f"/containers/{typed}").status_code == 200


def test_invalid_check_digit_is_rejected(client):
    number = new_container_number()
    wrong = number[:10] + str((int(number[10]) + 1) % 10)
    response = client.post("/containers", json={"number": wrong})
    assert response.status_code == 422


def test_duplicate_container_conflicts(client):
    container = create_container(client)
    response = client.post("/containers", json={"number": container["number"]})
    assert response.status_code == 409


def test_container_on_unknown_shipment_is_rejected(client):
    response = client.post(
        "/containers", json={"number": new_container_number(), "shipment_id": 999999}
    )
    assert response.status_code == 422


def test_list_containers_by_shipment(client):
    shipment = create_shipment(client)
    mine = {create_container(client, shipment_id=shipment["id"])["number"] for _ in range(3)}
    create_container(client)  # on no shipment
    listed = client.get("/containers", params={"shipment_id": shipment["id"]}).json()
    assert {c["number"] for c in listed} == mine


def test_unknown_container_is_404(client):
    assert client.get(f"/containers/{new_container_number()}").status_code == 404
