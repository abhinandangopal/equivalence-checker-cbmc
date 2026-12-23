"""C functions on linked structures: lists, trees, tries, a queue with a buffer (struct pointers inside structs).

The function is checked through a wrapper whose inputs are plain numbers, so the normal harness, the input
narrowing and the real runs all work unchanged:

* a pool of POOL nodes; every field of every node is one number input (h0_key, h0_left, ...). A pointer field
  holds a node number: 0..POOL-1 is that node, anything else is NULL;
* each struct pointer parameter gets one more number, its root node;
* the wrapper builds the nodes walking from the roots: a node already used is NULL instead. Whatever the
  numbers are, the result is a set of separate trees (no sharing, no cycles), the shape such functions expect;
* a pointer to numbers inside a struct (int *buf) is a buffer of BUF numbers whose length is the struct's
  cap / size / len field (brought into 0..BUF);
* after the call the wrapper writes out everything reachable from each parameter (and from a returned pointer)
  as a list of numbers: 1 = a node (then its fields), 0 = NULL, 2 k = the k-th node seen again (shared). Two
  functions are equivalent when these lists, and their return values, are equal.
"""
from pycparser import c_ast

from .model import CParam, Input, Signature, cat_of_ctype, inputs_from_params

POOL = 4            # nodes in the pool
POOL_LIST = 6       # ... for a singly linked list
POOL_WIDE = 3       # ... when a node has many pointers (a trie node with 26 children)
BUF = 4             # numbers in a buffer inside a struct
LEN_FIELDS = ("cap", "capacity", "size", "len", "length", "n", "max", "maxsize", "max_size")


class HeapError(Exception):
    pass


def _tag(t, typedefs, depth=0):
    """(struct node, name used in C) for a type that is a struct, else (None, None)."""
    if depth > 10 or not isinstance(t, c_ast.TypeDecl):
        return None, None
    inner = t.type
    if isinstance(inner, c_ast.IdentifierType) and len(inner.names) == 1 and inner.names[0] in typedefs:
        st, _ = _tag(typedefs[inner.names[0]], typedefs, depth + 1)
        return st, (inner.names[0] if st is not None else None)
    if isinstance(inner, c_ast.Struct):
        st = inner
        if st.decls is None:
            st = typedefs.get("struct " + (st.name or ""))
        return st, ("struct " + inner.name if inner.name else None)
    return None, None


def _same(a, b):
    return a is b or (a is not None and b is not None and a.name and a.name == b.name)


def struct_fields(st, typedefs, resolve):
    """Fields of a struct for the pool: [(kind, name, ctype, count)], or None if a field cannot be modelled.

    kind: num (a number), nums (a fixed array of numbers), self (a pointer to the same struct), selfs (a fixed
    array of such pointers), buf (a pointer to numbers)."""
    out = []
    for d in st.decls or []:
        t = d.type
        if d.bitsize is not None:
            return None
        if isinstance(t, c_ast.TypeDecl):
            name = resolve(t)
            if name is None:
                return None
            out.append(("num", d.name, name, 1))
        elif isinstance(t, c_ast.ArrayDecl) and isinstance(t.dim, c_ast.Constant):
            n = int(t.dim.value.rstrip("uUlL"), 0)
            if isinstance(t.type, c_ast.TypeDecl) and resolve(t.type):
                out.append(("nums", d.name, resolve(t.type), n))
            elif isinstance(t.type, c_ast.PtrDecl) and _same(_tag(t.type.type, typedefs)[0], st):
                out.append(("selfs", d.name, None, n))
            else:
                return None
        elif isinstance(t, c_ast.PtrDecl):
            if _same(_tag(t.type, typedefs)[0], st):
                out.append(("self", d.name, None, 1))
            elif isinstance(t.type, c_ast.TypeDecl) and resolve(t.type):
                out.append(("buf", d.name, resolve(t.type), BUF))
            else:
                return None
        else:
            return None
    if not any(k in ("self", "selfs", "buf") for k, *_ in out):
        return None             # only numbers: handled as rows of numbers elsewhere
    if any(k == "buf" for k, *_ in out) and not any(k == "num" and n.lower() in LEN_FIELDS for k, n, *_ in out):
        return None             # a buffer whose length the struct does not hold
    return out


