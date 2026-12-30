import { Link, useParams } from "react-router";
import { ApiError, getStages, getTimeline } from "../api/client";
import type {
  AgencyReview,
  Hold,
  InspectionResult,
  Stage,
  StageVisit,
  XrayEndorsement,
} from "../api/types";
import { useApi } from "../api/useApi";
import { LaneBadge } from "../components/LaneBadge";
import { RouteStageName } from "../components/RouteStageName";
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
  const endorsement = (value: XrayEndorsement) => t(`xray_${value}`);
  const holds = timeline.holds ?? [];
  const agencyReviews = timeline.agency_reviews ?? [];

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
        {timeline.xray_endorsement && (
          <div>
            <dt>{t("xrayEndorsement")}</dt>
            <dd>{endorsement(timeline.xray_endorsement)}</dd>
          </div>
        )}
      </dl>

      {timeline.return_inspection_pending && (
        <p className="warning" role="status">
          {t("returnPending", { endorsement: endorsement(timeline.return_inspection_pending) })}
        </p>
      )}
      {holds.length > 0 && <Holds holds={holds} />}

      <div className="where-now">
        <h2>{t("whereNow")}</h2>
        <WhereNow
          current={timeline.current}
          completedAt={timeline.completed_at}
          startedAt={timeline.started_at}
          stages={byCode}
        />
        {timeline.started_at !== null && timeline.completed_at === null && (
          <dl className="facts">
            <div>
              <dt>{t("cameFrom")}</dt>
              <dd>
                <RouteStageName stage={timeline.came_from} empty="–" />
              </dd>
            </div>
            <div>
              <dt>{t("expectedNext")}</dt>
              <dd>
                <RouteStageName stage={timeline.expected_next} empty={t("nextUnknown")} />
              </dd>
            </div>
          </dl>
        )}
      </div>

      {agencyReviews.length > 0 && (
        <AgencyReviews reviews={agencyReviews} asOf={timeline.as_of} />
      )}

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
                    {visit.after_xray && (
                      <span className="tag">
                        {t("returnAfterXray", { endorsement: endorsement(visit.after_xray) })}
                      </span>
                    )}{" "}
                    {t("entered")} {time(visit.entered_at)}
                    <RecordedBy user={visit.entered_by} />
                    {" – "}
                    {visit.exited_at
                      ? `${t("left")} ${time(visit.exited_at)}`
                      : t("stillThere")}
                    <RecordedBy user={visit.exited_by} />{" "}
                    ({duration(visit.dwell_seconds)})
                    {visit.stage_code === "xray_scan" && isEndorsement(visit.outcome) && (
                      <>
                        {" · "}
                        {t("xrayEndorsement")}: <strong>{endorsement(visit.outcome)}</strong>
                      </>
                    )}
                    {visit.after_xray && isInspectionResult(visit.outcome) && (
                      <>
                        {" · "}
                        {t("inspectionResult")}: <strong>{t(`inspection_${visit.outcome}`)}</strong>
                      </>
                    )}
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

function RecordedBy({ user }: { user: string | null | undefined }) {
  const { t } = useI18n();
  if (!user) return null;
  return (
    <span className="muted">
      {" "}
      {t("recordedBy")} <bdi>{user}</bdi>
    </span>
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

function isEndorsement(value: string | null | undefined): value is XrayEndorsement {
  return value === "no_notes" || value === "densities" || value === "suspicion";
}

function isInspectionResult(value: string | null | undefined): value is InspectionResult {
  return value === "violation_found" || value === "no_violation_found";
}

function AgencyReviews({ reviews, asOf }: { reviews: AgencyReview[]; asOf: string }) {
  const { t, locale, name } = useI18n();
  const time = (iso: string) => formatDateTime(iso, locale);
  // Reviews come in sampling order, and an agency's latest one is what counts.
  const latest = new Map(reviews.map((review) => [review.agency.code, review.id]));
  return (
    <div className="agency-reviews">
      <h2>{t("agencyReviews")}</h2>
      <p className="muted">{t("agencyReviewsHelp")}</p>
      <ul>
        {reviews.map((review) => {
          const superseded = latest.get(review.agency.code) !== review.id;
          const end = review.decided_at ?? asOf;
          // A sample can be a few minutes ahead of the server's clock.
          const seconds = Math.max(0, (Date.parse(end) - Date.parse(review.sampled_at)) / 1000);
          const blocks = review.status === "rejected" && !superseded;
          return (
            <li key={review.id} className={blocks ? "warning" : undefined}>
              <strong>{name(review.agency)}</strong>
              {": "}
              {t(superseded ? "agency_resampled" : `agency_${review.status}`)}
              <div className="muted">
                {t("agencySampled", { time: time(review.sampled_at) })}
                {review.decided_at && (
                  <>
                    {" – "}
                    {t("agencyDecided", { time: time(review.decided_at) })}
                  </>
                )}{" "}
                ({formatDuration(seconds, locale)})
              </div>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function Holds({ holds }: { holds: Hold[] }) {
  const { t, locale } = useI18n();
  const time = (iso: string) => formatDateTime(iso, locale);
  return (
    <div className="holds">
      <h2>{t("holds")}</h2>
      <ul>
        {holds.map((hold) => (
          <li key={hold.id} className={hold.status === "open" ? "warning" : undefined}>
            <strong>{t(hold.status === "open" ? "holdOpen" : "holdClosed")}</strong>
            <div>
              <span dir="ltr">
                {t("holdPapers", { report: hold.report_number, memo: hold.memo_number })}
              </span>
              {" · "}
              {t("holdRaised", { time: time(hold.raised_at) })}
            </div>
            {hold.closed_at && (
              <div className="muted">
                {t(hold.committee_head ? "holdClosedBy" : "holdClosedByOfficer", {
                  time: time(hold.closed_at),
                  head: hold.committee_head ?? "",
                  officer: hold.movement_officer ?? "",
                  committee: (hold.committee_members ?? []).join("، "),
                })}
              </div>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
