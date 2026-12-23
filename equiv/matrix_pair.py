"""Comparing two functions that take matrices (C 2-D arrays, Python lists of lists).

* C parameters: int m[n][n], int m[][3], int (*m)[3], int **m, with the sizes in other parameters;
* harness: every shape from 1 x 1 up to MAX_SIDE x MAX_SIDE is checked in turn, with any cell values;
* real runs: a small C main() is written for one concrete matrix.

CBMC cannot handle a parameter such as int m[n][n] (it stops with an internal error), so in the copy of
the program that CBMC gets, such arrays have a fixed row length of STRIDE. Element m[i][j] is still
element m[i][j]; only the unused space between rows differs.
"""
import json
import os
import subprocess

from pycparser import c_ast, c_generator

from .config import tool_env, which
from .model import DIM_NAMES, CParam, Input, Signature, cat_of_ctype, is_unsigned

STRIDE = 6          # cells reserved per row; also the largest fixed size in the source
MAX_SIDE = 3        # matrices up to this many rows and columns are checked
FILLER = 12345      # what an output array holds before the call (a program must not rely on it)


# ----------------------------------------------------------------------------- C parameters
def _const(e):
    try:
        if isinstance(e, c_ast.Constant):
            return int(e.value.rstrip("uUlL"), 0)
        if isinstance(e, c_ast.BinaryOp):
            a, b = _const(e.left), _const(e.right)
            if a is not None and b is not None:
                return {"+": a + b, "-": a - b, "*": a * b}.get(e.op)
    except ValueError:
        pass
    return None


def _label(e):
    """How a size is known: a number, the name of a parameter, or None."""
    if e is None:
        return None
    if isinstance(e, c_ast.ID):
        return e.name
    return _const(e)


def two_d(t):
    """(layout, row size, column size, element type) of a 2-D parameter type, else None."""
    if isinstance(t, c_ast.ArrayDecl) and isinstance(t.type, c_ast.ArrayDecl):
        return "array", t.dim, t.type.dim, t.type.type
    if isinstance(t, c_ast.PtrDecl) and isinstance(t.type, c_ast.ArrayDecl):
        return "array", None, t.type.dim, t.type.type
    if isinstance(t, (c_ast.PtrDecl, c_ast.ArrayDecl)) and isinstance(t.type, c_ast.PtrDecl):
        return "pointers", getattr(t, "dim", None), None, t.type.type
    return None


def has_matrix(fd):
    args = fd.decl.type.args
    return args is not None and any(isinstance(p, c_ast.Decl) and two_d(p.type) for p in args.params)


