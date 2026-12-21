"""Comparing two classes (an LRU cache, a stack, a counter) instead of two functions.

A file with classes and no functions gets one more function, CALLS: it makes an object, makes the calls a
list asks for, and returns what the calls return. Both programs get the same list, so they are equivalent
when every sequence of calls gives the same results (up to the number of calls the checker tries).

    def call_sequence(capacity: int, calls: list[tuple[int, int, int]]) -> list[int]:
        obj = LRUCache(capacity)
        out = []
        for which, x1, x2 in calls:
            which = which % 2
            if which == 0:
                out.append(obj.get(x1))
            elif which == 1:
                obj.put(x1, x2)
        return out
"""
import ast

CALLS = "call_sequence"


def _returns_value(m):
    if m.returns is not None:
        return not (isinstance(m.returns, ast.Constant) and m.returns.value is None)
    return any(isinstance(n, ast.Return) and n.value is not None and
               not (isinstance(n.value, ast.Constant) and n.value.value is None) for n in ast.walk(m))


def public_methods(c):
    return {m.name: m for m in c.body if isinstance(m, ast.FunctionDef) and not m.name.startswith("_")}


def main_class(tree):
    """The class with the most public methods (the others are helpers, such as a Node)."""
    classes = [c for c in tree.body if isinstance(c, ast.ClassDef)]
    classes = [c for c in classes if public_methods(c)]
    return max(classes, key=lambda c: len(public_methods(c)), default=None)


def driver(tree):
    """(Python source of CALLS, class name, method names) or None when the file has functions or no class."""
    if any(isinstance(f, ast.FunctionDef) for f in tree.body):
        return None
    c = main_class(tree)
    if c is None:
        return None
    methods = public_methods(c)
    init = next((m for m in c.body if isinstance(m, ast.FunctionDef) and m.name == "__init__"), None)
    params = [a.arg for a in init.args.args[1:]] if init else []
    if init and init.args.defaults:        # the values that have a default are not passed
        params = params[:len(params) - len(init.args.defaults)]
    names = sorted(methods)
    width = max([len(m.args.args) - 1 - len(m.args.defaults) for m in methods.values()] + [0])
    xs = [f"x{i + 1}" for i in range(width)]
    sig = ", ".join([f"{p}: int" for p in params] + [f"calls: list[tuple[{', '.join(['int'] * (width + 1))}]]"])
    L = [f"def {CALLS}({sig}) -> list[int]:",
         f"    obj = {c.name}({', '.join(params)})",
         "    out = []",
         f"    for which, {', '.join(xs) if xs else '_'} in calls:" if xs else "    for which in calls:"]
    if not xs:
        return None
    L.append(f"        which = which % {len(names)}")
    for i, n in enumerate(names):
        m = methods[n]
        k = len(m.args.args) - 1 - len(m.args.defaults)
        call = f"obj.{n}({', '.join(xs[:k])})"
        L.append(f"        {'if' if i == 0 else 'elif'} which == {i}:")
        L.append(f"            out.append({call})" if _returns_value(m) else f"            {call}")
    L.append("    return out")
    return "\n".join(L) + "\n", c.name, names
