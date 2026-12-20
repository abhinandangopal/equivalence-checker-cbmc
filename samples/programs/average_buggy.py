import sys

nums = list(map(int, sys.stdin.read().split()))
if not nums:
    print("no numbers")
else:
    print("count", len(nums))
    print(f"average {sum(nums) // len(nums):.2f}")
