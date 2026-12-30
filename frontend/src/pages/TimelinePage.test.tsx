import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { AgencyReview, StageVisit, Timeline } from "../api/types";
import { CONTAINER, STAGES } from "../test/fixtures";
import { mockApi, renderAt } from "../test/render";
import { TimelinePage } from "./TimelinePage";

const HOUR = 3600;

const IN_XRAY: Timeline = {
  container_number: CONTAINER,
  lane: "red",
  started_at: "2026-03-01T06:00:00Z",
  completed_at: null,
  elapsed_seconds: 10 * HOUR,
  waiting_seconds: 1 * HOUR,
  current: [
    {
      stage_code: "xray_scan",
      stage_name: "X-ray scan",
      department_code: "customs_xray",
      entered_at: "2026-03-01T13:00:00Z",
      exited_at: null,
      is_open: true,
      dwell_seconds: 3 * HOUR,
    },
  ],
  visits: [
    {
      stage_code: "physical_inspection",
      stage_name: "Physical inspection and sampling",
      department_code: "customs_inspection",
      entered_at: "2026-03-01T06:00:00Z",
      exited_at: "2026-03-01T12:00:00Z",
      is_open: false,
      dwell_seconds: 6 * HOUR,
    },
    {
      stage_code: "xray_scan",
      stage_name: "X-ray scan",
      department_code: "customs_xray",
      entered_at: "2026-03-01T13:00:00Z",
      exited_at: null,
      is_open: true,
      dwell_seconds: 3 * HOUR,
    },
  ],
  stage_totals: [
    { stage_code: "physical_inspection", stage_name: "", total_seconds: 6 * HOUR },
    { stage_code: "xray_scan", stage_name: "", total_seconds: 3 * HOUR },
  ],
  as_of: "2026-03-01T16:00:00Z",
};

function mockTimeline(timeline: Timeline | null) {
  return mockApi({
    "/stages": { body: STAGES },
    [`/containers/${CONTAINER}/timeline`]:
      timeline === null
        ? { status: 404, body: { detail: "container not found" } }
        : { body: timeline },
  });
}

