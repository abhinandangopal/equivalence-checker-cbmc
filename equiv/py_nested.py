"""Functions defined inside functions, and collections.deque, for the Python -> C translation.

C has no nested functions, so an inner function becomes an ordinary one:

* parameters of the outer function that never get a new value are passed along as extra arguments;
* other variables of the outer function that the inner one uses become static C variables called shared_<name>,
  which both functions see. That is what Python does too: there is one such variable per call of the outer
  function, so the outer function must not call itself.
"""
import ast
import copy

SHARED = "shared_"


class Deques(ast.NodeTransformer):
    """deque(x) -> list(x), q.popleft() -> q.pop(0), q.appendleft(x) -> q.insert(0, x), OrderedDict() -> dict(),
    and a = b = f() -> t = f(); a = t; b = t (the value is made once)"""
    def __init__(self, tree):
        self.own = {f.name for f in ast.walk(tree) if isinstance(f, (ast.FunctionDef, ast.ClassDef))}
        self.k = 0

    def generic_visit(self, node):
        super().generic_visit(node)
        for field in ("body", "orelse", "finalbody"):
            b = getattr(node, field, None)
            if isinstance(b, list) and any(isinstance(s, ast.Assign) and len(s.targets) > 1 and
                                           not isinstance(s.value, (ast.Name, ast.Constant)) for s in b):
                new = []
                for s in b:
                    if isinstance(s, ast.Assign) and len(s.targets) > 1 and not isinstance(s.value, (ast.Name, ast.Constant)):
                        self.k += 1
                        t = f"py_same{self.k}"
                        new.append(ast.copy_location(ast.Assign([ast.Name(t, ast.Store())], s.value), s))
                        new += [ast.copy_location(ast.Assign([tg], ast.Name(t, ast.Load())), s) for tg in s.targets]
                    else:
                        new.append(s)
                setattr(node, field, new)
        return node

    def visit_Call(self, node):
        self.generic_visit(node)
        f = node.func
        if isinstance(f, ast.Attribute) and f.attr not in self.own:
            if f.attr == "popleft" and not node.args:
                f.attr, node.args = "pop", [ast.Constant(0)]
            elif f.attr == "appendleft" and len(node.args) == 1:
                f.attr, node.args = "insert", [ast.Constant(0)] + node.args
        if (isinstance(f, ast.Name) and f.id == "OrderedDict" and "OrderedDict" not in self.own or
                isinstance(f, ast.Attribute) and f.attr == "OrderedDict") and len(node.args) <= 1 and not node.keywords:
            node.func = ast.copy_location(ast.Name("dict", ast.Load()), f)      # dicts keep their order too
            return node
        made = (isinstance(f, ast.Name) and f.id == "deque" and "deque" not in self.own) or (
            isinstance(f, ast.Attribute) and f.attr == "deque")
        if made and len(node.args) <= 1 and not node.keywords:
            node.func = ast.copy_location(ast.Name("list", ast.Load()), f)
        return node


def _own_nodes(f):
    """The nodes of a function without the functions inside it."""
    todo = list(f.body)
    while todo:
        n = todo.pop()
        yield n
        if not isinstance(n, (ast.FunctionDef, ast.ClassDef, ast.Lambda)):
            todo += list(ast.iter_child_nodes(n))


def _comp_names(f):
    """Loop variables of comprehensions: they belong to the comprehension only."""
    return {x.id for n in _own_nodes(f) if isinstance(n, ast.comprehension) for x in ast.walk(n.target)
            if isinstance(x, ast.Name)}


def _stores(f):
    """Names that get a value in the function (comprehension variables left out)."""
    skip = {id(x) for n in _own_nodes(f) if isinstance(n, ast.comprehension) for x in ast.walk(n.target)}
    out = {n.id for n in _own_nodes(f) if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load)
           and id(n) not in skip}
    return out | {n.name for n in _own_nodes(f) if isinstance(n, ast.ExceptHandler) and n.name}


class _Rename(ast.NodeTransformer):
    def __init__(self, names):
        self.names = names

    def visit_Name(self, node):
        if node.id in self.names:
            node.id = self.names[node.id]
        return node


class _AddArgs(ast.NodeTransformer):
    """Calls of the inner functions: new name, extra arguments."""
    def __init__(self, new, extra):
        self.new, self.extra = new, extra

    def visit_Call(self, node):
        self.generic_visit(node)
        if isinstance(node.func, ast.Name) and node.func.id in self.new:
            g = node.func.id
            node.func.id = self.new[g]
            node.args = node.args + [ast.copy_location(ast.Name(p, ast.Load()), node) for p in self.extra[g]]
        return node


