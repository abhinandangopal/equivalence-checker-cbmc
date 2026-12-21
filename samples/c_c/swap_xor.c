void swap_b(int *x, int *y) {
    *x ^= *y;
    *y ^= *x;
    *x ^= *y;
}
