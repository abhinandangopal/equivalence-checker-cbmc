#include <stdlib.h>
struct node { int val; struct node *next; };
int sum_list(struct node *h) {
    int s = 0;
    while (h && h->next) {    /* stops one node early */
        s += h->val;
        h = h->next;
    }
    return s;
}
