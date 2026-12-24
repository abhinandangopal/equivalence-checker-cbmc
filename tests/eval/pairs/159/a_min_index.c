int min_index(int a[], int n) {
    int best = 0;
    int i;
    if (n <= 0)
        return -1;
    for (i = 1; i < n; i++) {
        if (a[i] < a[best])
            best = i;
    }
    return best;
}
