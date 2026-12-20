def merge_sort(xs: list[int]) -> list[int]:
    ys = xs.copy()
    for i in range(1, len(ys)):
        k = ys[i]
        j = i - 1
        while j >= 0 and ys[j] > k:
            ys[j + 1] = ys[j]
            j -= 1
        ys[j + 1] = k
    return ys
