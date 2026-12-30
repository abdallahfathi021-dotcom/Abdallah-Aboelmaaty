import { getSession, sessionRefused } from "../auth/session";
import type {
  Alert,
  AlertSummary,
  Container,
  Department,
  DepartmentBoard,
  KpiReport,
  Lane,
  LoginResult,
  Stage,
  Timeline,
} from "./types";

// Requests go to /api, which is forwarded to the backend: by the Vite dev and
// preview servers (vite.config.ts) and by nginx in production (nginx.conf).
// VITE_API_BASE overrides it for other setups.
const API_BASE: string = import.meta.env.VITE_API_BASE ?? "/api";

export class ApiError extends Error {
  readonly status: number;
  /** Seconds to wait before trying again, if the server said so. */
  readonly retryAfter: number | null;

  constructor(status: number, message: string, retryAfter: number | null = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.retryAfter = retryAfter;
  }
}

/** Sends a request, signed in with `token` if there is one, and throws ApiError if refused. */
async function send(
  path: string,
  init: RequestInit & { headers?: Record<string, string> },
  token: string | undefined,
): Promise<Response> {
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      Accept: "application/json",
      ...init.headers,
      ...(token === undefined ? {} : { Authorization: `Bearer ${token}` }),
    },
  });
  if (!response.ok) {
    // Expired, revoked, or the account changed: back to the login page.
    if (response.status === 401 && token !== undefined) sessionRefused(token);
    let message = response.statusText;
    try {
      const body: unknown = await response.json();
      if (body && typeof body === "object" && "detail" in body && typeof body.detail === "string") {
        message = body.detail;
      }
    } catch {
      // Not a JSON error body; keep the status text.
    }
    // Missing, or a date instead of seconds: 0 or NaN, so null.
    const retryAfter = Number(response.headers.get("Retry-After")) || null;
    throw new ApiError(response.status, message, retryAfter);
  }
  return response;
}

async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await send(path, { signal }, getSession()?.token);
  return (await response.json()) as T;
}

export async function login(username: string, password: string): Promise<LoginResult> {
  const init = {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
  };
  const response = await send("/auth/login", init, undefined);
  return (await response.json()) as LoginResult;
}

/** Revokes the token on the server. */
export async function logout(token: string): Promise<void> {
  await send("/auth/logout", { method: "POST" }, token);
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

/** Open alerts of a department: 403 for users of another department. */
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

export interface ReportFilters {
  start?: string;
  end?: string;
  lane?: Lane;
}

/** Release time KPIs. For supervisors and admins: 403 for anyone else. */
export function getReleaseTimes(
  { start, end, lane }: ReportFilters,
  signal?: AbortSignal,
): Promise<KpiReport> {
  const params = new URLSearchParams();
  if (start) params.set("start", start);
  if (end) params.set("end", end);
  if (lane) params.set("lane", lane);
  const query = params.size > 0 ? `?${params.toString()}` : "";
  return getJson(`/kpis/release-times${query}`, signal);
}
