"""Library calls rewritten into plain Python that the translator knows, before the translation.

Each rewrite gives the same value as the call it replaces:

    list(accumulate(xs))                   [sum(xs[:i + 1]) for i in range(len(xs))]
    filter(None, xs) / filter(f, xs)       (x for x in xs if x) / (x for x in xs if f(x))
    [x + y for x, y in zip_longest(a, b, fillvalue=0)]
                                           [(a[i] if i < len(a) else 0) + (b[i] ...) for i in range(max(...))]
    groupby(xs), when the groups are only counted
                                           (i for i in range(len(xs)) if i == 0 or xs[i] != xs[i - 1])
    Counter(s) == Counter(t)               sorted(s) == sorted(t)
    list(dict.fromkeys(xs))                list({x: 0 for x in xs})
    float("nan"), float("inf")             math.nan, math.inf
    return [[v] * c] * r                   return [[v] * c for _ in range(r)]   (only returned: same values)
    d.rotate(k)                            if d: k = k % len(d); d = d[len(d) - k:] + d[:len(d) - k]
"""
import ast
import copy

N = 0


def _name(n, ctx=ast.Load):
    return ast.Name(n, ctx())


def _call(f, *args):
    return ast.Call(_name(f) if isinstance(f, str) else f, list(args), [])


def _fresh(base):
    global N
    N += 1
    return f"{base}__{N}"


def _is_call(node, *names):
    f = getattr(node, "func", None)
    return isinstance(node, ast.Call) and (isinstance(f, ast.Name) and f.id in names or
                                           isinstance(f, ast.Attribute) and f.attr in names)


class _Subst(ast.NodeTransformer):
    def __init__(self, names):
        self.names = names

    def visit_Name(self, node):
        if node.id in self.names and isinstance(node.ctx, ast.Load):
            return ast.copy_location(copy.deepcopy(self.names[node.id]), node)
        return node


def _at_or(seq, i, fill):
    """seq[i] if i < len(seq) else fill"""
    return ast.IfExp(ast.Compare(_name(i), [ast.Lt()], [_call("len", copy.deepcopy(seq))]),
                     ast.Subscript(copy.deepcopy(seq), _name(i), ast.Load()), copy.deepcopy(fill))


