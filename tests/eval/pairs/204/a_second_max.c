int second_max(int a[], int n) {
    int first = -10000, second = -10000;
    int i;
    for (i = 0; i < n; i++) {
        if (a[i] > first) {
            second = first;
            first = a[i];
        } else if (a[i] > second && a[i] < first) {
            second = a[i];
        }
    }
    return second;
}
