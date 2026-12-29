// Synthetic reference data shaped like GET /stages. Names follow the study's
// stage list; container numbers use the made-up owner code ZZZU.
import type { Department, Stage, User } from "../api/types";

type Row = [number, string, string, string, string, string, string, boolean];

// sequence, code, name, name_ar, department code, department name, department name_ar, red only
const ROWS: Row[] = [
  [3, "vessel_arrival", "Vessel arrival and berthing", "وصول السفينة والرسو", "port_authority", "Port authority", "هيئة الميناء", false],
  [4, "discharge_and_yard", "Discharge and yard storage", "التفريغ والتخزين في الساحة", "terminal_operator", "Terminal operator", "شركة المحطة", false],
  [5, "classification_and_lane", "Classification and lane assignment", "التصنيف وتحديد المسار", "customs_risk", "Customs: risk management and tariff", "الجمارك: إدارة المخاطر والتصنيف", false],
  [6, "physical_inspection", "Physical inspection and sampling", "المعاينة الفعلية وسحب العينات", "customs_inspection", "Customs: physical inspection", "الجمارك: المعاينة الفعلية", true],
  [7, "xray_queue", "X-ray queue", "انتظار الفحص بالأشعة", "customs_xray", "Customs: X-ray scanning", "الجمارك: الفحص بالأشعة", true],
  [8, "xray_scan", "X-ray scan", "الفحص بالأشعة", "customs_xray", "Customs: X-ray scanning", "الجمارك: الفحص بالأشعة", true],
  [14, "gate_out", "Gate-out", "الخروج من البوابة", "customs_gate", "Customs: exit gate", "الجمارك: بوابة الخروج", false],
]; // prettier-ignore

export const STAGES: Stage[] = ROWS.map(
  ([sequence, code, name, name_ar, deptCode, deptName, deptNameAr, red], index) => {
    const department: Department = { id: index + 1, code: deptCode, name: deptName, name_ar: deptNameAr };
    return { id: index + 1, code, sequence, name, name_ar, department, target_minutes: code === "xray_scan" ? 5 : null, red_lane_only: red };
  },
);

export const CONTAINER = "ZZZU0000010";

// Made-up users, one per role.
export const XRAY_USER: User = { id: 1, username: "test-xray", full_name: null, role: "department", department_code: "customs_xray" };
export const SUPERVISOR: User = { id: 2, username: "test-supervisor", full_name: "Test Supervisor", role: "supervisor", department_code: null };
