def linear_search(xs: list[int], target: int) -> int:
    """Index of the first occurrence of target in xs, or -1."""
    for i, v in enumerate(xs):
        if v == target:
            return i
    return -1
