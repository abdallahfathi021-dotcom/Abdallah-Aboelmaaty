import { LANES, type Lane } from "../api/types";
import { useI18n } from "../i18n/context";

interface Props {
  lane: Lane | undefined;
  // An empty string for all lanes.
  onChange: (value: string) => void;
}

export function LaneFilter({ lane, onChange }: Props) {
  const { t } = useI18n();
  return (
    <label>
      {t("filterLane")}
      <select value={lane ?? ""} onChange={(event) => onChange(event.target.value)}>
        <option value="">{t("filterAllLanes")}</option>
        {LANES.map((value) => (
          <option key={value} value={value}>
            {t(`lane_${value}`)}
          </option>
        ))}
      </select>
    </label>
  );
}
