#include <stdio.h>

int main(void)
{
    int n;
    scanf("%d", &n);
    int neg = n < 0;
    if (neg) n = -n;
    int r = 0;
    while (n > 0) {
        r = r * 10 + n % 10;
        n /= 10;
    }
    printf("%d\n", neg ? -r : r);
    return 0;
}
