// Who is signed in, kept in the browser tab's session storage: it survives a
// reload and is forgotten when the tab is closed. Port computers are shared,
// so the login is never written to local storage.
import { useSyncExternalStore } from "react";
import type { User } from "../api/types";

export interface Session {
  token: string;
  user: User;
}

const SESSION_KEY = "session";
// Set when the server refused the login, to say why the login page is back.
const ENDED_KEY = "session-ended";

const listeners = new Set<() => void>();

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function changed(): void {
  listeners.forEach((listener) => listener());
}

function parse(raw: string | null): Session | null {
  if (raw === null) return null;
  try {
    const value = JSON.parse(raw) as Partial<Session> | null;
    return value?.token && value.user ? { token: value.token, user: value.user } : null;
  } catch {
    return null;
  }
}

// Parsed once per stored text, so that React gets the same object each time.
let cachedRaw: string | null = null;
let cached: Session | null = null;

export function getSession(): Session | null {
  const raw = window.sessionStorage.getItem(SESSION_KEY);
  if (raw !== cachedRaw) {
    cachedRaw = raw;
    cached = parse(raw);
  }
  return cached;
}

export function startSession(session: Session): void {
  window.sessionStorage.setItem(SESSION_KEY, JSON.stringify(session));
  window.sessionStorage.removeItem(ENDED_KEY);
  changed();
}

export function clearSession(): void {
  window.sessionStorage.removeItem(SESSION_KEY);
  window.sessionStorage.removeItem(ENDED_KEY);
  changed();
}

/**
 * The server refused `token`. Does nothing when another login has replaced it
 * since: the refusal is then a late answer to an old request.
 */
export function sessionRefused(token: string): void {
  if (getSession()?.token !== token) return;
  window.sessionStorage.removeItem(SESSION_KEY);
  window.sessionStorage.setItem(ENDED_KEY, "1");
  changed();
}

export function useSession(): Session | null {
  return useSyncExternalStore(subscribe, getSession);
}

export function useSessionEnded(): boolean {
  return useSyncExternalStore(
    subscribe,
    () => window.sessionStorage.getItem(ENDED_KEY) !== null,
  );
}

/** The release time report is for supervisors and admins, as in the API. */
export function seesReports(user: User): boolean {
  return user.role === "supervisor" || user.role === "admin";
}
