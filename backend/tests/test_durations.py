import pytest

from app.durations import arabic_duration, english_duration


@pytest.mark.parametrize(
    ("minutes", "english", "arabic"),
    [
        (1, "1 min", "دقيقة واحدة"),
        (2, "2 min", "دقيقتان"),
        (5, "5 min", "5 دقائق"),
        (45, "45 min", "45 دقيقة"),
        (60, "1 h", "ساعة واحدة"),
        (90, "1 h 30 min", "ساعة واحدة و30 دقيقة"),
        (240, "4 h", "4 ساعات"),
        (2880, "48 h", "48 ساعة"),
    ],
)
def test_targets_read_naturally(minutes, english, arabic):
    assert english_duration(minutes) == english
    assert arabic_duration(minutes) == arabic
