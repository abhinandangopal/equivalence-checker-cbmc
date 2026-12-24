int sum_array(int a[], int n) {
    int s = 0;
    int i;
    for (i = 0; i < n; i++)
        s = s + a[i];
    return s;
}
