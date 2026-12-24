void prefix_sum(int a[], int n) {
    int i;
    for (i = 1; i < n; i++)
        a[i] = a[i] + a[i - 1];
}
