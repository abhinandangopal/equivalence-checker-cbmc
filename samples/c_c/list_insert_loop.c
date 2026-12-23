#include <stdlib.h>
typedef struct Node { int data; struct Node *next; } Node;
void sorted_insert(Node **head, int x) {
    Node *n = malloc(sizeof(Node)); n->data = x; n->next = NULL;
    if (*head == NULL || (*head)->data >= x) { n->next = *head; *head = n; return; }
    Node *c = *head;
    while (c->next && c->next->data < x) c = c->next;
    n->next = c->next; c->next = n;
}
