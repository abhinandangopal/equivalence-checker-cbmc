"""Input conditions typed by the user, such as "n >= 0", "sorted(a)" or "has_majority(nums)".

The condition is written like a Python expression over the parameter names and is turned into a C
expression over the harness variables. CBMC then only looks at inputs for which it holds (an assume), and a
YES says so. Arrays are at most MAXN long, so loops over them become a fixed number of terms.

Allowed:
  numbers, parameter names, + - * // % < <= > >= == !=, and / or / not, a if c else b
  len(a), a[i], min(x, y), max(x, y), abs(x)
  sorted(a)              ascending order (equal neighbours allowed)
  strictly_sorted(a)     ascending, no two equal
  distinct(a)            no value twice
  has_majority(a)        some value is in more than half of the places
  all(<cond on x> for x in a), any(<cond on x> for x in a)
  sum(a), count(a, v)    (a.count(v) also works)
"""
import ast


class ConditionError(Exception):
    pass


def translate(text, vars_, maxn, calls=None):
    """vars_: {parameter name: (C variable, C length variable or None, kind)}; kind is scalar/array/string.
    Returns a C expression."""
    text = (text or "").strip()
    if not text:
        return ""
    try:
        tree = ast.parse(text, mode="eval").body
    except SyntaxError as e:
        raise ConditionError(f"the condition is not a valid expression ({e.msg})")
    return _expr(tree, vars_, maxn, {"#calls": calls or {}})


def _arr(node, vars_):
    if not isinstance(node, ast.Name) or node.id not in vars_ or vars_[node.id][2] == "scalar":
        raise ConditionError(f"'{ast.unparse(node)}' is not an array or string parameter")
    return vars_[node.id]


def _each(n, f):
    return [f(k) for k in range(n)]


