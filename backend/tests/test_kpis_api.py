"""KPI report endpoints, against the database. All containers are synthetic."""

import csv
import io
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update

from app.models import Container, Stage, StageEvent
from tests.helpers import create_container, create_shipment, record, set_lane

# 1 March 2026, 10:00 at the port (Cairo, UTC+2).
T0 = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)
PERIOD = {"start": "2026-03-01", "end": "2026-03-07"}


def at(hours: float) -> datetime:
    return T0 + timedelta(hours=hours)


def ok(response) -> None:
    assert response.status_code == 201, response.text


def container(client, lane: str | None) -> str:
    shipment = create_shipment(client)
    if lane is not None:
        set_lane(client, shipment["id"], lane)
    return create_container(client, shipment_id=shipment["id"])["number"]


def through(client, number: str, stage: str, enter: float, exit: float | None = None) -> None:
    ok(record(client, number, stage, "enter", at(enter)))
    if exit is not None:
        ok(record(client, number, stage, "exit", at(exit)))


def red_path(client, inspection_hours: float = 4) -> str:
    """Discharge, inspection, then X-ray (Damietta's order), release and gate-out."""
    number = container(client, "red")
    i = inspection_hours
    through(client, number, "discharge_and_yard", 0, 10)
    through(client, number, "physical_inspection", 12, 12 + i)
    through(client, number, "xray_queue", 13 + i, 13 + i)
    through(client, number, "xray_scan", 13 + i, 14 + i)
    through(client, number, "customs_release", 20, 22)
    through(client, number, "gate_out", 30, 31)
    return number


def green_path(client) -> str:
    number = container(client, "green")
    through(client, number, "discharge_and_yard", 0, 5)
    through(client, number, "customs_release", 6, 7)
    through(client, number, "gate_out", 8, 9)
    return number


def report(client, **params) -> dict:
    response = client.get("/kpis/release-times", params=PERIOD | params)
    assert response.status_code == 200, response.text
    return response.json()


def stage(result: dict, code: str) -> dict:
    return next(s for s in result["stages"] if s["stage_code"] == code)


def department(result: dict, code: str) -> dict:
    return next(d for d in result["departments"] if d["department_code"] == code)


def test_empty_period(client):
    result = report(client)
    assert result["total_release"] == {"count": 0, "median_seconds": None, "p90_seconds": None}
    assert result["timezone"] == "Africa/Cairo"
    assert [s["stage_code"] for s in result["stages"]][:2] == [
        "pre_registration",
        "pre_arrival_declaration",
    ]
    assert len(result["stages"]) == 14
    assert result["lanes"] == []


def test_release_times_by_stage_department_and_lane(client):
    red_path(client, inspection_hours=2)
    red_path(client, inspection_hours=6)
    green_path(client)

    result = report(client)
    assert result["total_release"]["count"] == 3
    # Totals: 31h, 31h, 9h.
    assert result["total_release"]["median_seconds"] == 31 * 3600
    assert result["post_release"]["median_seconds"] == 9 * 3600

    inspection = stage(result, "physical_inspection")
    assert inspection["department_code"] == "customs_inspection"
    assert inspection["visits"]["count"] == 2
    assert inspection["visits"]["median_seconds"] == 4 * 3600
    assert stage(result, "xray_scan")["visits"]["median_seconds"] == 3600
    # A queue visit and a scan visit for each of the two containers.
    assert department(result, "customs_xray")["visits"]["count"] == 4

    lanes = {k["lane"]: k for k in result["lanes"]}
    assert [k["lane"] for k in result["lanes"]] == ["green", "red"]
    assert lanes["red"]["containers"] == 2
    assert lanes["red"]["share"] == round(2 / 3, 4)
    assert lanes["green"]["total_release"]["median_seconds"] == 9 * 3600

    only_red = report(client, lane="red")
    assert only_red["lane"] == "red"
    assert only_red["total_release"]["count"] == 2


def test_customs_release_starts_at_the_lodged_declaration(client):
    shipment = create_shipment(client)
    declaration = client.post(
        f"/shipments/{shipment['id']}/declarations",
        json={"number": "TESTKPIDECL1", "lodged_at": at(-24).isoformat()},
    )
    assert declaration.status_code == 201, declaration.text
    number = create_container(client, shipment_id=shipment["id"])["number"]
    through(client, number, "customs_release", 20, 22)

    result = report(client)
    assert result["customs_release"]["count"] == 1
    assert result["customs_release"]["median_seconds"] == 46 * 3600


def test_period_is_in_port_days(client):
    red_path(client)  # gate-out on 2 March, 17:00 Cairo
    assert report(client, start="2026-03-02", end="2026-03-02")["total_release"]["count"] == 1
    assert report(client, start="2026-03-03", end="2026-03-09")["total_release"]["count"] == 0


def test_over_target_now(client, session):
    session.execute(
        update(Stage).where(Stage.code == "physical_inspection").values(target_minutes=360)
    )
    waiting = container(client, "red")
    through(client, waiting, "physical_inspection", 0)  # still in inspection since T0

    result = report(client)
    assert result["over_target_now"] == 1
    assert stage(result, "physical_inspection")["over_target_now"] == 1
    assert stage(result, "physical_inspection")["target_minutes"] == 360
    assert department(result, "customs_inspection")["over_target_now"] == 1
    assert stage(result, "xray_scan")["over_target_now"] == 0
    assert report(client, lane="green")["over_target_now"] == 0


