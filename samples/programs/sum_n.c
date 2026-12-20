#include <stdio.h>

/* reads n, then n numbers, prints their sum and the largest one */
int main(void)
{
    int n;
    scanf("%d", &n);
    int sum = 0, best = 0;
    for (int i = 0; i < n; i++) {
        int x;
        scanf("%d", &x);
        sum += x;
        if (i == 0 || x > best)
            best = x;
    }
    printf("sum = %d\n", sum);
    if (n > 0)
        printf("max = %d\n", best);
    return 0;
}
