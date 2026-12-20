long long scale(long long x) {
    /* C long long wraps around past 9.2e18 */
    return x * 100000000000000000LL;
}
