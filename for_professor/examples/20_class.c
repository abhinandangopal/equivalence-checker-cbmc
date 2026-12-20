/* classes become structs; objects are pointers (Python references) */
struct Counter;
struct Counter {
    long long count;
};

/* prototypes */
struct Counter *Counter__new(void);
long long total(long long *nums, long long nums__len);
void Counter__init(struct Counter * self);
void Counter__add(struct Counter * self, long long n);

struct Counter *Counter__new(void) {
    struct Counter *self = (struct Counter *)malloc(sizeof(struct Counter));
    self->count = 0;
    Counter__init(self);
    return self;
}

long long total(long long *nums, long long nums__len) {
    struct Counter * c = 0;
    long long x = 0;
    c = Counter__new();  /* c = Counter() */
    if (py_exc) return 0;   /* an exception was raised: stop here */
    /* for x in nums */
    for (long long py_k1 = 0; py_k1 < nums__len; py_k1++) {
        x = nums[py_k1];
        Counter__add(c, x);  /* c.add(x) */
        if (py_exc) return 0;   /* an exception was raised: stop here */
    }
    if (py_exc) return 0;   /* an exception was raised: stop here */
    return c->count;  /* return c.count */
}

void Counter__init(struct Counter * self) {
    self->count = 0LL;  /* self.count = 0 */
    if (py_exc) return;   /* an exception was raised: stop here */
}

void Counter__add(struct Counter * self, long long n) {
    self->count = (self->count + n);  /* self.count += n */
    if (py_exc) return;   /* an exception was raised: stop here */
}

/* the exception (if any) the last call raised; read by the harness */
int py_exc_get(void) { return py_exc; }
