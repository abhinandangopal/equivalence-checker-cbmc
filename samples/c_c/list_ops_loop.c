#include <stdlib.h>
struct node { int val; struct node *next; };
struct node *reverse(struct node *head) {
    struct node *prev = NULL;
    while (head) { struct node *n = head->next; head->next = prev; prev = head; head = n; }
    return prev;
}
int length(struct node *h) { int c = 0; while (h) { c++; h = h->next; } return c; }
int sum_list(struct node *h) { int s = 0; for (; h; h = h->next) s += h->val; return s; }
