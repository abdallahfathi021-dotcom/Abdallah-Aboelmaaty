import { useSearchParams } from "react-router";
import { getReleaseTimes } from "../api/client";
import { parseLane, type KpiReport, type KpiSummary } from "../api/types";
import { useApi } from "../api/useApi";
import { seesReports, useSession } from "../auth/session";
import { LaneBadge } from "../components/LaneBadge";
import { LaneFilter } from "../components/LaneFilter";
import { ErrorMessage, Loading } from "../components/Status";
import { formatDateTime, formatDuration, formatShare } from "../format";
import { useI18n } from "../i18n/context";

export function ReleaseTimesPage() {
  const { t } = useI18n();
  const session = useSession();
  if (!session || !seesReports(session.user)) {
    return <p role="alert">{t("reportsRefused")}</p>;
  }
  return <Report />;
}

/** The KPI report of a period; the API's default is the last seven days. */
function Report() {
  const { t } = useI18n();
  const [params, setParams] = useSearchParams();
  const start = params.get("start") ?? undefined;
  const end = params.get("end") ?? undefined;
  const lane = parseLane(params.get("lane"));
  const [state, reload] = useApi(
    (signal) => getReleaseTimes({ start, end, lane }, signal),
    `${start ?? ""}|${end ?? ""}|${lane ?? ""}`,
  );
  const report = state.status === "ok" ? state.data : null;

  function setFilter(key: "start" | "end" | "lane", value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
  }

  return (
    <section>
      <h1>{t("reportTitle")}</h1>
      <p className="muted">{t("reportHelp")}</p>
      {/* Stays in place on an error, so that a wrong period can be changed. */}
      <form className="filters" onSubmit={(event) => event.preventDefault()}>
        <label>
          {t("reportStart")}
          <input
            type="date"
            value={start ?? report?.start ?? ""}
            onChange={(event) => setFilter("start", event.target.value)}
          />
        </label>
        <label>
          {t("reportEnd")}
          <input
            type="date"
            value={end ?? report?.end ?? ""}
            onChange={(event) => setFilter("end", event.target.value)}
          />
        </label>
        <LaneFilter lane={lane} onChange={(value) => setFilter("lane", value)} />
      </form>
      {state.status === "loading" && <Loading />}
      {state.status === "error" && <ErrorMessage error={state.error} onRetry={reload} />}
      {report && <ReportTables report={report} />}
    </section>
  );
}

function ReportTables({ report }: { report: KpiReport }) {
  const { t, locale, name } = useI18n();
  const departments = new Map(
    report.departments.map((d) => [
      d.department_code,
      name({ name: d.department_name, name_ar: d.department_name_ar }),
    ]),
  );
  const measureColumns = (
    <>
      <th scope="col">{t("reportCount")}</th>
      <th scope="col">{t("reportMedian")}</th>
      <th scope="col">{t("reportP90")}</th>
    </>
  );

  return (
    <>
      <table>
        <thead>
          <tr>
            <th scope="col">{t("reportMeasure")}</th>
            {measureColumns}
          </tr>
        </thead>
        <tbody>
          {(["total_release", "customs_release", "post_release", "waiting"] as const).map((key) => (
            <tr key={key}>
              <th scope="row">{t(`kpi_${key}`)}</th>
              <SummaryCells summary={report[key]} />
            </tr>
          ))}
        </tbody>
      </table>

      <h2>{t("reportStages")}</h2>
      <table>
        <thead>
          <tr>
            <th scope="col">{t("stage")}</th>
            <th scope="col">{t("department")}</th>
            {measureColumns}
            <th scope="col">{t("reportOverTargetNow")}</th>
          </tr>
        </thead>
        <tbody>
          {report.stages.map((stage) => (
            <tr key={stage.stage_code}>
              <th scope="row">{name({ name: stage.stage_name, name_ar: stage.stage_name_ar })}</th>
              <td>{departments.get(stage.department_code) ?? stage.department_code}</td>
              <SummaryCells summary={stage.visits} />
              <td>{stage.target_minutes === null ? t("noTarget") : stage.over_target_now}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <h2>{t("agencyReviews")}</h2>
      <table>
        <thead>
          <tr>
            <th scope="col">{t("reportAgency")}</th>
            {measureColumns}
            <th scope="col">{t("reportPendingNow")}</th>
          </tr>
        </thead>
        <tbody>
          {report.agencies.map((agency) => (
            <tr key={agency.agency_code}>
              <th scope="row">{name({ name: agency.agency_name, name_ar: agency.agency_name_ar })}</th>
              <SummaryCells summary={agency.reviews} />
              <td>{agency.pending_now}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <h2>{t("reportXray")}</h2>
      <p className="muted">{t("reportXrayHelp")}</p>
      <table>
        <thead>
          <tr>
            <th scope="col">{t("xrayEndorsement")}</th>
            <th scope="col">{t("reportChecked")}</th>
            <th scope="col">{t("reportViolations")}</th>
            <th scope="col">{t("reportRate")}</th>
          </tr>
        </thead>
        <tbody>
          {report.xray_hits.map((row) => (
            <tr key={row.endorsement}>
              <th scope="row">{t(`xray_${row.endorsement}`)}</th>
              <td>{row.checked}</td>
              <td>{row.violations}</td>
              <td>{row.rate === null ? "–" : formatShare(row.rate, locale)}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <h2>{t("reportLanes")}</h2>
      <table>
        <thead>
          <tr>
            <th scope="col">{t("lane")}</th>
            <th scope="col">{t("reportShare")}</th>
            {measureColumns}
          </tr>
        </thead>
        <tbody>
          {report.lanes.map((row) => (
            <tr key={row.lane ?? "none"}>
              <th scope="row">
                <LaneBadge lane={row.lane} />
              </th>
              <td>{formatShare(row.share, locale)}</td>
              <SummaryCells summary={row.total_release} />
            </tr>
          ))}
        </tbody>
      </table>
      <p className="muted">{t("asOf", { time: formatDateTime(report.as_of, locale) })}</p>
    </>
  );
}

function SummaryCells({ summary }: { summary: KpiSummary }) {
  const { locale } = useI18n();
  const time = (seconds: number | null) =>
    seconds === null ? "–" : formatDuration(seconds, locale);
  return (
    <>
      <td>{summary.count}</td>
      <td>{time(summary.median_seconds)}</td>
      <td>{time(summary.p90_seconds)}</td>
    </>
  );
}
