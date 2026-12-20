class Counter:
    def __init__(self):
        self.count = 0

    def add(self, n):
        self.count += n


def total(nums: list[int]):
    c = Counter()
    for x in nums:
        c.add(x)
    return c.count
