// ISO 6346 container numbers, the same rules as backend/app/container_number.py:
// 4 letters (owner code and category U, J or Z), 6 serial digits, 1 check digit.

const PATTERN = /^[A-Z]{3}[UJZ][0-9]{7}$/;
// 3 to 10 characters: fewer match too much, and 11 is a complete number.
const PART_PATTERN = /^[A-Z0-9]{3,10}$/;

const LETTER_VALUES: Record<string, number> = (() => {
  // Letters count from 10 upwards, skipping multiples of 11.
  const values: Record<string, number> = {};
  let value = 10;
  for (const letter of "ABCDEFGHIJKLMNOPQRSTUVWXYZ") {
    if (value % 11 === 0) value += 1;
    values[letter] = value;
    value += 1;
  }
  return values;
})();

/** Uppercase and drop the spaces and dashes people often type. */
export function normalize(number: string): string {
  return number.replace(/[\s-]/g, "").toUpperCase();
}

export function checkDigit(firstTen: string): number {
  let total = 0;
  [...firstTen].forEach((char, position) => {
    const value = LETTER_VALUES[char] ?? Number(char);
    total += value * 2 ** position;
  });
  return (total % 11) % 10;
}

export function isValid(number: string): boolean {
  const value = normalize(number);
  return PATTERN.test(value) && checkDigit(value.slice(0, 10)) === Number(value[10]);
}

/** Whether this is long enough to search for, but not a complete number. */
export function isSearchablePart(number: string): boolean {
  return PART_PATTERN.test(normalize(number));
}
