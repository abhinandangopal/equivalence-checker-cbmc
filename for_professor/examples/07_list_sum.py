def sum_positive(nums: list[int]):
    s = 0
    for x in nums:
        if x > 0:
            s += x
    return s
