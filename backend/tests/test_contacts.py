"""Where alerts are emailed: department mailboxes, brokers and importers.

Every address is synthetic, on domains reserved for examples.
"""

import pytest

from tests.helpers import create_shipment

BROKER = {"name": "Test Broker", "email": "broker@example.com"}


def test_admin_sets_and_clears_department_contacts(client):
    url = "/departments/customs_xray/contacts"
    assert client.get(url).json() == {
        "code": "customs_xray",
        "alert_email": None,
        "supervisor_email": None,
    }
    client.patch(url, json={"alert_email": "xray@example.com"})
    body = client.patch(url, json={"supervisor_email": "xray-lead@example.com"}).json()
    # Each change leaves the other address alone.
    assert body["alert_email"] == "xray@example.com"
    assert body["supervisor_email"] == "xray-lead@example.com"

    assert client.patch(url, json={"alert_email": None}).json()["alert_email"] is None
    audit = client.get("/audit-log", params={"entity_type": "department"}).json()
    assert [entry["changes"] for entry in audit] == [
        {"alert_email": {"old": "xray@example.com", "new": None}},
        {"supervisor_email": {"old": None, "new": "xray-lead@example.com"}},
        {"alert_email": {"old": None, "new": "xray@example.com"}},
    ]


def test_department_contacts_are_for_admins_and_not_in_the_public_list(client, as_user):
    url = "/departments/customs_xray/contacts"
    client.patch(url, json={"alert_email": "xray@example.com"})
    for user in (as_user("department", "customs_xray"), as_user("supervisor")):
        assert user.get(url).status_code == 403
        assert user.patch(url, json={"alert_email": None}).status_code == 403
    assert "example.com" not in client.get("/departments").text
    assert "example.com" not in client.get("/stages").text
    assert client.get("/departments/nobody/contacts").status_code == 404


@pytest.mark.parametrize(
    "email",
    [
        "not-an-address",
        "a@localhost",
        "two@example.com, other@example.com",
        "Name <name@example.com>",
        "x@example.com\nBcc: y@example.com",
        "x" * 65 + "@example.com",
    ],
)
def test_bad_addresses_are_refused(client, email):
    response = client.patch("/departments/customs_xray/contacts", json={"alert_email": email})
    assert response.status_code == 422


def test_broker_and_importer_of_a_shipment(client, as_user):
    shipment = create_shipment(client)
    url = f"/shipments/{shipment['id']}/contacts"
    terminal = as_user("department", "terminal_operator")
    assert terminal.put(f"{url}/broker", json=BROKER).json() == {"role": "broker"} | BROKER
    importer = {"name": "Test Importer", "email": "importer@example.com"}
    assert terminal.put(f"{url}/importer", json=importer).status_code == 200

    # Setting a role again replaces it.
    other = {"name": "Other Broker", "email": "other@example.com"}
    assert terminal.put(f"{url}/broker", json=other).json() == {"role": "broker"} | other
    assert terminal.get(url).json() == [
        {"role": "broker"} | other,
        {"role": "importer"} | importer,
    ]

    assert terminal.delete(f"{url}/broker").status_code == 204
    assert terminal.delete(f"{url}/broker").status_code == 404
    assert [c["role"] for c in terminal.get(url).json()] == ["importer"]


def test_shipment_contacts_need_a_login(client, anon_client, as_user):
    shipment = create_shipment(client)
    url = f"/shipments/{shipment['id']}/contacts"
    client.put(f"{url}/broker", json=BROKER)
    assert anon_client.get(url).status_code == 401
    assert anon_client.put(f"{url}/broker", json=BROKER).status_code == 401
    assert as_user("supervisor").put(f"{url}/broker", json=BROKER).status_code == 403
    # The shipment itself is public and does not carry them.
    assert "example.com" not in anon_client.get(f"/shipments/{shipment['id']}").text


def test_contact_of_an_unknown_shipment_or_role(client):
    assert client.put("/shipments/999999/contacts/broker", json=BROKER).status_code == 404
    shipment = create_shipment(client)
    response = client.put(f"/shipments/{shipment['id']}/contacts/friend", json=BROKER)
    assert response.status_code == 422
