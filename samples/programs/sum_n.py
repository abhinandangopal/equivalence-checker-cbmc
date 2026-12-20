n = int(input())
xs = []
if n > 0:
    xs = list(map(int, input().split()))
print("sum =", sum(xs))
if n > 0:
    print(f"max = {max(xs)}")