def _param_struct(p, typedefs, resolve):
    """(depth of pointers, struct name, struct node, fields) for a parameter that points to a modelled struct."""
    t, depth = p.type, 0
    while isinstance(t, c_ast.PtrDecl):
        t, depth = t.type, depth + 1
    if depth not in (1, 2):
        return None
    st, cname = _tag(t, typedefs)
    if st is None or not cname:
        return None
    fields = struct_fields(st, typedefs, resolve)
    return (depth, cname, st, fields) if fields else None


MAX_SHAPES = 64


def all_shapes(roots, links, pool):
    """Every forest of up to `pool` nodes: one entry per root, then `links` entries per node (-1 = NULL).
    Nodes are numbered in the order they are reached, so each shape appears once."""
    out = []

    def go(filled, todo, used):
        if len(out) >= MAX_SHAPES:
            return
        if not todo:
            row = [-1] * (roots + pool * links)
            for k, v in filled.items():
                row[k] = v
            out.append(row)
            return
        slot, rest = todo[0], todo[1:]
        go({**filled, slot: -1}, rest, used)
        if used < pool:
            kids = [roots + used * links + j for j in range(links)]
            go({**filled, slot: used}, rest + kids, used + 1)
    go({}, list(range(roots)), 0)
    return out


def has_heap(fd, typedefs, resolve):
    ftype = fd.decl.type
    params = [p for p in (ftype.args.params if ftype.args else []) if isinstance(p, c_ast.Decl)]
    if any(_param_struct(p, typedefs, resolve) for p in params):
        return True
    ret = ftype.type
    return isinstance(ret, c_ast.PtrDecl) and _param_struct(c_ast.Decl("r", [], [], [], [], ret, None, None),
                                                            typedefs, resolve) is not None


