import { fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import type { KpiReport, KpiSummary } from "../api/types";
import { startSession } from "../auth/session";
import { SUPERVISOR, XRAY_USER } from "../test/fixtures";
import { mockApi, renderAt } from "../test/render";
import { ReleaseTimesPage } from "./ReleaseTimesPage";

const HOUR = 3600;
const NOTHING: KpiSummary = { count: 0, median_seconds: null, p90_seconds: null };
const summary = (count: number, median: number, p90: number): KpiSummary => ({
  count,
  median_seconds: median,
  p90_seconds: p90,
});

const REPORT: KpiReport = {
  start: "2026-03-01",
  end: "2026-03-07",
  timezone: "Africa/Cairo",
  lane: null,
  as_of: "2026-03-07T10:00:00Z",
  total_release: summary(8, 50 * HOUR, 90 * HOUR),
  customs_release: summary(8, 40 * HOUR, 70 * HOUR),
  post_release: summary(8, 5 * HOUR, 9 * HOUR),
  waiting: NOTHING,
  xray_hits: [
    { endorsement: "suspicion", checked: 4, violations: 3, rate: 0.75, without_result: 1 },
    { endorsement: "densities", checked: 0, violations: 0, rate: null, without_result: 0 },
  ],
  stages: [
    {
      stage_code: "physical_inspection",
      stage_name: "Physical inspection and sampling",
      stage_name_ar: "المعاينة الفعلية وسحب العينات",
      department_code: "customs_inspection",
      target_minutes: null,
      visits: summary(4, 3 * HOUR, 6 * HOUR),
      over_target_now: 0,
    },
    {
      stage_code: "xray_scan",
      stage_name: "X-ray scan",
      stage_name_ar: "الفحص بالأشعة",
      department_code: "customs_xray",
      target_minutes: 5,
      visits: summary(4, 240, 420),
      over_target_now: 2,
    },
  ],
  departments: [
    {
      department_code: "customs_inspection",
      department_name: "Customs: physical inspection",
      department_name_ar: "الجمارك: المعاينة الفعلية",
      visits: NOTHING,
      over_target_now: 0,
    },
  ],
  agencies: [
    {
      agency_code: "nfsa",
      agency_name: "Food safety",
      agency_name_ar: "سلامة الغذاء",
      reviews: summary(3, 24 * HOUR, 48 * HOUR),
      pending_now: 7,
    },
  ],
  lanes: [
    { lane: "red", containers: 1, share: 0.125, total_release: summary(1, 50 * HOUR, 50 * HOUR) },
    { lane: null, containers: 7, share: 0.875, total_release: summary(7, 50 * HOUR, 50 * HOUR) },
  ],
  over_target_now: 2,
};

const show = (path = "/release-times", language?: "ar") =>
  renderAt(path, "/release-times", <ReleaseTimesPage />, language);
const row = (name: string) => screen.getByRole("rowheader", { name }).closest("tr")!;

describe("ReleaseTimesPage", () => {
  beforeEach(() => startSession({ token: "token-1", user: SUPERVISOR }));

  it("shows the measures, with inspection and the X-ray scan apart", async () => {
    mockApi({ "/kpis/release-times": { body: REPORT } });
    show();
    await screen.findByRole("heading", { name: "By stage" });

    expect(row("Total release: discharge to gate-out")).toHaveTextContent(
      /8\s*2 days,? 2 hrs?\s*3 days,? 18 hrs?/,
    );
    // Nothing measured is not the same as zero time.
    expect(row("Waiting between stages")).toHaveTextContent("0––");
    expect(row("Physical inspection and sampling")).toHaveTextContent(
      /Customs: physical inspection4\s*3 hrs?\s*6 hrs?No target set/,
    );
    expect(within(row("X-ray scan")).getAllByRole("cell").map((c) => c.textContent)).toEqual([
      "customs_xray",
      "4",
      expect.stringMatching(/^4 mins?$/),
      expect.stringMatching(/^7 mins?$/),
      "2",
    ]);
    expect(within(row("Food safety")).getAllByRole("cell").at(-1)).toHaveTextContent("7");
    expect(row("Red")).toHaveTextContent("12.5%");
    expect(row("Not assigned yet")).toHaveTextContent("87.5%");
    // The period the API chose.
    expect(screen.getByLabelText("From")).toHaveValue("2026-03-01");
    expect(screen.getByLabelText("To")).toHaveValue("2026-03-07");
  });

  it("shows the X-ray hit rate, with densities apart", async () => {
    mockApi({ "/kpis/release-times": { body: REPORT } });
    show();
    await screen.findByRole("heading", { name: "X-ray hit rate" });
    expect(row("Suspicion")).toHaveTextContent(/4\s*3\s*75%/);
    expect(row("Densities")).toHaveTextContent("–");
  });

  it("uses the Arabic names in Arabic", async () => {
    mockApi({ "/kpis/release-times": { body: REPORT } });
    show("/release-times", "ar");
    expect(await screen.findByRole("rowheader", { name: "الفحص بالأشعة" })).toBeVisible();
    expect(screen.getByRole("rowheader", { name: "سلامة الغذاء" })).toBeVisible();
  });

  it("asks again when the lane or the period changes", async () => {
    const fetchMock = mockApi({
      "/kpis/release-times": { body: REPORT },
      "/kpis/release-times?lane=red": { body: REPORT },
      "/kpis/release-times?start=2026-02-01&lane=red": { body: REPORT },
    });
    show();
    await screen.findByRole("heading", { name: "By stage" });
    await userEvent.selectOptions(screen.getByLabelText("Lane"), "red");
    fireEvent.change(screen.getByLabelText("From"), { target: { value: "2026-02-01" } });
    expect(await screen.findByRole("heading", { name: "By stage" })).toBeVisible();
    expect(fetchMock).toHaveBeenLastCalledWith(
      "/api/kpis/release-times?start=2026-02-01&lane=red",
      expect.anything(),
    );
  });

  it("keeps the period in place when the API refuses it", async () => {
    mockApi({
      "/kpis/release-times?start=2026-03-09&end=2026-03-01": {
        status: 422,
        body: { detail: "start is after end" },
      },
    });
    show("/release-times?start=2026-03-09&end=2026-03-01");
    expect(await screen.findByRole("alert")).toHaveTextContent("start is after end");
    expect(screen.getByLabelText("From")).toHaveValue("2026-03-09");
  });

  it("is refused to department users without asking the API", () => {
    startSession({ token: "token-2", user: XRAY_USER });
    const fetchMock = mockApi({});
    show();
    expect(screen.getByRole("alert")).toHaveTextContent("only to supervisors and admins");
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
