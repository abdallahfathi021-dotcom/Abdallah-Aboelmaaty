import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { Alert, DepartmentBoard } from "../api/types";
import { CONTAINER, STAGES } from "../test/fixtures";
import { mockApi, renderAt } from "../test/render";
import { DepartmentBoardPage } from "./DepartmentBoardPage";

const BOARD: DepartmentBoard = {
  department: {
    id: 7,
    code: "customs_xray",
    name: "Customs: X-ray scanning",
    name_ar: "الجمارك: الفحص بالأشعة",
  },
  as_of: "2026-03-01T16:00:00Z",
  day: "2026-03-01",
  timezone: "Africa/Cairo",
  stages: [
    {
      stage_code: "xray_scan",
      stage_name: "X-ray scan",
      stage_name_ar: "الفحص بالأشعة",
      target_minutes: 120,
      in_stage_now: 2,
      entered_on_day: 5,
      left_on_day: 3,
    },
  ],
  total_containers: 2,
  containers: [
    {
      container_number: CONTAINER,
      shipment_id: 1,
      lane: "red",
      stage_code: "xray_scan",
      entered_at: "2026-03-01T12:00:00Z",
      dwell_seconds: 4 * 3600,
      over_target: true,
    },
    {
      container_number: "ZZZU0000026",
      shipment_id: 1,
      lane: "red",
      stage_code: "xray_scan",
      entered_at: "2026-03-01T15:00:00Z",
      dwell_seconds: 3600,
      over_target: false,
    },
  ],
};

/** The two alert requests a board makes. */
function alertRequests(code: string, summary: unknown, list: unknown, status = 200) {
  return {
    [`/alerts/summary?department=${code}`]: { status, body: summary },
    [`/alerts?department=${code}&limit=20`]: { status, body: list },
  };
}

const REFUSED = { detail: "you can see the alerts of customs_gate only" };
const NO_ALERTS = alertRequests("customs_xray", REFUSED, REFUSED, 403);

