#include <stdlib.h>
typedef struct Node { int data; struct Node *next; } Node;
void sorted_insert(Node **head, int x) {
    Node **pp = head;
    while (*pp && (*pp)->data < x) pp = &(*pp)->next;
    Node *n = malloc(sizeof(Node)); n->data = x; n->next = *pp; *pp = n;
}
