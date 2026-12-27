"""ISO 6346 container number validation.

A container number is 4 letters (owner code + equipment category), 6 digits
(serial number) and 1 check digit, e.g. ``CSQU3054383``.
"""

import re

_PATTERN = re.compile(r"^[A-Z]{3}[UJZ][0-9]{7}$")

# Shorter parts match too many containers to be useful.
MIN_SEARCH_LENGTH = 3
_SEARCH_PATTERN = re.compile(rf"[A-Z0-9]{{{MIN_SEARCH_LENGTH},11}}")


def _letter_values() -> dict[str, int]:
    # Letters count from 10 upwards, skipping multiples of 11 (11, 22, 33).
    values: dict[str, int] = {}
    value = 10
    for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        if value % 11 == 0:
            value += 1
        values[letter] = value
        value += 1
    return values


_LETTER_VALUES = _letter_values()


def normalize(number: str) -> str:
    """Uppercase and drop the spaces and dashes people often type."""
    return re.sub(r"[\s-]", "", number).upper()


def check_digit(first_ten: str) -> int:
    """Check digit for the first 10 characters (owner code, category, serial)."""
    total = 0
    for position, char in enumerate(first_ten):
        value = _LETTER_VALUES[char] if char.isalpha() else int(char)
        total += value * 2**position
    return total % 11 % 10


def is_valid(number: str) -> bool:
    number = normalize(number)
    if not _PATTERN.match(number):
        return False
    return check_digit(number[:10]) == int(number[10])


def is_searchable(part: str) -> bool:
    """Whether ``part``, once normalized, can be looked for inside container numbers."""
    return _SEARCH_PATTERN.fullmatch(normalize(part)) is not None
