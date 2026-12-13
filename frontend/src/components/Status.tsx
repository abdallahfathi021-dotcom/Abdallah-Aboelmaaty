import { ApiError } from "../api/client";
import { useI18n } from "../i18n/context";

export function Loading() {
  const { t } = useI18n();
  return (
    <p className="muted" role="status">
      {t("loading")}
    </p>
  );
}

export function ErrorMessage({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const { t } = useI18n();
  // Server messages are in English; show ours unless the API explained why.
  const text = error instanceof ApiError && error.status < 500 ? error.message : t("errorGeneric");
  return (
    <div className="error" role="alert">
      <p>{text}</p>
      {onRetry && (
        <button type="button" onClick={onRetry}>
          {t("retry")}
        </button>
      )}
    </div>
  );
}
