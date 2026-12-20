#include <stdio.h>
int main(void) {
    int n;
    if (scanf("%d", &n) != 1) return 0;
    if (n > 20) n = 20;
    for (int i = 1; i <= n; i++) {
        int printed = 0;
        if (i % 3 == 0) { printf("Fizz"); printed = 1; }
        if (i % 5 == 0) { printf("Buzz"); printed = 1; }
        if (!printed) printf("%d", i);
        putchar('\n');
    }
    return 0;
}
