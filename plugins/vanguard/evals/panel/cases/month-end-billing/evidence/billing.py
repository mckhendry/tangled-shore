import calendar
from datetime import date


def charge_date(signup: date, n: int) -> date:
    """The date of charge number n, where n = 0 is the sign-up day."""
    months = signup.month - 1 + n
    year, month = signup.year + months // 12, months % 12 + 1
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(signup.day, last))


def schedule(signup: date, count: int) -> list[date]:
    return [charge_date(signup, n) for n in range(count)]
