import type { Lane, Stage, StageVisit, Timeline } from "./api/types";

export type StageStatus = "done" | "current" | "pending" | "skipped";

export interface PathRow {
  stage: Stage;
  status: StageStatus;
  totalSeconds: number;
  visits: StageVisit[];
}

/**
 * One row per stage, in the port's order (at Damietta: physical
 * inspection, then the X-ray queue, then the scan), with what the timeline says about it.
 *
 * Red-lane-only stages are "skipped" for a container whose lane is known and
 * not red, unless it somehow has visits there.
 */
export function buildPath(stages: Stage[], timeline: Timeline): PathRow[] {
  const visitsByStage = new Map<string, StageVisit[]>();
  for (const visit of timeline.visits) {
    const list = visitsByStage.get(visit.stage_code) ?? [];
    list.push(visit);
    visitsByStage.set(visit.stage_code, list);
  }
  const totals = new Map(timeline.stage_totals.map((s) => [s.stage_code, s.total_seconds]));

  return [...stages]
    .sort((a, b) => a.sequence - b.sequence)
    .map((stage) => {
      const visits = visitsByStage.get(stage.code) ?? [];
      return {
        stage,
        visits,
        totalSeconds: totals.get(stage.code) ?? 0,
        status: statusOf(stage, visits, timeline.lane),
      };
    });
}

function statusOf(stage: Stage, visits: StageVisit[], lane: Lane | null): StageStatus {
  if (visits.some((v) => v.is_open)) return "current";
  if (visits.length > 0) return "done";
  if (stage.red_lane_only && lane !== null && lane !== "red") return "skipped";
  return "pending";
}
