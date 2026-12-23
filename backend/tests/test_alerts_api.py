from datetime import UTC, datetime, timedelta

from app.alert_job import run_check
from app.alerts import StoragePolicy
from tests.helpers import create_container, create_shipment, record, set_lane

T0 = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)
H = timedelta(hours=1)
D = timedelta(days=1)


def setup_alerts(client, session) -> tuple[str, str]:
    """One red container over the inspection target, one near the end of free storage."""
    shipment = create_shipment(client)
    set_lane(client, shipment["id"], "red")
    inspected = create_container(client, shipment_id=shipment["id"])["number"]
    stored = create_container(client)["number"]
    client.patch("/stages/physical_inspection", json={"target_minutes": 240})
    record(client, inspected, "physical_inspection", "enter", T0)
    record(client, stored, "discharge_and_yard", "enter", T0)
    run_check(session, T0 + 2 * D + H, StoragePolicy(free_days=3, warning_days=1))
    return inspected, stored


def test_lists_open_alerts_oldest_first(client, session):
    inspected, stored = setup_alerts(client, session)
    body = client.get("/alerts").json()
    assert [(a["container_number"], a["kind"]) for a in body] == [
        (inspected, "stage_over_target"),
        (stored, "free_storage_ending"),
    ]
    first = body[0]
    assert first["status"] == "open"
    assert first["stage_code"] == "physical_inspection"
    assert first["department_code"] == "customs_inspection"
    assert first["target_minutes"] == 240
    assert first["closed_at"] is None


def test_filter_by_department_and_kind(client, session):
    inspected, stored = setup_alerts(client, session)
    body = client.get("/alerts", params={"department": "terminal_operator"}).json()
    assert [a["container_number"] for a in body] == [stored]
    body = client.get("/alerts", params={"kind": "stage_over_target"}).json()
    assert [a["container_number"] for a in body] == [inspected]


def test_filter_by_status(client, session):
    inspected, _ = setup_alerts(client, session)
    record(client, inspected, "physical_inspection", "exit", T0 + 2 * D + 2 * H)
    run_check(session, T0 + 2 * D + 3 * H, StoragePolicy(free_days=3, warning_days=1))

    closed = client.get("/alerts", params={"status": "closed"}).json()
    assert [(a["container_number"], a["close_reason"]) for a in closed] == [
        (inspected, "left_stage")
    ]
    assert len(client.get("/alerts", params={"status": "open"}).json()) == 1
    assert len(client.get("/alerts", params={"status": "all"}).json()) == 2


def test_unknown_department_is_404_and_bad_status_is_422(client):
    assert client.get("/alerts", params={"department": "nobody"}).status_code == 404
    assert client.get("/alerts", params={"status": "pending"}).status_code == 422


def test_summary_counts_open_alerts_only(client, session):
    inspected, _ = setup_alerts(client, session)
    assert client.get("/alerts/summary").json() == {
        "open": 2,
        "stage_over_target": 1,
        "free_storage_ending": 1,
    }
    terminal = client.get("/alerts/summary", params={"department": "terminal_operator"}).json()
    assert (terminal["open"], terminal["free_storage_ending"]) == (1, 1)

    record(client, inspected, "physical_inspection", "exit", T0 + 2 * D + 2 * H)
    run_check(session, T0 + 2 * D + 3 * H, StoragePolicy(free_days=3, warning_days=1))
    assert client.get("/alerts/summary").json()["stage_over_target"] == 0


def test_summary_follows_the_same_access_rules_as_the_list(client, session, as_user, anon_client):
    setup_alerts(client, session)
    # The X-ray unit does not see that inspection is late, only its own alerts.
    xray = as_user("department", "customs_xray")
    assert xray.get("/alerts/summary").json()["open"] == 0
    other = {"department": "customs_inspection"}
    assert xray.get("/alerts/summary", params=other).status_code == 403
    inspection = as_user("department", "customs_inspection")
    assert inspection.get("/alerts/summary").json()["open"] == 1
    assert as_user("supervisor").get("/alerts/summary").json()["open"] == 2
    assert anon_client.get("/alerts/summary").status_code == 401
    assert client.get("/alerts/summary", params={"department": "nobody"}).status_code == 404
