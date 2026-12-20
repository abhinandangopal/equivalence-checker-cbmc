def clamp(x, lo, hi):
    # Same as clamp_if.py when lo <= hi, but not when lo > hi.
    return min(max(x, lo), hi)
