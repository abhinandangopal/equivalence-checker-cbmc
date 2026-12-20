import sys
a, b = map(int, input().split())
if b == 0:
    print("division by zero")
    sys.exit(2)
q = abs(a) // abs(b)
if (a < 0) != (b < 0):
    q = -q
print(q, a - q * b)
