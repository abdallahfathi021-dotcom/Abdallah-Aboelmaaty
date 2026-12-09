def test_stages_follow_the_damietta_order(client):
    stages = client.get("/stages").json()
    assert [s["sequence"] for s in stages] == list(range(1, 14))
    codes = [s["code"] for s in stages]
    # At Damietta the physical inspection comes before the X-ray scan.
    assert codes.index("physical_inspection") < codes.index("xray_scan")
    assert codes[0] == "pre_registration"
    assert codes[-1] == "gate_out"


def test_only_inspection_and_xray_are_red_lane_only(client):
    stages = client.get("/stages").json()
    red_only = {s["code"] for s in stages if s["red_lane_only"]}
    assert red_only == {"physical_inspection", "xray_scan"}


def test_every_stage_has_an_owning_department(client):
    departments = {d["code"] for d in client.get("/departments").json()}
    for stage in client.get("/stages").json():
        assert stage["department"]["code"] in departments
