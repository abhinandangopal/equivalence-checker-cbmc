def spread(xs: list[int]) -> int:
    ys = sorted(xs)
    return ys[-1] - ys[0]