def signature(fd, symbol, type_info, resolve, error):
    """Signature of a C function with at least one 2-D parameter."""
    decl = fd.decl
    ret_t, ret_arr, _ = type_info(decl.type.type, "return type")
    if ret_arr:
        raise error("functions that return a pointer/array are not supported")
    params = []             # (name, kind, ctype, layout, [labels])
    for p in decl.type.args.params:
        if not isinstance(p, c_ast.Decl):
            raise error("this kind of parameter list is not supported")
        shape = two_d(p.type)
        if shape:
            layout, rows, cols, base = shape
            name = resolve(base)
            if name is None:
                raise error(f"parameter '{p.name}': only 2-D arrays of numbers are supported")
            cols_label = _label(cols)
            if layout == "array" and cols_label is None:
                raise error(f"parameter '{p.name}': the row length is not a number or a parameter")
            params.append([p.name, "matrix", name, layout, [_label(rows), cols_label]])
        else:
            ctype, is_arr, _ = type_info(p.type, f"parameter '{p.name}'")
            size = _label(getattr(p.type, "dim", None)) if is_arr else None
            params.append([p.name, "array" if is_arr else "scalar", ctype, "array", [size]])
    ints = {p[0] for p in params if p[1] == "scalar" and cat_of_ctype(p[2]) == "int"}
    used = set()
    # sizes given by the declarations: int m[n][n]
    for p in params:
        if p[1] != "scalar":
            fixed = [x for x in p[4] if isinstance(x, int)]
            if any(x < 1 or x > STRIDE for x in fixed):
                nums = [q for q in params if q[0] in ints]
                if not nums:
                    raise error(f"parameter '{p[0]}': arrays with more than {STRIDE} rows or columns are not supported")
            used |= {x for x in p[4] if x in ints}
    # sizes that follow the arrays: int **a, int **b, int n  /  int a[N][N], int rows, int cols
    i = 0
    while i < len(params):
        if params[i][1] == "scalar":
            i += 1
            continue
        j = i
        while j < len(params) and params[j][1] != "scalar":
            j += 1
        group = [p for p in params[i:j] if any(not isinstance(x, str) for x in p[4])]
        sizes = []
        while j < len(params) and params[j][0] in ints and params[j][0].lower() in DIM_NAMES | {"n1", "n2", "p", "k"} \
                and len(sizes) < 3 and params[j][0] not in used \
                and not (sizes and all(p[1] == "matrix" and p[4] == [None, 2] for p in group)):
            sizes.append(params[j][0])
            j += 1
        if not sizes and not used:      # f(int n, int **m)
            sizes = [p[0] for p in params[:i] if p[0] in ints and p[0].lower() in DIM_NAMES][-2:]
        mats = [p for p in group if p[1] == "matrix"]
        for k, p in enumerate(group):
            if not sizes:
                continue
            if p[1] == "array":
                p[4] = [sizes[0] if len(sizes) == 1 else sizes[min(1, len(sizes) - 1)]]
                continue
            if len(sizes) == 1:
                want = [sizes[0], p[4][1] if isinstance(p[4][1], int) and p[4][0] is None else sizes[0]]
            elif len(sizes) == 2:
                want = sizes
            else:                       # n x m times m x p
                want = [[sizes[0], sizes[1]], [sizes[1], sizes[2]], [sizes[0], sizes[2]]][min(mats.index(p), 2)]
            p[4] = [w if not isinstance(x, str) else x for x, w in zip(p[4], want)]
        used |= set(sizes)
        i = max(j, i + 1)
    # int topo(int n, const int adj[n][n], int *order): a 1-D array with no size of its own has the one size
    # the function uses (order holds n numbers)
    named = [x for x in used if isinstance(x, str)]
    if len(named) == 1:
        for p in params:
            if p[1] == "array" and p[4] == [None]:
                p[4] = [named[0]]
    inputs, cparams, proto = [], [], []
    for name, kind, ctype, layout, labels in params:
        if kind == "scalar":
            if name in used:
                cparams.append(CParam(name, "size", -1, ctype))
            else:
                inputs.append(Input(name, "scalar", cat_of_ctype(ctype), ctype, is_unsigned(ctype)))
                cparams.append(CParam(name, "scalar", len(inputs) - 1, ctype))
            proto.append(f"{ctype} {name}")
            continue
        if any(x is None for x in labels) and (kind == "array" or layout == "array"):
            labels = [None] * len(labels)
        if kind == "matrix" and layout == "array" and any(x is None for x in labels):
            raise error(f"parameter '{name}': its size is not given by another parameter")
        inp = Input(name, kind, cat_of_ctype(ctype), ctype, is_unsigned(ctype))
        inp.sizes, inp.layout = labels, layout
        declared = next(p for p in decl.type.args.params if p.name == name)
        cols = _label(two_d(declared.type)[2]) if kind == "matrix" and layout == "array" else None
        inp.stride = cols if isinstance(cols, int) else STRIDE
        inp.spare = kind == "matrix" and not isinstance(cols, int)      # the model has cells the program must not use
        inputs.append(inp)
        cparams.append(CParam(name, kind, len(inputs) - 1, ctype))
        proto.append(f"{ctype} *{name}" if kind == "array" else
                     f"{ctype} **{name}" if layout == "pointers" else f"{ctype} (*{name})[{inp.stride}]")
    ret_cat = None if ret_t == "void" else cat_of_ctype(ret_t)
    sig = Signature("c", decl.name, symbol or decl.name, ret_cat, None if ret_cat is None else ret_t, inputs, cparams,
                    f"{ret_t} {symbol or decl.name}({', '.join(proto)})")
    return sig


def unknown_size(sig):
    """The first input array whose size is not given by any parameter (None: all are known)."""
    return next((i.name for i in sig.inputs if i.kind != "scalar" and any(x is None for x in i.sizes)), None)


def drop_outputs(sig, extra):
    """The last `extra` arrays of a C function are results (the Python function returns them instead)."""
    arrays = [i for i in sig.inputs if i.kind != "scalar"]
    outs = arrays[len(arrays) - extra:]
    if extra != 1 or len(arrays) < 2 and not (arrays and arrays[0].kind == "array"):
        return False
    keep = [i for i in sig.inputs if i is not outs[0]]
    for cp in sig.cparams:
        if cp.input_index >= 0:
            inp = sig.inputs[cp.input_index]
            if inp is outs[0]:
                cp.role, cp.input_index = "result", -1
            else:
                cp.input_index = next(k for k, x in enumerate(keep) if x is inp)
    sig.inputs = keep
    sig.result = outs[0]
    sig.outs = [outs[0].name]
    return True


class _FixedRows(c_ast.NodeVisitor):
    def __init__(self):
        self.changed = False

    def visit_ArrayDecl(self, node):
        inner = node.type
        if isinstance(inner, c_ast.ArrayDecl) and inner.dim is not None and _const(inner.dim) is None:
            inner.dim = c_ast.Constant("int", str(STRIDE))
            if node.dim is not None and _const(node.dim) is None:
                node.dim = c_ast.Constant("int", str(STRIDE))
            self.changed = True
        self.generic_visit(node)

    def visit_PtrDecl(self, node):
        if isinstance(node.type, c_ast.ArrayDecl) and node.type.dim is not None and _const(node.type.dim) is None:
            node.type.dim = c_ast.Constant("int", str(STRIDE))
            self.changed = True
        self.generic_visit(node)


class _Products(c_ast.NodeVisitor):
    """x * y -> EQUIV_PRODUCT(x, y) for whole numbers, inside functions (see equiv_prelude.h)."""
    def __init__(self, is_int):
        self.is_int, self.changed = is_int, False

    def visit_ArrayDecl(self, node):
        self.visit(node.type)           # sizes stay as they are

    def product(self, x, y):
        self.changed = True
        return c_ast.FuncCall(c_ast.ID("EQUIV_PRODUCT"), c_ast.ExprList([x, y]))

    def generic_visit(self, node):
        for name in node.__slots__:
            v = getattr(node, name, None) if name not in ("coord", "__weakref__") else None
            if isinstance(v, c_ast.Node):
                self.visit(v)
                setattr(node, name, self.swap(v))
            elif isinstance(v, list):
                for x in v:
                    if isinstance(x, c_ast.Node):
                        self.visit(x)
                setattr(node, name, [self.swap(x) if isinstance(x, c_ast.Node) else x for x in v])

    def swap(self, e):
        if isinstance(e, c_ast.BinaryOp) and e.op == "*" and not isinstance(e.left, c_ast.Constant) and \
                not isinstance(e.right, c_ast.Constant) and self.is_int(e):
            return self.product(e.left, e.right)
        return e


