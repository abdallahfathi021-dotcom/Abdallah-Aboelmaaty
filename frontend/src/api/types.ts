// Response bodies of the backend API. They mirror backend/app/schemas.py.
// Datetimes arrive as ISO 8601 strings, durations as whole seconds.

export type Lane = "green" | "blue" | "yellow" | "red";

export const LANES: readonly Lane[] = ["green", "blue", "yellow", "red"];

export function parseLane(value: string | null): Lane | undefined {
  return LANES.find((lane) => lane === value);
}

export interface User {
  id: number;
  username: string;
  full_name: string | null;
  role: "department" | "committee" | "supervisor" | "admin";
  // Only department users have one.
  department_code: string | null;
}

export interface LoginResult {
  access_token: string;
  expires_at: string;
  user: User;
}

// What the X-ray specialist writes on the image, recorded on the scan's exit.
export type XrayEndorsement = "no_notes" | "densities" | "suspicion";

// What a return inspection after X-ray found.
export type InspectionResult = "violation_found" | "no_violation_found";

export interface Hold {
  id: number;
  container_number: string;
  reason: "xray_suspicion";
  status: "open" | "closed";
  report_number: string;
  memo_number: string;
  raised_at: string;
  raised_department_code: string;
  raised_by: string | null;
  closed_at: string | null;
  committee_head: string | null;
  committee_members: string[] | null;
  // Only on holds lifted before the committee's head signed them.
  movement_officer: string | null;
  close_notes: string | null;
  closed_by: string | null;
}

// One regulatory agency's review, from its sample to its decision.
export interface AgencyReview {
  id: number;
  container_number: string;
  agency: { code: string; name: string; name_ar: string };
  status: "pending" | "accepted" | "rejected";
  sampled_at: string;
  decided_at: string | null;
  notes: string | null;
  sampled_by: string | null;
  decided_by: string | null;
}

export interface Department {
  id: number;
  code: string;
  name: string;
  name_ar: string;
}

export interface Stage {
  id: number;
  code: string;
  sequence: number;
  name: string;
  name_ar: string;
  department: Department;
  target_minutes: number | null;
  red_lane_only: boolean;
}

// A stage before or after the current one, and whose it is.
export type RouteStage = Pick<Stage, "code" | "name" | "name_ar" | "department">;

export interface Container {
  id: number;
  number: string;
  size_type: string | null;
  seal_number: string | null;
  package_count: number | null;
  shipment_id: number | null;
}

export interface StageVisit {
  stage_code: string;
  stage_name: string;
  department_code: string;
  entered_at: string;
  exited_at: string | null;
  is_open: boolean;
  dwell_seconds: number;
  // Recorded at exit; for an X-ray scan the endorsement, for a return inspection
  // its result.
  outcome?: string | null;
  // Set on a physical inspection visit that is a return after X-ray.
  after_xray?: XrayEndorsement | null;
  // Usernames of who recorded the entry and the exit, where known.
  entered_by?: string | null;
  exited_by?: string | null;
}

export interface StageTotal {
  stage_code: string;
  stage_name: string;
  total_seconds: number;
}

export interface Timeline {
  container_number: string;
  lane: Lane | null;
  started_at: string | null;
  completed_at: string | null;
  elapsed_seconds: number;
  waiting_seconds: number;
  current: StageVisit[];
  came_from?: RouteStage | null;
  // What the port's order suggests; null when unknown or at the end.
  expected_next?: RouteStage | null;
  visits: StageVisit[];
  stage_totals: StageTotal[];
  xray_endorsement?: XrayEndorsement | null;
  // Still has to go back to physical inspection before release.
  return_inspection_pending?: XrayEndorsement | null;
  holds?: Hold[];
  agency_reviews?: AgencyReview[];
  as_of: string;
}

export interface BoardStage {
  stage_code: string;
  stage_name: string;
  stage_name_ar: string;
  target_minutes: number | null;
  in_stage_now: number;
  entered_on_day: number;
  left_on_day: number;
}

export interface BoardContainer {
  container_number: string;
  shipment_id: number | null;
  lane: Lane | null;
  stage_code: string;
  entered_at: string;
  dwell_seconds: number;
  // null while the stage has no target time.
  over_target: boolean | null;
  // In physical inspection: the X-ray endorsement that sent it back.
  after_xray?: XrayEndorsement | null;
  open_hold?: boolean;
  came_from?: RouteStage | null;
  expected_next?: RouteStage | null;
}

export interface Alert {
  id: number;
  kind: "stage_over_target" | "free_storage_ending";
  status: "open" | "closed";
  container_number: string;
  stage_code: string;
  department_code: string;
  visit_entered_at: string;
  // The target deadline, or the end of free storage.
  due_at: string;
  opened_at: string;
  closed_at: string | null;
  close_reason: string | null;
  target_minutes: number | null;
}

export interface AlertSummary {
  open: number;
  stage_over_target: number;
  free_storage_ending: number;
}

export interface DepartmentBoard {
  department: Department;
  as_of: string;
  day: string;
  timezone: string;
  stages: BoardStage[];
  total_containers: number;
  containers: BoardContainer[];
}

// Times in seconds, null when nothing was measured.
export interface KpiSummary {
  count: number;
  median_seconds: number | null;
  p90_seconds: number | null;
}

export interface KpiReport {
  start: string;
  end: string;
  timezone: string;
  lane: Lane | null;
  as_of: string;
  total_release: KpiSummary;
  customs_release: KpiSummary;
  post_release: KpiSummary;
  waiting: KpiSummary;
  xray_hits: {
    endorsement: XrayEndorsement;
    checked: number;
    violations: number;
    // violations / checked, null when nothing was checked.
    rate: number | null;
    without_result: number;
  }[];
  stages: {
    stage_code: string;
    stage_name: string;
    stage_name_ar: string;
    department_code: string;
    target_minutes: number | null;
    visits: KpiSummary;
    over_target_now: number;
  }[];
  departments: {
    department_code: string;
    department_name: string;
    department_name_ar: string;
    visits: KpiSummary;
    over_target_now: number;
  }[];
  agencies: {
    agency_code: string;
    agency_name: string;
    agency_name_ar: string;
    reviews: KpiSummary;
    pending_now: number;
  }[];
  lanes: {
    // null for containers whose lane was never recorded.
    lane: Lane | null;
    containers: number;
    share: number;
    total_release: KpiSummary;
  }[];
  over_target_now: number;
}
