def max_freq(s: str) -> int:
    """Largest number of times any character occurs (uses a dict)."""
    counts = {}
    for c in s:
        counts[c] = counts.get(c, 0) + 1
    best = 0
    for c, n in counts.items():
        if n > best:
            best = n
    return best
