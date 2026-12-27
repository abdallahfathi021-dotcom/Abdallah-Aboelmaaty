import { describe, expect, it } from "vitest";
import { checkDigit, isSearchablePart, isValid, normalize } from "./containerNumber";

describe("container numbers", () => {
  it("normalizes spaces, dashes and case", () => {
    expect(normalize(" zzzu 000001-0 ")).toBe("ZZZU0000010");
  });

  it("computes the ISO 6346 check digit like the backend", () => {
    // Same values as backend/app/container_number.check_digit.
    expect(checkDigit("ZZZU000001")).toBe(0);
    expect(checkDigit("ZZZU000002")).toBe(6);
    expect(checkDigit("ZZYU123456")).toBe(0);
  });

  it("accepts valid numbers and rejects the rest", () => {
    expect(isValid("ZZZU0000010")).toBe(true);
    expect(isValid("zzzu 000002 6")).toBe(true);
    expect(isValid("ZZZU0000011")).toBe(false); // wrong check digit
    expect(isValid("ZZZX0000010")).toBe(false); // category must be U, J or Z
    expect(isValid("ZZZU000001")).toBe(false); // too short
  });

  it("knows which parts of a number can be searched for", () => {
    expect(isSearchablePart("010")).toBe(true);
    expect(isSearchablePart("zzzu 0000-01")).toBe(true);
    expect(isSearchablePart("1 0")).toBe(false); // too short
    expect(isSearchablePart("ZZZU0000011")).toBe(false); // complete, though invalid
    expect(isSearchablePart("12%4")).toBe(false);
  });
});
