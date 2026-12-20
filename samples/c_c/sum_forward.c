#include <stdio.h>

/* Sum of the first n elements, walking forwards. */
int sum_array(int *a, int n)
{
    int s = 0;
    for (int i = 0; i < n; i++)
        s += a[i];
    return s;
}

int main(void)
{
    int a[] = {1, 2, 3};
    printf("%d\n", sum_array(a, 3));
    return 0;
}