def _expr(n, vars_, maxn, local):
    E = lambda x: _expr(x, vars_, maxn, local)
    if isinstance(n, ast.Constant):
        if isinstance(n.value, bool):
            return "1" if n.value else "0"
        if isinstance(n.value, (int, float)):
            return repr(n.value)
        if isinstance(n.value, str) and len(n.value) == 1:
            return str(ord(n.value))
        raise ConditionError(f"the value {n.value!r} is not supported")
    if isinstance(n, ast.Name):
        if n.id in local:
            return local[n.id]
        if n.id in ("True", "False"):
            return "1" if n.id == "True" else "0"
        if n.id not in vars_:
            raise ConditionError(f"'{n.id}' is not a parameter (parameters: {', '.join(vars_)})")
        var, lenv, kind = vars_[n.id]
        if kind != "scalar":
            raise ConditionError(f"'{n.id}' is an array: use len({n.id}), {n.id}[i] or a function such as sorted({n.id})")
        return f"({var})"
    if isinstance(n, ast.BoolOp):
        op = " && " if isinstance(n.op, ast.And) else " || "
        return "(" + op.join(E(v) for v in n.values) + ")"
    if isinstance(n, ast.UnaryOp):
        ops = {ast.Not: "!", ast.USub: "-", ast.UAdd: "+"}
        if type(n.op) not in ops:
            raise ConditionError("this operator is not supported")
        return f"({ops[type(n.op)]}{E(n.operand)})"
    if isinstance(n, ast.BinOp):
        ops = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.FloorDiv: "/", ast.Mod: "%", ast.Div: "/"}
        if type(n.op) not in ops:
            raise ConditionError("this operator is not supported")
        return f"({E(n.left)} {ops[type(n.op)]} {E(n.right)})"
    if isinstance(n, ast.Compare):
        ops = {ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=", ast.Eq: "==", ast.NotEq: "!="}
        parts, left = [], n.left
        for op, right in zip(n.ops, n.comparators):
            if isinstance(op, (ast.In, ast.NotIn)):
                var, lenv, _ = _arr(right, vars_)
                x = E(left)
                t = "(" + " || ".join(_each(maxn, lambda k: f"({k} < {lenv} && {var}[{k}] == {x})")) + ")"
                parts.append(t if isinstance(op, ast.In) else f"(!{t})")
            elif type(op) in ops:
                parts.append(f"({E(left)} {ops[type(op)]} {E(right)})")
            else:
                raise ConditionError("this comparison is not supported")
            left = right
        return "(" + " && ".join(parts) + ")"
    if isinstance(n, ast.IfExp):
        return f"({E(n.test)} ? {E(n.body)} : {E(n.orelse)})"
    if isinstance(n, ast.Subscript):
        var, lenv, _ = _arr(n.value, vars_)
        i = E(n.slice)
        # an index outside the array makes the condition false
        return f"(({i}) >= 0 && ({i}) < {lenv} ? {var}[({i}) >= 0 && ({i}) < {maxn} ? ({i}) : 0] : 0)"
    if isinstance(n, ast.Call):
        if isinstance(n.func, ast.Attribute) and n.func.attr == "count" and len(n.args) == 1:
            n = ast.Call(ast.Name("count"), [n.func.value, n.args[0]], [])
        if not isinstance(n.func, ast.Name):
            raise ConditionError(f"'{ast.unparse(n.func)}' is not supported")
        f, args = n.func.id, n.args
        if f in local.get("#calls", {}):
            return local["#calls"][f](args)
        if f in ("all", "any") and len(args) == 1 and isinstance(args[0], ast.GeneratorExp):
            g = args[0]
            if len(g.generators) != 1 or not isinstance(g.generators[0].target, ast.Name):
                raise ConditionError("use all(<condition on x> for x in a)")
            gen = g.generators[0]
            var, lenv, _ = _arr(gen.iter, vars_)
            terms = []
            for k in range(maxn):
                inner = _expr(g.elt, vars_, maxn, {**local, gen.target.id: f"{var}[{k}]"})
                for c in gen.ifs:
                    inner = f"(!{_expr(c, vars_, maxn, {**local, gen.target.id: f'{var}[{k}]'})} || {inner})"
                terms.append(f"({k} >= {lenv} || {inner})" if f == "all" else f"({k} < {lenv} && {inner})")
            return "(" + (" && " if f == "all" else " || ").join(terms) + ")" if terms else ("1" if f == "all" else "0")
        if f == "len" and len(args) == 1:
            return f"({_arr(args[0], vars_)[1]})"
        if f in ("min", "max") and len(args) == 2:
            a, b = E(args[0]), E(args[1])
            return f"({a} {'<' if f == 'min' else '>'} {b} ? {a} : {b})"
        if f == "abs" and len(args) == 1:
            a = E(args[0])
            return f"({a} < 0 ? -{a} : {a})"
        if f in ("sorted", "strictly_sorted", "ascending", "descending") and len(args) == 1:
            var, lenv, _ = _arr(args[0], vars_)
            op = {"sorted": "<=", "ascending": "<=", "strictly_sorted": "<", "descending": ">="}[f]
            return "(" + " && ".join(_each(maxn - 1, lambda k: f"({k + 1} >= {lenv} || {var}[{k}] {op} {var}[{k + 1}])"))\
                + ")" if maxn > 1 else "1"
        if f == "distinct" and len(args) == 1:
            var, lenv, _ = _arr(args[0], vars_)
            t = [f"({j} >= {lenv} || {var}[{i}] != {var}[{j}])" for i in range(maxn) for j in range(i + 1, maxn)]
            return "(" + " && ".join(t) + ")" if t else "1"
        if f == "sum" and len(args) == 1:
            var, lenv, _ = _arr(args[0], vars_)
            return "(" + " + ".join(_each(maxn, lambda k: f"({k} < {lenv} ? {var}[{k}] : 0)")) + ")"
        if f == "count" and len(args) == 2:
            var, lenv, _ = _arr(args[0], vars_)
            x = E(args[1])
            return "(" + " + ".join(_each(maxn, lambda k: f"({k} < {lenv} && {var}[{k}] == {x})")) + ")"
        if f == "has_majority" and len(args) == 1:
            var, lenv, _ = _arr(args[0], vars_)
            terms = []
            for i in range(maxn):
                cnt = " + ".join(f"({k} < {lenv} && {var}[{k}] == {var}[{i}])" for k in range(maxn))
                terms.append(f"({i} < {lenv} && 2 * ({cnt}) > {lenv})")
            return "(" + " || ".join(terms) + ")"
        raise ConditionError(f"'{f}(...)' is not supported in a condition (see the help under the box)")
    raise ConditionError(f"'{ast.unparse(n)}' is not supported in a condition")
