s = input().strip()
if s.startswith("-"):
    print(-int(s[1:][::-1]))
else:
    print(int(s[::-1]))
