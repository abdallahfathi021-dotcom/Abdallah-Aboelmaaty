import { useCallback, useEffect } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { ApiError, getDepartmentAlerts, getDepartmentBoard } from "../api/client";
import { parseLane } from "../api/types";
import { useApi } from "../api/useApi";
import { AlertsPanel } from "../components/AlertsPanel";
import { LaneBadge } from "../components/LaneBadge";
import { LaneFilter } from "../components/LaneFilter";
import { RouteStageName } from "../components/RouteStageName";
import { ErrorMessage, Loading } from "../components/Status";
import { formatDateTime, formatDay, formatDuration } from "../format";
import { useI18n } from "../i18n/context";

// Boards are left open on a screen, so they refresh themselves.
export const BOARD_REFRESH_MS = 60_000;

export function DepartmentBoardPage() {
  const { t, locale, name } = useI18n();
  const code = useParams().code ?? "";
  const [params, setParams] = useSearchParams();
  const lane = parseLane(params.get("lane"));
  const day = params.get("day") ?? undefined;

  const [state, reload] = useApi(
    (signal) => getDepartmentBoard(code, { lane, day }, signal),
    `${code}|${lane ?? ""}|${day ?? ""}`,
  );

  // Loaded on their own: every user sees the board, but not everyone the alerts.
  const [alerts, reloadAlerts] = useApi((signal) => getDepartmentAlerts(code, signal), code);

  const refresh = useCallback(() => {
    reload();
    reloadAlerts();
  }, [reload, reloadAlerts]);

  useEffect(() => {
    const timer = window.setInterval(refresh, BOARD_REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [refresh]);

  function setFilter(key: "lane" | "day", value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
  }

  if (state.status === "loading") return <Loading />;
  if (state.status === "error") {
    if (state.error instanceof ApiError && state.error.status === 404) {
      return (
        <section>
          <p role="alert">{state.error.message}</p>
          <Link to="/departments">{t("allDepartments")}</Link>
        </section>
      );
    }
    return <ErrorMessage error={state.error} onRetry={reload} />;
  }

  const board = state.data;
  const stageNames = new Map(
    board.stages.map((s) => [s.stage_code, name({ name: s.stage_name, name_ar: s.stage_name_ar })]),
  );
  const dayLabel = formatDay(board.day, locale);

  return (
    <section className="board">
      <p>
        <Link to="/departments">{t("allDepartments")}</Link>
      </p>
      <div className="page-head">
        <h1>{t("boardTitle", { department: name(board.department) })}</h1>
        <button type="button" onClick={refresh}>
          {t("refresh")}
        </button>
      </div>

      <AlertsPanel state={alerts} stageNames={stageNames} asOf={board.as_of} />

      <form className="filters" onSubmit={(event) => event.preventDefault()}>
        <LaneFilter lane={lane} onChange={(value) => setFilter("lane", value)} />
        <label>
          {t("filterDay")}
          <input
            type="date"
            value={day ?? board.day}
            onChange={(event) => setFilter("day", event.target.value)}
          />
        </label>
      </form>

      <h2>{t("boardStages")}</h2>
      <div className="stage-cards">
        {board.stages.map((stage) => (
          <article key={stage.stage_code} className="stage-card">
            <h3>{stageNames.get(stage.stage_code)}</h3>
            <dl>
              <div>
                <dt>{t("inStageNow")}</dt>
                <dd>{stage.in_stage_now}</dd>
              </div>
              <div>
                <dt>{t("enteredOnDay", { day: dayLabel })}</dt>
                <dd>{stage.entered_on_day}</dd>
              </div>
              <div>
                <dt>{t("leftOnDay", { day: dayLabel })}</dt>
                <dd>{stage.left_on_day}</dd>
              </div>
              <div>
                <dt>{t("target")}</dt>
                <dd>
                  {stage.target_minutes === null
                    ? t("noTarget")
                    : formatDuration(stage.target_minutes * 60, locale)}
                </dd>
              </div>
            </dl>
          </article>
        ))}
      </div>

      <h2>{t("boardContainers")}</h2>
      {board.containers.length === 0 ? (
        <p className="muted">{t("noContainers")}</p>
      ) : (
        <>
          <table>
            <thead>
              <tr>
                <th scope="col">{t("container")}</th>
                <th scope="col">{t("cameFrom")}</th>
                <th scope="col">{t("stage")}</th>
                <th scope="col">{t("expectedNext")}</th>
                <th scope="col">{t("lane")}</th>
                <th scope="col">{t("entered")}</th>
                <th scope="col">{t("dwell")}</th>
                <th scope="col">{t("target")}</th>
              </tr>
            </thead>
            <tbody>
              {board.containers.map((row) => (
                <tr
                  key={`${row.container_number}|${row.stage_code}`}
                  className={row.over_target ? "over-target" : undefined}
                >
                  <td>
                    <Link to={`/containers/${row.container_number}`} className="mono" dir="ltr">
                      {row.container_number}
                    </Link>
                    {row.open_hold && <span className="tag tag-hold">{t("onHold")}</span>}
                  </td>
                  <td>
                    <RouteStageName stage={row.came_from} empty="–" />
                  </td>
                  <td>
                    {stageNames.get(row.stage_code) ?? row.stage_code}
                    {row.after_xray && (
                      <div className="tag">
                        {t("returnAfterXray", { endorsement: t(`xray_${row.after_xray}`) })}
                      </div>
                    )}
                  </td>
                  <td>
                    <RouteStageName stage={row.expected_next} empty={t("nextUnknown")} />
                  </td>
                  <td>
                    <LaneBadge lane={row.lane} />
                  </td>
                  <td>{formatDateTime(row.entered_at, locale)}</td>
                  <td>{formatDuration(row.dwell_seconds, locale)}</td>
                  <td>
                    {row.over_target === null
                      ? t("noTarget")
                      : row.over_target
                        ? t("overTarget")
                        : t("withinTarget")}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {board.total_containers > board.containers.length && (
            <p className="muted">
              {t("showingOf", { shown: board.containers.length, total: board.total_containers })}
            </p>
          )}
        </>
      )}
      <p className="muted">{t("asOf", { time: formatDateTime(board.as_of, locale) })}</p>
    </section>
  );
}
