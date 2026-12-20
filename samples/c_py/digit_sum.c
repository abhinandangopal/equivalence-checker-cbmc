#include <stdlib.h>

/* Sum of the decimal digits of x (sign ignored). */
int digit_sum(int x)
{
    int s = 0;
    x = abs(x);
    while (x > 0) {
        s += x % 10;
        x /= 10;
    }
    return s;
}
