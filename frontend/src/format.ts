// Times are shown in the port's time zone, whatever the browser's is, so
// every department reads the same clock.
export const PORT_TIMEZONE: string = import.meta.env.VITE_PORT_TIMEZONE ?? "Africa/Cairo";

const MINUTE = 60;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

function unit(locale: string, name: "day" | "hour" | "minute", value: number): string {
  // Arabic needs the long form to get dual and plural right (يومان، 11 يومًا).
  const unitDisplay = locale.startsWith("ar") ? "long" : "short";
  return new Intl.NumberFormat(locale, { style: "unit", unit: name, unitDisplay }).format(value);
}

/**
 * A duration in seconds, as at most two units: "2 days 5 hr", "3 hr 20 min",
 * "45 min". Under a minute shows as 0 minutes.
 */
export function formatDuration(seconds: number, locale: string): string {
  const total = Math.max(0, Math.floor(seconds));
  const days = Math.floor(total / DAY);
  const hours = Math.floor((total % DAY) / HOUR);
  const minutes = Math.floor((total % HOUR) / MINUTE);

  const parts: string[] = [];
  if (days > 0) {
    parts.push(unit(locale, "day", days));
    if (hours > 0) parts.push(unit(locale, "hour", hours));
  } else if (hours > 0) {
    parts.push(unit(locale, "hour", hours));
    if (minutes > 0) parts.push(unit(locale, "minute", minutes));
  } else {
    parts.push(unit(locale, "minute", minutes));
  }
  return new Intl.ListFormat(locale, { type: "unit", style: "narrow" }).format(parts);
}

export function formatDateTime(iso: string, locale: string, timeZone = PORT_TIMEZONE): string {
  return new Intl.DateTimeFormat(locale, {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone,
  }).format(new Date(iso));
}

/** A calendar day (YYYY-MM-DD) as the port shows it. */
export function formatDay(day: string, locale: string): string {
  // Noon UTC keeps the date the same in every time zone.
  return new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeZone: "UTC" }).format(
    new Date(`${day}T12:00:00Z`),
  );
}

/** A share between 0 and 1, as a percentage: 0.125 is "12.5%". */
export function formatShare(share: number, locale: string): string {
  return new Intl.NumberFormat(locale, { style: "percent", maximumFractionDigits: 1 }).format(share);
}