def fixed_rows(source, nodes, is_int):
    """The C text with a fixed row length for arrays such as int m[n][n]; None when no function has a matrix.

    Changes the parsed program: call it on a copy."""
    v = _FixedRows()
    for n in nodes:
        v.visit(n)
    if not v.changed and not any(isinstance(n, c_ast.FuncDef) and has_matrix(n) for n in nodes):
        return None
    products = _Products(is_int)
    for n in nodes:
        if isinstance(n, c_ast.FuncDef):
            products.visit(n.body)
    gen = c_generator.CGenerator()
    includes = [ln for ln in source.splitlines() if ln.lstrip().startswith("#include")]
    body = [gen.visit(n) + ("" if isinstance(n, c_ast.FuncDef) else ";") for n in nodes]
    return "\n".join(includes + ["/* row length fixed for CBMC: int m[n][n] -> int m[][%d] */" % STRIDE] + body) + "\n"


# ----------------------------------------------------------------------------- harness
def is_matrix_pair(sa, sb):
    return any(i.kind == "matrix" for s in (sa, sb) for i in s.inputs) or \
        any(s.ret_cat == "matrix" or getattr(s, "result", None) is not None for s in (sa, sb))


def problems(sa, sb):
    """Why the results of two matrix functions cannot be compared (empty list: they can)."""
    ra, rb = result_kind(sa), result_kind(sb)
    if ra == rb or {ra, rb} == {"matrix", "changed"}:
        return []
    names = {"matrix": "returns a matrix", "list": "returns a list", "changed": "changes its matrix",
             "value": "returns one value"}
    return [f"A {names[ra]} and B {names[rb]}"]


def result_kind(sig):
    res = getattr(sig, "result", None)
    if res is not None:
        return "matrix" if res.kind == "matrix" else "list"
    if sig.ret_cat == "matrix":
        return "matrix"
    if sig.ret_cat == "array":
        return "list"
    return "changed" if sig.ret_cat is None else "value"


def shapes(sa, sb):
    """The size of every input: [[row label, column label], ...], and the labels that vary."""
    out = []
    for i, (a, b) in enumerate(zip(sa.inputs, sb.inputs)):
        if a.kind == "scalar":
            out.append(None)
            continue
        if sa.lang != "c" and sb.lang == "c":       # the C sizes are tied to other parameters
            a, b = b, a
        labels = getattr(a, "sizes", None) or getattr(b, "sizes", None) or \
            [f"rows{i}", f"cols{i}"][:2 if a.kind == "matrix" else 1]
        out.append(list(labels))
    known = [x for s in out if s for x in s]
    for s in (sa, sb):              # a size parameter that no input uses (only the result)
        known += [c.name for c in s.cparams if c.role == "size"]
    names = []
    for x in known:
        if isinstance(x, str) and x not in names:
            names.append(x)
    return out, names


def smallest(sa, sb):
    """{size name: 0} for the lengths of lists of pairs, which can be empty (a matrix has at least 1 row)."""
    sizes, _ = shapes(sa, sb)
    return {labels[0]: 0 for a, b, labels in zip(sa.inputs, sb.inputs, sizes)
            if labels and (getattr(a, "tuples", None) or getattr(b, "tuples", None))}


def largest(sa, sb):
    """{size name: most rows}: MAX_SIDE, or more for a sequence of calls (an LRU cache needs 5 to show a bug)."""
    sizes, names = shapes(sa, sb)
    out = {n: MAX_SIDE for n in names}
    for a, b, labels in zip(sa.inputs, sb.inputs, sizes):
        if labels and isinstance(labels[0], str):
            out[labels[0]] = max(getattr(a, "max_rows", MAX_SIDE), getattr(b, "max_rows", MAX_SIDE))
    return out


def graph_scalars(sa, sb, int_range):
    """Whole-number inputs that are checked one value at a time (the number of nodes of a graph)."""
    if not (smallest(sa, sb) and int_range and int_range[1] - int_range[0] <= 12):
        return []
    return [f"in{i}_{a.name}" for i, a in enumerate(sa.inputs) if a.kind == "scalar" and a.cat == "int"][:1]


def graph_parts(sa, sb, int_range):
    """One CBMC run for each number of nodes and of edges (all the numbers up to 0 together)."""
    sizes, names = shapes(sa, sb)
    least = smallest(sa, sb)
    nums = graph_scalars(sa, sb, int_range)
    lo, hi = int_range
    # one value per run, the numbers up to 0 too: a C array int dist[n] needs a known n (CBMC cannot
    # handle an array of unknown size there)
    vals = [(v, v) for v in range(lo, hi + 1)] if nums else [None]
    most = largest(sa, sb)
    dims = [[(d, d) for d in range(least.get(n, 1), most[n] + 1)] for n in names]
    out = []
    for v in vals:
        combos = [[]]
        for n, ds in zip(names, dims):
            combos = [c + [(n, d)] for c in combos for d in ds]
        for c in combos:
            flags = [f"-D LO_{nums[0]}={v[0]} -D HI_{nums[0]}={v[1]}"] if v else []
            flags += [f"-D LO_dim_{n}={d[0]} -D HI_dim_{n}={d[1]}" for n, d in c]
            out.append(" ".join(flags))
    return out


