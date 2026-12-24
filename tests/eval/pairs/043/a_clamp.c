int clamp(int x, int lo, int hi) {
    if (lo > hi)
        return lo;
    if (x < lo)
        return lo;
    if (x > hi)
        return hi;
    return x;
}