def signature(fd, symbol, typedefs, resolve, type_info):
    """Signature of the wrapper (numbers in, a list of numbers out) and the wrapper's C code."""
    ftype = fd.decl.type
    fname = symbol or fd.decl.name
    params = [p for p in (ftype.args.params if ftype.args else []) if isinstance(p, c_ast.Decl)]
    heap = {}
    kinds = set()
    for p in params:
        got = _param_struct(p, typedefs, resolve)
        if got:
            heap[p.name] = got
            kinds.add(got[1])
    ret = ftype.type
    ret_heap = None
    if isinstance(ret, c_ast.PtrDecl):
        ret_heap = _param_struct(c_ast.Decl("r", [], [], [], [], ret, None, None), typedefs, resolve)
        if ret_heap is None:
            raise HeapError("functions that return a pointer to something other than a struct node are not supported")
        if ret_heap[0] != 1:
            raise HeapError("returning a pointer to a pointer is not supported")
        kinds.add(ret_heap[1])
    if len(kinds) != 1:
        raise HeapError("only one kind of struct node per function is supported")
    cname = next(iter(kinds))
    fields = next(iter(heap.values()))[3] if heap else ret_heap[3]
    wide = sum(n for k, _, _, n in fields if k in ("self", "selfs")) > 4
    pool = POOL_WIDE if wide else POOL
    if sum(n for k, _, _, n in fields if k in ("self", "selfs")) == 1 and len(heap) <= 1:
        pool = POOL_LIST    # a list: one shape per length, so longer lists cost little
    if not any(k in ("self", "selfs") for k, *_ in fields):
        pool = 1            # a single struct (a queue with a buffer), not linked nodes
    lenf = next((n for k, n, *_ in fields if k == "num" and n.lower() in LEN_FIELDS), None)
    links_per_node = [(name, n if kind == "selfs" else None) for kind, name, ct, n in fields
                      if kind in ("self", "selfs")]
    nlinks = sum(n or 1 for _, n in links_per_node)
    shapes = all_shapes(len(heap), nlinks, pool)
    while len(shapes) >= MAX_SHAPES and pool > 1:      # fewer nodes rather than leaving shapes out
        pool -= 1
        shapes = all_shapes(len(heap), nlinks, pool)

    # the wrapper's parameters: the other parameters as they are, then the numbers of the pool
    plain, call, proto_parts = [], [], []
    for p in params:
        if p.name in heap:
            depth = heap[p.name][0]
            call.append(f"{'&' if depth == 2 else ''}equiv_r_{p.name}")
            continue
        ctype, is_arr, const = type_info(p.type, f"parameter '{p.name}'")
        plain.append((p.name, ctype, is_arr))
        proto_parts.append(("const " if const else "") + ctype + (" *" if is_arr else " ") + p.name)
        call.append(p.name)
    slots = []          # (wrapper parameter, C type, node, field, element)
    for k in range(pool):
        for kind, name, ct, n in fields:
            if kind == "num":
                slots.append((f"h{k}_{name}", ct, k, name, None))
            elif kind == "nums":
                slots += [(f"h{k}_{name}{j}", ct, k, name, j) for j in range(n)]
            elif kind in ("self", "selfs"):
                pass        # the links come from the shape
            else:           # buf
                slots += [(f"h{k}_{name}{j}", ct, k, name, j) for j in range(BUF)]
    all_params = plain + [("shape", "int", False)] + [(s[0], s[1], False) for s in slots]
    inputs, cparams = inputs_from_params(all_params)
    shape_in = next(i for i in inputs if i.name == "shape")
    shape_in.choices = len(shapes)
    proto_parts += ["int shape"] + [f"{s[1]} {s[0]}" for s in slots]

    # sizes of the list written out
    per_node = 1 + sum(n if k in ("num", "nums", "buf") else 0 for k, _, _, n in fields) + \
        sum(2 * n for k, _, _, n in fields if k in ("self", "selfs"))
    walk = pool + 2         # nodes written out at most (a function may add some)
    ser_len = (len(heap) + (1 if ret_heap else 0)) * (walk * per_node + 2) + 2

    ret_t = None if ret_heap else type_info(ret, "return type")[0]
    wsym = fname + "__heap"
    proto = f"void {wsym}({', '.join(proto_parts + ['long long *equiv_out', 'long long *equiv_out_len'])})"
    sets = []
    for kind, name, ct, n in fields:
        if kind == "num":
            sets.append(f"        equiv_node[k]->{name} = equiv_num_{name}[k];")
        elif kind == "nums":
            sets.append(f"        for (int j = 0; j < {n}; j++) equiv_node[k]->{name}[j] = equiv_num_{name}[k][j];")
    lens = f"        int equiv_bl = equiv_node[k]->{lenf} < 0 ? 0 : equiv_node[k]->{lenf} > {BUF} ? {BUF} : " \
           f"(int)equiv_node[k]->{lenf};\n        equiv_node[k]->{lenf} = equiv_bl;   /* the buffer holds that many */" \
        if lenf else ""
    for kind, name, ct, n in fields:
        if kind == "buf":
            sets.append(lens)
            sets.append(f"        equiv_node[k]->{name} = malloc(sizeof({ct}) * equiv_bl);")
            sets.append(f"        for (int j = 0; j < equiv_bl; j++) equiv_node[k]->{name}[j] = equiv_num_{name}[k][j];")
    # arrays of the field values, so that the code above can loop over the nodes
    nslot = len(heap) + pool * nlinks
    table = ",\n    ".join("{" + ", ".join(str(v) for v in sh) + "}" for sh in shapes)
    decl = [f"    int equiv_sh = shape;",
            "#ifdef EQUIV_SHAPE",
            "    equiv_sh = EQUIV_SHAPE;    /* this CBMC run checks one shape (the harness assumes shape == it) */",
            "#endif",
            f"    if (equiv_sh < 0 || equiv_sh >= {len(shapes)}) equiv_sh = 0;",
            f"    const int *equiv_lk = equiv_shapes[equiv_sh];"]
    off = 0
    for kind, name, ct, n in fields:
        if kind == "self":
            vals = ", ".join(f"equiv_lk[{len(heap) + k * nlinks + off}]" for k in range(pool))
            decl.append(f"    int equiv_ptr_{name}[{pool}] = {{{vals}}};")
            off += 1
        elif kind == "selfs":
            rows = ", ".join("{" + ", ".join(f"equiv_lk[{len(heap) + k * nlinks + off + j}]" for j in range(n)) + "}"
                             for k in range(pool))
            decl.append(f"    int equiv_ptr_{name}[{pool}][{n}] = {{{rows}}};")
            off += n
    for kind, name, ct, n in fields:
        if kind in ("self", "selfs"):
            continue
        cnt = {"num": None, "nums": n, "self": None, "selfs": n, "buf": BUF}[kind]
        et = "int" if kind in ("self", "selfs") else ct
        pre = "equiv_num_" if kind in ("num", "nums", "buf") else "equiv_ptr_"
        dims = f"[{pool}]" + (f"[{cnt}]" if cnt else "")
        init = []
        for k in range(pool):
            if cnt:
                init.append("{" + ", ".join(f"h{k}_{name}{j}" for j in range(cnt)) + "}")
            else:
                init.append(f"h{k}_{name}")
        decl.append(f"    {et} {pre}{name}{dims} = {{{', '.join(init)}}};")
    links = []
    for kind, name, ct, n in fields:
        if kind == "self":
            links.append(f"        equiv_node[k]->{name} = equiv_take(equiv_ptr_{name}[k]);")
        elif kind == "selfs":
            links.append(f"        for (int j = 0; j < {n}; j++) equiv_node[k]->{name}[j] = equiv_take(equiv_ptr_{name}[k][j]);")
    ser_fields = []
    for kind, name, ct, n in fields:
        if kind == "num":
            ser_fields.append(f"    equiv_put((long long)p->{name});")
        elif kind == "nums":
            ser_fields.append(f"    for (int j = 0; j < {n}; j++) equiv_put((long long)p->{name}[j]);")
        elif kind == "buf":
            ser_fields.append(f"    for (int j = 0; j < {BUF}; j++) equiv_put(j < p->{lenf} && p->{name} ? "
                              f"(long long)p->{name}[j] : 0);")
    for kind, name, ct, n in fields:
        if kind == "self":
            ser_fields.append(f"    equiv_ser(p->{name});")
        elif kind == "selfs":
            ser_fields.append(f"    for (int j = 0; j < {n}; j++) equiv_ser(p->{name}[j]);")
    pfx = wsym
    selfs = [n for k, n, _, c in fields if k == "self"]
    nums = [n for k, n, _, c in fields if k == "num"]
    keys_mode = ""
    if len(selfs) == 2 and nums and not any(k in ("selfs", "nums", "buf") for k, *_ in fields):
        # a binary tree: with EQUIV_KEYS_ONLY only the keys in order (left, node, right) are compared
        keys_mode = (f"#ifdef EQUIV_KEYS_ONLY\n    if ({pfx}_nseen >= {walk}) {{ {pfx}_put(3); return; }}\n"
                     f"    {pfx}_nseen++;\n    {pfx}_ser(p->{selfs[0]}); {pfx}_put(1); {pfx}_put((long long)p->{nums[0]}); "
                     f"{pfx}_ser(p->{selfs[1]}); return;\n#endif\n")
    code = f"""/* EQUIV_KEYS_MODE */
/* ---- {fd.decl.name}() works on linked {cname} nodes: built from numbers, written out as numbers ---- */
static {cname} *{pfx}_node[{pool}];
static {cname} *{pfx}_take(int i) {{ return i < 0 ? 0 : {pfx}_node[i]; }}    /* node i, or NULL (-1) */
/* every shape of up to {pool} nodes: the root of each parameter, then the links of node 0, 1, ...
   (-1 = NULL); node numbers are given in the order the nodes are reached */
static const int {pfx}_shapes[{len(shapes)}][{nslot}] = {{
    {table}
}};
static long long *{pfx}_out;
static long long {pfx}_n;
static void *{pfx}_seen[{walk}];
static int {pfx}_nseen;
static void {pfx}_put(long long v) {{ if ({pfx}_n < {ser_len}) {pfx}_out[{pfx}_n++] = v; }}
static void {pfx}_ser({cname} *p)
{{
    if (!p) {{
#ifndef EQUIV_KEYS_ONLY
        {pfx}_put(0);
#endif
        return;
    }}
{keys_mode}    for (int i = 0; i < {walk}; i++)
        if (i < {pfx}_nseen && {pfx}_seen[i] == (void *)p) {{ {pfx}_put(2); {pfx}_put(i); return; }}
    if ({pfx}_nseen >= {walk}) {{ {pfx}_put(3); return; }}     /* more nodes than are written out */
    {pfx}_seen[{pfx}_nseen++] = (void *)p;
    {pfx}_put(1);
{chr(10).join(ser_fields)}
}}
static int {pfx}_size({cname} *p, int d)       /* nodes reachable from p */
{{
    if (!p || d > {pool}) return 0;
    return 1{''.join(f" + {pfx}_size(p->{n}, d + 1)" for k, n, _, c in fields if k == "self")}{
    ''.join(f" + ({{ int s = 0; for (int j = 0; j < {c}; j++) s += {pfx}_size(p->{n}[j], d + 1); s; }})" for k, n, _, c in fields if k == "selfs")};
}}
{heap_helpers(pfx, cname, fields, pool)}
{proto}
{{
{chr(10).join(decl)}
    for (int k = 0; k < {pool}; k++) {{
        {pfx}_node[k] = calloc(1, sizeof({cname}));
    }}
    for (int k = 0; k < {pool}; k++) {{
{chr(10).join(sets)}
    }}
""".replace("equiv_node", f"{pfx}_node").replace("equiv_take", f"{pfx}_take").replace(
            "equiv_put", f"{pfx}_put").replace("equiv_ser", f"{pfx}_ser").replace("equiv_shapes", f"{pfx}_shapes")
    # the roots first, then the links in node order: every node is used at most once
    body = []
    for j, p in enumerate(heap):
        body.append(f"    {cname} *equiv_r_{p} = {pfx}_take(equiv_lk[{j}]);")
    body.append(f"    for (int k = 0; k < {pool}; k++) {{")
    body += [x.replace("equiv_take", f"{pfx}_take").replace("equiv_node", f"{pfx}_node") for x in links]
    body.append("    }")
    body.append("    /* EQUIV_HEAP_COND */")
    callexpr = f"{fname}({', '.join(call)})"
    body.append(f"    {pfx}_out = equiv_out; {pfx}_n = 0; {pfx}_nseen = 0;")
    if ret_heap:
        body.append(f"    {cname} *equiv_ret = {callexpr};")
    elif ret_t and ret_t != "void":
        body.append(f"    {ret_t} equiv_ret = {callexpr};")
        body.append(f"    {pfx}_put((long long)equiv_ret);")
    else:
        body.append(f"    {callexpr};")
    for p in heap:
        if ret_heap and heap[p][0] == 1:
            continue        # Node *f(Node *root): the caller goes on with the returned pointer only
        body.append(f"    {pfx}_ser(equiv_r_{p});   /* {p} after the call */")
    if ret_heap:
        body.append(f"    {pfx}_ser(equiv_ret);   /* the returned pointer */")
    body.append(f"    *equiv_out_len = {pfx}_n;")
    body.append("}")
    code += "\n".join(body) + "\n"
    sig = Signature("c", fd.decl.name, wsym, "array", "long long", inputs,
                    cparams + [CParam("equiv_out", "out", -1, "long long"),
                               CParam("equiv_out_len", "outlen", -1, "long long")], proto, ret_elem_cat="int")
    sig.wrapper = code
    sig.ser_len = ser_len
    sig.heap = {"keys_mode": bool(keys_mode), "key": nums[0] if nums else None, "pool": pool, "struct": cname, "params": list(heap), "returns": bool(ret_heap),
                "shapes": len(shapes), "table": shapes, "fields": [(k, n, c) for k, n, _, c in fields],
                "lenf": lenf, "ret_scalar": bool(ret_t and ret_t != "void"),
                "written": [p for p in heap if not (ret_heap and heap[p][0] == 1)] + (["(returned)"] if ret_heap else [])}
    shape_in.heap = sig.heap
    return sig


