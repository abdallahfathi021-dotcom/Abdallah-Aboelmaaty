import { describe, expect, it } from "vitest";
import { formatDateTime, formatDay, formatDuration } from "./format";

const HOUR = 3600;

describe("formatDuration", () => {
  // Unit abbreviations vary a little between ICU versions ("min" or "mins").
  it("shows at most two units in English", () => {
    expect(formatDuration(45 * 60, "en-GB")).toMatch(/^45 mins?$/);
    expect(formatDuration(3 * HOUR + 20 * 60, "en-GB")).toMatch(/^3 hrs? 20 mins?$/);
    expect(formatDuration(2 * 24 * HOUR + 5 * HOUR + 59 * 60, "en-GB")).toMatch(/^2 days 5 hrs?$/);
    expect(formatDuration(24 * HOUR, "en-GB")).toBe("1 day");
  });

  it("never shows a negative duration", () => {
    expect(formatDuration(-30, "en-GB")).toMatch(/^0 mins?$/);
  });

  it("uses Arabic units with Latin digits", () => {
    const text = formatDuration(11 * 24 * HOUR + 3 * HOUR, "ar-EG-u-nu-latn");
    expect(text).toContain("11");
    expect(text).toContain("يوم");
    expect(text).toContain("ساعات");
  });
});

describe("dates", () => {
  it("shows times in the port's time zone", () => {
    // 08:00 UTC is 10:00 in Cairo in March (no daylight saving yet).
    expect(formatDateTime("2026-03-01T08:00:00Z", "en-GB", "Africa/Cairo")).toContain("10:00");
  });

  it("keeps a calendar day unchanged", () => {
    expect(formatDay("2026-03-01", "en-GB")).toBe("1 Mar 2026");
  });
});
