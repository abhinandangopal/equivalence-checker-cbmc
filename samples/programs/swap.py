x = float(input("Enter first number: "))
y = float(input("Enter second number: "))
x, y = y, x
print()
print("After swapping, first number = %.2f" % x)
print("After swapping, second number = %.2f" % y, end="")
