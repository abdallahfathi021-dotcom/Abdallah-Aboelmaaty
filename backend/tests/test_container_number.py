import pytest

from app.container_number import check_digit, is_valid, normalize


@pytest.mark.parametrize("number", ["CSQU3054383", "MSKU9070323"])
def test_known_valid_numbers(number):
    assert is_valid(number)


def test_wrong_check_digit_is_rejected():
    assert not is_valid("CSQU3054384")


@pytest.mark.parametrize("number", ["CSQ3054383", "CSQX3054383", "CSQU305438", "1234U305438"])
def test_malformed_numbers_are_rejected(number):
    assert not is_valid(number)


def test_normalize_accepts_spaces_dashes_and_lowercase():
    assert normalize("csqu 305438-3") == "CSQU3054383"
    assert is_valid("csqu 305438-3")


def test_generated_check_digit_always_validates():
    for serial in range(0, 1_000_000, 7919):
        prefix = f"ZZZU{serial:06d}"
        assert is_valid(prefix + str(check_digit(prefix)))
