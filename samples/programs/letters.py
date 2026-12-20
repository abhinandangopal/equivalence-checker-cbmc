n = int(input())
if n < 0 or n > 26:
    print("bad")
    exit(1)
print("".join(chr(65 + k) for k in range(n)))
