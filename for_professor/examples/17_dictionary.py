def most_common(nums: list[int]):
    counts = {}
    for x in nums:
        counts[x] = counts.get(x, 0) + 1
    best = nums[0]
    for k in counts:
        if counts[k] > counts[best]:
            best = k
    return best
