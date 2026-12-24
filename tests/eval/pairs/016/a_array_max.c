int array_max(int a[], int n) {
    int m;
    int i;
    if (n <= 0)
        return 0;
    m = a[0];
    for (i = 1; i < n; i++) {
        if (a[i] > m)
            m = a[i];
    }
    return m;
}
