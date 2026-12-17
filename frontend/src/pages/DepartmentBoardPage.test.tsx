import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { DepartmentBoard } from "../api/types";
import { CONTAINER } from "../test/fixtures";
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
      target_hours: 2,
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

describe("DepartmentBoardPage", () => {
  it("shows stage counts and the containers waiting, longest first", async () => {
    mockApi({ "/departments/customs_xray/containers": { body: BOARD } });
    renderAt("/departments/customs_xray", "/departments/:code", <DepartmentBoardPage />);

    expect(await screen.findByRole("heading", { name: "Customs: X-ray scanning" })).toBeVisible();
    const card = screen.getByRole("heading", { name: "X-ray scan" }).closest("article")!;
    expect(card).toHaveTextContent("In stage now2");
    expect(card).toHaveTextContent("Entered on 1 Mar 20265");
    expect(card).toHaveTextContent("Target2 h");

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

  it("asks the API again when the lane filter changes", async () => {
    const fetchMock = mockApi({
      "/departments/customs_xray/containers": { body: BOARD },
      "/departments/customs_xray/containers?lane=red": { body: BOARD },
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
    mockApi({ "/departments/customs_inspection/containers": { body: inspection } });
    renderAt("/departments/customs_inspection", "/departments/:code", <DepartmentBoardPage />);

    const rows = within(await screen.findByRole("table")).getAllByRole("row").slice(1);
    expect(rows[0]).toHaveTextContent("Return after X-ray (Densities)");
    expect(rows[0]).not.toHaveTextContent("On hold");
    expect(rows[1]).toHaveTextContent("Return after X-ray (Suspicion)");
    expect(rows[1]).toHaveTextContent("On hold");
  });
});
