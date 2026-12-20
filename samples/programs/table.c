#include <stdio.h>

/* multiplication table of n, up to n x k */
int main(void)
{
    int n, k;
    scanf("%d %d", &n, &k);
    for (int i = 1; i <= k; i++)
        printf("%3d x %2d = %5d\n", n, i, n * i);
    return 0;
}
