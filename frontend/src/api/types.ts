// Response bodies of the backend API. They mirror backend/app/schemas.py.
// Datetimes arrive as ISO 8601 strings, durations as whole seconds.

export type Lane = "green" | "blue" | "yellow" | "red";

export const LANES: readonly Lane[] = ["green", "blue", "yellow", "red"];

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
  target_hours: number | null;
  red_lane_only: boolean;
}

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
  visits: StageVisit[];
  stage_totals: StageTotal[];
  as_of: string;
}

export interface BoardStage {
  stage_code: string;
  stage_name: string;
  stage_name_ar: string;
  target_hours: number | null;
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
