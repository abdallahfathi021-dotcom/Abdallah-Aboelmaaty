"""Regulatory agency reviews: samples, decisions and what they do to release.

All containers are synthetic.
"""

from datetime import UTC, datetime, timedelta

import pytest

from tests.helpers import create_container, create_shipment, record, set_lane

T0 = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)


def at(h: float) -> datetime:
    return T0 + timedelta(hours=h)


def ok(response):
    assert response.is_success, response.text
    return response.json()


def sample(client, number: str, agency: str, h: float, **extra):
    body = {"agency_code": agency, "sampled_at": at(h).isoformat()} | extra
    return client.post(f"/containers/{number}/agency-reviews", json=body)


def decide(client, review_id: int, decision: str, h: float, **extra):
    body = {"decision": decision, "decided_at": at(h).isoformat()} | extra
    return client.post(f"/agency-reviews/{review_id}/decision", json=body)


def release(client, number: str, h: float):
    return record(client, number, "customs_release", "enter", at(h))


@pytest.fixture
def number(client) -> str:
    """A yellow-lane container."""
    shipment = create_shipment(client)
    set_lane(client, shipment["id"], "yellow")
    return create_container(client, shipment_id=shipment["id"])["number"]


def test_agencies_of_the_study(client):
    agencies = {a["code"]: a for a in ok(client.get("/agencies"))}
    assert list(agencies) == [
        "goeic",
        "nfsa",
        "agricultural_quarantine",
        "veterinary_quarantine",
        "drug_authority",
    ]
    assert agencies["agricultural_quarantine"]["name_ar"] == "الحجر الزراعي"


def test_sample_then_decision(client, number):
    review = ok(sample(client, number, "nfsa", 1, notes="Sample bag TEST-1"))
    assert review["status"] == "pending"
    assert review["agency"]["code"] == "nfsa"
    assert review["decided_at"] is None
    assert review["sampled_by"] and review["decided_by"] is None

    review = ok(decide(client, review["id"], "accepted", 20, notes="Lab result clean"))
    assert review["status"] == "accepted"
    assert datetime.fromisoformat(review["decided_at"]) == at(20)
    assert review["decided_by"] == review["sampled_by"]
    assert review["notes"] == "Sample bag TEST-1\nLab result clean"
    assert ok(client.get(f"/containers/{number}/agency-reviews")) == [review]


def test_agencies_review_in_parallel_and_release_waits_for_all(client, number):
    goeic = ok(sample(client, number, "goeic", 1))
    nfsa = ok(sample(client, number, "nfsa", 2))

    refused = release(client, number, 3)
    assert refused.status_code == 409
    assert refused.json()["detail"].endswith("regulatory agency: goeic, nfsa")

    ok(decide(client, nfsa["id"], "accepted", 10))
    refused = release(client, number, 11)
    assert refused.status_code == 409
    assert refused.json()["detail"].endswith("regulatory agency: goeic")

    ok(decide(client, goeic["id"], "accepted", 12))
    ok(release(client, number, 13))


def test_only_release_waits_for_the_agencies(client, number):
    ok(sample(client, number, "goeic", 1))
    # Valuation can go on in parallel, as the study recommends.
    ok(record(client, number, "valuation", "enter", at(2)))
    ok(record(client, number, "valuation", "exit", at(3)))


def test_container_without_agency_reviews_can_be_released(client, number):
    ok(release(client, number, 3))


def test_rejection_blocks_release_until_a_new_sample_is_accepted(client, number):
    first = ok(sample(client, number, "nfsa", 1))
    ok(decide(client, first["id"], "rejected", 10))
    refused = release(client, number, 11)
    assert refused.status_code == 409
    assert refused.json()["detail"] == "rejected by regulatory agency: nfsa"

    assert sample(client, number, "nfsa", 9).status_code == 409  # before the last decision
    second = ok(sample(client, number, "nfsa", 12))
    assert "waiting" in release(client, number, 13).json()["detail"]
    ok(decide(client, second["id"], "accepted", 20))
    ok(release(client, number, 21))
    statuses = [r["status"] for r in ok(client.get(f"/containers/{number}/agency-reviews"))]
    assert statuses == ["rejected", "accepted"]


def test_sample_can_be_drawn_during_physical_inspection(client):
    shipment = create_shipment(client)
    set_lane(client, shipment["id"], "red")
    number = create_container(client, shipment_id=shipment["id"])["number"]
    ok(record(client, number, "physical_inspection", "enter", at(0)))
    ok(sample(client, number, "goeic", 1))


def test_one_pending_review_per_agency(client, number):
    ok(sample(client, number, "goeic", 1))
    assert sample(client, number, "goeic", 2).status_code == 409


def test_a_decision_is_final(client, number):
    review = ok(sample(client, number, "goeic", 1))
    ok(decide(client, review["id"], "accepted", 2))
    assert decide(client, review["id"], "rejected", 3).status_code == 409


def test_times_have_to_make_sense(client, number):
    tomorrow = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    assert sample(client, number, "goeic", 0, sampled_at=tomorrow).status_code == 409
    review = ok(sample(client, number, "goeic", 5))
    assert decide(client, review["id"], "accepted", 4).status_code == 409
    assert decide(client, review["id"], "accepted", 0, decided_at=tomorrow).status_code == 409


def test_no_sample_after_the_container_went_to_release(client, number):
    ok(release(client, number, 10))
    assert sample(client, number, "goeic", 11).status_code == 409
    # Recorded late, but drawn before: the history can still be completed.
    ok(sample(client, number, "goeic", 5))


def test_unknown_agency_container_and_review(client, number):
    assert sample(client, number, "nobody", 1).status_code == 422
    assert sample(client, "ZZZU0000000", "goeic", 1).status_code == 404
    assert decide(client, 0, "accepted", 1).status_code == 404
    assert client.get("/agency-reviews", params={"agency": "nobody"}).status_code == 404


def test_list_of_pending_reviews(client, number):
    goeic = ok(sample(client, number, "goeic", 2))
    nfsa = ok(sample(client, number, "nfsa", 1))

    def ids(**params):
        return [r["id"] for r in ok(client.get("/agency-reviews", params=params))]

    assert ids() == [nfsa["id"], goeic["id"]]  # oldest sample first
    assert ids(agency="goeic") == [goeic["id"]]
    ok(decide(client, nfsa["id"], "accepted", 3))
    assert ids() == [goeic["id"]]
    assert ids(status="decided") == [nfsa["id"]]
    assert ids(status="all") == [nfsa["id"], goeic["id"]]


def test_who_may_record_reviews(client, number, as_user, anon_client):
    agencies = as_user("department", "regulatory_agencies")
    review = ok(sample(agencies, number, "goeic", 1))
    for other in (as_user("department", "customs_inspection"), as_user("supervisor")):
        assert sample(other, number, "nfsa", 1).status_code == 403
        assert decide(other, review["id"], "accepted", 2).status_code == 403
    assert sample(anon_client, number, "nfsa", 1).status_code == 401
    ok(decide(agencies, review["id"], "accepted", 2))


def test_timeline_lists_the_reviews(client, number):
    assert ok(client.get(f"/containers/{number}/timeline"))["agency_reviews"] == []
    ok(sample(client, number, "goeic", 1))
    (review,) = ok(client.get(f"/containers/{number}/timeline"))["agency_reviews"]
    assert (review["agency"]["code"], review["status"]) == ("goeic", "pending")
