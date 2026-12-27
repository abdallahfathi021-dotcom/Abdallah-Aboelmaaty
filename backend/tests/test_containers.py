import pytest

from app.container_number import check_digit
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


def numbered(client, first_ten: str) -> str:
    """Register a container with these first 10 characters."""
    return create_container(client, number=first_ten + str(check_digit(first_ten)))["number"]


def search(client, q: str, **params) -> list[str]:
    response = client.get("/containers", params={"q": q} | params)
    assert response.status_code == 200, response.text
    return [c["number"] for c in response.json()]


def test_search_by_any_part_of_the_number(client):
    number = numbered(client, "ZZQU731946")
    numbered(client, "ZZYU250000")
    assert search(client, number[-5:]) == [number]  # the last digits
    assert search(client, "731946") == [number]  # the serial without its check digit
    assert search(client, "ZZQU") == [number]  # the owner code
    assert search(client, number) == [number]
    assert search(client, "999999") == []


def test_search_ignores_case_spaces_and_dashes(client):
    number = numbered(client, "ZZQU731946")
    assert search(client, " zzqu 731-9 ") == [number]


def test_search_lists_numbers_ending_with_the_part_first(client):
    ending = numbered(client, "ZZYU555731")
    part = ending[-4:]
    inside = [numbered(client, f"ZZ{letter}U{part}00") for letter in "BA"]
    assert search(client, part) == [ending, *sorted(inside)]
    assert search(client, part, limit=1) == [ending]
    assert search(client, part, limit=2, offset=1) == sorted(inside)


def test_search_within_a_shipment(client):
    shipment = create_shipment(client)
    mine = create_container(client, shipment_id=shipment["id"])["number"]
    create_container(client)
    assert search(client, "ZZZU", shipment_id=shipment["id"]) == [mine]


@pytest.mark.parametrize("q", ["", "12", "1 - 2", "123456789012", "12%", "1_3", "١٢٣٤"])
def test_search_refuses_what_cannot_be_part_of_a_number(client, q):
    response = client.get("/containers", params={"q": q})
    assert response.status_code == 422
    assert "3 to 11 letters or digits" in response.json()["detail"]
