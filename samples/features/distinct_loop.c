int distinct(int *a, int n) {
    int count = 0;
    for (int i = 0; i < n; i++) {
        int seen = 0;
        for (int j = 0; j < i; j++)
            if (a[j] == a[i]) seen = 1;
        if (!seen) count++;
    }
    return count;
}