def class_parts(sa, sb, ops, int_range):
    """Calls to a class: one CBMC run for each sequence of methods (get, put, put, ...), so that in each run
    it is known which method every call goes to. The numbers passed to them stay free."""
    from itertools import product
    sizes, names = shapes(sa, sb)
    most = largest(sa, sb)
    calls = next(labels[0] for a, labels in zip(sa.inputs, sizes) if getattr(a, "ops", None))
    nums = graph_scalars(sa, sb, int_range)     # the first number given to the class (a capacity, a size)
    lo, hi = int_range
    vals = [(lo, min(hi, 0))] + [(v, v) for v in range(max(lo, 1), hi + 1)] if nums else [None]
    out = []
    # short sequences first (cheap), then the longest ones with the capacities most bugs show with (2, then 1, ...)
    order = sorted(vals, key=lambda v: (v is None or v[0] != 2, v is None or v[0] != 1, v and v[0] <= 0)) \
        if nums else vals
    for d in range(0, most[calls] + 1):
        for v in order if d else [(lo, hi)] if nums else [None]:
            for seq in product(range(ops), repeat=d):
                flags = [f"-D LO_{nums[0]}={v[0]} -D HI_{nums[0]}={v[1]}"] if v else []
                flags += [f"-D LO_dim_{calls}={d} -D HI_dim_{calls}={d}"] + [f"-D OP_{r}={w}" for r, w in enumerate(seq)]
                out.append(" ".join(flags))
    # the longest sequences with the first capacity (2) go before the second longest: many bugs (an LRU cache
    # that forgets to refresh) only show there; the others follow every shorter sequence, so that when time runs
    # out every shorter sequence has been checked
    if nums and most[calls] >= 4:
        first = f"-D LO_{nums[0]}={order[0][0]} -D HI_{nums[0]}={order[0][1]} -D LO_dim_{calls}={most[calls]} "
        early = [p for p in out if p.startswith(first)]
        k = next(i for i, p in enumerate(out) if f"-D LO_dim_{calls}={most[calls] - 1} " in p)
        out = out[:k] + early + [p for p in out[k:] if p not in early]
    return out


def _nondet(ct):
    return "nondet_" + ct.replace(" ", "_")


