def linear_search(a: list[int], key: int) -> int:
    for i, v in enumerate(a):
        if v != key:
            return i
    return -1