# ----------------------------------------------------------------------------- readable text
def _node_text(fields, lenf, get_num, get_link, k, depth=0):
    if k is None or k < 0:
        return "NULL"
    if depth > 8:
        return "..."
    parts = []
    for kind, name, n in fields:
        if kind == "num":
            parts.append(f"{name}: {get_num(k, name, None)}")
        elif kind == "nums":
            parts.append(f"{name}: [{', '.join(str(get_num(k, name, j)) for j in range(n))}]")
        elif kind == "buf":
            cnt = get_num(k, lenf, None)
            cnt = max(0, min(BUF, cnt if isinstance(cnt, int) else 0))
            parts.append(f"{name}: [{', '.join(str(get_num(k, name, j)) for j in range(cnt))}]")
    for kind, name, n in fields:
        if kind == "self":
            c = get_link(k, name, None)
            if c is not None and c >= 0:
                parts.append(f"{name}: {_node_text(fields, lenf, get_num, get_link, c, depth + 1)}")
        elif kind == "selfs":
            for j in range(n):
                c = get_link(k, name, j)
                if c is not None and c >= 0:
                    parts.append(f"{name}[{j}]: {_node_text(fields, lenf, get_num, get_link, c, depth + 1)}")
    return "{" + ", ".join(parts) + "}"


