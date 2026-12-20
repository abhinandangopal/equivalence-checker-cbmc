def count_distinct(nums: list[int]):
    seen = set()
    for x in nums:
        seen.add(x)
    return len(seen)
