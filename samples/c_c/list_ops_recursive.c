#include <stdlib.h>
struct node { int val; struct node *next; };
static struct node *rev(struct node *h, struct node *acc) {
    if (!h) return acc;
    struct node *n = h->next; h->next = acc; return rev(n, h);
}
struct node *reverse(struct node *head) { return rev(head, NULL); }
int length(struct node *h) { return h ? 1 + length(h->next) : 0; }
int sum_list(struct node *h) { return h ? h->val + sum_list(h->next) : 0; }
