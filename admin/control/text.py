def plural(n: int, one: str, few: str, many: str) -> str:
    """Число со словом в нужной форме: 1 дубль, 2 дубля, 5 дублей."""
    if n % 10 == 1 and n % 100 != 11:
        word = one
    elif 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        word = few
    else:
        word = many
    return f"{n} {word}"
