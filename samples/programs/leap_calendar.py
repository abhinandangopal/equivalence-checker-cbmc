import calendar
year = int(input("Enter a year: "))
if calendar.isleap(year):
    print("{0} is a leap year.".format(year), end="")
else:
    print("{0} is not a leap year.".format(year), end="")
