import { Link, useParams } from "react-router";
import { ApiError, getStages, getTimeline } from "../api/client";
import type { Stage, StageVisit } from "../api/types";
import { useApi } from "../api/useApi";
import { LaneBadge } from "../components/LaneBadge";
import { ErrorMessage, Loading } from "../components/Status";
import { normalize } from "../containerNumber";
import { formatDateTime, formatDuration } from "../format";
import { useI18n } from "../i18n/context";
import { buildPath, type StageStatus } from "../timelinePath";

const STATUS_LABEL = {
  done: "statusDone",
  current: "statusCurrent",
  pending: "statusPending",
  skipped: "statusSkipped",
} as const satisfies Record<StageStatus, string>;

export function TimelinePage() {
  const { t, locale, name } = useI18n();
  const number = normalize(useParams().number ?? "");
  const [state, reload] = useApi(
    (signal) => Promise.all([getStages(signal), getTimeline(number, signal)]),
    number,
  );

  if (state.status === "loading") return <Loading />;
  if (state.status === "error") {
    if (state.error instanceof ApiError && state.error.status === 404) {
      return (
        <section>
          <p role="alert">{t("notFound", { number })}</p>
          <Link to="/">{t("backToSearch")}</Link>
        </section>
      );
    }
    return <ErrorMessage error={state.error} onRetry={reload} />;
  }

  const [stages, timeline] = state.data;
  const byCode = new Map(stages.map((s) => [s.code, s]));
  const rows = buildPath(stages, timeline);
  const time = (iso: string) => formatDateTime(iso, locale);
  const duration = (seconds: number) => formatDuration(seconds, locale);

  return (
    <section className="timeline">
      <div className="page-head">
        <h1>{t("timelineTitle", { number: timeline.container_number })}</h1>
        <button type="button" onClick={reload}>
          {t("refresh")}
        </button>
      </div>

      <dl className="facts">
        <div>
          <dt>{t("lane")}</dt>
          <dd>
            <LaneBadge lane={timeline.lane} />
          </dd>
        </div>
        <div>
          <dt>{t("elapsed")}</dt>
          <dd>{duration(timeline.elapsed_seconds)}</dd>
        </div>
        <div>
          <dt>{t("waiting")}</dt>
          <dd>{duration(timeline.waiting_seconds)}</dd>
        </div>
      </dl>

      <div className="where-now">
        <h2>{t("whereNow")}</h2>
        <WhereNow
          current={timeline.current}
          completedAt={timeline.completed_at}
          startedAt={timeline.started_at}
          stages={byCode}
        />
      </div>

      <h2>{t("path")}</h2>
      <ol className="path">
        {rows.map((row) => (
          <li key={row.stage.code} className={`step step-${row.status}`}>
            <div className="step-head">
              <span className="step-seq">{row.stage.sequence}</span>
              <span className="step-name">{name(row.stage)}</span>
              <span className={`step-status status-${row.status}`}>
                {t(STATUS_LABEL[row.status])}
              </span>
            </div>
            <div className="step-meta muted">
              {name(row.stage.department)}
              {row.stage.red_lane_only && ` · ${t("redLaneOnly")}`}
              {row.visits.length > 0 && ` · ${t("timeInStage")}: ${duration(row.totalSeconds)}`}
            </div>
            {row.visits.length > 0 && (
              <ul className="visits">
                {row.visits.map((visit) => (
                  <li key={visit.entered_at}>
                    {t("entered")} {time(visit.entered_at)}
                    {" – "}
                    {visit.exited_at
                      ? `${t("left")} ${time(visit.exited_at)}`
                      : t("stillThere")}{" "}
                    ({duration(visit.dwell_seconds)})
                  </li>
                ))}
              </ul>
            )}
          </li>
        ))}
      </ol>
      <p className="muted">{t("asOf", { time: time(timeline.as_of) })}</p>
    </section>
  );
}

function WhereNow({
  current,
  completedAt,
  startedAt,
  stages,
}: {
  current: StageVisit[];
  completedAt: string | null;
  startedAt: string | null;
  stages: Map<string, Stage>;
}) {
  const { t, locale, name } = useI18n();
  if (completedAt) return <p>{t("completed", { time: formatDateTime(completedAt, locale) })}</p>;
  if (startedAt === null) return <p>{t("notStarted")}</p>;
  if (current.length === 0) return <p className="warning">{t("betweenStages")}</p>;
  return (
    <ul className="current">
      {current.map((visit) => {
        const stage = stages.get(visit.stage_code);
        return (
          <li key={visit.stage_code}>
            <strong>{stage ? name(stage) : visit.stage_name}</strong>
            {stage && (
              <>
                {" · "}
                {t("department")}: {name(stage.department)}
              </>
            )}
            <div className="muted">
              {t("inStageSince", {
                time: formatDateTime(visit.entered_at, locale),
                duration: formatDuration(visit.dwell_seconds, locale),
              })}
            </div>
          </li>
        );
      })}
    </ul>
  );
}