def generate(sa, sb, int_range, compare_arrays, maxlist, harness_type):
    """The harness: all shapes, any values, both functions, equal results."""
    sizes, names = shapes(sa, sb)
    least = smallest(sa, sb)
    most = largest(sa, sb)
    lo, hi = int_range if int_range else (None, None)
    L = ["/* Equivalence harness for functions with matrices (generated). CBMC checks main() below. */",
         '#include "equiv_prelude.h"', f"#define SIDE {MAX_SIDE}      /* most rows and columns */",
         f"#define STRIDE {STRIDE}    /* cells reserved per row */",
         f"#ifndef RETMAX\n#define RETMAX {maxlist}   /* capacity of a list returned by Python */\n#endif",
         sa.prototype + ";", sb.prototype + ";", "int equiv_cap_hit;   /* only used by programs that read input */"]
    for s in (sa, sb):
        if s.exc_symbol:
            L.append(f"int {s.exc_symbol}(void);")
    decls, body = {"int nondet_int(void);"}, []
    var = {}
    for i, (a, b) in enumerate(zip(sa.inputs, sb.inputs)):
        ct, cat, uns = harness_type(a, b)
        decls.add(f"{ct} {_nondet(ct)}(void);")
        v = var[i] = f"in{i}_{a.name}"
        low = max(lo, 0) if uns and lo is not None else lo

        def limit(x):
            if cat == "float":
                rng = f"{x} >= {low} && {x} <= {hi}" if lo is not None else f"{x} > -1e300 && {x} < 1e300"
                return f"    __CPROVER_assume({x} == {x} && {rng});"
            return f"    __CPROVER_assume({x} >= {low} && {x} <= {hi});" if lo is not None and cat == "int" else ""
        cells = 1 if a.kind == "scalar" else STRIDE * STRIDE if a.kind == "matrix" else STRIDE
        L.append(f"static {ct} {v}{'' if a.kind == 'scalar' else f'[{cells}]'};")
        if a.kind == "scalar":
            body += [f"    {v} = {_nondet(ct)}();", limit(v)]
            continue
        rows, cols = (sizes[i] + [None])[:2]
        for r in range(rows if isinstance(rows, int) else most.get(rows, MAX_SIDE)):
            for c in range(1 if cols is None else cols if isinstance(cols, int) else MAX_SIDE):
                x = f"{v}[{r if cols is None else r * STRIDE + c}]"
                if c == 0 and getattr(a, "ops", None):      # which method call r goes to, when the run fixes it
                    body += [f"    {x} = {_nondet(ct)}();",     # (an input, so that the trace shows it)
                             f"#ifdef OP_{r}\n    __CPROVER_assume({x} == OP_{r});\n#else",
                             f"    __CPROVER_assume({x} >= 0 && {x} < {a.ops});\n#endif"]
                    continue
                body += [f"    {x} = {_nondet(ct)}();", limit(x)]
    dim = lambda x: str(x) if isinstance(x, int) else f"d_{x}"
    L.append("")
    S = []          # body of the function that checks one shape
    results = {}
    outside = []
    for side, s in (("A", sa), ("B", sb)):
        args = []
        role = {}
        for cp in s.cparams:
            i = cp.input_index
            if cp.role == "scalar":
                args.append(f"({cp.ctype}){var[i]}")
            elif cp.role == "size":
                args.append(f"({cp.ctype}){dim(cp.name)}")
            elif cp.role in ("rows", "len"):
                args.append(f"({cp.ctype}){dim(sizes[i][0])}")
            elif cp.role == "cols":
                args.append(f"({cp.ctype}){dim(sizes[i][1])}")
            elif cp.role in ("out", "outlen"):
                args.append(f"{side}_ret" if cp.role == "out" else f"&{side}_ret_len")
            else:
                res = cp.role == "result"
                inp = s.result if res else s.inputs[i]
                n = f"{side}_result" if res else f"{side}_{var[i]}"
                et = cp.ctype.replace("const", "").strip()
                rows, cols = (list(inp.sizes) if res else sizes[i] + [None])[:2] if inp.kind == "matrix" else (
                    (inp.sizes if res else sizes[i])[0], None)
                if s.lang == "c" and inp.kind == "matrix":
                    st = inp.stride
                    S.append(f"    {et} {n}[STRIDE * {st}];")
                    ok = f"i < {dim(rows)} && j < {dim(cols)}" if rows is not None and cols is not None else "1"
                    inside = str(FILLER) if res else f"({et}){var[i]}[i * STRIDE + j]"
                    S.append(f"    {et} {n}_pad = ({et})nondet_int();      /* cells outside the matrix hold anything */")
                    S.append(f"    for (int i = 0; i < STRIDE; i++) for (int j = 0; j < {st}; j++) "
                             f"{n}[i * {st} + j] = {ok} ? {inside} : {n}_pad;")
                    if inp.spare and ok != "1":
                        outside += [f"    for (int i = 0; i < STRIDE; i++) for (int j = 0; j < {st}; j++) if (!({ok}))",
                                    f'        __CPROVER_assert({n}[i * {st} + j] == {n}_pad, '
                                    f'"equivalence: program {side} writes only inside {inp.name}");']
                    if inp.layout == "pointers":
                        S.append(f"    {et} *{n}_row[STRIDE];")
                        S.append(f"    for (int i = 0; i < STRIDE; i++) {n}_row[i] = &{n}[i * {st}];")
                        args.append(f"{n}_row")
                    else:
                        args.append(f"(void *){n}")
                elif inp.kind == "matrix":
                    st = "STRIDE"
                    S.append(f"    {et} {n}[STRIDE * STRIDE]; long long {n}_w[STRIDE];")
                    S.append(f"    for (int i = 0; i < {dim(rows)}; i++) {{")
                    S.append(f"        for (int j = 0; j < {dim(cols)}; j++) {n}[i * STRIDE + j] = ({et}){var[i]}[i * STRIDE + j];")
                    S.append(f"        {n}_w[i] = {dim(cols)};\n    }}")
                    args += [n, f"{n}_w", dim(rows)]
                else:
                    st = None
                    size = "RETMAX" if res else "STRIDE"
                    S.append(f"    {et} {n}[{size}];")
                    S.append(f"    for (int i = 0; i < {size}; i++) {n}[i] = " + (f"{FILLER};" if res else f"({et}){var[i]}[i];"))
                    args.append(n)
                (role.setdefault("result", (n, st, rows, cols, inp)) if res else
                 role.setdefault("inputs", []).append((n, st, rows, cols, inp)))
        if s.ret_cat == "matrix":
            S.append(f"    {s.ret_ctype} {side}_ret[STRIDE * STRIDE]; long long {side}_ret_w[STRIDE], {side}_ret_len = 0;")
            args += [f"{side}_ret", f"{side}_ret_w", f"&{side}_ret_len"]
        elif s.ret_cat == "array":
            S.append(f"    {s.ret_ctype} {side}_ret[RETMAX]; long long {side}_ret_len = 0;")
        call = f"{s.symbol}({', '.join(args)});"
        S.append("    " + (call if s.ret_cat in (None, "matrix", "array") else f"{s.ret_ctype} out_{side} = {call}"))
        results[side] = role
    for side, s in (("A", sa), ("B", sb)):
        S.append(f"    int exc_{side} = {s.exc_symbol + '()' if s.exc_symbol else '0'};")
    S.append("#ifdef EQUIV_NO_UB\n    __CPROVER_assume(exc_A != 90 && exc_B != 90);\n#endif")
    S.append('    __CPROVER_assert(exc_A == exc_B, "equivalence: both raise the same exception (or neither does)");')
    S.append("    if (exc_A != 0 || exc_B != 0) return;")
    S += outside
    S.append("    /* THE EQUIVALENCE PROPERTY */")
    S += _compare(sa, sb, results, dim, compare_arrays)
    params = ", ".join(f"int d_{n}" for n in names) or "void"
    L += [f"static void equiv_shape({params})", "{"] + S + ["}", ""]
    M = ["int main(void)", "{"] + [x for x in body if x]
    for n in names:
        M.append(f"    int dim_{n} = nondet_int();")
        M.append(f"    __CPROVER_assume(dim_{n} >= {least.get(n, 1)} && dim_{n} <= {most[n]});")
    fixed = graph_scalars(sa, sb, int_range)
    for v in fixed:
        M.append(f"#ifndef LO_{v}\n#define LO_{v} ({lo})\n#define HI_{v} ({hi})\n#endif")
    for n in names:
        M.append(f"#ifndef LO_dim_{n}\n#define LO_dim_{n} {least.get(n, 1)}\n#define HI_dim_{n} {most[n]}\n#endif")
    M.append("#ifdef EQUIV_SPLIT\n    __CPROVER_assume(EQUIV_SPLIT);   /* this run checks one part of the inputs */\n#endif")
    M.append("    /* one shape after the other: CBMC works out the loops exactly when the sizes are known */")
    ind = "    "
    for v in fixed:         # a known number of nodes: CBMC works out much more before the solver starts
        M.append(f"{ind}for (long long k_{v} = LO_{v}; k_{v} <= HI_{v}; k_{v}++)")
        ind += "    "
    for n in names:
        M.append(f"{ind}for (int k_{n} = LO_dim_{n}; k_{n} <= HI_dim_{n}; k_{n}++)")
        ind += "    "
    cond = " && ".join([f"{v} == k_{v}" for v in fixed] + [f"dim_{n} == k_{n}" for n in names]) or "1"
    sets = "".join(f"{v} = k_{v}; " for v in fixed)
    M.append(f"{ind}if ({cond}) {{ {sets}equiv_shape({', '.join('k_' + n for n in names)}); return 0; }}")
    M += ["    return 0;", "}"]
    return "\n".join(L[:8] + sorted(decls) + L[8:] + M) + "\n"


