def is_sorted(a: list[int]) -> int:
    for i in range(len(a) - 2):
        if a[i] > a[i + 1]:
            return 0
    return 1
