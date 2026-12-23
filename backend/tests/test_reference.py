def test_stages_follow_the_damietta_order(client):
    stages = client.get("/stages").json()
    assert [s["sequence"] for s in stages] == list(range(1, 15))
    codes = [s["code"] for s in stages]
    # At Damietta the physical inspection comes before the X-ray queue and scan.
    at = codes.index("physical_inspection")
    assert codes[at : at + 3] == ["physical_inspection", "xray_queue", "xray_scan"]
    assert codes[0] == "pre_registration"
    assert codes[-1] == "gate_out"


def test_only_inspection_and_xray_are_red_lane_only(client):
    stages = client.get("/stages").json()
    red_only = {s["code"] for s in stages if s["red_lane_only"]}
    assert red_only == {"physical_inspection", "xray_queue", "xray_scan"}


def test_a_target_can_be_a_few_minutes(client):
    response = client.patch("/stages/valuation", json={"target_minutes": 5})
    assert response.status_code == 200, response.text
    assert response.json()["target_minutes"] == 5


def test_every_stage_has_an_owning_department(client):
    departments = {d["code"] for d in client.get("/departments").json()}
    for stage in client.get("/stages").json():
        assert stage["department"]["code"] in departments


def test_only_the_xray_scan_starts_with_a_target(client):
    # 5 minutes for the scan itself; every other stage waits for measurements.
    targets = {s["code"]: s["target_minutes"] for s in client.get("/stages").json()}
    assert targets.pop("xray_scan") == 5
    assert set(targets.values()) == {None}


def test_set_and_clear_a_stage_target(client):
    response = client.patch("/stages/xray_scan", json={"target_minutes": 360})
    assert response.status_code == 200, response.text
    assert response.json()["target_minutes"] == 360
    xray = next(s for s in client.get("/stages").json() if s["code"] == "xray_scan")
    assert xray["target_minutes"] == 360

    response = client.patch("/stages/xray_scan", json={"target_minutes": None})
    assert response.status_code == 200
    assert response.json()["target_minutes"] is None


def test_stage_target_must_be_positive_and_present(client):
    assert client.patch("/stages/xray_scan", json={"target_minutes": 0}).status_code == 422
    assert client.patch("/stages/xray_scan", json={"target_minutes": -2}).status_code == 422
    assert client.patch("/stages/xray_scan", json={}).status_code == 422
    # Targets used to be whole hours; a request in hours is refused, not misread.
    assert client.patch("/stages/xray_scan", json={"target_hours": 4}).status_code == 422


def test_unknown_stage_target_is_404(client):
    assert client.patch("/stages/no_such_stage", json={"target_minutes": 240}).status_code == 404
