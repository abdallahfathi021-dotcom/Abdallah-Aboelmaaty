import { describe, expect, it } from "vitest";
import type { Timeline } from "./api/types";
import { CONTAINER, STAGES } from "./test/fixtures";
import { buildPath } from "./timelinePath";

function timeline(overrides: Partial<Timeline>): Timeline {
  return {
    container_number: CONTAINER,
    lane: "red",
    started_at: null,
    completed_at: null,
    elapsed_seconds: 0,
    waiting_seconds: 0,
    current: [],
    visits: [],
    stage_totals: [],
    as_of: "2026-03-02T00:00:00Z",
    ...overrides,
  };
}

describe("buildPath", () => {
  it("lists stages in path order, physical inspection before X-ray", () => {
    const shuffled = [...STAGES].reverse();
    const codes = buildPath(shuffled, timeline({})).map((row) => row.stage.code);
    const at = codes.indexOf("physical_inspection");
    expect(codes.slice(at, at + 3)).toEqual(["physical_inspection", "xray_queue", "xray_scan"]);
    expect(codes[0]).toBe("vessel_arrival");
    expect(codes.at(-1)).toBe("gate_out");
  });

  it("marks done, current and pending stages from the visits", () => {
    const rows = buildPath(
      STAGES,
      timeline({
        visits: [
          {
            stage_code: "physical_inspection",
            stage_name: "Physical inspection and sampling",
            department_code: "customs_inspection",
            entered_at: "2026-03-01T08:00:00Z",
            exited_at: "2026-03-01T12:00:00Z",
            is_open: false,
            dwell_seconds: 4 * 3600,
          },
          {
            stage_code: "xray_scan",
            stage_name: "X-ray scan",
            department_code: "customs_xray",
            entered_at: "2026-03-01T13:00:00Z",
            exited_at: null,
            is_open: true,
            dwell_seconds: 3600,
          },
        ],
        stage_totals: [{ stage_code: "physical_inspection", stage_name: "", total_seconds: 4 * 3600 }],
      }),
    );
    const status = Object.fromEntries(rows.map((row) => [row.stage.code, row.status]));
    expect(status.physical_inspection).toBe("done");
    expect(status.xray_scan).toBe("current");
    expect(status.gate_out).toBe("pending");
    expect(rows.find((r) => r.stage.code === "physical_inspection")?.totalSeconds).toBe(4 * 3600);
  });

  it("skips red-lane-only stages for other lanes, but not while the lane is unknown", () => {
    const green = buildPath(STAGES, timeline({ lane: "green" }));
    expect(green.find((r) => r.stage.code === "xray_scan")?.status).toBe("skipped");
    expect(green.find((r) => r.stage.code === "gate_out")?.status).toBe("pending");

    const unknown = buildPath(STAGES, timeline({ lane: null }));
    expect(unknown.find((r) => r.stage.code === "xray_scan")?.status).toBe("pending");
  });
});
