import sys

nums = list(map(int, sys.stdin.read().split()))
if not nums:
    print("no numbers")
    sys.exit(1)
print("count", len(nums))
print(f"average {sum(nums) / len(nums):.2f}")