def test_invalid_periods_are_refused(client):
    response = client.get(
        "/kpis/release-times", params={"start": "2026-03-07", "end": "2026-03-01"}
    )
    assert response.status_code == 422
    response = client.get(
        "/kpis/release-times", params={"start": "2025-01-01", "end": "2026-03-01"}
    )
    assert response.status_code == 422


def test_default_period_is_the_last_seven_days(client):
    result = client.get("/kpis/release-times").json()
    start = datetime.fromisoformat(result["start"]).date()
    end = datetime.fromisoformat(result["end"]).date()
    assert (end - start).days == 6


def test_csv_export(client):
    red_path(client)
    green_path(client)

    response = client.get("/kpis/release-times.csv", params=PERIOD)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    assert "release-times_2026-03-01_2026-03-07.csv" in response.headers["content-disposition"]

    rows = list(csv.DictReader(io.StringIO(response.text)))
    by_key = {(r["measure"], r["group"]): r for r in rows}
    total = by_key[("total_release", "all")]
    assert total["count"] == "2"
    assert total["median_hours"] == "20.000"
    assert by_key[("stage", "xray_scan")]["median_hours"] == "1.000"
    assert by_key[("stage", "valuation")]["median_hours"] == ""
    assert by_key[("lane", "red")]["share"] == "0.5000"
    assert ("department", "customs_inspection") in by_key


def agency_review(client, number: str, agency: str, sampled: float, decided: float | None) -> None:
    response = client.post(
        f"/containers/{number}/agency-reviews",
        json={"agency_code": agency, "sampled_at": at(sampled).isoformat()},
    )
    ok(response)
    if decided is not None:
        response = client.post(
            f"/agency-reviews/{response.json()['id']}/decision",
            json={"decision": "accepted", "decided_at": at(decided).isoformat()},
        )
        assert response.status_code == 200, response.text


def test_time_per_regulatory_agency(client):
    first, second = container(client, "red"), container(client, "yellow")
    # In parallel on the first container: each agency has its own time.
    agency_review(client, first, "goeic", 0, 10)
    agency_review(client, first, "nfsa", 1, 49)
    agency_review(client, second, "goeic", 0, 20)
    agency_review(client, second, "nfsa", 5, None)
    # Decided after the period.
    agency_review(client, second, "veterinary_quarantine", 0, 24 * 20)

    agencies = {a["agency_code"]: a for a in report(client)["agencies"]}
    assert agencies["goeic"]["reviews"]["count"] == 2
    assert agencies["goeic"]["reviews"]["median_seconds"] == 15 * 3600
    assert agencies["goeic"]["pending_now"] == 0
    assert agencies["nfsa"]["reviews"]["median_seconds"] == 48 * 3600
    assert agencies["nfsa"]["pending_now"] == 1
    assert agencies["veterinary_quarantine"]["reviews"]["count"] == 0

    red = {a["agency_code"]: a for a in report(client, lane="red")["agencies"]}
    assert red["goeic"]["reviews"]["median_seconds"] == 10 * 3600
    assert red["nfsa"]["pending_now"] == 0

    text = client.get("/kpis/release-times.csv", params=PERIOD).text
    assert "agency,goeic,2,,15.000,19.000\n" in text
    assert "agency_pending_now,nfsa,1,,,\n" in text


def returned(client, endorsement: str, result: str, lane: str = "red") -> str:
    """A container sent back by the X-ray, whose return inspection found ``result``."""
    number = container(client, lane)
    through(client, number, "physical_inspection", 0, 1)
    through(client, number, "xray_queue", 2, 2)
    ok(record(client, number, "xray_scan", "enter", at(2)))
    papers = {"report_number": "TEST-RPT", "memo_number": "TEST-MEMO"}
    extra = papers if endorsement == "suspicion" else {}
    ok(record(client, number, "xray_scan", "exit", at(3), outcome=endorsement, **extra))
    ok(record(client, number, "physical_inspection", "enter", at(4)))
    refused = record(client, number, "physical_inspection", "exit", at(5))
    assert refused.status_code == 409
    assert "needs a result" in refused.json()["detail"]
    ok(record(client, number, "physical_inspection", "exit", at(5), outcome=result))
    return number


def test_xray_hit_rate(client, session):
    empty = {"checked": 0, "violations": 0, "rate": None, "without_result": 0}
    assert report(client)["xray_hits"] == [
        {"endorsement": "suspicion"} | empty,
        {"endorsement": "densities"} | empty,
    ]
    returned(client, "suspicion", "violation_found")
    returned(client, "suspicion", "violation_found")
    returned(client, "suspicion", "no_violation_found")
    returned(client, "densities", "no_violation_found")
    old = returned(client, "suspicion", "violation_found")
    # As recorded before a result was required: left out, not a miss.
    session.execute(
        update(StageEvent)
        .where(
            StageEvent.outcome == "violation_found",
            StageEvent.container_id
            == select(Container.id).where(Container.number == old).scalar_subquery(),
        )
        .values(outcome=None)
    )

    suspicion, densities = report(client)["xray_hits"]
    assert suspicion == {
        "endorsement": "suspicion",
        "checked": 3,
        "violations": 2,
        "rate": 0.6667,
        "without_result": 1,
    }
    assert (densities["checked"], densities["rate"]) == (1, 0)
    assert report(client, lane="green")["xray_hits"][0]["checked"] == 0

    text = client.get("/kpis/release-times.csv", params=PERIOD).text
    assert "xray_hit_rate,suspicion,3,0.6667,,\n" in text
    assert "xray_hit_rate,densities,1,0.0000,,\n" in text
    assert "xray_return_without_result,suspicion,1,,,\n" in text
