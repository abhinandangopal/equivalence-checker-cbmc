def leap_year(y: int) -> int:
    if (y % 4 == 0 and y % 100 != 0) and y % 400 == 0:
        return 1
    return 0
