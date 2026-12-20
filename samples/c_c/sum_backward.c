#include <stdio.h>

/* Same sum, walking backwards with a while loop. */
int sum_array(int *a, int n)
{
    int total = 0;
    int i = n - 1;
    while (i >= 0) {
        total = total + a[i];
        i--;
    }
    return total;
}