def case_text(info, names, values):
    """The linked nodes of a counterexample, written as nested braces: root={key: 2, left: {key: 1}}."""
    vals = dict(zip(names, values))
    table = info["table"]
    sh = vals.get("shape", 0)
    sh = sh if isinstance(sh, int) and 0 <= sh < len(table) else 0
    row = table[sh]
    nroots = len(info["params"])
    nlinks = sum(n if kind == "selfs" else 1 for kind, _, n in info["fields"] if kind in ("self", "selfs"))
    offs, o = {}, 0
    for kind, name, n in info["fields"]:
        if kind in ("self", "selfs"):
            offs[name] = o
            o += n if kind == "selfs" else 1
    lenf = info["lenf"]

    def get_num(k, name, j):
        v = vals.get(f"h{k}_{name}" + ("" if j is None else str(j)), 0)
        if name == lenf:
            v = max(0, min(BUF, v))
        return v

    def get_link(k, name, j):
        return row[nroots + k * nlinks + offs[name] + (j or 0)]
    out = [f"{p}={_node_text(info['fields'], lenf, get_num, get_link, row[i])}" for i, p in enumerate(info["params"])]
    others = [f"{n}={v}" for n, v in zip(names, values) if n != "shape" and not n.startswith("h") or
              (n.startswith("h") and not n[1:2].isdigit())]
    return ", ".join(others + out)