def _compare(sa, sb, results, dim, compare_arrays):
    ka, kb = result_kind(sa), result_kind(sb)
    out = []

    def cells(x, y, rows, cols, what):
        (nx, sx), (ny, sy) = x, y
        return [f"    for (int i = 0; i < {rows}; i++) for (int j = 0; j < {cols}; j++)",
                f'        __CPROVER_assert({nx}[i * {sx} + j] == {ny}[i * {sy} + j], "equivalence: {what}");']

    def after_call():
        r = []
        for x, y in zip(results["A"].get("inputs", []), results["B"].get("inputs", [])):
            if x[4].kind == "matrix":
                r += cells(x[:2], y[:2], dim(x[2]), dim(x[3]), f"matrix {x[4].name} is equal after the call")
            else:
                r += [f"    for (int i = 0; i < {dim(x[2])}; i++) __CPROVER_assert({x[0]}[i] == {y[0]}[i], "
                      f'"equivalence: array {x[4].name} is equal after the call");']
        return r
    if ka == kb == "changed":
        return after_call()
    if ka == kb == "value":
        if "bool" in (sa.ret_cat, sb.ret_cat) and "float" not in (sa.ret_cat, sb.ret_cat):
            out.append('    __CPROVER_assert((out_A != 0) == (out_B != 0), "equivalence: return values of A and B are equal");')
        elif "float" in (sa.ret_cat, sb.ret_cat):
            out.append('    __CPROVER_assert((double)out_A == (double)out_B || (out_A != out_A && out_B != out_B), '
                       '"equivalence: return values of A and B are equal");')
        else:
            out.append('    __CPROVER_assert((long long)out_A == (long long)out_B, '
                       '"equivalence: return values of A and B are equal");')
        return out + (after_call() if compare_arrays else [])
    if ka == kb == "list":
        def part(side):
            r = results[side].get("result")
            return (r[0], None) if r else (f"{side}_ret", f"{side}_ret_len")
        (xa, la), (xb, lb) = part("A"), part("B")
        n = la or lb
        if la and lb:
            out.append(f'    __CPROVER_assert({la} == {lb}, "equivalence: results have the same length");')
        if n is None:           # two C functions: the declared size
            n = dim(results["A"]["result"][2])
        return out + [f"    for (int i = 0; i < {n}; i++) __CPROVER_assert({xa}[i] == {xb}[i], "
                      '"equivalence: results are equal element by element");']
    # at least one side returns or fills a matrix; "changed" means the first matrix was changed in place
    desc = {}
    for side, s in (("A", sa), ("B", sb)):
        r = results[side].get("result")
        if s.ret_cat == "matrix":
            desc[side] = (f"{side}_ret", "STRIDE", None, None)
        else:
            n, st, rows, cols, inp = r or next(x for x in results[side]["inputs"] if x[4].kind == "matrix")
            exact = r is None or inp.layout == "array"
            desc[side] = (n, st, dim(rows) if exact else None, dim(cols) if exact else None)
    py = [x for x, s in (("A", sa), ("B", sb)) if s.ret_cat == "matrix"]
    if len(py) == 2:
        out.append('    __CPROVER_assert(A_ret_len == B_ret_len, "equivalence: results have the same number of rows");')
        out.append("    for (int i = 0; i < A_ret_len && i < B_ret_len; i++) __CPROVER_assert(A_ret_w[i] == B_ret_w[i], "
                   '"equivalence: rows have the same length");')
    if not py:
        return out + cells(desc["A"][:2], desc["B"][:2], desc["A"][2] or desc["B"][2] or "SIDE",
                           desc["A"][3] or desc["B"][3] or "SIDE", "the resulting matrices are equal")
    p = py[0]
    other = desc["B" if p == "A" else "A"]
    if other[2]:
        out.append(f'    __CPROVER_assert({p}_ret_len == {other[2]}, "equivalence: results have the same number of rows");')
        out.append(f"    for (int i = 0; i < {p}_ret_len; i++) __CPROVER_assert({p}_ret_w[i] == {other[3]}, "
                   '"equivalence: rows have the same length");')
    return out + cells(desc["A"][:2], desc["B"][:2], f"{p}_ret_len", f"{p}_ret_w[i]", "the resulting matrices are equal")


