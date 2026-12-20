#include <stdio.h>

/* reads numbers until the input ends, prints how many and their average */
int main(void)
{
    int x, count = 0;
    long total = 0;
    while (scanf("%d", &x) == 1) {
        total += x;
        count++;
    }
    if (count == 0) {
        printf("no numbers\n");
        return 1;
    }
    printf("count %d\n", count);
    printf("average %.2f\n", (double)total / count);
    return 0;
}
