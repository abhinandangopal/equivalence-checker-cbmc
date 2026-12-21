def topo_sort_b(n: int, edges: list[tuple[int, int]]) -> list[int]:
    adj = [[] for _ in range(n)]
    for u, v in edges:
        adj[u].append(v)

    state = [0] * n  # 0=unvisited, 1=visiting, 2=visited
    order = []

    def dfs(u: int) -> None:
        state[u] = 1
        for v in adj[u]:
            if state[v] == 1:
                raise ValueError("Cycle detected")
            if state[v] == 0:
                dfs(v)
        state[u] = 2
        order.append(u)

    for i in range(n):
        if state[i] == 0:
            dfs(i)

    return order[::-1]
