import { useCallback, useEffect, useState } from "react";

export type ApiState<T> =
  | { status: "loading" }
  | { status: "error"; error: unknown }
  | { status: "ok"; data: T };

const LOADING = { status: "loading" } as const;

/**
 * Runs `load` when `key` changes and on reload(). While a new key loads, the
 * state is "loading"; a reload keeps showing the current data until the new
 * answer arrives. A request that is superseded is aborted and ignored.
 */
export function useApi<T>(
  load: (signal: AbortSignal) => Promise<T>,
  key: string,
): [ApiState<T>, () => void] {
  const [result, setResult] = useState<{ key: string; state: ApiState<T> } | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal).then(
      (data) => {
        if (!controller.signal.aborted) setResult({ key, state: { status: "ok", data } });
      },
      (error: unknown) => {
        if (!controller.signal.aborted) setResult({ key, state: { status: "error", error } });
      },
    );
    return () => controller.abort();
    // `load` is recreated every render; `key` says when the request changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, attempt]);

  const reload = useCallback(() => setAttempt((n) => n + 1), []);
  return [result !== null && result.key === key ? result.state : LOADING, reload];
}
