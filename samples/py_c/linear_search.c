/* Index of the first occurrence of target in a[0..n-1], or -1. */
int linear_search(const int *a, int n, int target)
{
    int i = 0;
    while (i < n && a[i] != target)
        i++;
    return i < n ? i : -1;
}
