import type { RouteStage } from "../api/types";
import { useI18n } from "../i18n/context";

/** A stage and the department that owns it, or `empty` when there is none. */
export function RouteStageName({
  stage,
  empty,
}: {
  stage: RouteStage | null | undefined;
  empty: string;
}) {
  const { name } = useI18n();
  if (!stage) return <span className="muted">{empty}</span>;
  return (
    <>
      {name(stage)}
      <div className="muted route-department">{name(stage.department)}</div>
    </>
  );
}