# ----------------------------------------------------------------------------- one concrete case
def size_text(sa, sb):
    """The matrix sizes that were checked, for the answer."""
    sizes, names = shapes(sa, sb)
    least = smallest(sa, sb)
    if least:
        what = "pairs" if all(s[1] == 2 for s in sizes if s and len(s) == 2) else "tuples"
        rest = [n for n in names if n not in least]
        top = max(largest(sa, sb).values())
        if any(getattr(x, "max_rows", 0) for x in sa.inputs + sb.inputs):
            return f"sequences of 0 to {top} calls"
        return f"lists of 0 to {top} {what}" + (
            f" and other lists/matrices of 1 to {MAX_SIDE} rows and columns" if rest else "")
    if names:
        return f"matrices of 1 to {MAX_SIDE} rows and columns (all rows the same length)"
    return "matrices of size " + ", ".join(" x ".join(map(str, s)) for s in sizes if s and len(s) == 2)


def case_from_trace(vals, sa, sb, to_number):
    """The inputs in a counterexample -> (case, {size name: value})."""
    sizes, names = shapes(sa, sb)
    least = smallest(sa, sb)
    most = largest(sa, sb)
    dims = {n: max(least.get(n, 1), min(most[n], int(to_number(vals.get(f"dim_{n}", "1"))))) for n in names}
    size = lambda x: x if isinstance(x, int) else dims[x]
    num = lambda x: int(x) if isinstance(x, bool) else x
    case = []
    for i, inp in enumerate(sa.inputs):
        v = vals.get(f"in{i}_{inp.name}", "0")
        if inp.kind == "scalar":
            case.append(num(to_number(v)))
            continue
        cell = lambda k: num(to_number(v.get(k, "0"))) if isinstance(v, dict) else 0
        if inp.kind == "array":
            case.append([cell(k) for k in range(size(sizes[i][0]))])
        else:
            case.append([[cell(r * STRIDE + c) for c in range(size(sizes[i][1]))] for r in range(size(sizes[i][0]))])
    return case, dims


def _lit(v, cat):
    if cat == "float":
        return repr(float(v))
    return f"{int(v)}LL"


