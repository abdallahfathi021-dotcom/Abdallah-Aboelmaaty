import type { Lane } from "../api/types";
import { useI18n } from "../i18n/context";

export function LaneBadge({ lane }: { lane: Lane | null }) {
  const { t } = useI18n();
  if (lane === null) return <span className="lane lane-none">{t("laneUnknown")}</span>;
  return <span className={`lane lane-${lane}`}>{t(`lane_${lane}`)}</span>;
}
