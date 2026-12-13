import { Link } from "react-router";
import { getStages } from "../api/client";
import { useApi } from "../api/useApi";
import { ErrorMessage, Loading } from "../components/Status";
import { departmentsInPathOrder } from "../departments";
import { useI18n } from "../i18n/context";

export function DepartmentsPage() {
  const { t, name } = useI18n();
  const [state, reload] = useApi((signal) => getStages(signal), "stages");

  if (state.status === "loading") return <Loading />;
  if (state.status === "error") return <ErrorMessage error={state.error} onRetry={reload} />;

  return (
    <section>
      <h1>{t("departmentsTitle")}</h1>
      <p className="muted">{t("departmentsHelp")}</p>
      <ul className="departments">
        {departmentsInPathOrder(state.data).map(({ department, stages }) => (
          <li key={department.code}>
            <Link to={`/departments/${department.code}`}>{name(department)}</Link>
            <div className="muted">{stages.map((stage) => name(stage)).join(" · ")}</div>
          </li>
        ))}
      </ul>
    </section>
  );
}
