def split(cents: int, n: int) -> list[int]:
    base, extra = divmod(cents, n)
    return [base + 1] * extra + [base] * (n - extra)