def result_text(info, seq):
    """The list a wrapper wrote out -> 'returns 3; root becomes {key: 1, right: {key: 2}}'."""
    seq = list(seq or [])
    pos = [0]

    def nxt():
        v = seq[pos[0]] if pos[0] < len(seq) else 0
        pos[0] += 1
        return v
    seen = [0]

    def node():
        tag = nxt()
        if tag == 0:
            return "NULL"
        if tag == 2:
            return f"(node #{nxt() + 1} again)"
        if tag == 3:
            return "(more nodes)"
        seen[0] += 1
        parts = []
        lenv = None
        for kind, name, n in info["fields"]:
            if kind == "num":
                v = nxt()
                if name == info["lenf"]:
                    lenv = v
                parts.append(f"{name}: {v}")
            elif kind == "nums":
                parts.append(f"{name}: [{', '.join(str(nxt()) for _ in range(n))}]")
            elif kind == "buf":
                vals = [nxt() for _ in range(BUF)]
                cnt = max(0, min(BUF, lenv if isinstance(lenv, int) else BUF))
                parts.append(f"{name}: [{', '.join(str(x) for x in vals[:cnt])}]")
        for kind, name, n in info["fields"]:
            if kind == "self":
                t = node()
                if t != "NULL":
                    parts.append(f"{name}: {t}")
            elif kind == "selfs":
                for j in range(n):
                    t = node()
                    if t != "NULL":
                        parts.append(f"{name}[{j}]: {t}")
        return "{" + ", ".join(parts) + "}"
    out = []
    if info["ret_scalar"]:
        out.append(f"returns {nxt()}")
    if info.get("keys_only"):       # only keys in order were written: 0 = NULL, 1 k = a key
        keys = []
        while pos[0] < len(seq):
            t = nxt()
            if t == 1:
                keys.append(nxt())
            elif t == 3:
                keys.append("...")
        out.append(f"gives the keys {keys} in order")
        return "; ".join(out)
    for p in info["written"]:
        t = node()
        out.append(f"returns {t}" if p == "(returned)" else f"changes {p} to {t}")
    return "; ".join(out)