class Rewrites(ast.NodeTransformer):
    def visit_Call(self, node):
        self.generic_visit(node)
        f = node.func
        a = node.args
        # list(accumulate(xs))
        if _is_call(node, "list") and len(a) == 1 and _is_call(a[0], "accumulate") and len(a[0].args) == 1 \
                and not a[0].keywords:
            xs, i = a[0].args[0], _fresh("i")
            part = ast.Subscript(copy.deepcopy(xs), ast.Slice(None, ast.BinOp(_name(i), ast.Add(), ast.Constant(1)),
                                                              None), ast.Load())
            return ast.copy_location(ast.ListComp(_call("sum", part), [ast.comprehension(
                _name(i, ast.Store), _call("range", _call("len", xs)), [], 0)]), node)
        # filter(None, xs), filter(f, xs)
        if _is_call(node, "filter") and len(a) == 2 and not node.keywords and isinstance(f, ast.Name):
            x = _fresh("x")
            test = _name(x) if isinstance(a[0], ast.Constant) and a[0].value is None else \
                ast.Call(a[0], [_name(x)], []) if isinstance(a[0], ast.Name) else None
            if test is not None:
                return ast.copy_location(ast.GeneratorExp(_name(x), [ast.comprehension(
                    _name(x, ast.Store), a[1], [test], 0)]), node)
        # list(dict.fromkeys(xs))
        if _is_call(node, "list") and len(a) == 1 and _is_call(a[0], "fromkeys") and len(a[0].args) == 1:
            xs, i, x = a[0].args[0], _fresh("i"), _fresh("x")     # the first time each value appears
            seen = ast.Subscript(copy.deepcopy(xs), ast.Slice(None, _name(i), None), ast.Load())
            return ast.copy_location(ast.ListComp(_name(x), [ast.comprehension(
                ast.Tuple([_name(i, ast.Store), _name(x, ast.Store)], ast.Store()), _call("enumerate", xs),
                [ast.Compare(_name(x), [ast.NotIn()], [seen])], 0)]), node)
        # float("nan"), float("inf"), float("-inf")
        if isinstance(f, ast.Name) and f.id == "float" and len(a) == 1 and isinstance(a[0], ast.Constant) and \
                isinstance(a[0].value, str) and a[0].value.strip().lower() in ("nan", "inf", "-inf", "+inf",
                                                                                  "infinity", "-infinity"):
            v = a[0].value.strip().lower()
            m = ast.Constant(float("nan") if v == "nan" else float("inf"))
            return ast.copy_location(ast.UnaryOp(ast.USub(), m) if v.startswith("-") else m, node)
        return node

    def visit_Compare(self, node):
        self.generic_visit(node)
        # Counter(s) == Counter(t)
        if len(node.ops) == 1 and isinstance(node.ops[0], (ast.Eq, ast.NotEq)) and \
                all(_is_call(x, "Counter") and len(x.args) == 1 and not x.keywords
                    for x in (node.left, node.comparators[0])):
            node.left = _call("sorted", node.left.args[0])
            node.comparators = [_call("sorted", node.comparators[0].args[0])]
        return node

    def _comp(self, node):
        self.generic_visit(node)
        gens = node.generators
        for g in gens:
            # for x, y in zip_longest(a, b, fillvalue=v)
            if _is_call(g.iter, "zip_longest") and isinstance(g.target, ast.Tuple) and \
                    len(g.target.elts) == len(g.iter.args) and all(isinstance(t, ast.Name) for t in g.target.elts):
                fill = next((k.value for k in g.iter.keywords if k.arg == "fillvalue"), ast.Constant(None))
                i = _fresh("i")
                seqs = g.iter.args
                sub = _Subst({t.id: _at_or(s, i, fill) for t, s in zip(g.target.elts, seqs)})
                for field in ("elt", "key", "value"):
                    if hasattr(node, field):
                        setattr(node, field, sub.visit(getattr(node, field)))
                g.ifs = [sub.visit(c) for c in g.ifs]
                g.target = _name(i, ast.Store)
                g.iter = _call("range", _call("max", *[_call("len", copy.deepcopy(s)) for s in seqs]))
            # groupby(xs) when only the number of groups matters: for _ in groupby(xs)
            if _is_call(g.iter, "groupby") and len(g.iter.args) == 1 and not g.iter.keywords:
                used = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
                tn = {n.id for n in ast.walk(g.target) if isinstance(n, ast.Name)}
                if not (tn - {"_"}) & used or tn == {"_"}:
                    xs, i = g.iter.args[0], _fresh("i")
                    first = ast.BoolOp(ast.Or(), [
                        ast.Compare(_name(i), [ast.Eq()], [ast.Constant(0)]),
                        ast.Compare(ast.Subscript(copy.deepcopy(xs), _name(i), ast.Load()), [ast.NotEq()],
                                    [ast.Subscript(copy.deepcopy(xs), ast.BinOp(_name(i), ast.Sub(), ast.Constant(1)),
                                                   ast.Load())])])
                    g.target = _name(i, ast.Store)
                    g.iter = _call("range", _call("len", xs))
                    g.ifs = [first] + g.ifs
        return node

    visit_ListComp = visit_SetComp = visit_GeneratorExp = visit_DictComp = _comp

    def visit_Return(self, node):
        self.generic_visit(node)
        v = node.value
        # return [[0] * c] * r: the same values as r separate rows
        if isinstance(v, ast.BinOp) and isinstance(v.op, ast.Mult) and isinstance(v.left, ast.List) and \
                len(v.left.elts) == 1 and isinstance(v.left.elts[0], (ast.List, ast.BinOp)):
            node.value = ast.ListComp(v.left.elts[0], [ast.comprehension(_name("_", ast.Store), _call("range", v.right),
                                                                         [], 0)])
        return node

    def visit_Expr(self, node):
        self.generic_visit(node)
        c = node.value
        # d.rotate(k)
        if _is_call(c, "rotate") and isinstance(c.func, ast.Attribute) and isinstance(c.func.value, ast.Name) and \
                len(c.args) <= 1:
            d = c.func.value.id
            k = _fresh("k")
            n = _call("len", _name(d))
            cut = ast.BinOp(n, ast.Sub(), _name(k))
            return ast.copy_location(ast.If(_call("len", _name(d)), [
                ast.Assign([_name(k, ast.Store)], ast.BinOp(c.args[0] if c.args else ast.Constant(1), ast.Mod(),
                                                            _call("len", _name(d)))),
                ast.Assign([_name(d, ast.Store)], ast.BinOp(
                    ast.Subscript(_name(d), ast.Slice(cut, None, None), ast.Load()), ast.Add(),
                    ast.Subscript(_name(d), ast.Slice(None, copy.deepcopy(cut), None), ast.Load())))], []), node)
        return node


def rewrite(tree):
    return ast.fix_missing_locations(Rewrites().visit(tree))