def run_c(sig, source, case, dims, workdir, label, error, timeout=30):
    """Run the real C function on one case. -> {"ret", "result", "inputs", "error"}"""
    size = lambda x: x if isinstance(x, int) else dims[x]
    L = ["#include <stdio.h>", source, "int main(int argc, char **argv)", "{", '    FILE *res = fopen(argv[1], "w");']
    show = []
    args = []

    def table(name, inp, rows, cols, data, key):
        fmt, cast = ("%.17g", "double") if inp.cat == "float" else ("%lld", "long long")
        ct = inp.ctype.replace("const", "").strip()
        cell = lambda r, c: _lit(data[r][c], inp.cat) if data is not None and r < len(data) and c < len(data[r]) \
            else str(FILLER if data is None else 0)
        room = max(rows, 1)
        L.append(f"    static {ct} {name}[{room}][{cols}] = {{" + ", ".join(
            "{" + ", ".join(cell(r, c) for c in range(cols)) + "}" for r in range(room)) + "};")
        if inp.layout == "pointers" and inp.kind == "matrix":
            L.append(f"    {ct} *{name}_row[{room}]; for (int i = 0; i < {rows}; i++) {name}_row[i] = {name}[i];")
        show.append(f'    fprintf(res, "{key} {rows} {cols}"); for (int i = 0; i < {rows}; i++) for (int j = 0; j < {cols}; '
                    f'j++) fprintf(res, " {fmt}", ({cast}){name}[i][j]); fprintf(res, "\\n");')
        return f"{name}_row" if inp.layout == "pointers" and inp.kind == "matrix" else f"(void *){name}"
    for k, cp in enumerate(sig.cparams):
        if cp.role == "scalar":
            args.append(f"({cp.ctype}){_lit(case[cp.input_index], sig.inputs[cp.input_index].cat)}")
        elif cp.role == "size":
            args.append(f"({cp.ctype}){dims[cp.name]}")
        elif cp.role == "result":
            inp = sig.result
            if inp.kind == "array":
                args.append(table(f"v{k}", inp, 1, 64, None, "RESULT"))
            else:
                exact = inp.layout == "array"
                cols = inp.stride if exact and isinstance(two := inp.sizes[1], int) else size(inp.sizes[1]) if exact \
                    else STRIDE
                args.append(table(f"v{k}", inp, STRIDE if not exact else max(size(inp.sizes[0]), 1), cols, None, "RESULT"))
        else:
            inp, data = sig.inputs[cp.input_index], case[cp.input_index]
            if cp.role == "array":
                args.append(table(f"v{k}", inp, 1, max(1, len(data)), [data], "INPUT"))
            else:
                fixed = inp.layout == "array" and inp.stride != STRIDE or isinstance(inp.sizes[1], int)
                args.append(table(f"v{k}", inp, len(data), inp.stride if fixed and inp.layout == "array" else
                                  len(data[0]) if data else inp.sizes[1] if isinstance(inp.sizes[1], int) else 1,
                                  data, "INPUT"))
    call = f"{sig.symbol}({', '.join(args)})"
    if sig.ret_cat is None:
        L.append(f"    {call};")
    elif sig.ret_cat == "float":
        L.append(f'    double r = {call}; fprintf(res, "RET %.17g\\n", r);')
    else:
        L.append(f'    long long r = {call}; fprintf(res, "RET %lld\\n", r);')
    L += show + ["    fclose(res);", "    return 0;", "}"]
    src, exe, out = (os.path.join(workdir, f"matrix_{label}{x}") for x in (".c", ".exe", ".txt"))
    with open(src, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    p = subprocess.run([which("gcc"), "-std=gnu11", "-O0", "-fwrapv", "-w", src, "-o", exe, "-lm"], capture_output=True,
                       text=True, env=tool_env(), timeout=120)
    if p.returncode != 0:
        raise error(f"gcc could not build program {label} for concrete runs:\n{p.stderr}")
    if os.path.exists(out):
        os.remove(out)
    try:
        p = subprocess.run([exe, out], capture_output=True, text=True, timeout=timeout, env=tool_env())
    except subprocess.TimeoutExpired:
        raise error(f"program {label} did not finish within {timeout} s (infinite loop?)")
    r = {"ret": None, "result": None, "inputs": [], "error": None}
    if p.returncode != 0:
        r["error"] = f"crashed (exit code {p.returncode})"
        return r
    num = lambda x: float(x) if any(ch in x for ch in ".en") else int(x)
    for line in open(out).read().splitlines():
        t = line.split()
        if t[0] == "RET":
            r["ret"] = num(t[1])
            continue
        rows, cols = int(t[1]), int(t[2])
        grid = [[num(x) for x in t[3 + i * cols:3 + (i + 1) * cols]] for i in range(rows)]
        if t[0] == "RESULT":
            r["result"] = grid
        else:
            r["inputs"].append(grid)
    return r


def outcome(sig, r, case, dims):
    """(what a real run did, as a value that can be compared; a text for the user)"""
    if r.get("error"):
        text = f"raises {r['exc']}" if r.get("exc") else r["error"]
        return ("error", "ZeroDivisionError" if "-8" in r["error"] or "3221225620" in r["error"] else r.get("exc")), text
    kind = result_kind(sig)
    if sig.lang == "python":
        if kind == "value":
            return ("value", r["ret"]), f"returns {r['ret']}"
        if kind in ("matrix", "list"):
            return (kind, r["ret"]), f"returns {json.dumps(r['ret'])}"
        after = [a for a in r["arrays"]]
        return ("changed", after), "changes the matrix to " + json.dumps(after[0] if after else None)
    grids = []
    k = 0
    for i, inp in enumerate(sig.inputs):
        if inp.kind == "scalar":
            continue
        g, data = r["inputs"][k], case[i]
        k += 1
        grids.append(g[0][:len(data)] if inp.kind == "array" else [row[:len(data[0])] for row in g[:len(data)]])
    if kind == "value":
        return ("value", r["ret"]), f"returns {r['ret']}"
    if kind == "changed":
        return ("changed", grids), "changes the matrix to " + json.dumps(grids[0])
    if kind == "list":
        return ("list", r["result"][0]), None
    size = lambda x: x if isinstance(x, int) else dims[x]
    g = r["result"]
    if sig.result.layout == "array":
        g = [row[:size(sig.result.sizes[1])] for row in g[:size(sig.result.sizes[0])]]
        return ("matrix", g), "fills the matrix " + json.dumps(g)
    return ("cells", g), None


def same(oa, ob):
    """Do two outcomes agree? -> (bool, text for A, text for B)"""
    (va, ta), (vb, tb) = oa, ob
    if va[0] == "error" or vb[0] == "error":
        return va[0] == vb[0], ta or f"gives {va[1]}", tb or f"gives {vb[1]}"
    # a C result array without a known size: only the part the other program returns counts
    if va[0] == "cells" or vb[0] == "cells" or ta is None or tb is None:
        x, y = va[1], vb[1]
        if va[0] == "list" or vb[0] == "list":
            n = len(y) if ta is None else len(x)
            x, y = x[:n], y[:n]
        elif va[0] == "cells" and vb[0] != "cells":
            x = [r[:len(o)] for r, o in zip(x, y)]
        elif vb[0] == "cells" and va[0] != "cells":
            y = [r[:len(o)] for r, o in zip(y, x)]
        return x == y, ta or f"gives {json.dumps(x)}", tb or f"gives {json.dumps(y)}"
    x, y = va[1], vb[1]
    if {va[0], vb[0]} == {"matrix", "changed"}:
        x, y = (x[0] if va[0] == "changed" else x), (y[0] if vb[0] == "changed" else y)
    if va[0] == vb[0] == "value" and isinstance(x, (int, float)) and isinstance(y, (int, float)) and \
            bool in (type(x), type(y)):
        x, y = bool(x), bool(y)
    return x == y, ta, tb
