#include <stdio.h>
int main(void) {
    int n;
    scanf("%d", &n);
    if (n < 0 || n > 26) { printf("bad\n"); return 1; }
    for (int k = 0; k < n; k++) printf("%c", 'A' + k);
    printf("\n");
    return 0;
}
