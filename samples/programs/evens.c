#include <stdio.h>
int main(void) {
    int n, x, cnt = 0;
    scanf("%d", &n);
    for (int i = 0; i < n; i++) {
        scanf("%d", &x);
        if (x % 2 == 0) { printf("%d ", x); cnt++; }
    }
    printf("\n%d even\n", cnt);
    return 0;
}
