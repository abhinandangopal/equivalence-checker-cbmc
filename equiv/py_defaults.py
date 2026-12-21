"""Rewrite default parameter values before a Python program is translated.

C has no default values, so every call gets all its arguments:

* def f(n, base=10): the constant is written into the calls that leave it out. FEWER + "f" is a
  second version without the parameter, for comparing with a function that does not have it.
* def f(n, cache={}): the function moves to ALL + "f" (all parameters), and f(n) keeps one dict for the
  whole run, because Python creates a default value only once, and calls ALL + "f" with it.
* def f(n, memo=None) with "if memo is None: memo = {}": the same, but with a new dict for every call.
"""
import ast
import copy

ALL = "with_all_args__"
FEWER = "without_defaults__"


def is_generated(name):
    return name.startswith((ALL, FEWER))


def shown_name(name):
    for p in (ALL, FEWER):
        if name.startswith(p):
            return name[len(p):]
    return name


def _is_none(e):
    return isinstance(e, ast.Constant) and e.value is None


def _is_const(e):
    if isinstance(e, ast.UnaryOp) and isinstance(e.op, (ast.USub, ast.UAdd)):
        e = e.operand
    return isinstance(e, ast.Constant) and e.value is not None and e.value is not ...


def _is_container(e):
    """A new list or dict whose value cannot depend on anything but the parameters."""
    if isinstance(e, ast.Call) and isinstance(e.func, ast.Name) and e.func.id in ("dict", "list") and not e.args:
        return not e.keywords
    if isinstance(e, ast.BinOp) and isinstance(e.op, ast.Mult):
        return isinstance(e.left, ast.List) and all(_is_const(x) for x in e.left.elts)
    if isinstance(e, ast.Dict):
        return all(k is not None and _is_const(k) for k in e.keys) and all(_is_const(v) for v in e.values)
    return isinstance(e, ast.List) and all(_is_const(x) for x in e.elts)