describe("TimelinePage", () => {
  it("shows where the container is now and the department holding it", async () => {
    mockTimeline(IN_XRAY);
    renderAt(`/containers/${CONTAINER}`, "/containers/:number", <TimelinePage />);

    expect(await screen.findByRole("heading", { name: `Container ${CONTAINER}` })).toBeVisible();
    const whereNow = screen.getByRole("heading", { name: "Where it is now" }).parentElement!;
    expect(whereNow).toHaveTextContent("X-ray scan");
    expect(whereNow).toHaveTextContent("Department: Customs: X-ray scanning");
    expect(screen.getByText("Red")).toBeVisible();
  });

  it("lists the path in order, with inspection done before the X-ray scan", async () => {
    mockTimeline(IN_XRAY);
    renderAt(`/containers/${CONTAINER}`, "/containers/:number", <TimelinePage />);

    const steps = await screen.findAllByRole("listitem");
    const path = steps.filter((li) => li.classList.contains("step"));
    const names = path.map((li) => li.querySelector(".step-name")?.textContent);
    expect(names.indexOf("Physical inspection and sampling")).toBeLessThan(
      names.indexOf("X-ray scan"),
    );
    const inspection = path.find((li) => li.textContent?.includes("Physical inspection"))!;
    expect(inspection).toHaveTextContent("Done");
    expect(inspection).toHaveTextContent(/Time in stage: 6 hrs?/);
    const xray = path.find((li) => li.querySelector(".step-name")?.textContent === "X-ray scan")!;
    expect(xray).toHaveTextContent("In progress");
    expect(xray).toHaveTextContent("still there");
  });

  it("names who recorded an entry and an exit, where known", async () => {
    const [inspection, xray] = IN_XRAY.visits as [StageVisit, StageVisit];
    mockTimeline({
      ...IN_XRAY,
      visits: [
        { ...inspection, entered_by: null, exited_by: "test-inspector" },
        { ...xray, entered_by: "test-xray", exited_by: null },
      ],
    });
    renderAt(`/containers/${CONTAINER}`, "/containers/:number", <TimelinePage />);

    const visits = (await screen.findAllByText(/^Entered/)).map((li) => li.textContent);
    expect(visits[0]).toMatch(/Entered 1 Mar 2026, 08:00 – Left 1 Mar 2026, 14:00 by test-inspector/);
    expect(visits[1]).toMatch(/Entered 1 Mar 2026, 15:00 by test-xray – still there \(3 hrs?\)/);
  });

  it("shows where the container came from and where it is expected next", async () => {
    const stage = (code: string) => STAGES.find((s) => s.code === code)!;
    mockTimeline({
      ...IN_XRAY,
      came_from: stage("physical_inspection"),
      expected_next: null,
    });
    renderAt(`/containers/${CONTAINER}`, "/containers/:number", <TimelinePage />);
    expect((await screen.findByText("Came from")).parentElement).toHaveTextContent(
      "Physical inspection and samplingCustoms: physical inspection",
    );
    expect(screen.getByText("Expected next").parentElement).toHaveTextContent("Not known yet");
  });

  it("says when the container is between stages", async () => {
    mockTimeline({ ...IN_XRAY, current: [] });
    renderAt(`/containers/${CONTAINER}`, "/containers/:number", <TimelinePage />);
    expect(await screen.findByText("Between stages, nobody is working on it")).toBeVisible();
  });

  it("explains an unknown container", async () => {
    mockTimeline(null);
    renderAt(`/containers/${CONTAINER}`, "/containers/:number", <TimelinePage />);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      `Container ${CONTAINER} is not registered.`,
    );
  });

  it("uses Arabic names and right-to-left layout in Arabic", async () => {
    mockTimeline(IN_XRAY);
    renderAt(`/containers/${CONTAINER}`, "/containers/:number", <TimelinePage />, "ar");

    expect(await screen.findByRole("heading", { name: `الحاوية ${CONTAINER}` })).toBeVisible();
    expect(screen.getAllByText("الفحص بالأشعة").length).toBeGreaterThan(0);
    expect(document.documentElement).toHaveAttribute("dir", "rtl");
    expect(document.documentElement).toHaveAttribute("lang", "ar");
  });

  it("lists each regulatory agency's review with its own time", async () => {
    const review = (
      id: number,
      code: string,
      status: AgencyReview["status"],
      sampled_at: string,
      decided_at: string | null,
    ): AgencyReview => ({
      id,
      container_number: CONTAINER,
      agency: { code, name: `Agency ${code}`, name_ar: `جهة ${code}` },
      status,
      sampled_at,
      decided_at,
      notes: null,
      sampled_by: null,
      decided_by: null,
    });
    mockTimeline({
      ...IN_XRAY,
      agency_reviews: [
        review(1, "a", "rejected", "2026-03-01T07:00:00Z", "2026-03-01T09:00:00Z"),
        review(2, "b", "accepted", "2026-03-01T07:00:00Z", "2026-03-01T12:00:00Z"),
        review(3, "c", "rejected", "2026-03-01T08:00:00Z", "2026-03-01T09:00:00Z"),
        review(4, "a", "pending", "2026-03-01T10:00:00Z", null),
      ],
    });
    renderAt(`/containers/${CONTAINER}`, "/containers/:number", <TimelinePage />);

    const heading = await screen.findByRole("heading", { name: "Regulatory agencies" });
    const items = [...heading.parentElement!.querySelectorAll("li")];
    expect(items).toHaveLength(4);
    expect(items[0]).toHaveTextContent("Agency a: Rejected, then sampled again");
    expect(items[0]).not.toHaveClass("warning");
    expect(items[1]).toHaveTextContent(/Agency b: Accepted.*\(5 hrs?\)/);
    expect(items[2]).toHaveTextContent("Agency c: Rejected, release is blocked");
    expect(items[2]).toHaveClass("warning");
    // Still pending: counted up to the time of the timeline, 16:00.
    expect(items[3]).toHaveTextContent(/Agency a: Waiting for its decision.*\(6 hrs?\)/);
  });

  it("does not mention agencies when none has sampled the container", async () => {
    mockTimeline({ ...IN_XRAY, agency_reviews: [] });
    renderAt(`/containers/${CONTAINER}`, "/containers/:number", <TimelinePage />);
    await screen.findByRole("heading", { name: `Container ${CONTAINER}` });
    expect(screen.queryByRole("heading", { name: "Regulatory agencies" })).toBeNull();
  });

  it("shows a suspicion endorsement, the pending return and the open hold", async () => {
    const [inspection, xray] = IN_XRAY.visits as [StageVisit, StageVisit];
    const scanned: StageVisit = {
      ...xray,
      exited_at: "2026-03-01T14:00:00Z",
      is_open: false,
      dwell_seconds: HOUR,
      outcome: "suspicion",
    };
    const back: StageVisit = {
      ...inspection,
      entered_at: "2026-03-01T15:00:00Z",
      exited_at: null,
      is_open: true,
      dwell_seconds: HOUR,
      after_xray: "suspicion",
    };
    mockTimeline({
      ...IN_XRAY,
      current: [back],
      visits: [inspection, scanned, back],
      xray_endorsement: "suspicion",
      return_inspection_pending: "suspicion",
      holds: [
        {
          id: 1,
          container_number: CONTAINER,
          reason: "xray_suspicion",
          status: "open",
          report_number: "TEST-RPT-0001",
          memo_number: "TEST-MEMO-0001",
          raised_at: "2026-03-01T14:00:00Z",
          raised_department_code: "customs_xray",
          raised_by: "xray1",
          closed_at: null,
          movement_officer: null,
          committee_head: null,
          committee_members: null,
          close_notes: null,
          closed_by: null,
        },
      ],
    });
    renderAt(`/containers/${CONTAINER}`, "/containers/:number", <TimelinePage />);

    expect(
      await screen.findByText(
        "X-ray endorsement Suspicion: must go back to physical inspection before release.",
      ),
    ).toBeVisible();
    expect(screen.getByText("Open hold: X-ray suspicion, release is blocked")).toBeVisible();
    expect(screen.getByText(/Report TEST-RPT-0001, suspicion memo TEST-MEMO-0001/)).toBeVisible();
    expect(screen.getByText("Return after X-ray (Suspicion)")).toBeVisible();
    const steps = screen.getAllByRole("listitem").filter((li) => li.classList.contains("step"));
    const xrayStep = steps.find((li) => li.querySelector(".step-name")?.textContent === "X-ray scan")!;
    expect(xrayStep).toHaveTextContent("X-ray endorsement: Suspicion");
  });

  it("shows what the return inspection found", async () => {
    const [inspection] = IN_XRAY.visits as [StageVisit];
    const back: StageVisit = {
      ...inspection,
      entered_at: "2026-03-01T15:00:00Z",
      exited_at: "2026-03-01T16:00:00Z",
      is_open: false,
      after_xray: "suspicion",
      outcome: "violation_found",
    };
    // The first inspection's outcome is free text and is not shown as a result.
    mockTimeline({ ...IN_XRAY, visits: [{ ...inspection, outcome: "violation_found" }, back] });
    renderAt(`/containers/${CONTAINER}`, "/containers/:number", <TimelinePage />);
    expect(await screen.findAllByText("Violation found")).toHaveLength(1);
  });
  it("names who signed a lifted hold", async () => {
    const lifted = {
      id: 1,
      container_number: CONTAINER,
      reason: "xray_suspicion" as const,
      status: "closed" as const,
      report_number: "TEST-RPT-0001",
      memo_number: "TEST-MEMO-0001",
      raised_at: "2026-03-01T14:00:00Z",
      raised_department_code: "customs_xray",
      raised_by: "xray1",
      closed_at: "2026-03-01T18:00:00Z",
      committee_head: "Test Head",
      committee_members: ["Test Member"],
      movement_officer: null,
      close_notes: null,
      closed_by: "committee1",
    };
    const before = { ...lifted, id: 2, committee_head: null, movement_officer: "Test Officer" };
    mockTimeline({ ...IN_XRAY, holds: [lifted, before] });
    renderAt(`/containers/${CONTAINER}`, "/containers/:number", <TimelinePage />);
    expect(await screen.findByText(/by committee head Test Head and members: Test Member/)).toBeVisible();
    expect(screen.getByText(/by movement officer Test Officer and committee/)).toBeVisible();
  });
});