def lift(funcs, error):
    """Move the functions inside other functions out of them. Changes and extends the dict name -> FunctionDef."""
    taken = set()
    for name in list(funcs):
        f = funcs[name]
        inner = [n for n in _own_nodes(f) if isinstance(n, ast.FunctionDef)]
        if not inner:
            continue
        gs = {g.name: g for g in inner}
        params = {a.arg for a in f.args.args}
        for g in inner:
            if g not in f.body:
                raise error(f"function '{g.name}' is defined inside an if or a loop", g)
            if g.decorator_list and not all(ast.unparse(d).split("(")[0].split(".")[-1] in ("cache", "lru_cache")
                                            for d in g.decorator_list):
                raise error(f"decorators on the inner function '{g.name}' are not supported", g)
            if any(isinstance(n, ast.FunctionDef) for n in _own_nodes(g)):
                raise error(f"function '{g.name}' has another function inside it (only one level is supported)", g)
            if any(isinstance(n, ast.Global) for n in _own_nodes(g)):
                raise error("global variables are not supported", g)
        if len(gs) != len(inner):
            raise error(f"two functions inside '{name}' have the same name", f)
        for n in ast.walk(f):
            called = {id(c.func) for c in ast.walk(f) if isinstance(c, ast.Call)} if isinstance(n, ast.Name) and \
                n.id in gs else ()
            if isinstance(n, ast.Name) and n.id in gs and id(n) not in called:
                raise error(f"the inner function '{n.id}' is used as a value (only calls are supported)", n)
        outer = params | _stores(f)
        non = {g: {x for n in _own_nodes(gs[g]) if isinstance(n, ast.Nonlocal) for x in n.names} for g in gs}
        free = {}
        for g, node in gs.items():
            mine = ({a.arg for a in node.args.args} | _stores(node)) - non[g]
            used = {n.id for n in _own_nodes(node) if isinstance(n, ast.Name)}
            hidden = _comp_names(node) & outer - mine
            if hidden:
                raise error(f"'{min(hidden)}' is both a comprehension variable and a variable of '{name}'", node,
                            "Use a different name in the comprehension.")
            free[g] = (used & outer) - mine
        changed = _stores(f) | set().union(*non.values())
        extra = {g: {x for x in free[g] if x in params and x not in changed} for g in gs}
        calls = {g: {c.func.id for c in _own_nodes(node) if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
                     and c.func.id in gs} for g, node in gs.items()}
        while True:             # an inner function passes on what the functions it calls need
            more = {g: extra[g].union(*(extra[h] for h in calls[g])) for g in gs}
            if more == extra:
                break
            extra = more
        for g, node in gs.items():
            clash = (extra[g] - free[g]) & ({a.arg for a in node.args.args} | _stores(node))
            if clash:
                raise error(f"'{min(clash)}' in '{g}' hides the parameter of '{name}' with the same name", node,
                            "Give one of the two another name.")
        shared = set().union(*free.values()) - set().union(*extra.values())
        if shared:
            for g in [name, *gs]:
                node = f if g == name else gs[g]
                for c in _own_nodes(node):
                    if isinstance(c, ast.Call) and isinstance(c.func, ast.Name) and c.func.id == name:
                        raise error(f"'{name}' calls itself and shares variables with a function inside it", c)
        pre = SHARED if not {SHARED + x for x in shared} & taken else f"{SHARED}{name}_"
        taken |= {pre + x for x in shared}
        start = []
        for x in sorted(shared & params):       # a parameter that gets a new value: work on a copy
            start.append(ast.copy_location(ast.Assign([ast.Name(pre + x, ast.Store())], ast.Name(x, ast.Load())),
                                           f.body[0]))
        new = {g: f"{name}__{g}" for g in gs}
        extra = {g: sorted(v) for g, v in extra.items()}
        ren = _Rename({x: pre + x for x in shared})
        doc = f.body[:1] if isinstance(f.body[0], ast.Expr) and isinstance(f.body[0].value, ast.Constant) else []
        body = [ren.visit(st) for st in f.body[len(doc):] if st not in inner] or [ast.Pass()]
        f.body = doc + start + body
        add = _AddArgs(new, extra)
        add.visit(f)
        f.shared = {pre + x for x in shared}
        f.inner = [new[g] for g in gs]
        for g, node in gs.items():
            node = copy.copy(node)
            local = shared - free[g]            # names of its own that happen to be the same
            keep = _Rename({x: pre + x for x in shared - local})
            node.body = [keep.visit(st) for st in node.body if not isinstance(st, ast.Nonlocal)] or [ast.Pass()]
            node.body = [_drop_nonlocal(st) for st in node.body]
            add.visit(node)
            node.args = copy.deepcopy(node.args)
            node.args.args += [ast.arg(p, None) for p in extra[g]]
            node.name, node.outer, node.extra, node.shared = new[g], name, extra[g], f.shared
            node.decorator_list = []
            funcs[new[g]] = ast.fix_missing_locations(node)
        ast.fix_missing_locations(f)
    return funcs


def _drop_nonlocal(st):
    for n in ast.walk(st):
        for field in ("body", "orelse", "finalbody"):
            b = getattr(n, field, None)
            if isinstance(b, list) and any(isinstance(x, ast.Nonlocal) for x in b):
                setattr(n, field, [x for x in b if not isinstance(x, ast.Nonlocal)] or [ast.Pass()])
    return st


def tuple_widths(f):
    """{parameter: k} for parameters that are lists of k numbers each, such as edges: list[tuple[int, int]]."""
    out = {}
    names = {a.arg for a in f.args.args}
    for n in ast.walk(f):
        if not isinstance(n, (ast.For, ast.comprehension)):
            continue
        it, tg = n.iter, n.target
        if isinstance(it, ast.Call) and isinstance(it.func, ast.Name) and it.func.id == "enumerate" and it.args and \
                isinstance(tg, ast.Tuple) and len(tg.elts) == 2:
            it, tg = it.args[0], tg.elts[1]
        if isinstance(it, ast.Name) and it.id in names and isinstance(tg, (ast.Tuple, ast.List)):
            out[it.id] = len(tg.elts)
    for a in f.args.args:
        t = a.annotation
        if isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name) and t.value.id in ("list", "List", "Sequence") \
                and isinstance(t.slice, ast.Subscript) and isinstance(t.slice.value, ast.Name) and \
                t.slice.value.id in ("tuple", "Tuple") and isinstance(t.slice.slice, ast.Tuple):
            inner = t.slice.slice.elts
            if not any(isinstance(x, ast.Constant) and x.value is ... for x in inner):
                out[a.arg] = len(inner)
    return out
