import { Link } from "react-router";
import { ApiError, type DepartmentAlerts } from "../api/client";
import type { Alert } from "../api/types";
import type { ApiState } from "../api/useApi";
import { formatDateTime } from "../format";
import { useI18n } from "../i18n/context";

interface Props {
  state: ApiState<DepartmentAlerts>;
  stageNames: Map<string, string>;
  // Server time of the board, to tell "ends" from "ended".
  asOf: string;
}

/** Count and list of a department's open delay alerts, oldest first. */
export function AlertsPanel({ state, stageNames, asOf }: Props) {
  const { t, locale } = useI18n();
  if (state.status === "loading") return null;

  if (state.status === "error") {
    const { error } = state;
    const needsLogin = error instanceof ApiError && (error.status === 401 || error.status === 403);
    return <p className="muted">{t(needsLogin ? "alertsNeedLogin" : "alertsError")}</p>;
  }

  function describe(alert: Alert): string {
    const time = formatDateTime(alert.due_at, locale);
    if (alert.kind === "free_storage_ending") {
      const ended = Date.parse(alert.due_at) <= Date.parse(asOf);
      return t(ended ? "alertStorageEnded" : "alertStorageEnds", { time });
    }
    return t("alertOverTarget", {
      stage: stageNames.get(alert.stage_code) ?? alert.stage_code,
      time,
    });
  }

  const { summary, alerts } = state.data;
  return (
    <section className="alerts" aria-labelledby="alerts-title">
      <h2 id="alerts-title">
        {t("alertsTitle")}{" "}
        <span className={summary.open > 0 ? "tag tag-hold" : "tag"}>{summary.open}</span>
      </h2>
      {summary.open === 0 ? (
        <p className="muted">{t("alertsNone")}</p>
      ) : (
        <ul>
          {alerts.map((alert) => (
            <li key={alert.id}>
              <Link to={`/containers/${alert.container_number}`} className="mono" dir="ltr">
                {alert.container_number}
              </Link>{" "}
              {describe(alert)}
            </li>
          ))}
        </ul>
      )}
      {summary.open > alerts.length && (
        <p className="muted">{t("showingOf", { shown: alerts.length, total: summary.open })}</p>
      )}
    </section>
  );
}