def _names(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def _none_guard(f, name):
    """Index of "if name is None: name = {}" among the statements of f, and the value; None if there is none."""
    for i, st in enumerate(f.body):
        if isinstance(st, ast.If) and not st.orelse and len(st.body) == 1 and isinstance(st.test, ast.Compare) \
                and isinstance(st.test.left, ast.Name) and st.test.left.id == name \
                and len(st.test.ops) == 1 and isinstance(st.test.ops[0], (ast.Is, ast.Eq)) \
                and _is_none(st.test.comparators[0]):
            a = st.body[0]
            if isinstance(a, ast.Assign) and len(a.targets) == 1 and isinstance(a.targets[0], ast.Name) \
                    and a.targets[0].id == name and _is_container(a.value):
                params = {x.arg for x in f.args.args}
                stored = {n.id for n in ast.walk(f) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
                used = _names(a.value) - {"list", "dict", "len"}
                if used <= params - stored:
                    return i, a.value
            return None
        if name in _names(st):
            return None
    return None


def _without_none(ann):
    """The hint without None: Optional[X], X | None -> X."""
    if isinstance(ann, ast.BinOp) and isinstance(ann.op, ast.BitOr):
        return ann.left if _is_none(ann.right) else ann.right if _is_none(ann.left) else ann
    if isinstance(ann, ast.Subscript) and isinstance(ann.value, ast.Name) and ann.value.id == "Optional":
        return ann.slice
    return ann


class _Fn:
    """What is known about one function with default values."""
    def __init__(self, params, defaults, kept, containers):
        self.params, self.defaults, self.kept, self.containers = params, defaults, kept, containers


class _Calls(ast.NodeTransformer):
    """Give every call all its arguments, in order."""
    def __init__(self, fns, inits, methods):
        self.fns, self.inits, self.methods = fns, inits, methods

    def bind(self, node, params, defaults):
        if any(isinstance(a, ast.Starred) for a in node.args) or any(k.arg is None for k in node.keywords):
            return None
        got = dict(zip(params, node.args))
        if len(node.args) > len(params):
            return None
        for k in node.keywords:
            if k.arg not in params or k.arg in got:
                return None
            got[k.arg] = k.value
        return got

    def fill(self, node, params, defaults):
        got = self.bind(node, params, defaults)
        if got is None:
            return node
        args = []
        for p in params:
            v = got.get(p, defaults.get(p))
            if v is None:
                return node
            args.append(copy.deepcopy(v))
        node.args, node.keywords = args, []
        return node

    def visit_Call(self, node):
        self.generic_visit(node)
        if isinstance(node.func, ast.Attribute) and node.func.attr in self.methods:
            return self.fill(node, *self.methods[node.func.attr])
        if not isinstance(node.func, ast.Name):
            return node
        name = node.func.id
        if name in self.inits:
            return self.fill(node, *self.inits[name])
        fn = self.fns.get(name)
        if fn is None:
            return node
        if not fn.containers:
            return self.fill(node, fn.params, fn.defaults)
        got = self.bind(node, fn.params, fn.defaults)
        if got is None:
            return node
        given = [c for c in fn.containers if c in got and not _is_none(got[c])]
        if not given:
            for c in fn.containers:
                got.pop(c, None)
            if any(p not in fn.kept for p in got):
                return node
            args = [got.get(p, fn.defaults.get(p)) for p in fn.kept]
        elif len(given) == len(fn.containers):
            node.func = ast.copy_location(ast.Name(ALL + name, ast.Load()), node.func)
            args = [got.get(p, fn.defaults.get(p)) for p in fn.params]
        else:
            return node
        if any(a is None for a in args):
            return node
        node.args, node.keywords = [copy.deepcopy(a) for a in args], []
        return node


def _constant_defaults(f, skip=0):
    ps = [a.arg for a in f.args.args]
    d = dict(zip(ps[len(ps) - len(f.args.defaults):], f.args.defaults))
    return ps[skip:], d


def _plain_args(f):
    a = f.args
    return not (a.vararg or a.kwarg or a.kwonlyargs or a.posonlyargs)


def _wrapper(f, name, kept, extra, target):
    """def name(kept): extra...; return target(all arguments)"""
    keep = [a for a in f.args.args if a.arg in kept]
    call = ast.Call(ast.Name(target, ast.Load()), [], [])
    returns = any(isinstance(n, ast.Return) and n.value is not None for n in ast.walk(f))
    body = extra + [ast.Return(call) if returns else ast.Expr(call)]
    g = ast.FunctionDef(name=name, args=ast.arguments(posonlyargs=[], args=copy.deepcopy(keep), vararg=None,
                                                      kwonlyargs=[], kw_defaults=[], kwarg=None, defaults=[]),
                        body=body, decorator_list=[], returns=copy.deepcopy(f.returns))
    return g, call


def expand(tree):
    """The program without default values (a new tree; the same tree when there are none)."""
    funcs = [f for f in tree.body if isinstance(f, ast.FunctionDef)]
    classes = [c for c in tree.body if isinstance(c, ast.ClassDef)]
    meths = [(c, m) for c in classes for m in c.body if isinstance(m, ast.FunctionDef)]
    if not any(f.args.defaults for f in funcs + [m for _, m in meths]) and \
            not any(isinstance(n, ast.Call) and n.keywords and isinstance(n.func, ast.Name)
                    and n.func.id in {f.name for f in funcs} for n in ast.walk(tree)):
        return tree
    tree = copy.deepcopy(tree)
    fns, inits, methods, new = {}, {}, {}, []
    counts = {}
    for c in tree.body:
        if not isinstance(c, ast.ClassDef):
            continue
        for m in c.body:
            if isinstance(m, ast.FunctionDef) and _plain_args(m):
                counts[m.name] = counts.get(m.name, 0) + 1
                ps, d = _constant_defaults(m, 1)
                if all(_is_const(v) for v in d.values()):
                    m.args.defaults = []
                    if m.name == "__init__":
                        inits[c.name] = (ps, d)
                    elif d:
                        methods[m.name] = (ps, d)
    methods = {n: v for n, v in methods.items() if counts[n] == 1}
    for f in tree.body:
        if not isinstance(f, ast.FunctionDef):
            new.append(f)
            continue
        if not _plain_args(f):
            new.append(f)
            continue
        ps, d = _constant_defaults(f)
        containers, extra, drop = [], [], []
        ok = True
        for p in ps:
            v = d.get(p)
            if v is None or _is_const(v):
                continue
            guard = _none_guard(f, p) if _is_none(v) else None
            if guard is None and not (_is_container(v) and not _names(v) - {"list", "dict"}):
                ok = False
                break
            st = ast.Assign([ast.Name(p, ast.Store())], copy.deepcopy(guard[1] if guard else v))
            st.keep_between_calls = guard is None
            if guard:
                drop.append(f.body[guard[0]])
            containers.append(p)
            extra.append(st)
        if not ok:
            new.append(f)       # the translator reports it
            continue
        f.args.defaults = []
        for a in f.args.args:
            if a.arg in containers:
                a.annotation = _without_none(a.annotation)
                value = extra[containers.index(a.arg)].value
                if a.annotation is None and (isinstance(value, ast.Dict) or (
                        isinstance(value, ast.Call) and value.func.id == "dict")):
                    a.annotation = ast.Name("dict", ast.Load())
        first = ps.index(containers[0]) if containers else len(ps)
        kept = ps[:first]
        consts = {p: v for p, v in d.items() if p not in containers}
        fns[f.name] = _Fn(ps, consts, kept, containers)
        plain = [p for p in kept if p not in consts]
        if containers:
            f.body = [s for s in f.body if s not in drop] or [ast.Pass()]
            g, call = _wrapper(f, f.name, kept, extra, ALL + f.name)
            call.args = [copy.deepcopy(consts[p]) if p not in kept and p in consts else ast.Name(p, ast.Load())
                         for p in ps]
            g.default_types = {a.arg: a.annotation for a in f.args.args if a.arg in containers}
            f.name = ALL + f.name
            new += [f, ast.fix_missing_locations(ast.copy_location(g, f))]
        else:
            g = f
            new.append(f)
        if len(plain) < len(kept) and kept[:len(plain)] == plain:
            h, call = _wrapper(f, FEWER + shown_name(f.name), plain, [], g.name)
            call.args = [ast.Name(p, ast.Load()) if p in plain else copy.deepcopy(consts[p]) for p in kept]
            new.append(ast.fix_missing_locations(ast.copy_location(h, f)))
    tree.body = new
    done = _Calls(fns, inits, methods)
    for f in tree.body:
        # the wrappers already pass everything
        if not (isinstance(f, ast.FunctionDef) and (f.name.startswith(FEWER) or (
                fns.get(f.name) and fns[f.name].containers))):
            done.visit(f)
    return ast.fix_missing_locations(tree)
