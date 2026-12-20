n = int(input())
xs = [int(input()) for _ in range(n)]
ev = [x for x in xs if x % 2 == 0]
print(*ev)
print(len(ev), "even")