describe("DepartmentBoardPage", () => {
  it("shows stage counts and the containers waiting, longest first", async () => {
    mockApi({ "/departments/customs_xray/containers": { body: BOARD }, ...NO_ALERTS });
    renderAt("/departments/customs_xray", "/departments/:code", <DepartmentBoardPage />);

    expect(await screen.findByRole("heading", { name: "Customs: X-ray scanning" })).toBeVisible();
    const card = screen.getByRole("heading", { name: "X-ray scan" }).closest("article")!;
    expect(card).toHaveTextContent("In stage now2");
    expect(card).toHaveTextContent("Entered on 1 Mar 20265");
    expect(card).toHaveTextContent(/Target2 hrs?/);

    const rows = within(screen.getByRole("table")).getAllByRole("row").slice(1);
    expect(rows[0]).toHaveTextContent(CONTAINER);
    expect(rows[0]).toHaveTextContent("Over target");
    expect(rows[0]).toHaveClass("over-target");
    expect(rows[1]).toHaveTextContent("Within target");
    expect(within(rows[0]!).getByRole("link", { name: CONTAINER })).toHaveAttribute(
      "href",
      `/containers/${CONTAINER}`,
    );
  });

  it("shows the X-ray queue and the scan separately, with the scan target in minutes", async () => {
    const [scan] = BOARD.stages;
    const [slow, other] = BOARD.containers;
    const board: DepartmentBoard = {
      ...BOARD,
      stages: [
        {
          ...scan!,
          stage_code: "xray_queue",
          stage_name: "X-ray queue",
          stage_name_ar: "انتظار الفحص بالأشعة",
          target_minutes: null,
          in_stage_now: 1,
        },
        { ...scan!, target_minutes: 5, in_stage_now: 1 },
      ],
      containers: [
        { ...slow!, stage_code: "xray_queue", over_target: null },
        { ...other!, dwell_seconds: 7 * 60, over_target: true },
      ],
    };
    mockApi({ "/departments/customs_xray/containers": { body: board }, ...NO_ALERTS });
    renderAt("/departments/customs_xray", "/departments/:code", <DepartmentBoardPage />);

    const card = (name: string) => screen.getByRole("heading", { name }).closest("article")!;
    expect(await screen.findByRole("heading", { name: "X-ray queue" })).toBeVisible();
    expect(card("X-ray queue")).toHaveTextContent("TargetNo target set");
    expect(card("X-ray scan")).toHaveTextContent(/Target5 mins?/);

    const rows = within(screen.getByRole("table")).getAllByRole("row").slice(1);
    expect(rows[0]).toHaveTextContent("X-ray queue");
    expect(rows[0]).not.toHaveClass("over-target");
    expect(rows[1]).toHaveTextContent(/X-ray scan.*7 mins?.*Over target/);
  });

  it("shows where each container came from and where it is expected next", async () => {
    const stage = (code: string) => STAGES.find((s) => s.code === code)!;
    const [first, second] = BOARD.containers;
    const containers = [
      { ...first!, came_from: stage("xray_queue"), expected_next: stage("gate_out") },
      { ...second!, came_from: null, expected_next: null },
    ];
    mockApi({
      "/departments/customs_xray/containers": { body: { ...BOARD, containers } },
      ...NO_ALERTS,
    });
    renderAt("/departments/customs_xray", "/departments/:code", <DepartmentBoardPage />);

    const rows = within(await screen.findByRole("table")).getAllByRole("row").slice(1);
    const cells = rows.map((r) => within(r).getAllByRole("cell").map((c) => c.textContent));
    expect(cells[0]!.slice(1, 4)).toEqual([
      "X-ray queueCustoms: X-ray scanning",
      "X-ray scan",
      "Gate-outCustoms: exit gate",
    ]);
    expect(cells[1]!.slice(1, 4)).toEqual(["–", "X-ray scan", "Not known yet"]);
  });

  it("asks the API again when the lane filter changes", async () => {
    const fetchMock = mockApi({
      "/departments/customs_xray/containers": { body: BOARD },
      "/departments/customs_xray/containers?lane=red": { body: BOARD },
      ...NO_ALERTS,
    });
    renderAt("/departments/customs_xray", "/departments/:code", <DepartmentBoardPage />);

    await userEvent.selectOptions(await screen.findByLabelText("Lane"), "red");
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/departments/customs_xray/containers?lane=red",
      expect.anything(),
    );
  });

  it("says when nothing is waiting", async () => {
    mockApi({
      "/departments/customs_xray/containers": {
        body: { ...BOARD, total_containers: 0, containers: [] },
      },
      ...NO_ALERTS,
    });
    renderAt("/departments/customs_xray", "/departments/:code", <DepartmentBoardPage />);
    expect(
      await screen.findByText("No containers are in this department's stages right now."),
    ).toBeVisible();
  });

  it("marks a return to inspection after X-ray and a container on hold", async () => {
    const inspection: DepartmentBoard = {
      ...BOARD,
      department: { ...BOARD.department, code: "customs_inspection" },
      containers: [
        { ...BOARD.containers[0]!, stage_code: "physical_inspection", after_xray: "densities" },
        {
          ...BOARD.containers[1]!,
          stage_code: "physical_inspection",
          after_xray: "suspicion",
          open_hold: true,
        },
      ],
    };
    mockApi({
      "/departments/customs_inspection/containers": { body: inspection },
      ...alertRequests("customs_inspection", REFUSED, REFUSED, 403),
    });
    renderAt("/departments/customs_inspection", "/departments/:code", <DepartmentBoardPage />);

    const rows = within(await screen.findByRole("table")).getAllByRole("row").slice(1);
    expect(rows[0]).toHaveTextContent("Return after X-ray (Densities)");
    expect(rows[0]).not.toHaveTextContent("On hold");
    expect(rows[1]).toHaveTextContent("Return after X-ray (Suspicion)");
    expect(rows[1]).toHaveTextContent("On hold");
  });

  const OVER_TARGET: Alert = {
    id: 1,
    kind: "stage_over_target",
    status: "open",
    container_number: CONTAINER,
    stage_code: "xray_scan",
    department_code: "customs_xray",
    visit_entered_at: "2026-03-01T12:00:00Z",
    due_at: "2026-03-01T14:00:00Z",
    opened_at: "2026-03-01T14:00:00Z",
    closed_at: null,
    close_reason: null,
    target_minutes: 120,
  };

  it("shows the count and list of the department's open alerts", async () => {
    mockApi({
      "/departments/customs_xray/containers": { body: BOARD },
      ...alertRequests(
        "customs_xray",
        { open: 25, stage_over_target: 25, free_storage_ending: 0 },
        [OVER_TARGET],
      ),
    });
    renderAt("/departments/customs_xray", "/departments/:code", <DepartmentBoardPage />);

    const panel = await screen.findByRole("region", { name: "Open alerts 25" });
    const item = within(panel).getByRole("listitem");
    // 14:00 UTC is 16:00 at the port.
    expect(item).toHaveTextContent(/X-ray scan: over target since 1 Mar 2026, 16:00/);
    expect(within(item).getByRole("link", { name: CONTAINER })).toHaveAttribute(
      "href",
      `/containers/${CONTAINER}`,
    );
    expect(panel).toHaveTextContent("Showing 1 of 25");
  });

  it("tells free storage that is ending from storage that has ended", async () => {
    const storage: Alert = { ...OVER_TARGET, kind: "free_storage_ending", target_minutes: null };
    mockApi({
      "/departments/customs_xray/containers": { body: BOARD },
      ...alertRequests(
        "customs_xray",
        { open: 2, stage_over_target: 0, free_storage_ending: 2 },
        [
          { ...storage, id: 2, due_at: "2026-03-01T15:00:00Z" },
          { ...storage, id: 3, due_at: "2026-03-02T15:00:00Z" },
        ],
      ),
    });
    renderAt("/departments/customs_xray", "/departments/:code", <DepartmentBoardPage />);

    const panel = await screen.findByRole("region", { name: "Open alerts 2" });
    const items = within(panel).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("Free storage ended 1 Mar 2026");
    expect(items[1]).toHaveTextContent("Free storage ends 2 Mar 2026");
  });

  it("still shows the board to someone who may not see the alerts", async () => {
    mockApi({ "/departments/customs_xray/containers": { body: BOARD }, ...NO_ALERTS });
    renderAt("/departments/customs_xray", "/departments/:code", <DepartmentBoardPage />);

    expect(await screen.findByText(/Open alerts are shown only to this department/)).toBeVisible();
    expect(screen.getByRole("table")).toBeVisible();
  });
});