# ----------------------------------------------------------------------------- input conditions on nodes
def heap_helpers(pfx, cname, fields, pool):
    """C helpers for conditions: sorted(head) for a list, bst(root) for a binary tree (on the first number field)."""
    nums = [n for k, n, _, c in fields if k == "num"]
    selfs = [n for k, n, _, c in fields if k == "self"]
    if not nums:
        return ""
    key = nums[0]
    out = []
    if len(selfs) == 1:
        nx = selfs[0]
        out.append(f"""static int {pfx}_sorted({cname} *p)    /* the list is in ascending order */
{{
    for (int d = 0; p && p->{nx} && d < {pool}; d++, p = p->{nx})
        if (p->{key} > p->{nx}->{key}) return 0;
    return 1;
}}""")
    if len(selfs) == 2:
        l, r = selfs
        out.append(f"""static int {pfx}_bst({cname} *p, long long lo, long long hi, int d)   /* keys in (lo, hi) */
{{
    if (!p || d > {pool}) return 1;
    if (p->{key} <= lo || p->{key} >= hi) return 0;
    return {pfx}_bst(p->{l}, lo, p->{key}, d + 1) && {pfx}_bst(p->{r}, p->{key}, hi, d + 1);
}}""")
    return "\n".join(out)


def add_condition(sig, text, code):
    """Put the user's input condition into the wrapper (CBMC only). Returns the new wrapper code."""
    from . import conditions
    info = sig.heap
    pfx = sig.symbol
    names = {}
    for i in sig.inputs:
        if i.name != "shape" and not (i.name[:1] == "h" and i.name[1:2].isdigit()):
            names[i.name] = (i.name, None, "scalar")

    def node_arg(args, what):
        if len(args) != 1 or not hasattr(args[0], "id") or args[0].id not in info["params"]:
            raise conditions.ConditionError(f"{what}(...) takes one of the node parameters ({', '.join(info['params'])})")
        return f"equiv_r_{args[0].id}"
    calls = {
        "size": lambda a: f"{pfx}_size({node_arg(a, 'size')}, 0)",
        "len": lambda a: f"{pfx}_size({node_arg(a, 'len')}, 0)",
    }
    if f"{pfx}_sorted(" in code:
        calls["sorted"] = lambda a: f"{pfx}_sorted({node_arg(a, 'sorted')})"
    if f"{pfx}_bst(" in code:
        calls["bst"] = lambda a: f"{pfx}_bst({node_arg(a, 'bst')}, -9223372036854775807LL - 1, 9223372036854775807LL, 0)"
        calls["is_bst"] = calls["bst"]
    for p in info["params"]:
        names.setdefault(p, (f"(equiv_r_{p} != 0)", None, "scalar"))     # root: true when not NULL
    expr = conditions.translate(text, names, 1, calls)
    return code.replace("    /* EQUIV_HEAP_COND */", f"    __CPROVER_assume({expr});   /* the input condition: {text.strip()} */")
