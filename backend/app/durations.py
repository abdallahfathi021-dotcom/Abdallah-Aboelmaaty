"""Target times as people read them, in English and Arabic."""


def english_duration(minutes: int) -> str:
    """Such as "5 min", "4 h" or "1 h 30 min"."""
    hours, rest = divmod(minutes, 60)
    parts = [f"{hours} h"] if hours else []
    if rest or not hours:
        parts.append(f"{rest} min")
    return " ".join(parts)


def arabic_duration(minutes: int) -> str:
    """The same in Arabic, for example "5 دقائق" or "ساعة واحدة و30 دقيقة"."""
    hours, rest = divmod(minutes, 60)
    parts = [_counted(hours, "ساعة", "ساعتان", "ساعات")] if hours else []
    if rest or not hours:
        parts.append(_counted(rest, "دقيقة", "دقيقتان", "دقائق"))
    return " و".join(parts)


def _counted(n: int, one: str, two: str, few: str) -> str:
    """Arabic counts: a word of its own for one and two, a plural for 3 to 10."""
    if n == 1:
        return f"{one} واحدة"
    if n == 2:
        return two
    return f"{n} {few if 3 <= n % 100 <= 10 else one}"
