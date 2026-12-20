def grade(m):
    if not 0 <= m <= 100:
        return "invalid"
    for limit, name in ((90, "grade A"), (75, "grade B"), (50, "grade C")):
        if m >= limit:
            return name
    return "fail"


marks = int(input("Enter marks: "))
print(grade(marks))
