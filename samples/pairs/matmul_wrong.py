def matmul(a: list[list[int]], b: list[list[int]]) -> list[list[int]]:
    n = len(a)
    res = [[0] * n for _ in range(n)]
    for i in range(n):
        for j in range(n):
            for k in range(n):
                res[i][j] += b[i][k] * a[k][j]   # b x a instead of a x b
    return res
