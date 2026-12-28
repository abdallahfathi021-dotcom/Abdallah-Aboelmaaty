import type {
  Alert,
  AlertSummary,
  Container,
  Department,
  DepartmentBoard,
  Lane,
  Stage,
  Timeline,
} from "./types";

// Requests go to /api, which is forwarded to the backend: by the Vite dev and
// preview servers (vite.config.ts) and by nginx in production (nginx.conf).
// VITE_API_BASE overrides it for other setups.
const API_BASE: string = import.meta.env.VITE_API_BASE ?? "/api";

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    headers: { Accept: "application/json" },
    signal,
  });
  if (!response.ok) {
    let message = response.statusText;
    try {
      const body: unknown = await response.json();
      if (body && typeof body === "object" && "detail" in body && typeof body.detail === "string") {
        message = body.detail;
      }
    } catch {
      // Not a JSON error body; keep the status text.
    }
    throw new ApiError(response.status, message);
  }
  return (await response.json()) as T;
}

export function getStages(signal?: AbortSignal): Promise<Stage[]> {
  return getJson("/stages", signal);
}

export function getDepartments(signal?: AbortSignal): Promise<Department[]> {
  return getJson("/departments", signal);
}

export function getContainer(number: string, signal?: AbortSignal): Promise<Container> {
  return getJson(`/containers/${encodeURIComponent(number)}`, signal);
}

export const MATCHES_SHOWN = 20;

/**
 * Containers whose number contains `part`, those ending with it first. Asks
 * for one more than MATCHES_SHOWN, so the caller can tell that there are more.
 */
export function searchContainers(part: string, signal?: AbortSignal): Promise<Container[]> {
  const params = new URLSearchParams({ q: part, limit: String(MATCHES_SHOWN + 1) });
  return getJson(`/containers?${params.toString()}`, signal);
}

export function getTimeline(number: string, signal?: AbortSignal): Promise<Timeline> {
  return getJson(`/containers/${encodeURIComponent(number)}/timeline`, signal);
}

export const ALERTS_SHOWN = 20;

export interface DepartmentAlerts {
  summary: AlertSummary;
  // The oldest open alerts, at most ALERTS_SHOWN.
  alerts: Alert[];
}

/** Open alerts of a department. Needs a login: 401 or 403 for anyone else. */
export async function getDepartmentAlerts(
  code: string,
  signal?: AbortSignal,
): Promise<DepartmentAlerts> {
  const department = encodeURIComponent(code);
  const [summary, alerts] = await Promise.all([
    getJson<AlertSummary>(`/alerts/summary?department=${department}`, signal),
    getJson<Alert[]>(`/alerts?department=${department}&limit=${ALERTS_SHOWN}`, signal),
  ]);
  return { summary, alerts };
}

export interface BoardFilters {
  lane?: Lane;
  day?: string;
}

export function getDepartmentBoard(
  code: string,
  filters: BoardFilters = {},
  signal?: AbortSignal,
): Promise<DepartmentBoard> {
  const params = new URLSearchParams();
  if (filters.lane) params.set("lane", filters.lane);
  if (filters.day) params.set("day", filters.day);
  const query = params.size > 0 ? `?${params.toString()}` : "";
  return getJson(`/departments/${encodeURIComponent(code)}/containers${query}`, signal);
}
