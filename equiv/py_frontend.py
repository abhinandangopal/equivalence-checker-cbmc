"""Python front end: parse with ``ast`` and translate a function to C.

How the translation works (see also docs/python_to_c.md):

1. The file is parsed with Python's own ``ast`` module.
2. Types are decided for every parameter and local variable:
   * parameters: taken from the other program when it is C (so both sides get
     the same inputs), else from type hints (``x: int``, ``xs: list[int]``,
     ``s: str``), else guessed from how they are used;
   * locals: inferred from what is assigned to them, repeated until nothing
     changes (int + float -> float, ``/`` -> float, ...).
   int -> ``long long``, float -> ``double``, bool -> ``_Bool``,
   a one-character string -> its character code, list / str -> a C array plus
   a length variable ``name__len``.
3. Every statement and expression is rewritten as C. Where Python and C
   disagree, a helper with Python's meaning is used (``//``, ``%``, negative
   indexes, slices, ``round``, ``min/max/sum/abs/len``, ``x in xs``,
   ``sorted``, string methods ...). Comprehensions and generator expressions
   become loops. ``math`` functions call the same models as C's ``math.h``.
4. Anything outside this subset raises ``Unsupported`` and the answer is
   UNKNOWN with the reason.
"""
import ast
import copy
import math
import os
import re
import zlib

from . import py_nested, py_classes, py_rewrites
from .py_nested import tuple_widths
from . import py_defaults
from .py_matrix import (COLUMNS, CELL, Forms, MATRIX_HELPERS, MatrixMixin, is_mat, is_num_list, mat_decls,
                        mat_of, row_type)
from .model import Input, CParam, Signature, LEN_NAMES, DIM_NAMES

HERE = os.path.dirname(os.path.abspath(__file__))


def _prelude_names():
    try:
        text = open(os.path.join(HERE, "equiv_prelude.h"), encoding="utf-8").read()
    except OSError:
        return set()
    names = set(re.findall(r"#define\s+(\w+)", text))
    names |= set(re.findall(r"\b(\w+)\s*\(", text))
    names |= set(re.findall(r"typedef[^;]*?\b(\w+)\s*;", text))
    return names


C_KEYWORDS = {
    "auto", "break", "case", "char", "const", "continue", "default", "do", "double", "else", "enum",
    "extern", "float", "for", "goto", "if", "inline", "int", "long", "register", "restrict", "return",
    "short", "signed", "sizeof", "static", "struct", "switch", "typedef", "union", "unsigned", "void",
    "volatile", "while", "main", "bool", "true", "false", "NULL", "assert", "printf", "abs", "stdin",
    "stdout", "stderr", "FILE", "nondet_long_long",
} | _prelude_names()
RANK = {"bool": 0, "int": 1, "float": 2}

MATH_F1 = {"sqrt", "exp", "log", "log10", "log2", "sin", "cos", "tan", "atan", "cbrt"}
MATH_F2 = {"atan2", "hypot", "fmod", "pow"}
MATH_INT1 = {"floor", "ceil", "trunc"}
MATH_CONST = {"pi": 3.141592653589793, "e": 2.718281828459045, "tau": 6.283185307179586, "inf": float("inf"),
              "nan": float("nan")}


class Unsupported(Exception):
    def __init__(self, msg, node=None, hint=None):
        self.lineno = getattr(node, "lineno", None)
        self.reason = msg
        self.hint = hint or suggest(msg)
        super().__init__(f"line {self.lineno}: {msg}" if self.lineno else msg)


# What to change when something cannot be translated (matched against the reason text).
SUGGESTIONS = [
    (r"assigned None|is None|None", "Use a sentinel value instead of None (for example -1, or a separate bool "
                                    "flag such as `found = False`)."),
    (r"lists of lists|lists of strings|list of objects|producing lists", "Use a flat list (index `i * cols + j`) "
                                                                        "or several parallel lists."),
    (r"key=|keyword argument", "Remove `key=`/`lambda`: sort plain numbers, or write the comparison loop yourself."),
    (r"items\(\)", "Loop with `for k, v in d.items():` and build the list you need inside the loop."),
    (r"lambda", "Write a small named function (def) or an explicit loop instead of a lambda."),
    (r"substring", "Compare character by character in a loop, or test a single character with `in`."),
    (r"f-string|JoinedStr|format", "Return the number itself; text formatting is not compared."),
    (r"parameter '.*' is a (set|dict|object)", "Take a list (or numbers) as the parameter and build the "
                                               "set/dict/object inside the function."),
    (r"returns? a dict", "Return a list (for example `sorted(d.items())` is not supported, but "
                         "`[d[k] for k in sorted(d)]` and `sorted(d)` are)."),
    (r"class '.*' (inherits|has)", "Keep classes simple: no base classes, decorators or class-level variables; "
                                   "create every attribute in `__init__`."),
    (r"attribute .* created outside __init__", "Create every attribute in `__init__` (for example "
                                              "`self.total = 0`)."),
    (r"call to '(\w+)' is not supported", "Only these built-ins are translated: len, abs, min, max, sum, any, all, "
                                          "round, pow, int, float, bool, ord, chr, divmod, range, enumerate, zip, "
                                          "reversed, sorted, list, tuple, set, dict, and the math module. Write "
                                          "the loop yourself instead."),
    (r"import|module", "Only the `math` module is translated. Inline the code you need."),
    (r"while \.\.\. else|for \.\.\. else", "Use a flag variable (`found = False` ... `if not found:`) instead "
                                          "of the loop's `else`."),
    (r"finally|\bwith\b", "Remove the `finally`/`with` block; only `try`/`except` is supported."),
    (r"\*args|\*\*kwargs|keyword-only", "Give the function a fixed list of positional parameters."),
    (r"slice step", "Use a slice step of 1 or -1, or write a loop with `range(start, stop, step)`."),
    (r"tuple", "Tuples of numbers work like read-only lists; mixed-type tuples are not supported, return "
               "numbers of one type."),
    (r"float.*%|% on floats", "Use `math.fmod` or integers."),
    (r"global|nonlocal", "Pass the value as a parameter and return the new value instead of using global."),
    (r"yield|generator function", "Build and return a list instead of yielding values."),
    (r"type of", "Add a type hint (for example `x: int`, `xs: list[int]`) or give the variable a value before "
                 "it is used."),
]


def suggest(msg):
    for pat, tip in SUGGESTIONS:
        if re.search(pat, msg or "", re.I):
            return tip
    return "Rewrite this line with the supported subset (see *How is Python converted to C?*)."


# ----------------------------------------------------------------------------- exceptions
# Each exception Python can raise gets a number; the translated C records the first one in `py_exc`.
EXC_CODES = {"ZeroDivisionError": 1, "IndexError": 2, "KeyError": 3, "ValueError": 4, "AssertionError": 5,
             "TypeError": 6, "RecursionError": 7, "OverflowError": 8, "returned None": 9, "Exception": 10,
             "RuntimeError": 11, "ArithmeticError": 12, "LookupError": 13, "NotImplementedError": 14,
             "EOFError": 15, "SystemExit": 16, "AttributeError": 17,
             "an access outside an array (C undefined behaviour)": 90}
EXC_NAMES = {v: k for k, v in EXC_CODES.items()}
EXC_PARENTS = {"ArithmeticError": {"ZeroDivisionError", "OverflowError"},
               "LookupError": {"IndexError", "KeyError"}}


def exc_code(name):
    if name not in EXC_CODES:
        code = 100 + zlib.crc32(name.encode()) % 100000
        EXC_CODES[name] = code
        EXC_NAMES[code] = name
    return EXC_CODES[name]


def exc_name(code):
    try:
        code = int(code)
    except (TypeError, ValueError):
        return str(code)
    return EXC_NAMES.get(code, f"exception #{code}")


# ----------------------------------------------------------------------------- types
# Type strings: int float bool char none | list[T] (str = list[char]) | set[T] | dict[K,V] | obj[Class] | gen[T]
_CUR = {"prefix": "", "classes": set()}


def is_list(t):
    """Array-backed sequence: list, str, tuple (as a list) or set."""
    return t is not None and (t.startswith("list") or t.startswith("set"))


def is_set(t):
    return t is not None and t.startswith("set")


def is_dict(t):
    return t is not None and t.startswith("dict")


def is_obj(t):
    return t is not None and t.startswith("obj[")


def is_str(t):
    return t == "list[char]"


def elem(t):
    e = t[t.index("[") + 1:-1]
    return e or "int"


def dict_kv(t):
    inner = t[5:-1]
    if not inner:
        return None, None
    k, v = inner.split(",", 1)
    return k, v


def obj_class(t):
    return t[4:-1]


def join(a, b, node=None):
    if a is None:
        return b
    if b is None or a == b:
        return a
    if a == "none" and is_obj(b) or b == "none" and is_obj(a):     # an object or None
        return a if is_obj(a) else b
    if is_mat(a) or is_mat(b):
        if is_mat(a) and is_mat(b):
            return "mat[float]"
        if "list[]" in (a, b):          # an empty list that gets rows later
            return a if is_mat(a) else b
    for fam in ("list", "set"):
        if a.startswith(fam + "[") and b.startswith(fam + "["):
            if a == fam + "[]":
                return b
            if b == fam + "[]":
                return a
            return f"{fam}[{join(elem(a), elem(b), node)}]"
    if is_dict(a) and is_dict(b):
        if a == "dict[]":
            return b
        if b == "dict[]":
            return a
        ka, va = dict_kv(a)
        kb, vb = dict_kv(b)
        return f"dict[{join(ka, kb, node)},{join(va, vb, node)}]"
    if any(is_list(x) or is_dict(x) or is_obj(x) or is_mat(x) or x.startswith("gen[") for x in (a, b)):
        raise Unsupported(f"a value is used both as {_tn(a)} and as {_tn(b)}", node)
    if "char" in (a, b) or "none" in (a, b):
        raise Unsupported(f"a value is both {_tn(a)} and {_tn(b)}", node)
    return a if RANK[a] >= RANK[b] else b


def _tn(t):
    if t is None:
        return "?"
    if is_set(t):
        return f"set of {_tn(elem(t))}"
    if is_dict(t):
        k, v = dict_kv(t)
        return f"dict {_tn(k)} -> {_tn(v)}" if k else "dict"
    if is_obj(t):
        return f"{obj_class(t)} object"
    if is_mat(t):
        return f"list of lists of {_tn(t[4:-1])}"
    if t.startswith("list[") and t != "list[char]":
        return f"list of {_tn(elem(t))}"
    return {"list[char]": "str", "char": "1-character str", "none": "None"}.get(t, t)


def _seq_hint(inner_nodes, ann):
    t = None
    for n in inner_nodes:
        if isinstance(n, ast.Constant) and n.value is Ellipsis:
            continue
        h = hint_type(n)
        if h in ("int", "float", "bool"):
            t = join(t, "int" if h == "bool" else h, ann)
        elif h == "char" or h == "list[char]":
            raise Unsupported("lists/tuples/sets of strings are not supported", ann)
        elif h is not None:
            raise Unsupported(f"nested containers ({ast.unparse(ann)}) are not supported", ann)
    return t or "int"


def hint_type(ann):
    """Type hint -> our type string (None when absent/unknown)."""
    if ann is None:
        return None
    if isinstance(ann, ast.Constant) and ann.value is None:
        return "none"
    if isinstance(ann, ast.Constant) and isinstance(ann.value, str):
        try:
            return hint_type(ast.parse(ann.value, mode="eval").body)
        except SyntaxError:
            return None
    if isinstance(ann, ast.Name):
        if ann.id in ("int", "float", "bool"):
            return ann.id
        if ann.id == "str":
            return "list[char]"
        if ann.id in ("list", "List", "tuple", "Tuple", "Sequence", "deque", "Deque"):
            return "list[int]"
        if ann.id in ("set", "Set", "frozenset", "FrozenSet"):
            return "set[int]"
        if ann.id in ("dict", "Dict"):
            return "dict[int,int]"
        if ann.id in _CUR["classes"]:
            return f"obj[{ann.id}]"
    if isinstance(ann, ast.Subscript) and isinstance(ann.value, ast.Name):
        base = ann.value.id
        inner = ann.slice.elts if isinstance(ann.slice, ast.Tuple) else [ann.slice]
        if base in ("list", "List", "tuple", "Tuple", "Sequence", "deque", "Deque"):
            if len(inner) == 1 and isinstance(inner[0], ast.Subscript):
                h = hint_type(inner[0])
                if is_num_list(h):
                    return mat_of(h)
            return f"list[{_seq_hint(inner, ann)}]"
        if base in ("set", "Set", "frozenset", "FrozenSet"):
            return f"set[{_seq_hint(inner, ann)}]"
        if base in ("dict", "Dict") and len(inner) == 2:
            k, v = hint_type(inner[0]), hint_type(inner[1])
            if k == "list[char]" or v == "list[char]":
                raise Unsupported("dicts with str keys/values (only single characters and numbers)", ann)
            if k not in ("int", "bool", "char") or v not in ("int", "float", "bool", "char"):
                raise Unsupported(f"dict type {ast.unparse(ann)} is not supported (keys: int/char, values: numbers)",
                                  ann)
            return f"dict[{k},{v}]"
    return None


def cname(n):
    return n + "_" if n in C_KEYWORDS or n.startswith("py_") or n.startswith("__") else n


def ctype_of(t):
    if t == "bool":
        return "_Bool"
    if t == "float":
        return "double"
    return "long long"      # an object is a number: its place in the pool of its class (0 = None)


def store_ctype(t):
    """C type used to store a dict value (bools are stored as long long)."""
    return "double" if t == "float" else "long long"


def clit(v):
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, int):
        if not (-(2 ** 63) <= v < 2 ** 63):
            raise Unsupported(f"integer constant {v} does not fit in 64 bits")
        return f"{v}LL" if v >= 0 else f"({v}LL)"
    if isinstance(v, float):
        if v != v:
            return "(0.0 / 0.0)"        # NaN
        if v in (float("inf"), float("-inf")):
            return "(1.0 / 0.0)" if v > 0 else "(-1.0 / 0.0)"
        return repr(v)
    raise Unsupported(f"constant {v!r} is not a number")


def chlit(ch):
    code = ord(ch)
    if code > 127:
        raise Unsupported(f"non-ASCII character {ch!r}")
    shown = ch if 32 <= code < 127 and ch not in "*/\\'" else "\\x%02x" % code
    return f"{code}LL /* '{shown}' */"


# ----------------------------------------------------------------------------- listing
def parse_python(src, filename="program.py"):
    tree = py_rewrites.rewrite(ast.parse(src, filename=filename))
    return ast.fix_missing_locations(Forms().visit(py_nested.Deques(tree).visit(tree)))


def list_functions(tree):
    out = []
    if is_script(tree):
        first = script_statements(tree)[0]
        out.append({"name": SCRIPT, "line": first.lineno, "node": None,
                    "signature": "whole program (reads standard input, prints output)"})
    for f in tree.body:
        if isinstance(f, ast.FunctionDef) and not f.name.startswith(py_rewrites.HELPER):
            params = []
            for a in f.args.args:
                params.append(f"{a.arg}: {ast.unparse(a.annotation)}" if a.annotation else a.arg)
            ret = f" -> {ast.unparse(f.returns)}" if f.returns else ""
            out.append({"name": f.name, "line": f.lineno, "signature": f"{f.name}({', '.join(params)}){ret}",
                        "node": f})
    return out


def guess_param_types(fdef):
    """Parameter types from hints, else from how the body uses them."""
    types = {}
    for a in fdef.args.args:
        types[a.arg] = hint_type(a.annotation)
    listy, floaty, stry = set(), set(), set()
    has_str_lit = any(isinstance(n, ast.Constant) and isinstance(n.value, str) and n is not
                      getattr(fdef.body[0], "value", None) for n in ast.walk(fdef))
    for node in ast.walk(fdef):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and \
                node.func.id in ("len", "sum", "sorted", "reversed", "enumerate", "list", "any", "all") \
                and node.args and isinstance(node.args[0], ast.Name):
            listy.add(node.args[0].id)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("min", "max") \
                and len(node.args) == 1 and isinstance(node.args[0], ast.Name):
            listy.add(node.args[0].id)
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
            listy.add(node.value.id)
        if isinstance(node, (ast.For, ast.comprehension)) and isinstance(node.iter, ast.Name):
            listy.add(node.iter.id)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if node.attr in ("append", "pop", "sort", "index", "count", "extend", "reverse"):
                listy.add(node.value.id)
            if node.attr in ("lower", "upper", "isdigit", "isalpha", "isalnum", "isspace", "isupper",
                             "islower", "find", "startswith", "endswith"):
                stry.add(node.value.id)
        if isinstance(node, ast.Compare) and any(isinstance(o, (ast.In, ast.NotIn)) for o in node.ops):
            for c in node.comparators:
                if isinstance(c, ast.Name):
                    listy.add(c.id)
        if isinstance(node, ast.BinOp):
            for side, other in ((node.left, node.right), (node.right, node.left)):
                if isinstance(side, ast.Name) and isinstance(other, ast.Constant) and isinstance(other.value, float):
                    floaty.add(side.id)
    grids = set()       # m[i][j], len(m[0]), for row in m: ... row[j] / for x in row
    row_loops = {n.target.id: n.iter.id for n in ast.walk(fdef) if isinstance(n, (ast.For, ast.comprehension))
                 and isinstance(n.target, ast.Name) and isinstance(n.iter, ast.Name)}
    for node in ast.walk(fdef):
        base = None
        if isinstance(node, ast.Subscript):
            base = node.value
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and len(node.args) == 1 and \
                node.func.id in ("len", "sum", "list", "sorted", "min", "max", "enumerate", "reversed"):
            base = node.args[0]
        elif isinstance(node, (ast.For, ast.comprehension)):
            base = node.iter
        if isinstance(base, ast.Subscript) and not isinstance(base.slice, ast.Slice) and isinstance(base.value, ast.Name):
            grids.add(base.value.id)
        if isinstance(base, ast.Name) and base.id in row_loops:
            grids.add(row_loops[base.id])
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == COLUMNS:
            grids |= {n.id for n in ast.walk(node.args[0]) if isinstance(n, ast.Name)}
    grids |= set(tuple_widths(fdef))
    for name in types:
        if types[name] is None and name in grids:
            types[name] = "mat[int]"
        if types[name] is None:
            if name in stry or (name in listy and has_str_lit):
                types[name] = "list[char]"
            elif name in listy:
                types[name] = "list[int]"
            else:
                types[name] = "float" if name in floaty else "int"
    return types


def python_inputs(param_names, types, widths=()):
    """Python params -> abstract inputs (list followed by n -> array with length)."""
    params = [(n, types[n], is_list(types[n])) for n in param_names]
    inputs, cparams = [], []
    i = 0
    while i < len(params):
        n, t, arr = params[i]
        if is_mat(t):
            idx = len(inputs)
            inputs.append(Input(n, "matrix", t[4:-1], ctype_of(t[4:-1])))
            cparams.append(CParam(n, "matrix", idx, ctype_of(t[4:-1])))
            if n in widths:         # a list of pairs, such as the edges of a graph; it can be empty
                inputs[-1].tuples = widths[n]
                i += 1
                continue
            sizes = []
            while i + 1 < len(params) and params[i + 1][1] == "int" and len(sizes) < 2 and \
                    params[i + 1][0].lower() in DIM_NAMES:
                i += 1
                sizes.append(params[i][0])
            for size, role in zip(sizes, ("rows", "cols")):
                cparams.append(CParam(size, role, idx, "long long"))
        elif arr:
            e = elem(t)
            idx = len(inputs)
            nxt = params[i + 1] if i + 1 < len(params) else None
            binds = nxt is not None and not nxt[2] and nxt[1] == "int" and \
                (nxt[0].lower() in LEN_NAMES or nxt[0].lower() in (f"{n}_len", f"n_{n}", f"len_{n}"))
            inputs.append(Input(n, "string" if e == "char" else "array", e, ctype_of(e), has_len=True))
            cparams.append(CParam(n, "array", idx, ctype_of(e)))
            cparams.append(CParam(n + "__len", "len", idx, "long long"))
            if binds:
                cparams.append(CParam(nxt[0], "len", idx, "long long"))
                i += 1
        else:
            idx = len(inputs)
            inputs.append(Input(n, "scalar", t, ctype_of(t)))
            cparams.append(CParam(n, "scalar", idx, ctype_of(t)))
        i += 1
    return inputs, cparams


# ----------------------------------------------------------------------------- helpers in C
PY_HELPERS = r"""#include "equiv_prelude.h"   /* math models shared with C programs */

/* ---- helpers that give C the same meaning as Python ---- */
#ifndef PY_MAXLIST
#define PY_MAXLIST @MAXLIST@     /* capacity of lists/sets/dicts built inside the function */
#endif
long long nondet_long_long(void);

/* Python exceptions: the code of the first exception raised (0 = none). After a statement that can
   raise, the translated code returns at once (or jumps to the matching except block). */
static int py_exc = 0;
#define PY_RAISE(c) do { if (!py_exc) py_exc = (c); } while (0)

/* math.isqrt: the r with r*r <= n < (r+1)*(r+1) (exact) */
static long long py_isqrt(long long n) {
    if (n < 0) { PY_RAISE(4); return 0; }      /* ValueError */
    long long r = nondet_long_long();
    __CPROVER_assume(r >= 0 && r <= 3037000499LL);
    __CPROVER_assume(r * r <= n && (r + 1) * (r + 1) > n);
    return r;
}

/* From here on CBMC checks every signed operation: Python integers never overflow, so a result that
   does not fit in 64 bits is reported (and replayed on the real programs) instead of wrapping. */
#pragma CPROVER check push
#pragma CPROVER check enable "signed-overflow"

/* Python // rounds toward minus infinity, C / truncates toward zero */
static long long py_floordiv(long long a, long long b) {
    if (b == 0) { PY_RAISE(1); return 0; }      /* ZeroDivisionError */
    long long q = a / b;
    if ((a % b != 0) && ((a < 0) != (b < 0))) q = q - 1;
    return q;
}
/* Python % takes the sign of the divisor */
static long long py_mod(long long a, long long b) {
    if (b == 0) { PY_RAISE(1); return 0; }
    long long r = a % b;
    if (r != 0 && ((r < 0) != (b < 0))) r = r + b;
    return r;
}
/* Python / always gives a float */
static double py_truediv(double a, double b) {
    if (b == 0) { PY_RAISE(1); return 0; }
    return a / b;
}
/* integer power by repeated squaring */
static long long py_pow(long long b, long long e) {
    __CPROVER_assert(e >= 0, "model capacity: int ** negative int gives a float in Python");
    long long r = 1;
    while (e > 0) { if (e & 1) r = r * b; e = e >> 1; if (e > 0) b = b * b; }
    return r;
}
/* float // : floor of the quotient */
static double py_fmod_py(double a, double b) {    /* Python's % on floats: the sign of b */
    if (b == 0) { PY_RAISE(1); return 0; }
    double r = fmod(a, b);
    if (r != 0 && ((b < 0) != (r < 0))) r += b;
    else if (r == 0) r = (b < 0) ? -0.0 : 0.0;
    return r;
}
static double py_ffloordiv(double a, double b) {
    if (b == 0) { PY_RAISE(1); return 0; }
    return floor(a / b);
}
/* Python round(): halfway cases go to the even neighbour */
static long long py_round(double x) {
    double f = floor(x);
    double d = x - f;
    long long r = (long long)f;
    if (d > 0.5 || (d == 0.5 && (r % 2 != 0))) r = r + 1;
    return r;
}
static long long py_gcd(long long a, long long b) {
    if (a < 0) a = -a;
    if (b < 0) b = -b;
    while (b != 0) { long long t = a % b; a = b; b = t; }
    return a;
}
/* a valid index (negative counts from the end), else IndexError */
static long long py_idx(long long i, long long n) {
    if (i < -n || i >= n) { PY_RAISE(2); return 0; }
    return i < 0 ? i + n : i;
}
static long long py_slice_at(long long i, long long n) {   /* clamp a slice bound */
    if (i < 0) { i = i + n; if (i < 0) i = 0; }
    if (i > n) i = n;
    return i;
}
static long long py_abs(long long a) { return a < 0 ? -a : a; }
static double py_fabs(double a) { return a < 0 ? -a : (a == 0 ? 0.0 : a); }
static long long py_min(long long a, long long b) { return b < a ? b : a; }
static long long py_max(long long a, long long b) { return b > a ? b : a; }
static double py_fmin(double a, double b) { return b < a ? b : a; }
static double py_fmax(double a, double b) { return b > a ? b : a; }
static long long py_list_min(const long long *a, long long n) {
    if (n <= 0) { PY_RAISE(4); return 0; }      /* min() of an empty sequence: ValueError */
    long long m = a[0];
    for (long long i = 1; i < n; i++) if (a[i] < m) m = a[i];
    return m;
}
static long long py_list_max(const long long *a, long long n) {
    if (n <= 0) { PY_RAISE(4); return 0; }
    long long m = a[0];
    for (long long i = 1; i < n; i++) if (a[i] > m) m = a[i];
    return m;
}
static double py_list_fmin(const double *a, long long n) {
    if (n <= 0) { PY_RAISE(4); return 0; }
    double m = a[0];
    for (long long i = 1; i < n; i++) if (a[i] < m) m = a[i];
    return m;
}
static double py_list_fmax(const double *a, long long n) {
    if (n <= 0) { PY_RAISE(4); return 0; }
    double m = a[0];
    for (long long i = 1; i < n; i++) if (a[i] > m) m = a[i];
    return m;
}
static long long py_sum(const long long *a, long long n) {
    long long s = 0;
    for (long long i = 0; i < n; i++) s = s + a[i];
    return s;
}
static double py_fsum(const double *a, long long n) {
    double s = 0;
    for (long long i = 0; i < n; i++) s = s + a[i];
    return s;
}
static _Bool py_contains(const long long *a, long long n, long long x) {
    for (long long i = 0; i < n; i++) if (a[i] == x) return 1;
    return 0;
}
static _Bool py_fcontains(const double *a, long long n, double x) {
    for (long long i = 0; i < n; i++) if (a[i] == x) return 1;
    return 0;
}
static long long py_count(const long long *a, long long n, long long x) {
    long long c = 0;
    for (long long i = 0; i < n; i++) if (a[i] == x) c++;
    return c;
}
static long long py_find(const long long *a, long long n, long long x) {
    for (long long i = 0; i < n; i++) if (a[i] == x) return i;
    return -1;
}
static long long py_index(const long long *a, long long n, long long x) {   /* list.index: ValueError */
    for (long long i = 0; i < n; i++) if (a[i] == x) return i;
    PY_RAISE(4);
    return 0;
}
static _Bool py_seq_eq(const long long *a, long long an, const long long *b, long long bn) {
    if (an != bn) return 0;
    for (long long i = 0; i < an; i++) if (a[i] != b[i]) return 0;
    return 1;
}
static _Bool py_fseq_eq(const double *a, long long an, const double *b, long long bn) {
    if (an != bn) return 0;
    for (long long i = 0; i < an; i++) if (a[i] != b[i]) return 0;
    return 1;
}
/* sets are arrays without duplicates (kept in insertion order) */
static void py_dedup(long long *a, long long *n) {
    long long m = 0;
    for (long long i = 0; i < *n; i++) {
        if (!py_contains(a, m, a[i])) { a[m] = a[i]; m++; }
    }
    *n = m;
}
static void py_fdedup(double *a, long long *n) {
    long long m = 0;
    for (long long i = 0; i < *n; i++) {
        if (!py_fcontains(a, m, a[i])) { a[m] = a[i]; m++; }
    }
    *n = m;
}
static _Bool py_subset(const long long *a, long long an, const long long *b, long long bn) {
    for (long long i = 0; i < an; i++) if (!py_contains(b, bn, a[i])) return 0;
    return 1;
}
static _Bool py_set_eq(const long long *a, long long an, const long long *b, long long bn) {
    return an == bn && py_subset(a, an, b, bn);
}
/* set.remove / set.discard / del list[i]: delete position i keeping the order */
static void py_del_at(long long *a, long long *n, long long i) {
    for (long long k = i; k + 1 < *n; k++) a[k] = a[k + 1];
    *n = *n - 1;
}
static void py_fdel_at(double *a, long long *n, long long i) {
    for (long long k = i; k + 1 < *n; k++) a[k] = a[k + 1];
    *n = *n - 1;
}
/* dicts: parallel key / value arrays in insertion order (Python 3.7+ order) */
static long long py_dget(const long long *ks, const long long *vs, long long n, long long k) {
    for (long long i = 0; i < n; i++) if (ks[i] == k) return vs[i];
    PY_RAISE(3);       /* KeyError */
    return 0;
}
static double py_fdget(const long long *ks, const double *vs, long long n, long long k) {
    for (long long i = 0; i < n; i++) if (ks[i] == k) return vs[i];
    PY_RAISE(3);
    return 0;
}
static long long py_dgetd(const long long *ks, const long long *vs, long long n, long long k, long long d) {
    for (long long i = 0; i < n; i++) if (ks[i] == k) return vs[i];
    return d;
}
static double py_fdgetd(const long long *ks, const double *vs, long long n, long long k, double d) {
    for (long long i = 0; i < n; i++) if (ks[i] == k) return vs[i];
    return d;
}
static long long py_dpop(long long *ks, long long *vs, long long *n, long long k, _Bool hasd, long long d) {
    long long i = py_find(ks, *n, k);
    if (i < 0) { if (!hasd) PY_RAISE(3); return d; }
    long long v = vs[i];
    py_del_at(ks, n, i);
    *n = *n + 1;
    py_del_at(vs, n, i);
    return v;
}
static double py_fdpop(long long *ks, double *vs, long long *n, long long k, _Bool hasd, double d) {
    long long i = py_find(ks, *n, k);
    if (i < 0) { if (!hasd) PY_RAISE(3); return d; }
    double v = vs[i];
    py_del_at(ks, n, i);
    *n = *n + 1;
    py_fdel_at(vs, n, i);
    return v;
}
/* Python's list.sort() / sorted(): insertion sort (stable) */
static void py_sort(long long *a, long long n, _Bool rev) {
    for (long long i = 1; i < n; i++) {
        long long x = a[i];
        long long j = i - 1;
        while (j >= 0 && (rev ? a[j] < x : a[j] > x)) { a[j + 1] = a[j]; j--; }
        a[j + 1] = x;
    }
}
static void py_fsort(double *a, long long n, _Bool rev) {
    for (long long i = 1; i < n; i++) {
        double x = a[i];
        long long j = i - 1;
        while (j >= 0 && (rev ? a[j] < x : a[j] > x)) { a[j + 1] = a[j]; j--; }
        a[j + 1] = x;
    }
}
/* list.pop(i): IndexError on an empty list / bad index */
static long long py_pop_at(long long *a, long long *n, long long i) {
    if (i < -*n || i >= *n) { PY_RAISE(2); return 0; }
    if (i < 0) i = i + *n;
    long long v = a[i];
    py_del_at(a, n, i);
    return v;
}
static double py_fpop_at(double *a, long long *n, long long i) {
    if (i < -*n || i >= *n) { PY_RAISE(2); return 0; }
    if (i < 0) i = i + *n;
    double v = a[i];
    py_fdel_at(a, n, i);
    return v;
}
/* math functions that raise ValueError outside their domain (C would return NaN) */
static double py_root(double x) {     /* x ** 0.5 */
    __CPROVER_assert(x >= 0, "model capacity: a negative number ** 0.5 gives a complex number in Python");
    return sqrt(x);
}
static double py_msqrt(double x) { if (x < 0) { PY_RAISE(4); return 0; } return sqrt(x); }
static double py_mlog(double x) { if (x <= 0) { PY_RAISE(4); return 0; } return log(x); }
static double py_mlog10(double x) { if (x <= 0) { PY_RAISE(4); return 0; } return log10(x); }
static double py_mlog2(double x) { if (x <= 0) { PY_RAISE(4); return 0; } return log2(x); }
/* str methods on ASCII character codes (Python semantics) */
static _Bool py_isdigit(long long c) { return c >= '0' && c <= '9'; }
static _Bool py_isascii(long long c) { return c >= 0 && c < 128; }
static _Bool py_isupper(long long c) { return c >= 'A' && c <= 'Z'; }
static _Bool py_islower(long long c) { return c >= 'a' && c <= 'z'; }
static _Bool py_isalpha(long long c) { return py_isupper(c) || py_islower(c); }
static _Bool py_isalnum(long long c) { return py_isalpha(c) || py_isdigit(c); }
static _Bool py_isspace(long long c) { return c == ' ' || (c >= 9 && c <= 13) || (c >= 28 && c <= 31); }
static long long py_upper(long long c) { return py_islower(c) ? c - 32 : c; }
static long long py_swapcase(long long c) { return py_isupper(c) ? c + 32 : py_islower(c) ? c - 32 : c; }
/* Python compares lists and strs element by element: -1, 0 or 1 */
static int py_seq_cmp(const long long *a, long long an, const long long *b, long long bn) {
    for (long long i = 0; i < an && i < bn; i++) if (a[i] != b[i]) return a[i] < b[i] ? -1 : 1;
    return an < bn ? -1 : an > bn ? 1 : 0;
}
static long long py_ord(const long long *s, long long n) {   /* ord() of a str: TypeError unless 1 character */
    if (n != 1) { PY_RAISE(6); return 0; }
    return s[0];
}
static long long py_lower(long long c) { return py_isupper(c) ? c + 32 : c; }

static long long py_exit_code;    /* sys.exit(n): n (the exception code is 16, SystemExit) */

/* printing (print, f-strings) goes through the output model in equiv_prelude.h */
#define PY_FREPR EQUIV_FFMT(13, 0, 0, -1)      /* a float printed the way Python's str() does it */
static void py_put_bool(_Bool b) { equiv_put_str(EQUIV_SIDE, b ? "True" : "False", 0, 0); }
static void py_put_chars(const long long *s, long long n, long long width, int left)
{
    if (!left) for (long long k = n; k < width; k++) equiv_put_char(EQUIV_SIDE, ' ');
    for (long long k = 0; k < n; k++) equiv_put_char(EQUIV_SIDE, (char)s[k]);
    if (left) for (long long k = n; k < width; k++) equiv_put_char(EQUIV_SIDE, ' ');
}
/* str(n): the decimal digits of n */
static void py_itoa(long long v, long long *out, long long *n)
{
    long long d[20];
    long long k = 0;
    unsigned long long u = v < 0 ? 0ULL - (unsigned long long)v : (unsigned long long)v;
    do { d[k++] = '0' + (long long)(u % 10); u /= 10; } while (u);
    long long m = 0;
    if (v < 0) {
        __CPROVER_assert(m < PY_MAXLIST, "python list grew past PY_MAXLIST");
        out[m++] = '-';
    }
    while (k > 0) {
        __CPROVER_assert(m < PY_MAXLIST, "python list grew past PY_MAXLIST");
        out[m++] = d[--k];
    }
    *n = m;
}
/* the text of a line of input: its numbers separated by single spaces */
/* (a line that does not fit sets equiv_cap_hit; the harness checks it only for inputs that count) */
static void py_line_text(const long long *tok, long long n, long long *out, long long *len)
{
    long long m = 0;
    for (long long i = 0; i < n; i++) {
        long long d[24];
        long long k = 0;
        unsigned long long u = tok[i] < 0 ? 0ULL - (unsigned long long)tok[i] : (unsigned long long)tok[i];
        do { d[k++] = '0' + (long long)(u % 10); u /= 10; } while (u);
        if (tok[i] < 0) d[k++] = '-';
        if (m + (i > 0) + k > PY_MAXLIST) { equiv_cap_hit = 1; break; }
        if (i) out[m++] = ' ';
        while (k > 0) out[m++] = d[--k];
    }
    *len = m;
}
/* int(s) for a str: optional spaces, sign, digits; anything else is a ValueError */
static long long py_atoi(const long long *s, long long n)
{
    long long i = 0, v = 0, sign = 1, digits = 0;
    while (i < n && py_isspace(s[i])) i++;
    if (i < n && (s[i] == '-' || s[i] == '+')) { if (s[i] == '-') sign = -1; i++; }
    while (i < n && py_isdigit(s[i])) { v = v * 10 + (s[i] - '0'); i++; digits++; }
    while (i < n && py_isspace(s[i])) i++;
    if (digits == 0 || i != n) { PY_RAISE(4); return 0; }
    return sign * v;
}
"""

BINOPS = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.BitAnd: "&", ast.BitOr: "|", ast.BitXor: "^",
          ast.LShift: "<<", ast.RShift: ">>"}
CMPOPS = {ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">="}
CHAR_PRED = {"isdigit", "isalpha", "isalnum", "isspace", "isupper", "islower", "isascii"}


def const_eval(node, consts):
    """Evaluate a module-level constant expression (numbers / strings)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float, bool, str)):
        return node.value
    if isinstance(node, ast.Name) and node.id in consts:
        return consts[node.id]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        v = const_eval(node.operand, consts)
        return -v if isinstance(node.op, ast.USub) else v
    if isinstance(node, ast.BinOp):
        a, b = const_eval(node.left, consts), const_eval(node.right, consts)
        ops = {ast.Add: lambda: a + b, ast.Sub: lambda: a - b, ast.Mult: lambda: a * b,
               ast.Div: lambda: a / b, ast.FloorDiv: lambda: a // b, ast.Mod: lambda: a % b,
               ast.Pow: lambda: a ** b}
        if type(node.op) in ops:
            return ops[type(node.op)]()
    raise Unsupported("not a constant", node)


class _InlineStrConsts(ast.NodeTransformer):
    def __init__(self, consts):
        self.consts = consts

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Load) and isinstance(self.consts.get(node.id), str):
            return ast.copy_location(ast.Constant(self.consts[node.id]), node)
        return node


# ----------------------------------------------------------------------------- module translator
# ----------------------------------------------------------------------------- standard input
# The usual ways of reading input are rewritten into three forms first:
#   __py_line__(prompt)   input() / sys.stdin.readline(): a line holding one whole number
#   __py_split__(prompt)  input().split(), map(int, input().split()): the numbers on one line
#   __py_rest__()         sys.stdin.read().split(): all numbers that are left
INPUT_LINE, INPUT_SPLIT, INPUT_REST = "__py_line__", "__py_split__", "__py_rest__"


def _is_pseudo(node, *names):
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in names


def _pseudo(node, name, args):
    return ast.copy_location(ast.Call(func=ast.Name(id=name, ctx=ast.Load()), args=list(args), keywords=[]), node)


def _is_stdin(f, method):
    return isinstance(f, ast.Attribute) and f.attr == method and isinstance(f.value, ast.Attribute) and \
        f.value.attr == "stdin" and isinstance(f.value.value, ast.Name) and f.value.value.id == "sys"


class _InputForms(ast.NodeTransformer):
    def visit_For(self, node):
        """for a, b in ((1, "x"), (2, "y")): ... -> a loop over the positions of a literal table."""
        self.generic_visit(node)
        it = node.iter
        if not isinstance(it, (ast.List, ast.Tuple)) or not it.elts or node.orelse:
            return node
        if not any(isinstance(e, (ast.Tuple, ast.List)) or (isinstance(e, ast.Constant) and isinstance(e.value, str)
                                                            and len(e.value) != 1) for e in it.elts):
            return node
        i = ast.Name(id="py_row", ctx=ast.Load())
        chain = None
        for k in reversed(range(len(it.elts))):
            row, tgt = it.elts[k], node.target
            if isinstance(tgt, ast.Tuple) and isinstance(row, (ast.Tuple, ast.List)) and \
                    len(row.elts) == len(tgt.elts) and all(isinstance(t, ast.Name) for t in tgt.elts):
                # one assignment per name (the row is constant, so the order does not matter)
                body = [ast.Assign(targets=[ast.Name(id=t.id, ctx=ast.Store())], value=v, lineno=node.lineno)
                        for t, v in zip(tgt.elts, row.elts)]
            else:
                body = [ast.Assign(targets=[copy.deepcopy(tgt)], value=row, lineno=node.lineno)]
            test = ast.Compare(left=i, ops=[ast.Eq()], comparators=[ast.Constant(value=k)])
            chain = ast.If(test=test, body=body, orelse=[chain] if chain else [])
        loop = ast.For(target=ast.Name(id="py_row", ctx=ast.Store()),
                       iter=ast.Call(func=ast.Name(id="range", ctx=ast.Load()),
                                     args=[ast.Constant(value=len(it.elts))], keywords=[]),
                       body=[chain] + node.body, orelse=[])
        return ast.fix_missing_locations(ast.copy_location(loop, node))

    def visit_Call(self, node):
        self.generic_visit(node)
        f = node.func
        if isinstance(f, ast.Attribute) and f.attr == "isleap" and isinstance(f.value, ast.Name) and \
                f.value.id == "calendar" and len(node.args) == 1:
            # calendar.isleap(y) is (y % 4 == 0 and y % 100 != 0) or y % 400 == 0
            y = node.args[0]
            m = lambda k, op: ast.Compare(left=ast.BinOp(left=copy.deepcopy(y), op=ast.Mod(), right=ast.Constant(k)),
                                          ops=[op], comparators=[ast.Constant(0)])
            e = ast.BoolOp(op=ast.Or(), values=[ast.BoolOp(op=ast.And(), values=[m(4, ast.Eq()), m(100, ast.NotEq())]),
                                                 m(400, ast.Eq())])
            return ast.fix_missing_locations(ast.copy_location(e, node))
        if isinstance(f, ast.Attribute) and f.attr in ("strip", "rstrip", "lstrip") and not node.args and \
                _is_pseudo(f.value, INPUT_LINE):
            return f.value
        if isinstance(f, ast.Name) and f.id == "input" and len(node.args) <= 1 and not node.keywords:
            return _pseudo(node, INPUT_LINE, node.args)
        if _is_stdin(f, "readline") and not node.args:
            return _pseudo(node, INPUT_LINE, [])
        plain_split = not node.args or (len(node.args) == 1 and isinstance(node.args[0], ast.Constant)
                                         and node.args[0].value == " ")
        if isinstance(f, ast.Attribute) and f.attr == "split" and plain_split and not node.keywords:
            if _is_pseudo(f.value, INPUT_LINE):
                return _pseudo(node, INPUT_SPLIT, f.value.args)
            if isinstance(f.value, ast.Call) and _is_stdin(f.value.func, "read") and not f.value.args:
                return _pseudo(node, INPUT_REST, [])
        if isinstance(f, ast.Name) and f.id == "map" and len(node.args) == 2 and \
                isinstance(node.args[0], ast.Name) and _is_pseudo(node.args[1], INPUT_SPLIT, INPUT_REST):
            if node.args[0].id == "int":
                return node.args[1]
            if node.args[0].id == "float":
                x = ast.Name(id="py_tok", ctx=ast.Load())
                comp = ast.ListComp(
                    elt=ast.Call(func=ast.Name(id="float", ctx=ast.Load()), args=[x], keywords=[]),
                    generators=[ast.comprehension(target=ast.Name(id="py_tok", ctx=ast.Store()),
                                                  iter=node.args[1], ifs=[], is_async=0)])
                return ast.fix_missing_locations(ast.copy_location(comp, node))
        return node


SCRIPT = "__script__"


def _is_main_guard(st):
    t = st.test if isinstance(st, ast.If) else None
    return isinstance(t, ast.Compare) and isinstance(t.left, ast.Name) and t.left.id == "__name__" and \
        len(t.comparators) == 1 and isinstance(t.comparators[0], ast.Constant) and \
        t.comparators[0].value == "__main__"


def script_statements(tree):
    """The top-level statements that run when the file is run as a program (not defs, imports, docstrings)."""
    out = []
    for st in tree.body:
        if isinstance(st, (ast.FunctionDef, ast.ClassDef, ast.Import, ast.ImportFrom)):
            continue
        if isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant) and isinstance(st.value.value, str):
            continue
        if _is_main_guard(st):
            out += st.body
            continue
        out.append(st)
    return out


def _assigned_names(stmts):
    names = {}
    for st in stmts:
        for node in ast.walk(st):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                names[node.id] = names.get(node.id, 0) + 1
    return names


def is_script(tree):
    """Does the file do something when it is run (read input, print, call its functions)?"""
    for st in script_statements(tree):
        if not (isinstance(st, ast.Assign) and len(st.targets) == 1 and isinstance(st.targets[0], ast.Name)
                and isinstance(st.value, ast.Constant)):
            return True
    return False


def reads_text_lines(tree):
    """True if some input() line is used as text (not only as numbers)."""
    t = _InputForms().visit(copy.deepcopy(tree))
    numeric = set()
    for node in ast.walk(t):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("int", "float") \
                and node.args and _is_pseudo(node.args[0], INPUT_LINE):
            numeric.add(id(node.args[0]))
    return any(_is_pseudo(n, INPUT_LINE) and id(n) not in numeric for n in ast.walk(t))


def uses_io(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("print", "input"):
            return True
        if isinstance(node, ast.Attribute) and node.attr == "stdin":
            return True
    return False


class ClassInfo:
    def __init__(self, node):
        self.node = node
        self.name = node.name
        self.methods = {}
        self.fields = {}          # attribute -> type (in order of creation)
        self.error = None
        self.ready = False
        self.building = False
        if node.bases and not (len(node.bases) == 1 and isinstance(node.bases[0], ast.Name)
                               and node.bases[0].id == "object"):
            self.error = (f"class '{node.name}' inherits from another class", node)
        if node.decorator_list:
            self.error = (f"class '{node.name}' has a decorator", node)
        for st in node.body:
            if isinstance(st, ast.FunctionDef):
                if st.decorator_list:
                    self.error = (f"class '{node.name}' has a decorated method ('{st.name}')", st)
                elif st.name.startswith("__") and st.name.endswith("__") and st.name != "__init__":
                    self.error = (f"class '{node.name}' has a special method '{st.name}' (only __init__ is "
                                  f"supported)", st)
                self.methods[st.name] = st
            elif isinstance(st, ast.Pass) or (isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant)):
                continue
            elif isinstance(st, (ast.Assign, ast.AnnAssign)) and all(
                    isinstance(t, ast.Name) and t.id == "__slots__" for t in (st.targets if isinstance(st, ast.Assign) else [st.target])):
                continue
            else:
                self.error = (f"class '{node.name}' has class-level statements (only methods are supported)", st)


class ModuleTranslator:
    def __init__(self, tree, prefix, maxlist=8):
        tree = _InputForms().visit(copy.deepcopy(tree))
        script = script_statements(tree)
        top_stores = _assigned_names(script)
        self.prefix = prefix
        self.maxlist = maxlist
        self.consts = {}
        self.ignored = []
        self.math_names = {}        # local name -> math function name (from math import sqrt)
        self.math_modules = set()   # names bound to the math module
        self.classes = {}
        funcs = {}
        for st in tree.body:
            if isinstance(st, ast.FunctionDef):
                funcs[st.name] = st
                continue
            if isinstance(st, ast.ClassDef):
                self.classes[st.name] = ClassInfo(st)
                continue
            if isinstance(st, ast.Import):
                for a in st.names:
                    if a.name == "math":
                        self.math_modules.add(a.asname or "math")
                    else:
                        self.ignored.append(ast.unparse(st))
                continue
            if isinstance(st, ast.ImportFrom):
                if st.module == "math":
                    for a in st.names:
                        self.math_names[a.asname or a.name] = a.name
                elif st.module not in ("typing", "__future__"):
                    self.ignored.append(ast.unparse(st))
                continue
            if isinstance(st, ast.Assign) and len(st.targets) == 1 and isinstance(st.targets[0], ast.Name) \
                    and top_stores.get(st.targets[0].id) == 1:
                try:
                    self.consts[st.targets[0].id] = const_eval(st.value, self.consts)
                    continue
                except (Unsupported, ArithmeticError, TypeError):
                    pass
            if isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant) and isinstance(st.value.value, str):
                continue
            self.ignored.append(ast.unparse(st).splitlines()[0])
        # the statements that run when the file is run as a program become one more function
        body = [st for st in script if not (isinstance(st, ast.Assign) and len(st.targets) == 1 and
                                             isinstance(st.targets[0], ast.Name) and st.targets[0].id in self.consts)]
        if body:
            f = ast.FunctionDef(name=SCRIPT, args=ast.arguments(posonlyargs=[], args=[], vararg=None, kwonlyargs=[],
                                                                  kw_defaults=[], kwarg=None, defaults=[]),
                                body=body, decorator_list=[], returns=ast.Constant(value=None))
            funcs[SCRIPT] = ast.fix_missing_locations(ast.copy_location(f, body[0]))
        _CUR["prefix"] = prefix
        _CUR["classes"] = set(self.classes)
        tr = _InlineStrConsts(self.consts)
        for f in funcs.values():
            f.widths = tuple_widths(f)
        py_nested.lift(funcs, Unsupported)
        self.shared = {}      # variables that an inner function shares with the function around it -> type
        self.settled = set()
        self.funcs = {n: ast.fix_missing_locations(tr.visit(f)) for n, f in funcs.items()}
        for ci in self.classes.values():
            ci.methods = {n: ast.fix_missing_locations(tr.visit(f)) for n, f in ci.methods.items()}
        self.sigs = {}        # name (or "Class.method") -> (param_types dict, ret type)
        self.done = {}        # name -> C code
        self.queue = []
        self.used_classes = []

    # ---------------------------------------------------------------- functions and methods
    def fdef(self, name):
        if "." in name:
            c, m = name.split(".", 1)
            return self.classes[c].methods[m]
        return self.funcs[name]

    def symbol(self, name):
        if "." in name:
            c, m = name.split(".", 1)
            return f"{self.prefix}{c}__{m.strip('_') or m}"
        return self.prefix + name

    def const_type(self, name):
        v = self.consts[name]
        return "bool" if isinstance(v, bool) else "int" if isinstance(v, int) else "float"

    def cls(self, cname_, node=None):
        """ClassInfo with its field types worked out (raises if the class is not supported)."""
        ci = self.classes[cname_]
        if ci.error:
            raise Unsupported(ci.error[0], ci.error[1])
        if cname_ not in self.used_classes:
            self.used_classes.append(cname_)
        if not ci.ready:
            ci.ready = True     # set first: methods may refer to the class while being typed
            ci.building = True
            order = (["__init__"] if "__init__" in ci.methods else []) + \
                [m for m in ci.methods if m != "__init__"]
            for _ in range(4):
                before = dict(ci.fields)
                for m in order:
                    self.sigs.pop(f"{cname_}.{m}", None)
                    self.signature(f"{cname_}.{m}")
                if before == ci.fields:
                    break
            for a, t in ci.fields.items():
                if t in ("list[]", "set[]"):
                    ci.fields[a] = t[:-1] + "int]"
                elif t == "dict[]":
                    ci.fields[a] = "dict[int,int]"
            ci.building = False
        return ci

    def signature(self, name, overrides=None):
        if name in self.sigs:
            return self.sigs[name]
        f = self.fdef(name)
        a = f.args
        if a.vararg or a.kwarg or a.kwonlyargs or a.posonlyargs or a.defaults:
            raise Unsupported(f"function '{f.name}': *args, **kwargs, keyword-only parameters and this kind of "
                              f"default value are not supported (numbers, text, lists, dicts, and None followed by "
                              f"'if x is None: x = ...' are)", f)
        ptypes = guess_param_types(f)
        for p, c in self.object_params(f).items():
            ptypes[p] = f"obj[{c}]"
        if "." in name:
            c = name.split(".")[0]
            if not a.args:
                raise Unsupported(f"method '{name}' has no 'self' parameter", f)
            ptypes[a.args[0].arg] = f"obj[{c}]"
        if overrides:
            ptypes.update({k: v for k, v in overrides.items() if k != RETURN})
        ret = hint_type(f.returns)
        if overrides and overrides.get(RETURN) == "char" and ret == "list[char]":
            ret = "char"        # a str of one character, next to a C function that returns a char
        if name.endswith(".__init__"):
            ret = "none"
        if getattr(f, "extra", None):       # arguments that an inner function gets from the function around it
            for p in f.extra:
                ptypes[p] = self.sigs[f.outer][0][p]
        self.sigs[name] = (ptypes, ret or "int")   # provisional for recursion
        if getattr(f, "inner", None) and name not in self.settled:
            self.settle(name, f, ptypes)
        ft = FuncTranslator(self, f, ptypes, name)
        ft.infer()
        if ret is None:
            ret = ft.infer_return()
            if ret in ("list[]", "set[]"):
                ret = ret[:-1] + "int]"
        if is_dict(ret):
            raise Unsupported(f"function '{f.name}' returns a dict", f)
        self.sigs[name] = (ptypes, ret)
        return self.sigs[name]

    def object_params(self, f):
        """Parameters without a hint whose attributes are used (n.prev, n.key): objects of the class that has
        all of those attributes."""
        out = {}
        for a in f.args.args[1:] if self.classes else []:
            if a.annotation is not None:
                continue
            used = {n.attr for n in ast.walk(f) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
                    and n.value.id == a.arg}
            if not used:
                continue
            fits = [c for c, ci in self.classes.items() if used <= self.attr_names(ci)]
            if len(fits) == 1:
                out[a.arg] = fits[0]
        return out

    @staticmethod
    def attr_names(ci):
        init = ci.methods.get("__init__")
        names = set(ci.methods)
        if init is not None and init.args.args:
            me = init.args.args[0].arg
            names |= {n.attr for n in ast.walk(init) if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store)
                      and isinstance(n.value, ast.Name) and n.value.id == me}
        return names

    def none_field(self, cls, attr):
        """The class of an attribute that __init__ sets to None: what else is stored in it."""
        for fn in list(self.funcs.values()) + [m for ci in self.classes.values() for m in ci.methods.values()]:
            made = {}
            for n in ast.walk(fn):
                if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call) and isinstance(n.value.func, ast.Name) \
                        and n.value.func.id in self.classes:
                    for t in n.targets:
                        if isinstance(t, ast.Name):
                            made[t.id] = n.value.func.id
            for n in ast.walk(fn):
                if isinstance(n, ast.Assign) and any(isinstance(t, ast.Attribute) and t.attr == attr
                                                     for t in n.targets):
                    v = n.value
                    if isinstance(v, ast.Call) and isinstance(v.func, ast.Name) and v.func.id in self.classes:
                        return v.func.id
                    if isinstance(v, ast.Name) and v.id in made:
                        return made[v.id]
        return cls      # a node of a linked structure: next, prev, left, right, parent

    def settle(self, name, f, ptypes):
        """Work out the types of the variables that the inner functions of f share with it."""
        self.settled.add(name)
        for _ in range(8):
            before = dict(self.shared)
            for g in f.inner:
                self.sigs.pop(g, None)
            FuncTranslator(self, f, ptypes, name).infer()
            for g in f.inner:
                self.signature(g)
            if before == self.shared:
                break
        for x in f.shared:
            t = self.shared.get(x)
            if t in ("list[]", "set[]"):
                self.shared[x] = t[:-1] + "int]"
            elif t == "dict[]":
                self.shared[x] = "dict[int,int]"
        for g in f.inner:
            self.sigs.pop(g, None)

    def require(self, name):
        if name not in self.done and name not in self.queue:
            self.queue.append(name)

    def prototype(self, name):
        ptypes, ret = self.sigs[name]
        f = self.fdef(name)
        parts = []
        own = local_lists(f, ptypes)
        for a in f.args.args:
            t = ptypes[a.arg]
            if is_list(t) and a.arg in own:     # the function works on its own copy (see emit)
                parts.append(f"{ctype_of(elem(t))} *{cname(a.arg)}__arg, long long {cname(a.arg)}__arg__len")
            elif is_list(t):
                parts.append(f"{ctype_of(elem(t))} *{cname(a.arg)}, long long {cname(a.arg)}__len")
            elif is_mat(t):
                parts.append(f"{ctype_of(t[4:-1])} *{cname(a.arg)}, long long *{cname(a.arg)}__w, "
                             f"long long {cname(a.arg)}__len")
            elif is_dict(t):
                k, v = dict_kv(t)
                parts.append(f"long long *{cname(a.arg)}__k, {store_ctype(v)} *{cname(a.arg)}__v, "
                             f"long long *{cname(a.arg)}__lenp")
            else:
                parts.append(f"{ctype_of(t)} {cname(a.arg)}")
        if is_mat(ret):
            parts.append(f"{ctype_of(ret[4:-1])} *__out, long long *__out__w, long long *__out__len")
            rt = "void"
        elif is_list(ret):
            parts.append(f"{ctype_of(elem(ret))} *__out, long long *__out__len")
            rt = "void"
        else:
            rt = "void" if ret == "none" else ctype_of(ret)
        return f"{rt} {self.symbol(name)}({', '.join(parts) or 'void'})"

    def ctor_prototype(self, c):
        ci = self.classes[c]
        if "__init__" in ci.methods:
            ptypes, _ = self.sigs[f"{c}.__init__"]
            proto = self.prototype(f"{c}.__init__")
            params = proto[proto.index("(") + 1:-1]
            params = params.split(",", 1)[1].strip() if "," in params else "void"
        else:
            params = "void"
        return f"long long {self.prefix}{c}__new({params})"

    def translate(self, target, overrides=None):
        if target not in self.funcs:
            raise Unsupported(f"no function named '{target}'")
        self.signature(target, overrides)
        self.require(target)
        while self.queue:
            name = self.queue.pop(0)
            self.signature(name)
            ft = FuncTranslator(self, self.fdef(name), self.sigs[name][0], name)
            ft.infer()
            self.done[name] = ft.emit()
        out = [f"/* C translation of Python function '{target}' (generated) */",
               PY_HELPERS.replace("@MAXLIST@", str(self.maxlist))]
        if any("PY_ROW" in code or "PY_ROOM" in code or "py_cell(" in code for code in self.done.values()):
            out.append(MATRIX_HELPERS)
        nums = {n: v for n, v in self.consts.items() if not isinstance(v, str)}
        if nums:
            out.append("/* module-level constants */")
            for n, v in nums.items():
                out.append(f"static const {ctype_of(self.const_type(n))} {cname(n)} = {clit(v)};")
            out.append("")
        if self.used_classes:
            out.append("/* classes become structs. An object is its number in the pool of its class; 0 is None */")
            out.append("#ifndef PY_POOL\n#define PY_POOL 12   /* most objects of one class */\n#endif")
            out.append("static long long py_nn(long long h) {   /* None.attribute: AttributeError */\n"
                       "    if (h == 0) PY_RAISE(17);\n    return h;\n}")
            for c in self.used_classes:
                ci = self.classes[c]
                out.append(f"struct {self.prefix}{c} {{")
                for a, t in ci.fields.items():
                    out += ["    " + x for x in field_decls(cname(a), t)]
                if not ci.fields:
                    out.append("    char py_empty;")
                out.append("};")
                out.append(f"static struct {self.prefix}{c} {self.prefix}{c}__pool[PY_POOL + 1];")
                out.append(f"static long long {self.prefix}{c}__count;")
            out.append("")
        live = sorted(x for n in self.done for x in getattr(self.fdef(n), "shared", ()) if x in self.shared)
        if live:
            out.append("/* variables that a function shares with the functions defined inside it */")
            for x in dict.fromkeys(live):
                out += ["static " + d for d in field_decls(cname(x), self.shared[x])]
            out.append("")
        out.append("/* prototypes */")
        for c in self.used_classes:
            out.append(self.ctor_prototype(c) + ";")
        for n in self.done:
            out.append(self.prototype(n) + ";")
        out.append("")
        for c in self.used_classes:
            out.append(self.ctor_code(c))
        for n in self.done:
            # local lists start as zeros: after an IndexError the model reads xs[0] of an empty list, and an
            # arbitrary value there could overflow and hide the exception
            out.append(re.sub(r"^(\s+(?:long long|double|_Bool) \w+\[PY_(?:MAXLIST|ROW|ROW \* PY_ROW)\]);",
                              r"\1 = {0};", self.done[n], flags=re.M))
        out.append("/* the exception (if any) the last call raised; read by the harness */")
        out.append(f"int {self.prefix}py_exc_get(void) {{ return py_exc; }}")
        out.append(f"int {self.prefix}py_exit_get(void) {{ return (int)py_exit_code; }}")
        return "\n".join(out)

    def ctor_code(self, c):
        ci = self.classes[c]
        st = f"struct {self.prefix}{c}"
        pool = f"{self.prefix}{c}__pool"
        lines = [self.ctor_prototype(c) + " {",
                 f'    __CPROVER_assert({self.prefix}{c}__count < PY_POOL, "model capacity: more than PY_POOL objects");',
                 f"    __CPROVER_assume({self.prefix}{c}__count < PY_POOL);",
                 f"    long long self = ++{self.prefix}{c}__count;"]
        for a, t in ci.fields.items():
            if is_list(t) or is_dict(t):
                lines.append(f"    {pool}[self].{cname(a)}__len = 0;")
            elif not is_mat(t):
                lines.append(f"    {pool}[self].{cname(a)} = 0;")
        if "__init__" in ci.methods:
            f = ci.methods["__init__"]
            args = ["self"] + []
            ptypes, _ = self.sigs[f"{c}.__init__"]
            for p in f.args.args[1:]:
                t = ptypes[p.arg]
                if is_list(t):
                    args.append(f"{cname(p.arg)}, {cname(p.arg)}__len")
                elif is_dict(t):
                    args.append(f"{cname(p.arg)}__k, {cname(p.arg)}__v, {cname(p.arg)}__lenp")
                else:
                    args.append(cname(p.arg))
            lines.append(f"    {self.symbol(c + '.__init__')}({', '.join(args)});")
        lines += ["    return self;", "}", ""]
        return "\n".join(lines)


GROW = ("append", "extend", "pop", "clear", "insert", "remove")


def local_lists(fdef, ptypes):
    """List parameters the function works on as its own copy: {name: True if the caller's list changes
    length (append, remove, ...), False if the name only gets a new list (xs = sorted(xs))}."""
    out = {}
    for n in ast.walk(fdef):
        tgt = None
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in GROW and \
                isinstance(n.func.value, ast.Name):
            tgt, grows = n.func.value.id, True
        elif isinstance(n, ast.Delete):
            for t in n.targets:
                if isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name):
                    out[t.value.id] = True if t.value.id in ptypes else out.get(t.value.id)
        elif isinstance(n, ast.AugAssign) and isinstance(n.target, ast.Name):
            tgt, grows = n.target.id, False     # xs += ys makes a new list for a tuple; for a list it extends it
        elif isinstance(n, (ast.Assign, ast.AnnAssign)):
            for t in (n.targets if isinstance(n, ast.Assign) else [n.target]):
                if isinstance(t, ast.Name) and t.id in ptypes:
                    out.setdefault(t.id, False)
        if tgt is not None and tgt in ptypes:
            out[tgt] = out.get(tgt, False) or grows
    return {k: v for k, v in out.items() if k in ptypes and v is not None and is_list(ptypes[k])}


def field_decls(n, t):
    """C declarations of a variable / struct field of type t."""
    if is_list(t):
        return [f"{ctype_of(elem(t))} {n}[PY_MAXLIST];", f"long long {n}__len;"]
    if is_mat(t):
        return mat_decls(n, ctype_of(t[4:-1]))
    if is_dict(t):
        k, v = dict_kv(t)
        return [f"long long {n}__k[PY_MAXLIST];", f"{store_ctype(v)} {n}__v[PY_MAXLIST];", f"long long {n}__len;"]
    return [f"{ctype_of(t)} {n};"]


def _indent(lines, n):
    p = "    " * n
    return [p + x for x in lines]


# ----------------------------------------------------------------------------- function translator
class FuncTranslator(MatrixMixin):
    Unsupported = Unsupported
    cname = staticmethod(cname)
    ctype = staticmethod(ctype_of)
    join = staticmethod(join)

    def __init__(self, mt, fdef, ptypes, qname=None):
        self.mt = mt
        self.f = fdef
        self.qname = qname or fdef.name
        self.cls_name = self.qname.split(".")[0] if "." in self.qname else None
        self.is_init = self.qname.endswith(".__init__")
        self.params = [a.arg for a in fdef.args.args]
        self.env = {p: ptypes[p] for p in self.params}
        self.shared = getattr(fdef, "shared", set())
        self.env.update({x: mt.shared[x] for x in self.shared if x in mt.shared})
        for p, ann in getattr(fdef, "default_types", {}).items():
            if hint_type(ann):
                self.env[p] = hint_type(ann)
        self.tmp = 0
        self.row_names = set()  # variables that are rows of a matrix (pointers)
        self.row_home = {}      # temporary row pointer -> where the length of that row is stored
        self.row_target = None
        self.pre = []          # statements that must run before the current one (relative indent)
        self.ret = None
        self.try_stack = []    # labels of the enclosing except blocks
        self.caught = []       # variables holding the exception being handled (for a bare `raise`)
        self.raise_re = re.compile(r"PY_RAISE|py_exc|\bpy_(nn|floordiv|mod|truediv|ffloordiv|idx|list_f?min|list_f?max|"
                                   r"isqrt|index|cell|dget|fdget|dpop|fdpop|pop_at|fpop_at|msqrt|mlog|mlog10|mlog2|atoi)\(|"
                                   + re.escape(mt.prefix))
        for node in ast.walk(fdef):
            if isinstance(node, (ast.Yield, ast.YieldFrom)):
                raise Unsupported(f"'{fdef.name}' is a generator function (yield)", node)
            if isinstance(node, (ast.Global, ast.Nonlocal)):
                raise Unsupported("global / nonlocal variables are not supported", node)
            if isinstance(node, ast.Lambda):
                raise Unsupported("lambda functions are not supported", node)

    # ================================================================ type inference
    def infer(self):
        for _ in range(12):
            before = dict(self.env)
            self._infer_block(self.f.body)
            if before == self.env:
                break
        for n, t in self.env.items():
            if t in ("list[]", "set[]"):
                self.env[n] = t[:-1] + "int]"
            elif t == "dict[]":
                self.env[n] = "dict[int,int]"
        if any(is_mat(t) for t in self.env.values()):
            self.find_row_names()
            for x in self.row_names & self.shared:
                raise Unsupported(f"the row '{x[len(py_nested.SHARED):]}' of a matrix is used by an inner function", self.f)

    def _set(self, name, t, node):
        if t is None:
            return
        if t == "none" and not (self.env.get(name) in (None, "none") or is_obj(self.env.get(name))):
            raise Unsupported(f"'{name}' is assigned None", node)
        if name in self.params and (is_list(t) != is_list(self.env[name]) or is_dict(t) != is_dict(self.env[name])):
            raise Unsupported(f"parameter '{name}' is reassigned with a different kind of value", node)
        self.env[name] = join(self.env.get(name), t, node)
        if name in self.shared:
            self.mt.shared[name] = join(self.mt.shared.get(name), self.env[name], node)

    def _field_store(self, tgt, t, node):
        bt = self.typ(tgt.value)
        if bt is None or t is None:
            return
        if not is_obj(bt):
            raise Unsupported(f"assignment to attribute '{ast.unparse(tgt)}' of something that is not an object", node)
        ci = self.mt.classes[obj_class(bt)]
        if tgt.attr in ci.methods:
            raise Unsupported(f"assignment over method '{tgt.attr}'", node)
        if t == "none":
            t = ci.fields.get(tgt.attr) if is_obj(ci.fields.get(tgt.attr)) else \
                f"obj[{self.mt.none_field(obj_class(bt), tgt.attr)}]"
        own = self.is_init and isinstance(tgt.value, ast.Name) and tgt.value.id == self.params[0] and \
            obj_class(bt) == self.cls_name
        if tgt.attr not in ci.fields and not own:
            raise Unsupported(f"attribute '{tgt.attr}' of {obj_class(bt)} is created outside __init__", node)
        ci.fields[tgt.attr] = join(ci.fields.get(tgt.attr), t, node)

    def _container_store(self, base, t, node):
        if isinstance(base, ast.Name):
            self._set(base.id, t, node)
        elif isinstance(base, ast.Attribute):
            self._field_store(base, t, node)

    def _infer_target(self, tgt, t, node):
        if isinstance(tgt, ast.Name):
            self._set(tgt.id, t, node)
        elif isinstance(tgt, ast.Attribute):
            self._field_store(tgt, t, node)
        elif isinstance(tgt, ast.Subscript):
            bt = self.typ(tgt.value)
            if bt is not None and is_dict(bt):
                kt = self.typ(tgt.slice)
                if kt is not None and t is not None:
                    if kt not in ("int", "bool", "char"):
                        raise Unsupported(f"dict keys must be int or single characters (got {_tn(kt)})", node)
                    if t not in ("int", "float", "bool", "char") and not is_obj(t):
                        raise Unsupported(f"dict values must be numbers or single characters (got {_tn(t)})", node)
                    self._container_store(tgt.value, f"dict[{kt},{t}]", node)
        elif isinstance(tgt, ast.Tuple):
            raise Unsupported("tuple unpacking from a non-tuple value", node)

    def _infer_block(self, body):
        for st in body:
            if isinstance(st, ast.Assign):
                if len(st.targets) == 1 and isinstance(st.targets[0], ast.Tuple):
                    tg = st.targets[0]
                    if isinstance(st.value, ast.Tuple):
                        if len(st.value.elts) != len(tg.elts):
                            raise Unsupported("tuple assignment needs the same number of values on both sides", st)
                        for a, b in zip(tg.elts, st.value.elts):
                            self._infer_target(a, self.typ(b), st)
                    else:
                        t = self.typ(st.value)
                        if t is not None:
                            if not is_list(t) or is_set(t):
                                raise Unsupported(f"unpacking a {_tn(t)} into several variables", st)
                            for a in tg.elts:
                                self._infer_target(a, elem(t), st)
                else:
                    t = self.typ(st.value)
                    for tg in st.targets:
                        self._infer_target(tg, t, st)
            elif isinstance(st, ast.AnnAssign):
                h = hint_type(st.annotation)
                self._infer_target(st.target, h or (self.typ(st.value) if st.value else None), st)
            elif isinstance(st, ast.AugAssign):
                tgt = st.target
                if isinstance(tgt, ast.Name):
                    if self.env.get(tgt.id) is not None:
                        self._set(tgt.id, self.typ(ast.BinOp(left=tgt, op=st.op, right=st.value)), st)
                elif isinstance(tgt, (ast.Attribute, ast.Subscript)):
                    load = ast.copy_location(type(tgt)(**{**{f: getattr(tgt, f) for f in tgt._fields},
                                                          "ctx": ast.Load()}), tgt)
                    try:
                        t = self.typ(ast.BinOp(left=load, op=st.op, right=st.value))
                    except Unsupported:
                        t = None
                    if t is not None:
                        self._infer_target(tgt, t, st)
            elif isinstance(st, ast.Expr) and isinstance(st.value, ast.Call) and \
                    isinstance(st.value.func, ast.Attribute) and st.value.func.attr in ("append", "extend", "add",
                                                                                         "update", "insert") and \
                    isinstance(st.value.func.value, (ast.Name, ast.Attribute)) and st.value.args:
                recv = st.value.func.value
                m = st.value.func.attr
                rt = self.typ(recv)
                arg = st.value.args[-1]
                t = self.typ(arg)
                if t is None or rt is None:
                    continue
                if is_dict(rt) or is_obj(rt):
                    continue
                if m in ("extend", "update"):
                    if is_dict(t):
                        t = f"list[{dict_kv(t)[0] or 'int'}]"
                    if is_list(t):
                        self._container_store(recv, ("set[" if is_set(rt) else "list[") + elem(t) + "]", st)
                elif t == "char" and not is_str(rt):
                    raise Unsupported("lists/sets of strings are not supported", st)
                elif not is_list(t) and not is_dict(t) and not is_obj(t):
                    fam = "set" if is_set(rt) or m == "add" else "list"
                    self._container_store(recv, f"{fam}[{'int' if t == 'bool' else t}]", st)
                elif is_num_list(t) and m == "append" and (is_mat(rt) or rt == "list[]"):
                    self._container_store(recv, mat_of(t if t != "list[]" else "list[int]"), st)
                elif is_list(t) or is_obj(t):
                    raise Unsupported("lists of strings / lists of objects are not supported", st)
            elif isinstance(st, ast.For):
                for tg, t in self._iter_types(st.target, st.iter):
                    self._set(tg, t, st)
                self._infer_block(st.body)
                self._infer_block(st.orelse)
            elif isinstance(st, (ast.If, ast.While)):
                self._infer_block(st.body)
                self._infer_block(st.orelse)
            elif isinstance(st, ast.Try):
                self._infer_block(st.body)
                for h in st.handlers:
                    self._infer_block(h.body)
                self._infer_block(st.orelse)
                self._infer_block(st.finalbody)

    def _iter_types(self, target, it):
        """[(name, type)] bound by `for target in it` (types may be None while inferring)."""
        def seq_elem(lt):
            if lt is None:
                return None
            if is_dict(lt):
                return dict_kv(lt)[0]
            if is_mat(lt):
                return row_type(lt)
            return elem(lt) if is_list(lt) else None
        if isinstance(it, ast.Call) and isinstance(it.func, ast.Attribute) and \
                it.func.attr in ("keys", "values", "items") and not it.args:
            dt = self.typ(it.func.value)
            if dt is not None and is_dict(dt):
                k, v = dict_kv(dt)
                if it.func.attr == "items":
                    if not (isinstance(target, ast.Tuple) and len(target.elts) == 2 and
                            all(isinstance(x, ast.Name) for x in target.elts)):
                        raise Unsupported("loop over dict.items() needs two names: for k, v in d.items()", target)
                    return [(target.elts[0].id, k), (target.elts[1].id, v)]
                if isinstance(target, ast.Name):
                    return [(target.id, k if it.func.attr == "keys" else v)]
        if isinstance(it, ast.Call) and isinstance(it.func, ast.Name):
            fn = it.func.id
            if fn == "range" and isinstance(target, ast.Name):
                return [(target.id, "int")]
            if fn == "enumerate" and isinstance(target, ast.Tuple) and len(target.elts) == 2:
                lt = self.typ(it.args[0]) if it.args else None
                out = [(target.elts[0].id, "int")] if isinstance(target.elts[0], ast.Name) else []
                if isinstance(target.elts[1], ast.Name):
                    out.append((target.elts[1].id, seq_elem(lt)))
                return out
            if fn == "zip" and isinstance(target, ast.Tuple) and len(target.elts) == len(it.args):
                out = []
                for tn, a in zip(target.elts, it.args):
                    if isinstance(tn, ast.Name):
                        out.append((tn.id, seq_elem(self.typ(a))))
                return out
            if fn == "reversed" and isinstance(target, ast.Name) and it.args:
                return [(target.id, seq_elem(self.typ(it.args[0])))]
            if fn == "enumerate" and it.args and isinstance(target, ast.Tuple) and len(target.elts) == 2 and \
                    self._pair_target(target.elts[1], self.typ(it.args[0])):
                et = (self.typ(it.args[0]) or "mat[]")[4:-1] or None
                return [(target.elts[0].id, "int")] + [(x.id, et) for x in target.elts[1].elts]
        if isinstance(target, ast.Name):
            return [(target.id, seq_elem(self.typ(it)))]
        if self._pair_target(target, self.typ(it)):         # for u, v in edges
            et = (self.typ(it) or "mat[]")[4:-1] or None
            return [(x.id, et) for x in target.elts]
        raise Unsupported("this kind of for-loop target is not supported (lists of tuples are not supported; "
                          "use enumerate, zip or dict.items())", target)

    @staticmethod
    def _pair_target(target, t):
        """Is it (u, v), taking the rows of a list of lists / pairs apart?"""
        return isinstance(target, (ast.Tuple, ast.List)) and (t is None or is_mat(t)) and \
            all(isinstance(x, ast.Name) for x in target.elts)

    def _open_pairs(self, target, row, m, et, p, bind):
        """Lines that take row number `row` of m apart into the names of target."""
        n = len(target.elts)
        return [p + f"if ({m}__w[{row}] != {n}) PY_RAISE(4);   /* ValueError: the row does not have {n} values */",
                self.exc_check(p)] + \
            [p + bind(x, f"{m}[{row} * PY_ROW + {j}]", et) for j, x in enumerate(target.elts)]

    def infer_return(self):
        ts = []
        for node in ast.walk(self.f):
            if isinstance(node, ast.Return):
                if node.value is None or (isinstance(node.value, ast.Constant) and node.value.value is None):
                    ts.append("none")
                else:
                    ts.append(self.typ(node.value))
        real = [t for t in ts if t not in (None, "none")]
        if not real:
            return "none"
        r = None
        for t in real:
            r = join(r, t)
        return r

    def _with_env(self, binds, fn):
        saved = dict(self.env)
        try:
            for n, t in binds:
                if t is None:
                    return None
                self.env[n] = t
            return fn()
        finally:
            self.env = saved

    def _comp_elt_type(self, node):
        def go(i):
            if i == len(node.generators):
                return self.typ(node.elt)
            g = node.generators[i]
            return self._with_env(self._iter_types(g.target, g.iter), lambda: go(i + 1))
        return go(0)

    def _field_type(self, cls, attr, node):
        ci = self.mt.cls(cls, node)
        if attr in ci.fields:
            return ci.fields[attr]
        if attr in ci.methods:
            raise Unsupported(f"method '{attr}' used as a value (call it instead)", node)
        if not ci.building:
            raise Unsupported(f"{cls} objects have no attribute '{attr}' (create it in __init__)", node)
        return None     # still being worked out

    def _elems_type(self, elts, node, what):
        r = None
        for v in elts:
            t = self.typ(v)
            if t is None:
                return None
            r = join(r, t, node)
        if r is None:
            return ""
        if r == "char":
            return "char"       # ("-", "+"): one-character strings, kept like the characters of a str
        if is_list(r) or is_dict(r) or is_obj(r):
            raise Unsupported(f"nested {what}s ({what}s of lists/dicts/objects) are not supported", node)
        return "int" if r == "bool" else r

    def typ(self, e):
        """Type of an expression (None when it depends on a not-yet-typed name)."""
        if isinstance(e, ast.Constant):
            v = e.value
            if isinstance(v, bool):
                return "bool"
            if isinstance(v, int):
                return "int"
            if isinstance(v, float):
                return "float"
            if isinstance(v, str):
                return "char" if len(v) == 1 else "list[char]"
            if v is None:
                return "none"
            raise Unsupported(f"constant {v!r} is not supported", e)
        if isinstance(e, ast.Name):
            if e.id in self.env:
                return self.env[e.id]
            if e.id in self.mt.consts:
                return self.mt.const_type(e.id)
            return None
        if isinstance(e, ast.Attribute):
            if isinstance(e.value, ast.Name) and e.value.id in self.mt.math_modules and e.attr in MATH_CONST:
                return "float"
            bt = self.typ(e.value)
            if bt is None:
                return None
            if is_obj(bt):
                return self._field_type(obj_class(bt), e.attr, e)
            raise Unsupported(f"attribute '{ast.unparse(e)}' is not supported", e)
        if isinstance(e, ast.BinOp):
            a, b = self.typ(e.left), self.typ(e.right)
            if a is None or b is None:
                return None
            if is_set(a) and is_set(b) and isinstance(e.op, (ast.BitOr, ast.BitAnd, ast.Sub, ast.BitXor)):
                return join(a, b, e)
            if any(is_mat(x) for x in (a, b)):
                raise Unsupported(f"operator on a list of lists: {ast.unparse(e)}", e,
                                  "Build the rows one by one: [[0] * n for _ in range(m)].")
            if any(is_set(x) or is_dict(x) or is_obj(x) for x in (a, b)):
                raise Unsupported(f"operator on a {_tn(a if not is_list(a) or is_set(a) else b)}: {ast.unparse(e)}",
                                  e)
            if isinstance(e.op, ast.Add) and (is_list(a) or is_list(b) or (a == b == "char")):
                if a == b == "char":
                    return "list[char]"
                la = a if is_list(a) else f"list[{a}]"
                lb = b if is_list(b) else f"list[{b}]"
                return join(la, lb, e)
            if is_list(a) or is_list(b):
                if isinstance(e.op, ast.Mult) and not is_str(a) and not is_str(b):
                    return a if is_list(a) else b
                raise Unsupported(f"operator on a list/str: {ast.unparse(e)}", e)
            if "char" in (a, b):
                raise Unsupported(f"arithmetic on a character: {ast.unparse(e)} (use ord())", e)
            if isinstance(e.op, ast.Div):
                return "float"
            if isinstance(e.op, (ast.BitAnd, ast.BitOr, ast.BitXor)) and a == b == "bool":
                return "bool"
            if "float" in (a, b):
                return "float"
            return "int"
        if isinstance(e, ast.UnaryOp):
            t = self.typ(e.operand)
            if isinstance(e.op, ast.Not):
                return "bool"
            if t is None:
                return None
            if t == "char" or is_list(t) or is_dict(t) or is_obj(t) or is_mat(t):
                raise Unsupported(f"unary operator on {_tn(t)}", e)
            return "int" if t == "bool" else t
        if isinstance(e, ast.BoolOp):
            r = None
            for v in e.values:
                t = self.typ(v)
                if t is None:
                    return None
                r = join(r, t, e)
            return r
        if isinstance(e, ast.Compare):
            return "bool"
        if isinstance(e, ast.IfExp):
            a, b = self.typ(e.body), self.typ(e.orelse)
            return None if a is None or b is None else join(a, b, e)
        if isinstance(e, ast.Subscript):
            t = self.typ(e.value)
            if t is None:
                return None
            if is_dict(t):
                return dict_kv(t)[1]
            if is_mat(t):
                return t if isinstance(e.slice, ast.Slice) else row_type(t)
            if is_set(t):
                raise Unsupported("sets cannot be indexed", e)
            if not is_list(t):
                raise Unsupported(f"indexing a {_tn(t)} (only lists, tuples, str and dicts can be indexed)", e)
            if isinstance(e.slice, ast.Tuple):
                raise Unsupported("multi-dimensional indexing a[i, j] is not supported", e)
            return t if isinstance(e.slice, ast.Slice) else elem(t)
        if isinstance(e, (ast.List, ast.Tuple)):
            mt = self.mat_type(e)
            if mt:
                return mt
            what = "list" if isinstance(e, ast.List) else "tuple"
            r = self._elems_type(e.elts, e, what)
            if r is None:
                return None
            return "list[]" if r == "" else f"list[{r}]"
        if isinstance(e, ast.Set):
            r = self._elems_type(e.elts, e, "set")
            return None if r is None else f"set[{r or 'int'}]"
        if isinstance(e, ast.Dict):
            if any(k is None for k in e.keys):
                raise Unsupported("dict unpacking {**d} is not supported", e)
            if not e.keys:
                return "dict[]"
            kt = self._elems_type(e.keys, e, "dict key")
            vt = None
            for v in e.values:
                t = self.typ(v)
                if t is None:
                    return None
                vt = join(vt, t, e)
            if kt is None:
                return None
            return self._dict_type(kt, vt, e)
        if isinstance(e, (ast.ListComp, ast.SetComp)):
            t = self._comp_elt_type(e)
            if t is None:
                return None
            if isinstance(e, ast.ListComp) and is_num_list(t):
                return mat_of(t if t != "list[]" else "list[int]")
            if is_list(t) or is_dict(t) or is_obj(t) or is_mat(t) or t == "char":
                raise Unsupported("comprehension producing lists / strings / objects", e)
            fam = "list" if isinstance(e, ast.ListComp) else "set"
            return f"{fam}[{'int' if t == 'bool' else t}]"
        if isinstance(e, ast.DictComp):
            def go(i):
                if i == len(e.generators):
                    k, v = self.typ(e.key), self.typ(e.value)
                    return None if k is None or v is None else (k, v)
                g = e.generators[i]
                return self._with_env(self._iter_types(g.target, g.iter), lambda: go(i + 1))
            kv = go(0)
            return None if kv is None else self._dict_type(kv[0], kv[1], e)
        if isinstance(e, ast.GeneratorExp):
            t = self._comp_elt_type(e)
            return None if t is None else f"gen[{t}]"
        if isinstance(e, ast.Call):
            return self._call_type(e)
        raise Unsupported(f"expression '{ast.unparse(e)}' is not supported", e)

    def _dict_type(self, kt, vt, node):
        if kt == "bool":
            kt = "int"
        if kt not in ("int", "char"):
            raise Unsupported(f"dict keys must be int or single characters (got {_tn(kt)})", node)
        if vt not in ("int", "float", "bool", "char") and not is_obj(vt):
            raise Unsupported(f"dict values must be numbers or single characters (got {_tn(vt)})", node)
        return f"dict[{kt},{vt}]"

    def _seq_elem(self, t, e, what):
        if t.startswith("gen["):
            return t[4:-1]
        if is_list(t):
            return elem(t)
        if is_dict(t):
            return dict_kv(t)[0] or "int"
        raise Unsupported(f"{what} needs a list, str, set, dict or generator", e)

    def _call_type(self, e):
        f = e.func
        if isinstance(f, ast.Attribute):
            if isinstance(f.value, ast.Name) and f.value.id in self.mt.math_modules:
                return self._math_type(f.attr, e)
            recv = self.typ(f.value)
            if recv is None:
                return None
            m = f.attr
            if is_obj(recv):
                c = obj_class(recv)
                ci = self.mt.cls(c, e)
                if m not in ci.methods:
                    raise Unsupported(f"{c} objects have no method '{m}'", e)
                return self.mt.signature(f"{c}.{m}")[1]
            if is_mat(recv) and m == "copy" and not e.args:
                return recv
            if is_dict(recv):
                k, v = dict_kv(recv)
                if m in ("get", "pop"):
                    if len(e.args) == 2:
                        dt = self.typ(e.args[1])
                        return None if dt is None else join(v, dt, e) if v else dt
                    if m == "get":
                        raise Unsupported("d.get(key) without a default can return None", e,
                                          "Give a default (d.get(key, 0)) or test `key in d` first.")
                    return v
                if m == "keys":
                    return f"list[{k or 'int'}]"
                if m == "values":
                    return f"list[{'int' if v in (None, 'bool') else v}]"
                if m == "copy":
                    return recv
                if m == "items":
                    raise Unsupported("dict.items() is only supported directly in a for loop "
                                      "(for k, v in d.items())", e)
                raise Unsupported(f"dict method '{m}' is not supported", e)
            if recv == "char":
                if m in CHAR_PRED:
                    return "bool"
                if m in ("upper", "lower", "swapcase"):
                    return "char"
            elif is_set(recv) or (is_list(recv) and m == "isdisjoint"):
                if m == "isdisjoint":
                    return "bool"
                if m in ("union", "intersection", "difference", "symmetric_difference", "copy"):
                    return recv
                if m in ("issubset", "issuperset", "isdisjoint"):
                    return "bool"
                raise Unsupported(f"set method '{m}' is not supported here", e)
            elif is_list(recv):
                if m in ("pop",):
                    return elem(recv)
                if m in ("copy",):
                    return recv
                if m in ("index", "count", "find"):
                    return "int"
                if is_str(recv):
                    if m in CHAR_PRED:
                        return "bool"
                    if m in ("upper", "lower", "swapcase", "strip", "lstrip", "rstrip", "removeprefix",
                             "removesuffix"):
                        return recv
                    if m in ("startswith", "endswith"):
                        return "bool"
            raise Unsupported(f"method call '{ast.unparse(e)}' is not supported", e)
        if not isinstance(f, ast.Name):
            raise Unsupported("calls through expressions are not supported", e)
        n = f.id
        if n in self.mt.math_names:
            return self._math_type(self.mt.math_names[n], e)
        if n in self.mt.classes and n not in self.env:
            self.mt.cls(n, e)
            return f"obj[{n}]"
        if n == "print":
            return "none"
        if n == INPUT_LINE:
            return "list[char]"
        if n in (INPUT_SPLIT, INPUT_REST):
            return "list[int]"
        if n == "input" or n == "open":
            raise Unsupported(f"this way of using {n}() is not supported", e)
        if e.keywords and n not in ("sorted",):
            raise Unsupported(f"keyword arguments in a call to '{n}' are not supported", e)
        if n in ("set", "frozenset", "tuple", "list", "dict") and not e.args:
            return {"set": "set[]", "frozenset": "set[]", "tuple": "list[]", "list": "list[]", "dict": "dict[]"}[n]
        args = [self.typ(a) for a in e.args]
        if any(a is None for a in args):
            return None
        if n == "len":
            return "int"
        if n == COLUMNS and is_mat(args[0]):
            return args[0]
        if any(is_mat(a) for a in args) and n not in self.mt.funcs and n not in ("enumerate", "zip", "reversed"):
            raise Unsupported(f"{n}() of a list of lists is not supported", e)
        if n == "abs":
            return "int" if args[0] == "bool" else args[0]
        if n in ("min", "max"):
            if len(args) == 1:
                t = self._seq_elem(args[0], e, f"{n}()")
            else:
                t = None
                for a in args:
                    t = join(t, a, e)
            return "int" if t == "bool" else t
        if n == "sum":
            t = self._seq_elem(args[0], e, "sum()")
            return "float" if t == "float" else "int"
        if n in ("any", "all"):
            self._seq_elem(args[0], e, f"{n}()")
            return "bool"
        if n == "round":
            if len(args) != 1:
                raise Unsupported("round() with a number of digits", e)
            return "int"
        if n == "pow":
            return self.typ(ast.BinOp(left=e.args[0], op=ast.Pow(), right=e.args[1]))
        if n == "divmod":
            return "list[float]" if "float" in args else "list[int]"
        if n in ("int", "float") and e.args and _is_pseudo(e.args[0], INPUT_LINE):
            return n
        if n in ("int", "float", "bool"):
            if args and (is_list(args[0]) or is_dict(args[0])):
                if n == "bool":
                    return "bool"
                if n == "int" and is_str(args[0]) and len(args) == 1:
                    return "int"
                raise Unsupported(f"{n}() of a str/list (parsing text) is not supported", e)
            return n
        if n == "str" and len(args) == 1:
            if args[0] in ("int", "bool"):
                return "list[char]"
            if is_str(args[0]) or args[0] == "char":
                return "list[char]"
            raise Unsupported(f"str() of a {_tn(args[0])} is only supported inside print()", e)
        if n == "ord":
            return "int"
        if n == "chr":
            return "char"
        if n in ("list", "sorted", "tuple"):
            t = self._seq_elem(args[0], e, f"{n}()")
            return f"list[{'int' if t == 'bool' else t}]"
        if n in ("set", "frozenset"):
            t = self._seq_elem(args[0], e, f"{n}()")
            return f"set[{'int' if t == 'bool' else t}]"
        if n == "dict":
            if is_dict(args[0]):
                return args[0]
            raise Unsupported("dict(...) of anything but another dict is not supported", e)
        if n in self.mt.funcs:
            return self.mt.signature(n)[1]
        if n == "print":
            return "none"
        raise Unsupported(f"call to '{n}' is not supported", e)

    def _math_type(self, name, e):
        if name in MATH_F1 or name in MATH_F2 or name == "fabs":
            return "float"
        if name in MATH_INT1 or name in ("isqrt", "gcd"):
            return "int"
        if name in ("isnan", "isinf", "isfinite"):
            return "bool"
        raise Unsupported(f"math.{name} is not supported", e)

    # ================================================================ helpers
    def conv(self, code, frm, to):
        if frm == to or to is None:
            return code
        if to == "float":
            return f"((double)({code}))"
        if to == "int" and frm == "float":
            return f"((long long)({code}))"
        if to == "bool" and frm != "bool":
            return f"(({code}) != 0)"
        return code

    def new_tmp(self):
        self.tmp += 1
        return self.tmp

    def capture(self, fn):
        saved = self.pre
        self.pre = []
        try:
            r = fn()
            got = self.pre
        finally:
            self.pre = saved
        return r, got

    def materialize(self, e, et=None):
        """Evaluate a list/str/set-valued expression into a temporary array; return its C name."""
        t = self.typ(e)
        if is_dict(t):
            d = self.dict_name(e)
            k = self.new_tmp()
            name = f"py_tmp{k}"
            self.pre += [f"long long {name}[PY_MAXLIST];", f"long long {name}__len = {d}__len;",
                         f"for (long long py_k{k} = 0; py_k{k} < {d}__len; py_k{k}++) {name}[py_k{k}] = {d}__k[py_k{k}];"]
            return name
        if not is_list(t):
            raise Unsupported(f"'{ast.unparse(e)}' is not a list, str or set", e)
        et = et or elem(t)
        k = self.new_tmp()
        name = f"py_tmp{k}"
        lines = [f"{ctype_of(et)} {name}[PY_MAXLIST];", f"long long {name}__len = 0;"]
        lines += self.list_assign(name, et, e, 0, e)
        self.pre += lines
        return name

    def storage(self, e):
        """C name of the array that stores a list/str/set variable or attribute (no copy), else None."""
        t = self.typ(e)
        if not is_list(t):
            return None
        if isinstance(e, ast.Name):
            return cname(e.id)
        if self.is_row(e):
            return self.row_pointer(e)
        if isinstance(e, ast.Attribute) and is_obj(self.typ(e.value)):
            return self.field(e)
        return None

    def list_name(self, e, what="this operation"):
        """C name of an array holding the list/str value of e (materialized if needed)."""
        t = self.typ(e)
        if is_mat(t):
            if what in ("len()", "enumerate()", "zip()", "reversed()", "a for loop"):
                return self.mat_name(e)
            raise Unsupported(f"{what} on a list of lists is not supported", e)
        st = self.storage(e)
        if st:
            return st
        if is_list(t) or is_dict(t):
            return self.materialize(e)
        raise Unsupported(f"{what} needs a list, tuple, str or set", e)

    def field(self, e):
        """C lvalue of obj.attr: a field of the struct in the pool (None gives AttributeError)."""
        c = obj_class(self.typ(e.value))
        base, _ = self.expr(e.value)
        me = isinstance(e.value, ast.Name) and self.cls_name and e.value.id == self.params[0]
        if not me:
            base = f"py_nn({base})"
        return f"{self.mt.prefix}{c}__pool[{base}].{cname(e.attr)}"

    def dict_name(self, e):
        """C prefix of the arrays of a dict variable or attribute: X__k, X__v, X__len."""
        if isinstance(e, ast.Name):
            return cname(e.id)
        if isinstance(e, ast.Attribute) and is_obj(self.typ(e.value)):
            return self.field(e)
        raise Unsupported(f"dict expression '{ast.unparse(e)}' must be stored in a variable first", e)

    # ================================================================ expressions
    def expr(self, e):
        t = self.typ(e)
        if t is None:
            raise Unsupported(f"cannot work out the type of '{ast.unparse(e)}' (variable used before it is "
                              f"assigned?)", e)
        if is_list(t) or t.startswith("gen[") or is_dict(t) or is_mat(t):
            raise Unsupported(f"{_tn(t)} value '{ast.unparse(e)}' used where a single value is needed", e)
        if t == "none" and isinstance(e, ast.Constant):
            return "0", t           # None where an object goes
        if t == "none":
            raise Unsupported(f"'{ast.unparse(e)}' is None (or returns nothing) but its value is used", e)
        if isinstance(e, ast.Constant):
            if isinstance(e.value, str):
                return chlit(e.value), t
            return clit(e.value), t
        if isinstance(e, ast.Name):
            return cname(e.id), t
        if isinstance(e, ast.Attribute):
            if isinstance(e.value, ast.Name) and e.value.id in self.mt.math_modules:
                return clit(MATH_CONST[e.attr]), t
            return self.field(e), t
        if isinstance(e, ast.BinOp):
            return self.binop(e.left, e.op, e.right, e), t
        if isinstance(e, ast.UnaryOp):
            if isinstance(e.op, ast.Not):
                return f"(!{self.cond(e.operand)})", t
            c, _ = self.expr(e.operand)
            op = {ast.USub: "-", ast.UAdd: "+", ast.Invert: "~"}[type(e.op)]
            return f"({op}{c})", t
        if isinstance(e, ast.BoolOp) and t in ("int", "float"):
            # x or y / x and y on numbers: the first value that decides it (Python returns that operand)
            k = self.new_tmp()
            out = f"py_bo{k}"
            (c0, t0), pre0 = self.capture(lambda: self.expr(e.values[0]))
            self.pre += pre0 + [f"{ctype_of(t)} {out} = {self.conv(c0, t0, t)};"]
            for v in e.values[1:]:
                (c, tv), pre = self.capture(lambda v=v: self.expr(v))
                if pre:
                    raise Unsupported("'and'/'or' with a complex right side", e)
                test = f"{out} == 0" if isinstance(e.op, ast.Or) else f"{out} != 0"
                self.pre.append(f"if ({test}) {out} = {self.conv(c, tv, t)};")
            return out, t
        if isinstance(e, ast.BoolOp):
            if t != "bool":
                raise Unsupported("'and'/'or' on non-bool values (Python returns one of the operands) is only "
                                  "supported inside conditions", e)
            op = " && " if isinstance(e.op, ast.And) else " || "
            parts = []
            for v in e.values:
                c, pre = self.capture(lambda v=v: self.cond(v))
                if pre and parts:
                    raise Unsupported("comprehension inside the right side of 'and'/'or'", e)
                self.pre += pre
                parts.append(c)
            return "(" + op.join(parts) + ")", t
        if isinstance(e, ast.Compare):
            return self.compare(e), t
        if isinstance(e, ast.IfExp):
            cnd = self.cond(e.test)
            (a, ta), pa = self.capture(lambda: self.expr(e.body))
            (b, tb), pb = self.capture(lambda: self.expr(e.orelse))
            if any("equiv_read" in x or "equiv_put" in x for x in pa + pb):
                raise Unsupported("input() inside a conditional expression (x if c else y)", e,
                                  "Read the input into a variable first, then use the variable.")
            self.pre += pa + pb     # no side effects in supported expressions: safe to evaluate both
            return f"({cnd} ? {self.conv(a, ta, t)} : {self.conv(b, tb, t)})", t
        if isinstance(e, ast.Subscript):
            return self.subscript(e), t
        if isinstance(e, ast.Call):
            return self.call(e, t), t
        if isinstance(e, ast.JoinedStr):
            raise Unsupported("f-strings are only supported inside print()", e)
        raise Unsupported(f"expression '{ast.unparse(e)}' is not supported", e)

    def _num_const(self, e):
        if isinstance(e, ast.Constant) and type(e.value) in (int, float):
            return e.value
        if isinstance(e, ast.Attribute) and isinstance(e.value, ast.Name) and \
                e.value.id in self.mt.math_modules and e.attr in MATH_CONST:
            return MATH_CONST[e.attr]
        return None

    def binop(self, left, op, right, node):
        ca, cb = self._num_const(left), self._num_const(right)
        if isinstance(op, ast.Div) and ca is not None and cb and isinstance(ca / cb, float) and \
                (isinstance(ca, float) or isinstance(cb, float)) and math.isfinite(ca / cb):
            return clit(ca / cb)        # math.pi / 180.0: worked out here, as Python does at run time
        a, ta = self.expr(left)
        b, tb = self.expr(right)
        if isinstance(op, ast.Div):
            return f"py_truediv((double)({a}), (double)({b}))"
        if isinstance(op, ast.FloorDiv):
            if "float" in (ta, tb):
                return f"py_ffloordiv({a}, {b})"
            return f"py_floordiv({a}, {b})"
        if isinstance(op, ast.Mod):
            if "float" in (ta, tb):
                return f"py_fmod_py({a}, {b})"
            return f"py_mod({a}, {b})"
        if isinstance(op, ast.Pow):
            if isinstance(right, ast.Constant) and right.value == 0.5:
                return f"py_root((double)({a}))"
            if "float" in (ta, tb):
                return f"pow((double)({a}), (double)({b}))"
            if isinstance(right, ast.Constant) and isinstance(right.value, int) and 0 <= right.value <= 8:
                if right.value == 0:
                    return "1LL"
                return "(" + " * ".join([f"({a})"] * right.value) + ")"
            if isinstance(right, ast.Constant) and isinstance(right.value, int) and right.value < 0:
                raise Unsupported("integer ** negative exponent (gives a float in Python)", node)
            return f"py_pow({a}, {b})"
        if type(op) in BINOPS:
            if isinstance(op, (ast.LShift, ast.RShift, ast.BitAnd, ast.BitOr, ast.BitXor)) and "float" in (ta, tb):
                raise Unsupported("bit operations on floats", node)
            if isinstance(op, ast.Mult) and "float" not in (ta, tb) and any(is_mat(t) for t in self.env.values()) \
                    and not isinstance(left, ast.Constant) and not isinstance(right, ast.Constant):
                return f"EQUIV_PRODUCT({a}, {b})"           # a * b, see equiv_prelude.h
            return f"({a} {BINOPS[type(op)]} {b})"
        raise Unsupported(f"operator {type(op).__name__} is not supported", node)

    def _in_literal(self, x, lit, neg):
        codes = [chlit(ch).split()[0] for ch in lit]
        if not codes:
            return "1" if neg else "0"
        c = "(" + " || ".join(f"({x} == {cd})" for cd in codes) + ")"
        return f"(!{c})" if neg else c

    def compare(self, e):
        parts = []
        left = e.left
        for op, right in zip(e.ops, e.comparators):
            lt, rt = self.typ(left), self.typ(right)
            if isinstance(op, (ast.In, ast.NotIn)):
                neg = isinstance(op, ast.NotIn)
                if lt == "char" and isinstance(right, ast.Constant) and isinstance(right.value, str):
                    x, _ = self.expr(left)
                    parts.append(self._in_literal(x, right.value, neg))
                elif is_dict(rt) and not is_list(lt):
                    x, _ = self.expr(left)
                    d = self.dict_name(right)
                    c = f"py_contains({d}__k, {d}__len, {x})"
                    parts.append(f"(!{c})" if neg else c)
                elif is_list(rt) and not is_list(lt):
                    if is_str(rt) and lt != "char":
                        raise Unsupported("'in' on a str needs a single character on the left", e)
                    x, tx = self.expr(left)
                    arr = self.list_name(right, "'in'")
                    fn = "py_fcontains" if elem(rt) == "float" else "py_contains"
                    c = f"{fn}({arr}, {arr}__len, {x})"
                    parts.append(f"(!{c})" if neg else c)
                else:
                    raise Unsupported("'in' with a substring / these operand types is not supported", e)
            elif isinstance(op, (ast.Is, ast.IsNot)):
                if (lt == "none" and is_obj(rt)) or (rt == "none" and is_obj(lt)) or lt == rt == "none":
                    a, _ = self.expr(left)
                    b, _ = self.expr(right)
                    parts.append(f"({a} {'==' if isinstance(op, ast.Is) else '!='} {b})")
                    left = right
                    continue
                if (lt == "none") != (rt == "none") and {lt, rt} - {"none"} <= {"int", "float", "bool"}:
                    # a number is never None (the checker gives numbers, never None)
                    parts.append("0" if isinstance(op, ast.Is) else "1")
                    left = right
                    continue
                if lt == "none" or rt == "none":
                    raise Unsupported("comparison with None ('is None') is not supported", e)
                if not (is_obj(lt) and is_obj(rt)):
                    raise Unsupported("'is' is only supported between objects (use == for numbers)", e)
                a, _ = self.expr(left)
                b, _ = self.expr(right)
                parts.append(f"({a} {'==' if isinstance(op, ast.Is) else '!='} {b})")
            elif type(op) in CMPOPS:
                if ((lt == "none" and is_obj(rt)) or (rt == "none" and is_obj(lt))) and \
                        isinstance(op, (ast.Eq, ast.NotEq)):
                    a, _ = self.expr(left)
                    b, _ = self.expr(right)
                    parts.append(f"({a} {CMPOPS[type(op)]} {b})")
                    left = right
                    continue
                if lt == "none" or rt == "none":
                    raise Unsupported("comparison with None is not supported", e)
                if is_set(lt) and is_set(rt):
                    if "float" in (elem(lt), elem(rt)):
                        raise Unsupported("comparing sets of floats is not supported", e)
                    a, b = self.list_name(left), self.list_name(right)
                    sub = lambda x, y: f"py_subset({x}, {x}__len, {y}, {y}__len)"
                    c = {ast.Eq: f"py_set_eq({a}, {a}__len, {b}, {b}__len)",
                         ast.NotEq: f"(!py_set_eq({a}, {a}__len, {b}, {b}__len))",
                         ast.LtE: sub(a, b), ast.GtE: sub(b, a),
                         ast.Lt: f"({sub(a, b)} && {a}__len < {b}__len)",
                         ast.Gt: f"({sub(b, a)} && {b}__len < {a}__len)"}[type(op)]
                    parts.append(c)
                elif is_dict(lt) or is_dict(rt):
                    raise Unsupported("comparing dicts is not supported", e)
                elif is_list(lt) or is_list(rt):
                    if is_list(lt) != is_list(rt) and "char" in (lt, rt) and (is_str(lt) or is_str(rt)):
                        # a str compared with a 1-character str
                        one = left if lt == "char" else right
                        k = self.new_tmp()
                        c, _ = self.expr(one)
                        self.pre += [f"long long py_one{k}[1] = {{ {c} }}; long long py_one{k}__len = 1;"]
                        a = self.list_name(left) if lt != "char" else f"py_one{k}"
                        b = self.list_name(right) if rt != "char" else f"py_one{k}"
                        parts.append(f"(py_seq_cmp({a}, {a}__len, {b}, {b}__len) {CMPOPS[type(op)]} 0)")
                        left = right
                        continue
                    if not (is_list(lt) and is_list(rt)):
                        raise Unsupported("only == and != are supported between lists/tuples/strs", e)
                    if not isinstance(op, (ast.Eq, ast.NotEq)):
                        if is_set(lt) or is_set(rt) or "float" in (elem(lt), elem(rt)):
                            raise Unsupported("ordering comparisons of sets / lists of floats are not supported", e)
                        a, b = self.list_name(left), self.list_name(right)
                        parts.append(f"(py_seq_cmp({a}, {a}__len, {b}, {b}__len) {CMPOPS[type(op)]} 0)")
                        left = right
                        continue
                    if is_set(lt) != is_set(rt):
                        parts.append("0" if isinstance(op, ast.Eq) else "1")   # a set never equals a list
                    else:
                        a, b = self.list_name(left), self.list_name(right)
                        fn = "py_fseq_eq" if "float" in (elem(lt), elem(rt)) else "py_seq_eq"
                        c = f"{fn}({a}, {a}__len, {b}, {b}__len)"
                        parts.append(c if isinstance(op, ast.Eq) else f"(!{c})")
                else:
                    if (lt == "char") != (rt == "char"):
                        raise Unsupported("comparing a character with a number (use ord())", e)
                    if is_obj(lt) != is_obj(rt) or (is_obj(lt) and not isinstance(op, (ast.Eq, ast.NotEq))):
                        raise Unsupported("objects can only be compared with == / != / is", e)
                    a, _ = self.expr(left)
                    b, _ = self.expr(right)
                    parts.append(f"({a} {CMPOPS[type(op)]} {b})")
            else:
                raise Unsupported(f"comparison '{type(op).__name__}' is not supported", e)
            left = right
        return parts[0] if len(parts) == 1 else "(" + " && ".join(parts) + ")"

    def cond(self, e):
        """C condition with Python truthiness."""
        if isinstance(e, ast.BoolOp):
            op = " && " if isinstance(e.op, ast.And) else " || "
            parts = []
            for v in e.values:
                c, pre = self.capture(lambda v=v: self.cond(v))
                if pre and parts:
                    raise Unsupported("comprehension inside the right side of 'and'/'or'", e)
                self.pre += pre
                parts.append(c)
            return "(" + op.join(parts) + ")"
        if isinstance(e, ast.UnaryOp) and isinstance(e.op, ast.Not):
            return f"(!{self.cond(e.operand)})"
        t = self.typ(e)
        if t is not None and is_dict(t):
            return f"({self.dict_name(e)}__len != 0)"
        if t is not None and is_list(t):
            return f"({self.list_name(e)}__len != 0)"
        if is_mat(t):
            return f"({self.mat_name(e)}__len != 0)"
        if t is not None and is_obj(t):
            return f"({self.expr(e)[0]} != 0)"
        if t == "char":
            return "1"
        c, t = self.expr(e)
        return c if t == "bool" else f"(({c}) != 0)"

    def subscript(self, e):
        if isinstance(e.slice, ast.Slice):
            raise Unsupported("a slice used where a single value is needed", e)
        bt = self.typ(e.value)
        if is_dict(bt):
            d = self.dict_name(e.value)
            key, kt = self.expr(e.slice)
            fn = "py_fdget" if dict_kv(bt)[1] == "float" else "py_dget"
            return f"{fn}({d}__k, {d}__v, {d}__len, {key})"
        if self.is_row(e.value) and isinstance(e.value.value, ast.Name):         # m[i][j]
            m = self.mat_name(e.value.value)
            (i, ti), (j, tj) = self.expr(e.value.slice), self.expr(e.slice)
            if not {ti, tj} <= {"int", "bool"}:
                raise Unsupported("list index must be an int", e)
            return f"{m}[py_cell({i}, {j}, {m}__w, {m}__len)]"
        arr = self.list_name(e.value, "indexing")
        i, ti = self.expr(e.slice)
        if ti not in ("int", "bool"):
            raise Unsupported("list index must be an int", e)
        return f"{arr}[py_idx({i}, {arr}__len)]"

    def _aggregate(self, kind, arg, t, node):
        """sum/min/max/any/all/len over a comprehension: a loop in the pre-statements."""
        k = self.new_tmp()
        acc = f"py_acc{k}"
        has = f"py_has{k}"
        if kind in ("sum", "len"):
            init = [f"{ctype_of(t)} {acc} = 0;"]
        elif kind == "any":
            init = [f"_Bool {acc} = 0;"]
        elif kind == "all":
            init = [f"_Bool {acc} = 1;"]
        else:
            init = [f"{ctype_of(t)} {acc} = 0;", f"_Bool {has} = 0;"]

        def on_elt(depth):
            if kind == "len":
                return [f"{acc} = {acc} + 1;"]
            if kind == "any":
                return [f"if ({self.cond(arg.elt)}) {acc} = 1;"]
            if kind == "all":
                return [f"if (!{self.cond(arg.elt)}) {acc} = 0;"]
            c, ct = self.expr(arg.elt)
            c = self.conv(c, ct, t)
            if kind == "sum":
                return [f"{acc} = {acc} + {c};"]
            cmp = "<" if kind == "min" else ">"
            return [f"{{ {ctype_of(t)} py_v = {c};",
                    f"  if (!{has} || py_v {cmp} {acc}) {{ {acc} = py_v; {has} = 1; }} }}"]
        self.pre += init + self.comp_loop(arg, on_elt)
        if kind in ("min", "max"):
            self.pre.append(f"if (!{has}) PY_RAISE(4);   /* {kind}() of an empty sequence: ValueError */")
        return acc

    def method_call(self, e, extra_args=None):
        """Call of a method on an object: C function with the object pointer first."""
        f = e.func
        c = obj_class(self.typ(f.value))
        q = f"{c}.{f.attr}"
        base, _ = self.expr(f.value)
        args = [base] + self.call_args(q, e, skip_self=True) + (extra_args or [])
        return f"{self.mt.symbol(q)}({', '.join(args)})"

    def call(self, e, t):
        f = e.func
        if isinstance(f, ast.Attribute):
            if isinstance(f.value, ast.Name) and f.value.id in self.mt.math_modules:
                return self.math_call(f.attr, e)
            recv_t = self.typ(f.value)
            m = f.attr
            if is_obj(recv_t):
                return self.method_call(e)
            if is_dict(recv_t):
                d = self.dict_name(f.value)
                vt = dict_kv(recv_t)[1]
                ff = "f" if vt == "float" else ""
                key, _ = self.expr(e.args[0])
                if m == "get":
                    dv, dt = self.expr(e.args[1])
                    return f"py_{ff}dgetd({d}__k, {d}__v, {d}__len, {key}, {self.conv(dv, dt, t)})"
                if m == "pop":
                    if len(e.args) == 2:
                        dv, dt = self.expr(e.args[1])
                        return f"py_{ff}dpop({d}__k, {d}__v, &{d}__len, {key}, 1, {self.conv(dv, dt, t)})"
                    return f"py_{ff}dpop({d}__k, {d}__v, &{d}__len, {key}, 0, 0)"
            if recv_t == "char":
                c, _ = self.expr(f.value)
                if m in CHAR_PRED or m in ("upper", "lower", "swapcase"):
                    return f"py_{m}({c})"
            elif m == "isdisjoint" and (is_set(recv_t) or is_list(recv_t)) and len(e.args) == 1:
                a, b = self.list_name(f.value), self.list_name(e.args[0])
                k = self.new_tmp()
                self.pre += [f"_Bool py_p{k} = 1;",
                             f"for (long long py_k{k} = 0; py_k{k} < {a}__len; py_k{k}++) "
                             f"if (py_contains({b}, {b}__len, {a}[py_k{k}])) py_p{k} = 0;"]
                return f"py_p{k}"
            elif is_set(recv_t) and m in ("issubset", "issuperset"):
                a, b = self.list_name(f.value), self.list_name(e.args[0])
                if m == "issuperset":
                    a, b = b, a
                return f"py_subset({a}, {a}__len, {b}, {b}__len)"
            elif is_list(recv_t):
                if m == "pop":
                    arr = self.storage(f.value)
                    if arr is None:
                        raise Unsupported("pop() on something that is not a list variable", e)
                    if isinstance(f.value, ast.Name) and f.value.id in self.params and \
                            f.value.id not in local_lists(self.f, self.mt.sigs[self.qname][0]):
                        raise Unsupported("pop() on a list parameter is not supported", e)
                    i = self.expr(e.args[0])[0] if e.args else "-1"
                    fn = "py_fpop_at" if elem(recv_t) == "float" else "py_pop_at"
                    return f"{fn}({arr}, &{arr}__len, {i})"
                arr = self.list_name(f.value, f".{m}()")
                if m in ("count", "index", "find"):
                    x, tx = self.expr(e.args[0])
                    if is_str(recv_t) and tx != "char":
                        raise Unsupported(f"str.{m}() of a substring (only single characters)", e)
                    if elem(recv_t) == "float":
                        raise Unsupported(f".{m}() on a list of floats is not supported", e)
                    return f"py_{m}({arr}, {arr}__len, {x})"
                if is_str(recv_t) and m in CHAR_PRED:
                    k = self.new_tmp()
                    self.pre += [f"_Bool py_p{k} = {'1' if m == 'isascii' else f'{arr}__len > 0'};",
                                 f"for (long long py_k{k} = 0; py_k{k} < {arr}__len; py_k{k}++) "
                                 f"if (!py_{m}({arr}[py_k{k}])) py_p{k} = 0;"]
                    return f"py_p{k}"
                if is_str(recv_t) and m in ("startswith", "endswith") and self.typ(e.args[0]) == "char":
                    c, _ = self.expr(e.args[0])
                    pos = "0" if m == "startswith" else f"{arr}__len - 1"
                    return f"({arr}__len > 0 && {arr}[{pos}] == {c})"
                if is_str(recv_t) and m in ("startswith", "endswith"):
                    pre = self.list_name(e.args[0], m)
                    k = self.new_tmp()
                    off = "0" if m == "startswith" else f"{arr}__len - {pre}__len"
                    self.pre += [f"_Bool py_p{k} = {pre}__len <= {arr}__len;",
                                 f"for (long long py_k{k} = 0; py_p{k} && py_k{k} < {pre}__len; py_k{k}++) "
                                 f"if ({arr}[{off} + py_k{k}] != {pre}[py_k{k}]) py_p{k} = 0;"]
                    return f"py_p{k}"
            raise Unsupported(f"method '{m}' is not supported here", e)
        n = f.id
        if n in self.mt.math_names:
            return self.math_call(self.mt.math_names[n], e)
        if n in self.mt.classes and n not in self.env:
            args = self.call_args(f"{n}.__init__", e, skip_self=True) if "__init__" in self.mt.classes[n].methods \
                else []
            if "__init__" not in self.mt.classes[n].methods and e.args:
                raise Unsupported(f"class {n} has no __init__ but is called with arguments", e)
            return f"{self.mt.prefix}{n}__new({', '.join(args)})"
        if n == "len":
            a = e.args[0]
            if isinstance(a, (ast.ListComp, ast.GeneratorExp)):
                return self._aggregate("len", a, "int", e)
            if is_dict(self.typ(a)):
                return f"{self.dict_name(a)}__len"
            if self.is_row(a) and isinstance(a.value, ast.Name):
                m = self.mat_name(a.value)
                return f"{m}__w[py_idx({self.expr(a.slice)[0]}, {m}__len)]"
            return f"{self.list_name(a, 'len()')}__len"
        if n == "abs":
            a, ta = self.expr(e.args[0])
            return f"py_fabs({a})" if ta == "float" else f"py_abs({a})"
        if n in ("min", "max"):
            if len(e.args) == 1:
                a = e.args[0]
                if isinstance(a, (ast.GeneratorExp, ast.ListComp)):
                    return self._aggregate(n, a, t, e)
                arr = self.list_name(a, f"{n}()")
                fn = f"py_list_{'f' if t == 'float' else ''}{n}"
                return f"{fn}({arr}, {arr}__len)"
            fn = f"py_{'f' if t == 'float' else ''}{n}"
            codes = [self.conv(*self.expr(a), t) for a in e.args]
            acc = codes[-1]
            for c in reversed(codes[:-1]):
                acc = f"{fn}({c}, {acc})"
            return acc
        if n in ("sum", "any", "all"):
            if len(e.args) != 1:
                raise Unsupported(f"{n}() with extra arguments", e)
            a = e.args[0]
            if isinstance(a, (ast.GeneratorExp, ast.ListComp)):
                return self._aggregate(n, a, t, e)
            arr = self.list_name(a, f"{n}()")
            if n == "sum":
                return f"{'py_fsum' if t == 'float' else 'py_sum'}({arr}, {arr}__len)"
            k = self.new_tmp()
            if n == "any":
                self.pre += [f"_Bool py_p{k} = 0;",
                             f"for (long long py_k{k} = 0; py_k{k} < {arr}__len; py_k{k}++) if ({arr}[py_k{k}] != 0) py_p{k} = 1;"]
            else:
                self.pre += [f"_Bool py_p{k} = 1;",
                             f"for (long long py_k{k} = 0; py_k{k} < {arr}__len; py_k{k}++) if ({arr}[py_k{k}] == 0) py_p{k} = 0;"]
            return f"py_p{k}"
        if n == "round":
            a, ta = self.expr(e.args[0])
            return f"py_round({a})" if ta == "float" else f"((long long)({a}))"
        if n == "pow":
            if len(e.args) != 2:
                raise Unsupported("pow() with a modulus", e)
            return self.binop(e.args[0], ast.Pow(), e.args[1], e)
        if n in ("int", "float") and _is_pseudo(e.args[0], INPUT_LINE):
            # int(input()): the line must hold exactly one number
            k = self.new_tmp()
            if e.args[0].args:
                self.pre += self.print_parts([e.args[0].args[0]], "", "")
            if n == "float" and getattr(self.mt, "text_io", False):
                self.pre += [f"double py_fl{k} = 0;",
                             f"int py_fr{k} = equiv_read_float_line(EQUIV_SIDE, &py_fl{k});",
                             f"if (py_fr{k} < 0) PY_RAISE(15);   /* EOFError: no more input */",
                             f"equiv_line_check(EQUIV_SIDE, py_fr{k} == 1);",
                             f"if (py_fr{k} == 0) PY_RAISE(4);   /* ValueError: not a number */"]
                return f"py_fl{k}"
            self.pre += [f"long long py_in{k}[1] = {{ 0 }};",
                         f"long long py_in{k}__len = equiv_read_line(EQUIV_SIDE, py_in{k}, 1);",
                         f"if (py_in{k}__len == -1) PY_RAISE(15);   /* EOFError: no more input */",
                         f"equiv_line_check(EQUIV_SIDE, py_in{k}__len == 1);",
                         f"if (py_in{k}__len != 1) PY_RAISE(4);   /* ValueError: {n}() of a line that is not one number */"]
            return f"py_in{k}[0]" if n == "int" else f"((double)py_in{k}[0])"
        if n == "int":
            if is_str(self.typ(e.args[0])):
                arr = self.list_name(e.args[0], "int()")
                return f"py_atoi({arr}, {arr}__len)"
            if self.typ(e.args[0]) == "char" and len(e.args) == 1:     # int("7") of one character of a str
                a, _ = self.expr(e.args[0])
                return f"({{ long long py_c1 = ({a}); py_atoi(&py_c1, 1); }})"
            a, ta = self.expr(e.args[0])
            return f"((long long)({a}))"
        if n == "float":
            a, ta = self.expr(e.args[0])
            return f"((double)({a}))"
        if n == "bool":
            return self.cond(e.args[0])
        if n == "ord" and is_str(self.typ(e.args[0])):
            s = self.list_name(e.args[0], "ord()")
            return f"py_ord({s}, {s}__len)"
        if n == "ord":
            a, ta = self.expr(e.args[0])
            if ta != "char":
                raise Unsupported("ord() of something that is not a single character", e)
            return f"({a})"
        if n == "chr":
            a, _ = self.expr(e.args[0])
            return f"({a})"
        if n in self.mt.funcs:
            ptypes, ret = self.mt.signature(n)
            if is_list(ret):
                raise Unsupported("internal: list-returning call in a scalar context", e)
            return f"{self.mt.symbol(n)}({', '.join(self.call_args(n, e))})"
        raise Unsupported(f"call to '{n}' is not supported", e)

    # ================================================================ print and text formatting
    # Everything printed becomes calls into the output model (equiv_put_char / equiv_put_int /
    # equiv_put_float). A number keeps its format code, so the same value printed the same way
    # gives the same item on both sides, whichever language printed it.
    def print_stmt(self, call, p, cmt):
        sep, end = " ", "\n"
        for kw in call.keywords:
            if kw.arg in ("sep", "end"):
                v = kw.value
                if not (isinstance(v, ast.Constant) and (v.value is None or isinstance(v.value, str))):
                    raise Unsupported(f"print({kw.arg}=...) must be a constant string", call)
                if kw.arg == "sep":
                    sep = " " if v.value is None else v.value
                else:
                    end = "\n" if v.value is None else v.value
            elif kw.arg == "file":
                if isinstance(kw.value, ast.Attribute) and kw.value.attr == "stderr":
                    return [p + f"/* {ast.unparse(call)}  -- standard error is not compared */"]
                if not (isinstance(kw.value, ast.Attribute) and kw.value.attr == "stdout"):
                    raise Unsupported("print(file=...) to anything but sys.stdout / sys.stderr", call)
            elif kw.arg != "flush":
                raise Unsupported(f"print({kw.arg}=...) is not supported", call)
        lines = self.print_parts(call.args, sep, end)
        out = [p + x for x in lines]
        if out:
            out[-1] += cmt
        return out

    def print_parts(self, args, sep, end):
        """C lines that print args the way print(*args, sep=sep, end=end) does."""
        evals, emits = [], []
        for i, a in enumerate(args):
            if i:
                emits += self.put_text(sep)
            if isinstance(a, ast.Starred):
                ev, em = self.print_join(a.value, sep)
            else:
                ev, em = self.print_value(a)
            evals += ev
            emits += em
        return evals + emits + self.put_text(end)

    def put_text(self, text):
        if not text:
            return []
        if len(text) == 1 and ord(text) < 128:
            return [f"equiv_put_char(EQUIV_SIDE, {chlit(text)});"]
        lit = "".join(ch if 32 <= ord(ch) < 127 and ch not in '"\\?' else
                      "".join(f"\\{b:03o}" for b in ch.encode("utf-8")) for ch in text)
        return [f'equiv_put_str(EQUIV_SIDE, "{lit}", 0, 0);']

    def _is_text(self, node):
        if isinstance(node, ast.Constant):
            return isinstance(node.value, str)
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mult)):
            return self._is_text(node.left) or self._is_text(node.right)
        if isinstance(node, ast.JoinedStr):
            return True
        if isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Name) and f.id in ("str", "repr"):
                return True
            if isinstance(f, ast.Attribute) and f.attr in ("join", "format") and isinstance(f.value, ast.Constant):
                return True
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod) and isinstance(node.left, ast.Constant) \
                and isinstance(node.left.value, str):
            return True
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return self._is_text(node.left) or self._is_text(node.right)
        try:
            t = self.typ(node)
        except Unsupported:
            return False
        return t == "char" or is_str(t)

    def _maybe_char_list(self, node):
        """A list[char] variable that may be a list of 1-character strings, not a str (they print differently)."""
        if not isinstance(node, ast.Name):
            return False
        for n in ast.walk(self.f):
            if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == node.id for t in n.targets):
                v = n.value
                if isinstance(v, (ast.List, ast.ListComp)) or (
                        isinstance(v, ast.Call) and isinstance(v.func, ast.Name) and v.func.id in ("list", "sorted")):
                    return True
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "append" and \
                    isinstance(n.func.value, ast.Name) and n.func.value.id == node.id:
                return True
        return node.id in [a.arg for a in self.f.args.args] and self.typ(node) == "list[char]" and False

    def print_value(self, node, spec=None, conversion=-1):
        """(lines that evaluate node, lines that print it) for one value given to print / an f-string."""
        if conversion == ord("a"):
            raise Unsupported("!a in an f-string is not supported", node)
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if spec:
                return [], self._pad_text(self.put_text(node.value), str(len(node.value)), spec, node)
            return [], self.put_text(node.value)
        if isinstance(node, ast.Constant) and node.value is None:
            return [], self.put_text("None")
        if isinstance(node, ast.JoinedStr):
            if spec:
                raise Unsupported("a format spec applied to an f-string", node)
            ev, em = [], []
            for part in node.values:
                if isinstance(part, ast.Constant):
                    em += self.put_text(part.value)
                else:
                    pspec = None
                    if part.format_spec is not None:
                        if not all(isinstance(x, ast.Constant) for x in part.format_spec.values):
                            raise Unsupported("a format spec with {...} inside it is not supported", node)
                        pspec = "".join(x.value for x in part.format_spec.values)
                    a, b = self.print_value(part.value, pspec, part.conversion)
                    ev += a
                    em += b
            return ev, em
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("str", "repr") \
                and len(node.args) == 1 and not node.keywords:
            inner_t = self.typ(node.args[0])
            if node.func.id == "repr" and inner_t not in ("int", "float", "bool"):
                raise Unsupported("repr() of text is not supported", node)
            if spec and inner_t not in ("char",) and not is_str(inner_t):
                raise Unsupported(f"a format spec applied to {node.func.id}(...) is not supported", node)
            return self.print_value(node.args[0], spec)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "join" \
                and isinstance(node.func.value, ast.Constant) and isinstance(node.func.value.value, str) \
                and len(node.args) == 1 and not spec:
            return self.print_join(node.args[0], node.func.value.value, text_only=True)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format" \
                and isinstance(node.func.value, ast.Constant) and isinstance(node.func.value.value, str) and not spec:
            return self.print_str_format(node)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod) and isinstance(node.left, ast.Constant) \
                and isinstance(node.left.value, str) and not spec:
            return self.print_percent(node)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add) and not spec and \
                (self._is_text(node.left) or self._is_text(node.right)):
            ev1, em1 = self.print_value(node.left)
            ev2, em2 = self.print_value(node.right)
            return ev1 + ev2, em1 + em2
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mult) and not spec and \
                (self._is_text(node.left) or self._is_text(node.right)):
            txt, cnt = (node.left, node.right) if self._is_text(node.left) else (node.right, node.left)
            (c, ct), ev0 = self.capture(lambda: self.expr(cnt))
            if ct not in ("int", "bool"):
                raise Unsupported(f"'{ast.unparse(node)}': text can only be repeated a whole number of times", node)
            k = self.new_tmp()
            ev1, em1 = self.print_value(txt)
            return (ev0 + [f"long long py_rep{k} = {c};"] + ev1,
                    [f"for (long long py_r{k} = 0; py_r{k} < py_rep{k}; py_r{k}++) {{"] + ["    " + x for x in em1] +
                    ["}"])
        t = self.typ(node)
        if t is None:
            raise Unsupported(f"cannot work out the type of '{ast.unparse(node)}'", node)
        if is_str(t):
            if self._maybe_char_list(node):
                raise Unsupported(f"printing '{ast.unparse(node)}', which may be a list of characters "
                                  "(it would print as ['a', 'b'])", node, "Print ''.join(...) of it instead.")
            if conversion == ord("r"):
                raise Unsupported("!r of text is not supported", node)
            arr, ev = self.capture(lambda: self.list_name(node, "print"))
            emit = [f"py_put_chars({arr}, {arr}__len, 0, 0);"]
            if spec:
                width, left = self._text_spec(spec, node)
                emit = [f"py_put_chars({arr}, {arr}__len, {width}, {int(left)});"]
            return ev, emit
        if is_list(t) and not is_set(t):
            et = elem(t)
            if spec:
                raise Unsupported("a format spec applied to a list", node)
            arr, ev = self.capture(lambda: self.list_name(node, "print"))
            k = self.new_tmp()
            one = self._put_scalar(f"{arr}[py_k{k}]", et, None, node)
            return ev, ["equiv_put_char(EQUIV_SIDE, '[');",
                        f"for (long long py_k{k} = 0; py_k{k} < {arr}__len; py_k{k}++) {{",
                        f"    if (py_k{k}) equiv_put_str(EQUIV_SIDE, \", \", 0, 0);"] + \
                ["    " + x for x in one] + ["}", "equiv_put_char(EQUIV_SIDE, ']');"]
        if is_set(t):
            raise Unsupported("printing a set (Python's set order is not the order of insertion)", node,
                              "Print sorted(the_set) instead.")
        if is_dict(t) or is_obj(t) or t.startswith("gen["):
            raise Unsupported(f"printing a {_tn(t)} is not supported", node,
                              "Print the numbers inside it one by one.")
        if t == "none":
            return [], self.put_text("None")
        c, pre = self.capture(lambda: self.expr(node)[0])
        k = self.new_tmp()
        ctype = ctype_of(t)
        ev = pre + [f"{ctype} py_pv{k} = {c};"]
        return ev, self._put_scalar(f"py_pv{k}", t, spec, node)

    def _put_scalar(self, v, t, spec, node):
        if t == "bool":
            if spec:
                raise Unsupported("a format spec applied to a bool", node)
            return [f"py_put_bool({v});"]
        if t == "char":
            if spec:
                width, left = self._text_spec(spec, node)
                return [f"{{ long long py_c1[1] = {{ {v} }}; py_put_chars(py_c1, 1, {width}, {int(left)}); }}"]
            return [f"equiv_put_char(EQUIV_SIDE, (char){v});"]
        if t == "none":
            return self.put_text("None")
        if t not in ("int", "float"):
            raise Unsupported(f"printing a {_tn(t)} is not supported", node)
        if spec is None:
            return [f"equiv_put_int(EQUIV_SIDE, {v}, 0);"] if t == "int" else \
                [f"equiv_put_float(EQUIV_SIDE, {v}, PY_FREPR);"]
        s = self._num_spec(spec, node)
        kind = s["type"]
        if kind in ("d", "") and t == "int":
            if s["prec"] is not None:
                raise Unsupported("a precision on an integer format", node)
            return [f"equiv_put_int(EQUIV_SIDE, {v}, EQUIV_IFMT(0, {s['flags']}, {s['width']}, -1));"]
        if kind in ("x", "X", "o") and t == "int":
            conv = {"x": 2, "X": 3, "o": 4}[kind]
            return [f"equiv_put_int(EQUIV_SIDE, {v}, EQUIV_IFMT({conv}, {s['flags']}, {s['width']}, -1));"]
        if kind in ("f", "F", "e", "E", "g", "G"):
            conv = {"f": 8, "F": 8, "e": 9, "E": 10, "g": 11, "G": 12}[kind]
            prec = 6 if s["prec"] is None else s["prec"]
            return [f"equiv_put_float(EQUIV_SIDE, (double)({v}), EQUIV_FFMT({conv}, {s['flags']}, {s['width']}, {prec}));"]
        if kind == "" and t == "float" and s["prec"] is None:
            return [f"equiv_put_float(EQUIV_SIDE, {v}, EQUIV_FFMT(13, {s['flags']}, {s['width']}, -1));"]
        raise Unsupported(f"the format spec ':{spec}' is not supported for a {_tn(t)}", node)

    SPEC_RE = re.compile(r"^(?:(?P<fill>.)?(?P<align>[<>=^]))?(?P<sign>[+\- ])?(?P<zero>0)?(?P<width>\d+)?"
                         r"(?:\.(?P<prec>\d+))?(?P<type>[a-zA-Z%]?)$")

    def _num_spec(self, spec, node):
        m = self.SPEC_RE.match(spec)
        if not m or (m.group("fill") not in (None, " ")) or m.group("align") in ("^", "=") \
                or m.group("type") not in ("", "d", "x", "X", "o", "f", "F", "e", "E", "g", "G"):
            raise Unsupported(f"the format spec ':{spec}' is not supported", node,
                              "Use a width, a sign, zero padding and d/f/e/g/x, for example {x:8.2f}.")
        flags = (1 if m.group("align") == "<" else 0) | (2 if m.group("zero") else 0) | \
            (4 if m.group("sign") == "+" else 0) | (8 if m.group("sign") == " " else 0)
        return {"flags": flags, "width": int(m.group("width") or 0),
                "prec": None if m.group("prec") is None else int(m.group("prec")), "type": m.group("type")}

    def _text_spec(self, spec, node):
        m = self.SPEC_RE.match(spec)
        if not m or m.group("fill") not in (None, " ") or m.group("align") in ("^", "=") or m.group("sign") \
                or m.group("zero") or m.group("prec") or m.group("type") not in ("", "s"):
            raise Unsupported(f"the format spec ':{spec}' is not supported for text", node)
        return int(m.group("width") or 0), m.group("align") != ">"

    def _pad_text(self, emit, length, spec, node):
        width, left = self._text_spec(spec, node)
        pad = max(0, width - int(length))
        sp = self.put_text(" " * pad)
        return emit + sp if left else sp + emit

    def print_join(self, it, sep, text_only=False):
        """sep.join(it) or print(*it, sep=sep): the elements of it with sep between them."""
        k = self.new_tmp()
        first = f"py_first{k}"
        between = [f"if (!{first}) {{"] + ["    " + x for x in self.put_text(sep)] + ["}", f"{first} = 0;"]
        if isinstance(it, ast.Call) and isinstance(it.func, ast.Name) and it.func.id == "map" and \
                len(it.args) == 2 and isinstance(it.args[0], ast.Name) and it.args[0].id == "str":
            it = it.args[1]
        elif text_only and not isinstance(it, (ast.GeneratorExp, ast.ListComp)) and not is_str(self.typ(it)):
            raise Unsupported("join() of something that is not text", it, "Use ' '.join(map(str, numbers)).")
        if isinstance(it, (ast.GeneratorExp, ast.ListComp)):
            def on_elt(depth):
                ev, em = self.print_value(it.elt)
                return ev + between + em
            loop = self.comp_loop(it, on_elt)
            return [], [f"_Bool {first} = 1;"] + loop
        t = self.typ(it)
        if not is_list(t) or is_set(t):
            raise Unsupported(f"cannot print the elements of a {_tn(t)}", it)
        arr, ev = self.capture(lambda: self.list_name(it, "print"))
        one = self._put_scalar(f"{arr}[py_k{k}]", elem(t), None, it)
        return ev, [f"_Bool {first} = 1;", f"for (long long py_k{k} = 0; py_k{k} < {arr}__len; py_k{k}++) {{"] + \
            ["    " + x for x in between + one] + ["}"]

    PCT_RE = re.compile(r"%(?P<flags>[-+ 0]*)(?P<width>\d+)?(?:\.(?P<prec>\d+))?[hlL]?(?P<conv>[diouxXeEfFgGcrs%])")

    def print_percent(self, node):
        fmt = node.left.value
        vals = list(node.right.elts) if isinstance(node.right, ast.Tuple) else [node.right]
        ev, em, pos, vi = [], [], 0, 0
        for m in self.PCT_RE.finditer(fmt):
            em += self.put_text(fmt[pos:m.start()])
            pos = m.end()
            conv = m.group("conv")
            if conv == "%":
                em += self.put_text("%")
                continue
            if vi >= len(vals):
                raise Unsupported("not enough values for the % format", node)
            v = vals[vi]
            vi += 1
            flags = m.group("flags")
            align = "<" if "-" in flags else ""
            sign = "+" if "+" in flags else (" " if " " in flags else "")
            zero = "0" if "0" in flags and "-" not in flags else ""
            width = m.group("width") or ""
            prec = f".{m.group('prec')}" if m.group("prec") is not None else ""
            if conv in "sr":
                t = self.typ(v)
                if t in ("int", "float", "bool") and not width and not prec:
                    a, b = self.print_value(v)
                elif (is_str(t) or t == "char") and not prec and conv == "s":
                    a, b = self.print_value(v, f"{'<' if align else '>'}{width}" if width else None)
                else:
                    raise Unsupported(f"%{conv} with this value or width is not supported", node)
            elif conv == "c":
                a, b = self.print_value(v)
            else:
                t = self.typ(v)
                pyconv = {"i": "d", "u": "d"}.get(conv, conv)
                if pyconv in "dxXo" and t == "float":
                    v = ast.copy_location(ast.Call(func=ast.Name(id="int", ctx=ast.Load()), args=[v], keywords=[]), v)
                spec = f"{align}{sign}{zero}{width}{prec if pyconv not in 'dxXo' else ''}{pyconv}"
                a, b = self.print_value(v, spec)
            ev += a
            em += b
        if vi != len(vals):
            raise Unsupported("too many values for the % format", node)
        em += self.put_text(fmt[pos:])
        return ev, em

    def print_str_format(self, node):
        fmt = node.func.value.value
        if node.keywords:
            raise Unsupported("str.format() with keyword arguments", node)
        ev, em, auto = [], [], 0
        i, buf = 0, ""
        while i < len(fmt):
            ch = fmt[i]
            if ch in "{}" and fmt[i:i + 2] in ("{{", "}}"):
                buf += ch
                i += 2
                continue
            if ch == "}":
                raise Unsupported("single '}' in a format string", node)
            if ch != "{":
                buf += ch
                i += 1
                continue
            j = fmt.find("}", i)
            if j < 0:
                raise Unsupported("unclosed '{' in a format string", node)
            em += self.put_text(buf)
            buf = ""
            field = fmt[i + 1:j]
            name, _, spec = field.partition(":")
            if "!" in name:
                raise Unsupported("!r / !s in str.format() is not supported", node)
            if name == "":
                idx = auto
                auto += 1
            elif name.isdigit():
                idx = int(name)
            else:
                raise Unsupported("named fields in str.format() are not supported", node)
            if idx >= len(node.args):
                raise Unsupported("not enough arguments for str.format()", node)
            a, b = self.print_value(node.args[idx], spec or None)
            ev += a
            em += b
            i = j + 1
        em += self.put_text(buf)
        return ev, em

    def call_args(self, n, e, skip_self=False):
        ptypes, ret = self.mt.signature(n)
        fdef = self.mt.fdef(n)
        params = fdef.args.args[1:] if skip_self else fdef.args.args
        shown = n.split(".")[0] if n.endswith(".__init__") else py_defaults.shown_name(n)
        if len(e.args) != len(params) or e.keywords:
            raise Unsupported(f"call to '{shown}' must pass every argument positionally "
                              f"({len(params)} expected)", e)
        self.mt.require(n)
        args = []
        for a, p in zip(e.args, params):
            pt = ptypes[p.arg]
            if is_list(pt):
                arr = self.list_name(a, f"passing a list to {shown}()")
                args.append(f"{arr}, {arr}__len")
            elif is_mat(pt):
                m = self.mat_name(a)
                args.append(f"{m}, {m}__w, {m}__len")
            elif is_dict(pt):
                d = self.dict_name(a)
                args.append(f"{d}__k, {d}__v, &{d}__len")     # the length too: the function may add entries
            elif is_obj(pt):
                at = self.typ(a)
                if at != pt and at != "none":
                    raise Unsupported(f"argument '{ast.unparse(a)}' should be a {_tn(pt)}", e)
                args.append(self.expr(a)[0])
            else:
                args.append(self.conv(*self.expr(a), pt))
        return args

    def math_call(self, name, e):
        args = [self.conv(*self.expr(a), "float") for a in e.args]
        if name in ("sqrt", "log", "log10", "log2") and len(args) == 1:
            return f"py_m{name}({args[0]})"       # these raise ValueError outside their domain
        if name in MATH_F1 and len(args) == 1:
            return f"{name}({args[0]})"
        if name == "fabs":
            return f"py_fabs({args[0]})"
        if name in MATH_F2 and len(args) == 2:
            return f"{name}({args[0]}, {args[1]})"
        if name in MATH_INT1 and len(args) == 1:
            return f"((long long){name}({args[0]}))"
        if name == "isqrt":
            a, _ = self.expr(e.args[0])
            return f"py_isqrt({a})"
        if name in ("isnan", "isinf", "isfinite") and len(args) == 1:
            return {"isnan": f"({args[0]} != {args[0]})", "isinf": f"(py_fabs({args[0]}) == 1.0 / 0.0)",
                    "isfinite": f"(py_fabs({args[0]}) < 1.0 / 0.0)"}[name]
        if name == "gcd" and len(e.args) == 2:
            a, _ = self.expr(e.args[0])
            b, _ = self.expr(e.args[1])
            return f"py_gcd({a}, {b})"
        raise Unsupported(f"math.{name} with these arguments is not supported", e)

    # ================================================================ loops
    def loop_open(self, target, it, depth, declare):
        """Lines that open a loop over `it` binding `target`. -> (open_lines, n_closing_braces, inner_depth)."""
        k = self.new_tmp()
        p = "    " * depth

        def bind(tnode, code, t):
            if not isinstance(tnode, ast.Name):
                raise Unsupported("loop variable must be a name", tnode)
            n = cname(tnode.id)
            if is_num_list(t):          # a row of a matrix
                m = CELL.match(code)
                return self.row_bind(n, m.group(1), m.group(2), elem(t), declare)
            return f"{ctype_of(t)} {n} = {code};" if declare else f"{n} = {code};"

        if isinstance(it, ast.Call) and isinstance(it.func, ast.Attribute) and \
                it.func.attr in ("keys", "values", "items") and not it.args and is_dict(self.typ(it.func.value)):
            d = self.dict_name(it.func.value)
            kt, vt = dict_kv(self.typ(it.func.value))
            lines = [p + f"for (long long py_k{k} = 0; py_k{k} < {d}__len; py_k{k}++) {{"]
            if it.func.attr == "items":
                lines.append(p + "    " + bind(target.elts[0], f"{d}__k[py_k{k}]", kt))
                lines.append(p + "    " + bind(target.elts[1], f"{d}__v[py_k{k}]", vt))
            else:
                lines.append(p + "    " + bind(target, f"{d}__{'k' if it.func.attr == 'keys' else 'v'}[py_k{k}]",
                                                 kt if it.func.attr == "keys" else vt))
            return lines, 1, depth + 1
        if isinstance(it, (ast.Name, ast.Attribute)) and is_dict(self.typ(it)):
            d = self.dict_name(it)
            lines = [p + f"for (long long py_k{k} = 0; py_k{k} < {d}__len; py_k{k}++) {{",
                     p + "    " + bind(target, f"{d}__k[py_k{k}]", dict_kv(self.typ(it))[0])]
            return lines, 1, depth + 1
        if isinstance(it, ast.Call) and isinstance(it.func, ast.Name) and it.func.id == "range":
            args = it.args
            (vals, pre) = self.capture(lambda: [self.expr(a)[0] for a in args[:2]])
            if len(args) == 1:
                start, stop, step = "0LL", vals[0], 1
            elif len(args) in (2, 3):
                start, stop, step = vals[0], vals[1], 1
                if len(args) == 3:
                    try:
                        step = const_eval(args[2], self.mt.consts)
                    except Unsupported:     # a step that is only known when the program runs
                        (sc, st_), more = self.capture(lambda: self.expr(args[2]))
                        if st_ not in ("int", "bool"):
                            raise Unsupported("range() step must be an integer", it)
                        lines = _indent(pre + more, depth) + [
                            p + "{",
                            p + f"    long long py_start{k} = {start};",
                            p + f"    long long py_stop{k} = {stop};",
                            p + f"    long long py_step{k} = {sc};",
                            p + f"    if (py_step{k} == 0) PY_RAISE(4);   /* ValueError: range() arg 3 must not be zero */",
                            self.exc_check(p + "    "),
                            p + f"    for (long long py_k{k} = py_start{k}; py_step{k} > 0 ? py_k{k} < py_stop{k} : "
                                f"py_k{k} > py_stop{k}; py_k{k} += py_step{k}) {{",
                            p + "        " + bind(target, f"py_k{k}", "int")]
                        return lines, 2, depth + 2
                    if not isinstance(step, int) or step == 0:
                        raise Unsupported("range() step must be a non-zero integer", it)
            else:
                raise Unsupported("range() with wrong arguments", it)
            cmp = "<" if step > 0 else ">"
            lines = _indent(pre, depth) + [
                p + "{",
                p + f"    long long py_start{k} = {start};",
                p + f"    long long py_stop{k} = {stop};",
                p + f"    for (long long py_k{k} = py_start{k}; py_k{k} {cmp} py_stop{k}; py_k{k} += {step}) {{",
                p + "        " + bind(target, f"py_k{k}", "int")]
            return lines, 2, depth + 2
        if isinstance(it, ast.Call) and isinstance(it.func, ast.Name) and it.func.id == "enumerate":
            arr, pre = self.capture(lambda: self.list_name(it.args[0], "enumerate()"))
            start = "0"
            if len(it.args) > 1:
                start, _ = self.expr(it.args[1])
            i_t, v_t = target.elts
            et = self._iter_types(target, it)[-1][1]
            if isinstance(v_t, (ast.Tuple, ast.List)):
                lines = _indent(pre, depth) + [
                    p + f"for (long long py_k{k} = 0; py_k{k} < {arr}__len; py_k{k}++) {{",
                    p + "    " + bind(i_t, f"py_k{k} + {start}", "int")]
                return lines + self._open_pairs(v_t, f"py_k{k}", arr, et, p + "    ", bind), 1, depth + 1
            lines = _indent(pre, depth) + [
                p + f"for (long long py_k{k} = 0; py_k{k} < {arr}__len; py_k{k}++) {{",
                p + "    " + bind(i_t, f"py_k{k} + {start}", "int"),
                p + "    " + bind(v_t, f"{arr}[py_k{k}]", et)]
            return lines, 1, depth + 1
        if isinstance(it, ast.Call) and isinstance(it.func, ast.Name) and it.func.id == "zip":
            arrs, pre = self.capture(lambda: [self.list_name(a, "zip()") for a in it.args])
            cond = " && ".join(f"py_k{k} < {a}__len" for a in arrs)
            lines = _indent(pre, depth) + [p + f"for (long long py_k{k} = 0; {cond}; py_k{k}++) {{"]
            for tn, a, (_, et) in zip(target.elts, arrs, self._iter_types(target, it)):
                lines.append(p + "    " + bind(tn, f"{a}[py_k{k}]", et))
            return lines, 1, depth + 1
        if isinstance(it, ast.Call) and isinstance(it.func, ast.Name) and it.func.id == "reversed":
            arr, pre = self.capture(lambda: self.list_name(it.args[0], "reversed()"))
            et = self._iter_types(target, it)[0][1]
            lines = _indent(pre, depth) + [
                p + f"for (long long py_k{k} = {arr}__len - 1; py_k{k} >= 0; py_k{k}--) {{",
                p + "    " + bind(target, f"{arr}[py_k{k}]", et)]
            return lines, 1, depth + 1
        arr, pre = self.capture(lambda: self.list_name(it, "a for loop"))
        et = self._iter_types(target, it)[0][1]
        head = p + f"for (long long py_k{k} = 0; py_k{k} < {arr}__len; py_k{k}++) {{"
        if isinstance(target, (ast.Tuple, ast.List)):
            return _indent(pre, depth) + [head] + self._open_pairs(target, f"py_k{k}", arr, et, p + "    ", bind), 1, \
                depth + 1
        lines = _indent(pre, depth) + [head, p + "    " + bind(target, f"{arr}[py_k{k}]", et)]
        return lines, 1, depth + 1

    def comp_loop(self, node, on_elt):
        """Loops of a comprehension; on_elt(depth) gives the innermost lines. Relative indentation."""
        lines = []
        closers = []
        saved_env = dict(self.env)
        depth = 0
        try:
            for g in node.generators:
                if g.is_async:
                    raise Unsupported("async comprehension", node)
                binds = self._iter_types(g.target, g.iter)
                open_, n_close, inner = self.loop_open(g.target, g.iter, depth, declare=True)
                for nme, t in binds:
                    if t is None:
                        raise Unsupported("cannot work out the type of a comprehension variable", node)
                    self.env[nme] = t
                lines += open_
                for d in range(n_close):
                    closers.append("    " * (depth + d) + "}")
                depth = inner
                for c in g.ifs:
                    cc, pre = self.capture(lambda c=c: self.cond(c))
                    lines += _indent(pre, depth)
                    lines.append("    " * depth + f"if ({cc}) {{")
                    closers.append("    " * depth + "}")
                    depth += 1
            body, pre = self.capture(lambda: on_elt(depth))
            lines += _indent(pre, depth) + _indent(body, depth)
        finally:
            self.env = saved_env
        # close in reverse order of opening
        lines += list(reversed(closers))
        return lines

    # ================================================================ statements
    def ret_default(self):
        return "return;" if self.ret == "none" or is_list(self.ret) or is_mat(self.ret) else "return 0;"

    def exc_check(self, p):
        """Stop at a raised exception: jump to the enclosing except block, or return."""
        if self.try_stack:
            return p + f"if (py_exc) goto {self.try_stack[-1]};"
        return p + f"if (py_exc) {self.ret_default()}   /* an exception was raised: stop here */"

    def may_raise(self, lines):
        return bool(self.raise_re.search("\n".join(lines)))

    def emit(self):
        ptypes, ret = self.mt.sigs[self.qname]
        self.ret = ret
        lines = [self.mt.prototype(self.qname) + " {"]
        own = local_lists(self.f, ptypes)
        if any(own.values()) and ret == "none":
            raise Unsupported(f"'{self.f.name}' changes the length of a list it was given and returns nothing", self.f,
                              "Return the list as well: the checker compares what the functions return.")
        for n in own:
            c, et = cname(n), ctype_of(elem(ptypes[n]))
            lines += [f"    {et} {c}[PY_MAXLIST];   /* {n}: a copy, as the function changes it */",
                      f"    long long {c}__len = {c}__arg__len;",
                      f'    __CPROVER_assert({c}__len <= PY_MAXLIST, "python list grew past PY_MAXLIST");',
                      f"    for (long long py_i = 0; py_i < {c}__len; py_i++) {c}[py_i] = {c}__arg[py_i];"]
        locals_ = [n for n in self.env if n not in self.params and self.env[n] is not None
                   and n not in self.shared]
        if is_list(ret):
            lines.append(f"    {ctype_of(elem(ret))} __retv[PY_MAXLIST];")
            lines.append("    long long __retv__len = 0;")
        if is_mat(ret):
            lines += ["    " + d for d in mat_decls("__retv", ctype_of(ret[4:-1]), True)]
        kept = {st.targets[0].id for st in self.f.body if getattr(st, "keep_between_calls", False)}
        for n in locals_:
            t = self.env[n]
            if n in kept:       # a default value: Python makes it once and every call uses the same one
                lines += ["    static " + d for d in field_decls(cname(n), t)]
                lines.append(f"    static _Bool {cname(n)}__made;")
                continue
            if n in self.row_names:
                lines += [f"    {ctype_of(elem(t))} *{cname(n)} = 0;", f"    long long {cname(n)}__len = 0;"]
                continue
            for d in field_decls(cname(n), t):
                if d.endswith("__len;") or not (is_list(t) or is_dict(t) or is_mat(t)):
                    d = d[:-1] + " = 0;"
                lines.append("    " + d)
        body = list(self.f.body)
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                and isinstance(body[0].value.value, str):
            body = body[1:]
        lines += self.block(body, 1)
        if ret != "none" and not (body and isinstance(body[-1], (ast.Return, ast.Raise))):
            lines.append("    PY_RAISE(9);   /* the function can end without a return: Python returns None */")
            lines.append("    " + self.ret_default())
        lines.append("}")
        code = "\n".join(lines) + "\n"
        for n in self.params:       # a dict parameter shares its length with the caller's dict
            if is_dict(self.env[n]):
                code = re.sub(r"(?<!->)(?<!\.)\b%s__len\b" % re.escape(cname(n)), f"(*{cname(n)}__lenp)", code)
        return code

    def block(self, body, ind):
        out = []
        for st in body:
            out += self.stmt(st, ind)
        return out

    def stmt(self, st, ind):
        saved = self.pre
        self.pre = []
        try:
            lines = self._stmt(st, ind)
            pre = self.pre
        finally:
            self.pre = saved
        out = _indent(pre, ind) + lines
        simple = not isinstance(st, (ast.If, ast.For, ast.While, ast.Try, ast.Return, ast.Raise))
        if simple and self.may_raise(out):
            out.append(self.exc_check("    " * ind))
        return out

    def _stmt(self, st, ind):
        p = "    " * ind
        src = ast.unparse(st).splitlines()[0] if not isinstance(st, (ast.If, ast.For, ast.While, ast.Try)) else None
        cmt = f"  /* {src.replace('*/', '* /')} */" if src else ""
        if getattr(st, "keep_between_calls", False):
            st.keep_between_calls = False
            made = cname(st.targets[0].id) + "__made"
            try:
                return [p + f"if (!{made}) {{"] + self._stmt(st, ind + 1) + [p + f"    {made} = 1;", p + "}"]
            finally:
                st.keep_between_calls = True
        if isinstance(st, ast.Pass):
            return [p + ";"]
        if isinstance(st, ast.Break):
            return [p + "break;"]
        if isinstance(st, ast.Continue):
            return [p + "continue;"]
        if isinstance(st, ast.Return):
            if st.value is None or (isinstance(st.value, ast.Constant) and st.value.value is None):
                if is_obj(self.ret):
                    return [p + "return 0;" + cmt]
                if self.ret != "none":
                    return [p + "PY_RAISE(9);   /* returns None */", p + self.ret_default() + cmt]
                return [p + "return;"]
            if is_mat(self.ret):
                lines = [p + x for x in self.mat_assign("__retv", self.ret, st.value, st)]
                if self.try_stack and self.may_raise(self.pre + lines):
                    lines.append(self.exc_check(p))
                return lines + [p + x for x in self._mat_copy("__out", "__retv", self.new_tmp())[:-1]] + [
                    p + "*__out__len = __retv__len;", p + "return;" + cmt]
            if is_list(self.ret):
                lines = [p + x for x in self.list_assign("__retv", elem(self.ret), st.value, 0, st)]
                if is_set(self.ret):     # a set has no order: return it sorted so results can be compared
                    lines.append(p + f"{'py_fsort' if elem(self.ret) == 'float' else 'py_sort'}"
                                     f"(__retv, __retv__len, 0);   /* sets are compared sorted */")
                if self.try_stack and self.may_raise(self.pre + lines):
                    lines.append(self.exc_check(p))
                k = self.new_tmp()
                return lines + [
                    p + f"for (long long py_k{k} = 0; py_k{k} < __retv__len; py_k{k}++) __out[py_k{k}] = __retv[py_k{k}];",
                    p + "*__out__len = __retv__len;",
                    p + "return;" + cmt]
            c, t = self.expr(st.value)
            if is_obj(self.ret) and t != self.ret:
                raise Unsupported("returning different kinds of objects", st)
            if self.try_stack and self.may_raise(self.pre + [c]):     # inside try: an exception goes to except
                k = self.new_tmp()
                return [p + f"{{ {ctype_of(self.ret)} py_r{k} = {self.conv(c, t, self.ret)};",
                        self.exc_check(p + "  "), p + f"  return py_r{k}; }}" + cmt]
            return [p + f"return {self.conv(c, t, self.ret)};" + cmt]
        if isinstance(st, ast.Raise):
            return self.raise_stmt(st, p, cmt)
        if isinstance(st, ast.Try):
            return self.try_stmt(st, ind)
        if isinstance(st, ast.Assign):
            if len(st.targets) == 1 and isinstance(st.targets[0], ast.Tuple):
                return self.tuple_assign(st, ind, cmt)
            out = []
            for tg in st.targets:
                out += self.assign(tg, st.value, ind, st)
            if out:
                out[-1] += cmt
            return out
        if isinstance(st, ast.AnnAssign):
            if st.value is None:
                return []
            return self.assign(st.target, st.value, ind, st)
        if isinstance(st, ast.AugAssign):
            tgt = st.target
            if isinstance(tgt, ast.Name):
                load = ast.Name(id=tgt.id, ctx=ast.Load())
            elif isinstance(tgt, ast.Subscript):
                load = ast.Subscript(value=tgt.value, slice=tgt.slice, ctx=ast.Load())
            elif isinstance(tgt, ast.Attribute):
                load = ast.Attribute(value=tgt.value, attr=tgt.attr, ctx=ast.Load())
            else:
                raise Unsupported("this augmented assignment target is not supported", st)
            ast.copy_location(load, st)
            tt = self.typ(load)
            if tt is not None and is_list(tt) and isinstance(st.op, ast.Add):    # xs += ys  ==  xs.extend(ys)
                call = ast.copy_location(ast.Call(func=ast.Attribute(value=tgt, attr="extend", ctx=ast.Load()),
                                                  args=[st.value], keywords=[]), st)
                return self.method_stmt(call, ind, cmt, st)
            return self.assign(tgt, ast.copy_location(ast.BinOp(left=load, op=st.op, right=st.value), st),
                               ind, st, cmt)
        if isinstance(st, ast.If):
            c, pre = self.capture(lambda: self.cond(st.test))
            out = _indent(pre, ind)
            if self.may_raise(pre + [c]):
                k = self.new_tmp()
                out += [p + f"_Bool py_c{k} = {c};", self.exc_check(p)]
                c = f"py_c{k}"
            out.append(p + f"if ({c}) {{  /* if {ast.unparse(st.test)} */")
            out += self.block(st.body, ind + 1)
            if st.orelse:
                out.append(p + "} else {")
                out += self.block(st.orelse, ind + 1)
            out.append(p + "}")
            return out
        if isinstance(st, ast.While):
            if st.orelse:
                raise Unsupported("while ... else is not supported", st)
            c, pre = self.capture(lambda: self.cond(st.test))
            if pre or self.may_raise([c]):     # condition needs statements: re-evaluate them on every iteration
                k = self.new_tmp()
                out = [p + f"while (1) {{  /* while {ast.unparse(st.test)} */"]
                out += _indent(pre, ind + 1)
                out.append(p + f"    _Bool py_c{k} = {c};")
                if self.may_raise(pre + [c]):
                    out.append(self.exc_check(p + "    "))
                out.append(p + f"    if (!py_c{k}) break;")
            else:
                out = [p + f"while ({c}) {{  /* while {ast.unparse(st.test)} */"]
            out += self.block(st.body, ind + 1)
            out.append(p + "}")
            return out
        if isinstance(st, ast.For):
            if st.orelse:
                raise Unsupported("for ... else is not supported", st)
            open_, n_close, inner = self.loop_open(st.target, st.iter, ind, declare=False)
            out = [p + f"/* for {ast.unparse(st.target)} in {ast.unparse(st.iter)} */"] + open_
            out += self.block(st.body, inner)
            for d in range(n_close):
                out.append("    " * (inner - 1 - d) + "}")
            if self.may_raise(open_):
                out.append(self.exc_check(p))
            return out
        if isinstance(st, ast.Delete):
            out = []
            for tg in st.targets:
                out += self.delete(tg, p, st)
            return out
        if isinstance(st, ast.Expr):
            v = st.value
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                return []
            if isinstance(v, ast.Call) and isinstance(v.func, ast.Name) and v.func.id == "print":
                return self.print_stmt(v, p, cmt)
            if isinstance(v, ast.Call) and ((isinstance(v.func, ast.Name) and v.func.id in ("exit", "quit")) or (
                    isinstance(v.func, ast.Attribute) and v.func.attr == "exit" and
                    isinstance(v.func.value, ast.Name) and v.func.value.id == "sys")):
                if len(v.args) > 1 or v.keywords:
                    raise Unsupported("sys.exit() with more than one argument", st)
                code = "0"
                if v.args and not (isinstance(v.args[0], ast.Constant) and v.args[0].value is None):
                    c, t = self.expr(v.args[0])
                    if t not in ("int", "bool"):
                        raise Unsupported("sys.exit() with a message (only exit codes are supported)", st)
                    code = c
                return [p + f"py_exit_code = {code}; PY_RAISE(16);   /* SystemExit */" + cmt]
            if _is_pseudo(v, INPUT_LINE, INPUT_SPLIT, INPUT_REST):     # input() whose value is not used
                k = self.new_tmp()
                return [p + f"long long py_skip{k}[PY_MAXLIST]; long long py_skip{k}__len = 0;"] + \
                    self.list_assign(f"py_skip{k}", "int", v, ind, st)
            if isinstance(v, ast.Call) and isinstance(v.func, ast.Attribute):
                return self.method_stmt(v, ind, cmt, st)
            if isinstance(v, ast.Call) and isinstance(v.func, ast.Name) and v.func.id in self.mt.funcs:
                ptypes, ret = self.mt.signature(v.func.id)
                if is_list(ret):
                    k = self.new_tmp()
                    args = self.call_args(v.func.id, v) + [f"py_ign{k}", f"&py_ign{k}__len"]
                    return [p + f"{{ {ctype_of(elem(ret))} py_ign{k}[PY_MAXLIST]; long long py_ign{k}__len = 0;",
                            p + f"  {self.mt.symbol(v.func.id)}({', '.join(args)}); }}" + cmt]
                if is_mat(ret):
                    self.mat_name(v)
                    return [p + ";" + cmt]
                if ret == "none":
                    return [p + f"{self.mt.symbol(v.func.id)}({', '.join(self.call_args(v.func.id, v))});" + cmt]
                c, _ = self.expr(v)
                return [p + c + ";" + cmt]
            if isinstance(v, ast.Call) and isinstance(v.func, ast.Name) and v.func.id in self.mt.classes:
                c, _ = self.expr(v)
                return [p + c + ";" + cmt]
            raise Unsupported("expression statement with no effect", st)
        if isinstance(st, ast.Assert):
            return [p + f"if (!{self.cond(st.test)}) PY_RAISE(5);   /* AssertionError */" + cmt]
        if isinstance(st, ast.With):
            raise Unsupported("'with' blocks are not supported", st)
        raise Unsupported(f"statement '{type(st).__name__}' is not supported", st)

    # ---------------------------------------------------------------- exceptions
    def _exc_type_name(self, node):
        if node is None:
            return None
        if isinstance(node, ast.Call):
            node = node.func
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            return node.attr
        raise Unsupported(f"raise of '{ast.unparse(node)}' is not supported", node)

    def raise_stmt(self, st, p, cmt):
        if st.exc is None:
            if not self.caught:
                raise Unsupported("a bare 'raise' outside an except block", st)
            return [p + f"py_exc = {self.caught[-1]};   /* re-raise */", self.exc_check(p)]
        name = self._exc_type_name(st.exc)
        if name in self.mt.classes:
            raise Unsupported(f"raising a user-defined class '{name}' (raise a built-in exception such as "
                              f"ValueError instead)", st)
        code = exc_code(name)
        return [p + f"PY_RAISE({code});   /* raise {name} */" + cmt, self.exc_check(p)]

    def _handler_cond(self, h, var):
        if h.type is None:
            return "1"
        types = h.type.elts if isinstance(h.type, ast.Tuple) else [h.type]
        conds = []
        for tnode in types:
            name = self._exc_type_name(tnode)
            if name == "BaseException":
                return "1"
            if name == "Exception":             # everything except sys.exit()
                conds.append(f"({var} != 16)")
                continue
            names = {name} | EXC_PARENTS.get(name, set())
            conds += [f"{var} == {exc_code(n)}" for n in sorted(names)]
        return "(" + " || ".join(conds) + ")"

    def try_stmt(self, st, ind):
        p = "    " * ind
        if st.finalbody:
            raise Unsupported("try ... finally is not supported", st)
        k = self.new_tmp()
        lbl, end = f"py_except{k}", f"py_endtry{k}"
        out = [p + "/* try: */"]
        self.try_stack.append(lbl)
        try:
            out += self.block(st.body, ind)
        finally:
            self.try_stack.pop()
        if st.orelse:
            out.append(p + "/* else: (no exception) */")
            out += self.block(st.orelse, ind)
        out += [p + f"goto {end};", p + f"{lbl}: ;", p + "{", p + f"    int py_caught{k} = py_exc;"]
        first = True
        for h in st.handlers:
            c = self._handler_cond(h, f"py_caught{k}")
            kw = "if" if first else "} else if"
            first = False
            out.append(p + f"    {kw} ({c}) {{  /* except {ast.unparse(h.type) if h.type else ''} */")
            out.append(p + "        py_exc = 0;")
            self.caught.append(f"py_caught{k}")
            try:
                out += self.block(h.body, ind + 2)
            finally:
                self.caught.pop()
        out.append(p + "    }")
        out.append(p + "}")
        out.append(self.exc_check(p))
        out.append(p + f"{end}: ;")
        return out

    def delete(self, tg, p, st):
        if not isinstance(tg, ast.Subscript) or isinstance(tg.slice, ast.Slice):
            raise Unsupported("only 'del d[key]' and 'del xs[i]' are supported", st)
        bt = self.typ(tg.value)
        k = self.new_tmp()
        if is_dict(bt):
            d = self.dict_name(tg.value)
            key, _ = self.expr(tg.slice)
            vdel = "py_fdel_at" if dict_kv(bt)[1] == "float" else "py_del_at"
            return [p + f"{{ long long py_i{k} = py_find({d}__k, {d}__len, {key});",
                    p + f"  if (py_i{k} < 0) PY_RAISE(3);   /* KeyError */",
                    p + f"  else {{ py_del_at({d}__k, &{d}__len, py_i{k}); {d}__len++; "
                        f"{vdel}({d}__v, &{d}__len, py_i{k}); }} }}"]
        arr = self.storage(tg.value)
        if arr is None or is_set(bt) or is_str(bt):
            raise Unsupported("'del' on this value is not supported", st)
        if isinstance(tg.value, ast.Name) and tg.value.id in self.params and \
                tg.value.id not in local_lists(self.f, self.mt.sigs[self.qname][0]):
            raise Unsupported("'del' on a list parameter is not supported", st)
        i, _ = self.expr(tg.slice)
        fn = "py_fdel_at" if elem(bt) == "float" else "py_del_at"
        return [p + f"{{ long long py_i{k} = py_idx({i}, {arr}__len);",
                p + f"  if (!py_exc) {fn}({arr}, &{arr}__len, py_i{k}); }}"]

    # ---------------------------------------------------------------- methods used as statements
    def method_stmt(self, v, ind, cmt, st):
        p = "    " * ind
        m = v.func.attr
        recv = v.func.value
        rt = self.typ(recv)
        if rt is not None and is_obj(rt):
            ci = self.mt.cls(obj_class(rt), v)
            ret = self.mt.signature(f"{obj_class(rt)}.{m}")[1] if m in ci.methods else None
            if ret is not None and is_list(ret):
                k = self.new_tmp()
                return [p + f"{{ {ctype_of(elem(ret))} py_ign{k}[PY_MAXLIST]; long long py_ign{k}__len = 0;",
                        p + "  " + self.method_call(v, [f"py_ign{k}", f"&py_ign{k}__len"]) + "; }" + cmt]
            return [p + self.method_call(v) + ";" + cmt]
        if rt is not None and is_dict(rt):
            d = self.dict_name(recv)
            if m == "clear":
                return [p + f"{d}__len = 0;" + cmt]
            if m == "pop":
                return [p + self.call(v, dict_kv(rt)[1]) + ";" + cmt]
            if m in ("move_to_end", "popitem"):
                return [p + x for x in self.ordered(d, dict_kv(rt)[1], v, st)]
            raise Unsupported(f"dict method '{m}' is not supported", st)
        if is_mat(rt):
            return [p + x for x in self.mat_method(v, st)]
        if (self.is_row(recv) or (isinstance(recv, ast.Name) and recv.id in self.row_names)) and \
                m not in ("reverse", "sort") and not getattr(st, "row_done", False):
            if not (m in ("append", "pop", "insert") and self.is_row(recv)):
                raise Unsupported(f"{m}() on a row of a matrix is not supported", st)
            st.row_done = True          # the length of the row changes: write it back afterwards
            try:
                lines = self.method_stmt(v, ind, cmt, st)
            finally:
                st.row_done = False
            row = self.row_target
            room = [] if m == "pop" else [p + f"PY_ROOM({row}__len + 1);"]
            return room + lines + [p + f"{self.row_home[row]} = {row}__len;"]
        arr = self.storage(recv)
        self.row_target = arr
        if arr is None:
            raise Unsupported(f"method call '{ast.unparse(v)}' as a statement", st)
        et = elem(rt)
        is_param = isinstance(recv, ast.Name) and recv.id in self.params and \
            recv.id not in local_lists(self.f, self.mt.sigs[self.qname][0])
        fl = "f" if et == "float" else ""
        grow = p + f"__CPROVER_assert({arr}__len < PY_MAXLIST, \"python list grew past PY_MAXLIST\");"
        if is_param and m in ("append", "extend", "pop", "clear", "insert", "add", "discard", "remove", "update"):
            raise Unsupported(f"{m}() on a list/set parameter is not supported (it would change the caller's list)",
                              st, "Copy the parameter first (ys = list(xs)) and change the copy.")
        if is_set(rt):
            if m == "add" and len(v.args) == 1:
                c, t = self.expr(v.args[0])
                k = self.new_tmp()
                return [p + f"{{ {ctype_of(et)} py_x{k} = {self.conv(c, t, et)};",
                        p + f"  if (!py_{fl}contains({arr}, {arr}__len, py_x{k})) {{",
                        "  " + grow, p + f"    {arr}[{arr}__len++] = py_x{k}; }} }}" + cmt]
            if m in ("discard", "remove") and len(v.args) == 1:
                c, t = self.expr(v.args[0])
                if fl:
                    raise Unsupported("removing from a set of floats is not supported", st)
                k = self.new_tmp()
                miss = "PY_RAISE(3);   /* KeyError */" if m == "remove" else ";"
                return [p + f"{{ long long py_i{k} = py_find({arr}, {arr}__len, {c});",
                        p + f"  if (py_i{k} < 0) {miss} else py_del_at({arr}, &{arr}__len, py_i{k}); }}" + cmt]
            if m == "update" and len(v.args) == 1:
                src = self.list_name(v.args[0], "update()")
                k = self.new_tmp()
                return [p + f"for (long long py_k{k} = 0, py_n{k} = {src}__len; py_k{k} < py_n{k}; py_k{k}++) {{",
                        p + f"    if (py_{fl}contains({arr}, {arr}__len, {src}[py_k{k}])) continue;",
                        "  " + grow, p + f"    {arr}[{arr}__len++] = {src}[py_k{k}];", p + "}" + cmt]
            if m == "clear":
                return [p + f"{arr}__len = 0;" + cmt]
            raise Unsupported(f"set method '{m}' is not supported", st)
        if m == "append" and len(v.args) == 1:
            c, t = self.expr(v.args[0])
            return [grow, p + f"{arr}[{arr}__len++] = {self.conv(c, t, et)};" + cmt]
        if m == "extend" and len(v.args) == 1:
            src = self.list_name(v.args[0], "extend()")
            k = self.new_tmp()
            return [p + f"for (long long py_k{k} = 0, py_n{k} = {src}__len; py_k{k} < py_n{k}; py_k{k}++) {{",
                    "  " + grow,
                    p + f"    {arr}[{arr}__len++] = {src}[py_k{k}];",
                    p + "}" + cmt]
        if m == "pop":
            return [p + self.call(v, et) + ";" + cmt]
        if m == "remove" and len(v.args) == 1:
            if fl:
                raise Unsupported("remove() on a list of floats is not supported", st)
            x, _ = self.expr(v.args[0])
            k = self.new_tmp()
            return [p + f"{{ long long py_i{k} = py_index({arr}, {arr}__len, {x});   /* ValueError if missing */",
                    p + f"  if (!py_exc) py_del_at({arr}, &{arr}__len, py_i{k}); }}" + cmt]
        if m == "sort":
            rev = self._reverse_kw(v)
            return [p + f"py_{fl}sort({arr}, {arr}__len, {rev});" + cmt]
        if m == "reverse":
            k = self.new_tmp()
            return [p + f"for (long long py_k{k} = 0; py_k{k} < {arr}__len / 2; py_k{k}++) {{",
                    p + f"    {ctype_of(et)} py_t{k} = {arr}[py_k{k}];",
                    p + f"    {arr}[py_k{k}] = {arr}[{arr}__len - 1 - py_k{k}];",
                    p + f"    {arr}[{arr}__len - 1 - py_k{k}] = py_t{k};",
                    p + "}" + cmt]
        if m == "clear":
            return [p + f"{arr}__len = 0;" + cmt]
        if m == "insert" and len(v.args) == 2:
            i, _ = self.expr(v.args[0])
            x, tx = self.expr(v.args[1])
            k = self.new_tmp()
            return [grow,
                    p + f"{{ long long py_i{k} = py_slice_at({i}, {arr}__len);",
                    p + f"  for (long long py_k{k} = {arr}__len; py_k{k} > py_i{k}; py_k{k}--) {arr}[py_k{k}] = {arr}[py_k{k} - 1];",
                    p + f"  {arr}[py_i{k}] = {self.conv(x, tx, et)}; {arr}__len++; }}" + cmt]
        raise Unsupported(f"method '{m}' is not supported", st)

    def ordered(self, d, vt, call, st):
        """OrderedDict.move_to_end(key, last) and popitem(last) (dict.popitem() takes the last entry too)."""
        m = call.func.attr
        last = call.args[1 if m == "move_to_end" else 0] if len(call.args) > (1 if m == "move_to_end" else 0) \
            else next((kw.value for kw in call.keywords if kw.arg == "last"), ast.Constant(True))
        if not (isinstance(last, ast.Constant) and isinstance(last.value, bool)):
            raise Unsupported(f"{m}(): 'last' must be True or False", st)
        vc = store_ctype(vt)
        dl = "py_fdel_at" if vt == "float" else "py_del_at"
        k = self.new_tmp()
        if m == "popitem":
            if last.value:
                return [f"if ({d}__len == 0) PY_RAISE(3); else {d}__len--;   /* popitem(): KeyError if empty */"]
            return [f"if ({d}__len == 0) PY_RAISE(3);",
                    f"else {{ py_del_at({d}__k, &{d}__len, 0); {d}__len++; {dl}({d}__v, &{d}__len, 0); }}"]
        key, _ = self.expr(call.args[0])
        out = [f"{{ long long py_i{k} = py_find({d}__k, {d}__len, {key});",
               f"  if (py_i{k} < 0) PY_RAISE(3);   /* KeyError */",
               f"  else {{ long long py_kk{k} = {d}__k[py_i{k}]; {vc} py_vv{k} = {d}__v[py_i{k}];",
               f"    py_del_at({d}__k, &{d}__len, py_i{k}); {d}__len++; {dl}({d}__v, &{d}__len, py_i{k});"]
        if last.value:
            out.append(f"    {d}__k[{d}__len] = py_kk{k}; {d}__v[{d}__len] = py_vv{k}; {d}__len++; }} }}")
        else:
            out += [f"    for (long long py_j{k} = {d}__len; py_j{k} > 0; py_j{k}--) {{ {d}__k[py_j{k}] = {d}__k[py_j{k} - 1]; "
                    f"{d}__v[py_j{k}] = {d}__v[py_j{k} - 1]; }}",
                    f"    {d}__k[0] = py_kk{k}; {d}__v[0] = py_vv{k}; {d}__len++; }} }}"]
        return out

    def _reverse_kw(self, call):
        for kw in call.keywords:
            if kw.arg == "reverse":
                return self.cond(kw.value)
            raise Unsupported(f"keyword argument '{kw.arg}' (e.g. key=) is not supported", call)
        return "0"

    # ---------------------------------------------------------------- assignment
    def assign(self, tgt, value, ind, st, cmt=""):
        p = "    " * ind
        if isinstance(tgt, ast.Subscript):
            if isinstance(tgt.slice, ast.Slice):
                raise Unsupported("slice assignment", st)
            bt = self.typ(tgt.value)
            if is_mat(bt):
                base = self.mat_name(tgt.value)
                i, _ = self.expr(tgt.slice)
                k = self.new_tmp()
                return [p + f"{{ long long py_ri{k} = py_idx({i}, {base}__len);"] + \
                    [p + "  " + x for x in self._put_row(base, bt, f"py_ri{k}", value, st)] + [p + "}" + cmt]
            if is_dict(bt):
                d = self.dict_name(tgt.value)
                kt, vt = dict_kv(bt)
                key, _ = self.expr(tgt.slice)
                c, t = self.expr(value)
                out = [p + x for x in self._dict_put(d, key, self.conv(c, t, vt), vt)]
                out[-1] += cmt
                return out
            if is_str(bt):
                raise Unsupported("strings cannot be changed (str is immutable in Python)", st,
                                  "Build a new string, or use a list of characters.")
            et = elem(bt)
            c, t = self.expr(value)
            if (et == "char") != (t == "char"):
                raise Unsupported("storing a non-character into a str / a character into a list", st)
            k = self.new_tmp()
            first = p + f"{{ {ctype_of(et)} py_v{k} = {self.conv(c, t, et)};"   # Python evaluates the value first
            lhs = self.subscript(tgt)
            return [first, p + f"  {lhs} = py_v{k}; }}" + cmt]
        if isinstance(tgt, ast.Attribute):
            tt = self.typ(tgt)
            lhs = self.field(tgt)
            if is_list(tt):
                return [p + f"/* {ast.unparse(st).splitlines()[0]} */"] + \
                    [p + x for x in self.list_assign(lhs, elem(tt), value, 0, st)]
            if is_dict(tt):
                return [p + f"/* {ast.unparse(st).splitlines()[0]} */"] + \
                    [p + x for x in self.dict_assign(lhs, tt, value, st)]
            c, t = self.expr(value)
            return [p + f"{lhs} = {self.conv(c, t, tt)};" + cmt]
        if not isinstance(tgt, ast.Name):
            raise Unsupported("assignment target must be a variable, list element, dict entry or attribute", st)
        name = cname(tgt.id)
        tt = self.env.get(tgt.id)
        if is_mat(tt):
            if tgt.id in self.params:
                raise Unsupported("re-binding a list/str/dict parameter is not supported", st)
            return [p + f"/* {ast.unparse(st).splitlines()[0]} */"] + \
                [p + x for x in self.mat_assign(name, tt, value, st)]
        if tgt.id in self.row_names:
            row = self.row_pointer(value)
            return [p + f"{name} = {row}; {name}__len = {row}__len;" + cmt]
        if is_list(tt) or is_dict(tt):
            if tgt.id in self.params and tgt.id not in local_lists(self.f, self.mt.sigs[self.qname][0]):
                raise Unsupported("re-binding a list/str/dict parameter is not supported", st)
            body = self.list_assign(name, elem(tt), value, 0, st) if is_list(tt) else \
                self.dict_assign(name, tt, value, st)
            return [p + f"/* {ast.unparse(st).splitlines()[0]} */"] + [p + x for x in body]
        c, t = self.expr(value)
        return [p + f"{name} = {self.conv(c, t, tt)};" + cmt]

    def _dict_put(self, d, key, val, vt):
        k = self.new_tmp()
        return [f"{{ long long py_key{k} = {key}; {store_ctype(vt)} py_val{k} = {val};",
                f"  long long py_i{k} = py_find({d}__k, {d}__len, py_key{k});",
                f"  if (py_i{k} < 0) {{",
                f"    __CPROVER_assert({d}__len < PY_MAXLIST, \"python list grew past PY_MAXLIST\");",
                f"    py_i{k} = {d}__len; {d}__len = {d}__len + 1; {d}__k[py_i{k}] = py_key{k};",
                f"  }}",
                f"  {d}__v[py_i{k}] = py_val{k}; }}"]

    def dict_assign(self, d, t, value, st):
        """Lines (relative indent) that store the dict `value` into the arrays d__k / d__v / d__len."""
        kt, vt = dict_kv(t)
        if isinstance(value, ast.Dict):
            out = []
            vals = []
            for kn, vn in zip(value.keys, value.values):
                kc, _ = self.expr(kn)
                vc, vtt = self.expr(vn)
                vals.append((kc, self.conv(vc, vtt, vt)))
            if any(d + "__" in kc or d + "__" in vc for kc, vc in vals):
                raise Unsupported("a dict literal that refers to the dict it replaces", st)
            out.append(f"{d}__len = 0;")
            for kc, vc in vals:
                out += self._dict_put(d, kc, vc, vt)
            return out
        if isinstance(value, ast.DictComp):
            k = self.new_tmp()
            tmp = f"py_dc{k}"
            out = [f"long long {tmp}__k[PY_MAXLIST]; {store_ctype(vt)} {tmp}__v[PY_MAXLIST]; "
                   f"long long {tmp}__len = 0;"]

            def on_elt(depth):
                kc, _ = self.expr(value.key)
                vc, vtt = self.expr(value.value)
                return self._dict_put(tmp, kc, self.conv(vc, vtt, vt), vt)
            out += self.comp_loop(value, on_elt)
            return out + self._dict_copy(d, tmp)
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == "dict":
            if not value.args:
                return [f"{d}__len = 0;"]
            return self._dict_copy(d, self.dict_name(value.args[0]))
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and value.func.attr == "copy":
            return self._dict_copy(d, self.dict_name(value.func.value))
        if isinstance(value, (ast.Name, ast.Attribute)):
            return self._dict_copy(d, self.dict_name(value))
        raise Unsupported(f"this way of building a dict is not supported: {ast.unparse(value)}", st)

    def _dict_copy(self, d, src):
        if d == src:
            return []
        k = self.new_tmp()
        return [f"for (long long py_k{k} = 0; py_k{k} < {src}__len; py_k{k}++) {{ "
                f"{d}__k[py_k{k}] = {src}__k[py_k{k}]; {d}__v[py_k{k}] = {src}__v[py_k{k}]; }}",
                f"{d}__len = {src}__len;"]

    def list_assign(self, name, et, value, ind, st):
        """Lines (relative indent) that store the list/str/set `value` into array `name` (+ name__len)."""
        out = self._list_assign(name, et, value, ind, st)
        vt = self.typ(value)
        if vt is not None and is_set(vt):
            out.append("    " * ind + f"{'py_fdedup' if et == 'float' else 'py_dedup'}({name}, &{name}__len);"
                                       f"   /* a set keeps one copy of each value */")
        return out

    def _trim(self, name, m, s, args, p, k, st):
        """s.strip(chars), lstrip, rstrip, removeprefix(x), removesuffix(x) into name."""
        src = self.list_name(s, m)
        lo, hi = f"py_lo{k}", f"py_hi{k}"
        out = [p + f"long long {lo} = 0, {hi} = {src}__len;"]
        if m in ("strip", "lstrip", "rstrip"):
            if args and not (isinstance(args[0], ast.Constant) and (args[0].value is None or
                                                                   isinstance(args[0].value, str))):
                raise Unsupported(f"{m}() needs a constant string of characters", st)
            chars = args[0].value if args and args[0].value is not None else " \t\n\r\x0b\x0c"
            if m != "rstrip":
                out.append(p + f"while ({lo} < {hi} && {self._in_literal(f'{src}[{lo}]', chars, False)}) {lo}++;")
            if m != "lstrip":
                out.append(p + f"while ({hi} > {lo} && {self._in_literal(f'{src}[{hi} - 1]', chars, False)}) {hi}--;")
        else:
            if len(args) != 1:
                raise Unsupported(f"{m}() needs one argument", st)
            x = self.list_name(args[0], m)
            if m == "removeprefix":
                out += [p + f"if ({x}__len <= {src}__len) {{ _Bool py_ok{k} = 1;",
                        p + f"    for (long long py_j{k} = 0; py_j{k} < {x}__len; py_j{k}++) if ({src}[py_j{k}] != {x}[py_j{k}]) py_ok{k} = 0;",
                        p + f"    if (py_ok{k}) {lo} = {x}__len; }}"]
            else:
                out += [p + f"if ({x}__len <= {src}__len) {{ _Bool py_ok{k} = 1;",
                        p + f"    for (long long py_j{k} = 0; py_j{k} < {x}__len; py_j{k}++) "
                            f"if ({src}[{src}__len - {x}__len + py_j{k}] != {x}[py_j{k}]) py_ok{k} = 0;",
                        p + f"    if (py_ok{k}) {hi} = {src}__len - {x}__len; }}"]
        j = self.new_tmp()
        return out + [p + f"long long py_t{k}[PY_MAXLIST];",
                      p + f"for (long long py_k{j} = {lo}; py_k{j} < {hi}; py_k{j}++) py_t{k}[py_k{j} - {lo}] = {src}[py_k{j}];",
                      p + f"for (long long py_k{j} = 0; py_k{j} < {hi} - {lo}; py_k{j}++) {name}[py_k{j}] = py_t{k}[py_k{j}];",
                      p + f"{name}__len = {hi} - {lo};"]

    def _set_op(self, name, et, value, ind, st):
        """a | b, a & b, a - b, a ^ b (and the method forms) on sets."""
        p = "    " * ind
        ops = {"union": ast.BitOr(), "intersection": ast.BitAnd(), "difference": ast.Sub(),
               "symmetric_difference": ast.BitXor()}
        if isinstance(value, ast.Call):
            op, left, right = ops[value.func.attr], value.func.value, value.args[0]
        else:
            op, left, right = value.op, value.left, value.right
        a = self.list_name(left, "a set operation")
        b = self.list_name(right, "a set operation")
        fl = "f" if et == "float" else ""
        k = self.new_tmp()
        tmp = f"py_so{k}"
        out = [p + f"{ctype_of(et)} {tmp}[PY_MAXLIST];", p + f"long long {tmp}__len = 0;"]
        cap = p + f"    __CPROVER_assert({tmp}__len < PY_MAXLIST, \"python list grew past PY_MAXLIST\");"

        def take(src, other, keep_if_in):
            j = self.new_tmp()
            test = f"py_{fl}contains({other}, {other}__len, {src}[py_k{j}])"
            test = test if keep_if_in else f"!{test}"
            return [p + f"for (long long py_k{j} = 0; py_k{j} < {src}__len; py_k{j}++) if ({test}) {{",
                    cap, p + f"    {tmp}[{tmp}__len++] = {src}[py_k{j}]; }}"]

        def take_all(src):
            j = self.new_tmp()
            return [p + f"for (long long py_k{j} = 0; py_k{j} < {src}__len; py_k{j}++) {{",
                    cap, p + f"    {tmp}[{tmp}__len++] = {src}[py_k{j}]; }}"]
        if isinstance(op, ast.BitOr):
            out += take_all(a) + take(b, a, False)
        elif isinstance(op, ast.BitAnd):
            out += take(a, b, True)
        elif isinstance(op, ast.Sub):
            out += take(a, b, False)
        else:
            out += take(a, b, False) + take(b, a, False)
        j = self.new_tmp()
        return out + [p + f"for (long long py_k{j} = 0; py_k{j} < {tmp}__len; py_k{j}++) "
                          f"{name}[py_k{j}] = {tmp}[py_k{j}];",
                      p + f"{name}__len = {tmp}__len;"]

    def _list_assign(self, name, et, value, ind, st):
        p = "    " * ind
        cap = f'__CPROVER_assert({{n}} <= PY_MAXLIST, "python list grew past PY_MAXLIST");'
        k = self.new_tmp()
        vt = self.typ(value)
        # literals
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            if len(value.value) > self.mt.maxlist:
                raise Unsupported(f"string literal longer than the max list size ({self.mt.maxlist})", st)
            out = [p + f"{name}[{i}] = {chlit(ch)};" for i, ch in enumerate(value.value)]
            return out + [p + f"{name}__len = {len(value.value)};"]
        if isinstance(value, (ast.List, ast.Tuple, ast.Set)):
            if len(value.elts) > self.mt.maxlist:
                raise Unsupported("list/tuple/set literal longer than the max list size", st)
            out = []
            vals = []
            for v in value.elts:
                c, t = self.expr(v)
                vals.append(self.conv(c, t, et))
            if any(v_ for v_ in vals) and name in " ".join(vals):
                # the new list refers to the old one: build in a temporary first
                out.append(p + f"{ctype_of(et)} py_lt{k}[{max(1, len(vals))}];")
                out += [p + f"py_lt{k}[{i}] = {v};" for i, v in enumerate(vals)]
                out += [p + f"{name}[{i}] = py_lt{k}[{i}];" for i in range(len(vals))]
            else:
                out += [p + f"{name}[{i}] = {v};" for i, v in enumerate(vals)]
            return out + [p + f"{name}__len = {len(vals)};"]
        # set operations
        if isinstance(value, ast.BinOp) and is_set(vt):
            return self._set_op(name, et, value, ind, st)
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and is_set(vt) and \
                value.func.attr in ("union", "intersection", "difference", "symmetric_difference"):
            if len(value.args) != 1:
                raise Unsupported(f"set.{value.func.attr}() with several arguments", st)
            return self._set_op(name, et, value, ind, st)
        # divmod(a, b) -> (a // b, a % b)
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == "divmod":
            a, ta = self.expr(value.args[0])
            b, tb = self.expr(value.args[1])
            if "float" in (ta, tb):
                raise Unsupported("divmod() on floats is not supported", st)
            return [p + f"{name}[0] = py_floordiv({a}, {b});", p + f"{name}[1] = py_mod({a}, {b});",
                    p + f"{name}__len = 2;"]
        # a line of standard input as text
        if _is_pseudo(value, INPUT_LINE):
            out = [p + x for x in self.print_parts([value.args[0]], "", "")] if value.args else []
            if getattr(self.mt, "text_io", False):
                return out + [p + f"{name}__len = equiv_read_text_line(EQUIV_SIDE, {name}, PY_MAXLIST);",
                              p + f"if ({name}__len < 0) {{ {name}__len = 0; PY_RAISE(15); }}   /* EOFError */"]
            return out + [p + f"long long py_ln{k}[PY_MAXLIST];",
                          p + f"long long py_ln{k}__len = equiv_read_line(EQUIV_SIDE, py_ln{k}, PY_MAXLIST);",
                          p + f"if (py_ln{k}__len < 0) {{ py_ln{k}__len = 0; PY_RAISE(15); }}   /* EOFError */",
                          p + f"py_line_text(py_ln{k}, py_ln{k}__len, {name}, &{name}__len);"]
        # reading numbers from standard input
        if _is_pseudo(value, INPUT_SPLIT, INPUT_REST):
            out = []
            if value.args:
                out += [p + x for x in self.print_parts([value.args[0]], "", "")]
            fn = "equiv_read_line" if value.func.id == INPUT_SPLIT else "equiv_read_rest"
            # -1: no more input (EOFError); -2: a word that is not a whole number (ValueError)
            bad = [p + f"if ({name}__len == -2) {{ {name}__len = 0; equiv_line_check(EQUIV_SIDE, 0); "
                       f"PY_RAISE(4); }}   /* ValueError */"]
            eof = [p + f"if ({name}__len == -1) {{ {name}__len = 0; PY_RAISE(15); }}   /* EOFError */"]
            cap = [p + f'__CPROVER_assert({name}__len <= PY_MAXLIST, "python list grew past PY_MAXLIST");']
            if et == "int":
                return out + [p + f"{name}__len = {fn}(EQUIV_SIDE, {name}, PY_MAXLIST);"] + eof + bad + cap
            if getattr(self.mt, "text_io", False):
                raise Unsupported("reading several decimal numbers from one line of text input", st,
                                  "Read each number with float(input()) on its own line, or use whole numbers.")
            return out + [p + f"long long py_rd{k}[PY_MAXLIST];",
                          p + f"long long py_rd{k}__len = {fn}(EQUIV_SIDE, py_rd{k}, PY_MAXLIST);",
                          p + f"if (py_rd{k}__len == -1) {{ py_rd{k}__len = 0; PY_RAISE(15); }}   /* EOFError */",
                          p + f"if (py_rd{k}__len == -2) {{ py_rd{k}__len = 0; equiv_line_check(EQUIV_SIDE, 0); "
                              f"PY_RAISE(4); }}",
                          p + f"for (long long py_k{k} = 0; py_k{k} < py_rd{k}__len; py_k{k}++) "
                              f"{name}[py_k{k}] = {self.conv(f'py_rd{k}[py_k{k}]', 'int', et)};",
                          p + f"{name}__len = py_rd{k}__len;"]
        # str(x)
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == "str" and \
                len(value.args) == 1:
            at = self.typ(value.args[0])
            if at in ("int", "bool"):
                if at == "bool":
                    raise Unsupported("str() of a bool is only supported inside print()", st)
                c, _ = self.expr(value.args[0])
                return [p + f"py_itoa({c}, {name}, &{name}__len);"]
            if at == "char":
                c, _ = self.expr(value.args[0])
                return [p + f"{name}[0] = {c};", p + f"{name}__len = 1;"]
            if is_str(at):
                return self._copy_from(name, value.args[0], p, k)
            raise Unsupported(f"str() of a {_tn(at)} is only supported inside print()", st)
        # empty constructors
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and \
                value.func.id in ("set", "frozenset", "tuple", "list") and not value.args:
            return [p + f"{name}__len = 0;"]
        # [x] * n
        if isinstance(value, ast.BinOp) and isinstance(value.op, ast.Mult):
            lst, cnt = (value.left, value.right) if isinstance(value.left, (ast.List, ast.Tuple)) \
                else (value.right, value.left)
            if not isinstance(lst, (ast.List, ast.Tuple)) or len(lst.elts) != 1:
                raise Unsupported("only [x] * n list creation is supported", st)
            c, t = self.expr(lst.elts[0])
            n, _ = self.expr(cnt)
            return [p + "{",
                    p + f"    long long py_n{k} = {n};",
                    p + f"    if (py_n{k} < 0) py_n{k} = 0;",
                    p + "    " + cap.format(n=f"py_n{k}"),
                    p + f"    for (long long py_k{k} = 0; py_k{k} < py_n{k}; py_k{k}++) {name}[py_k{k}] = {self.conv(c, t, et)};",
                    p + f"    {name}__len = py_n{k};",
                    p + "}"]
        # concatenation a + b (+ single characters)
        if isinstance(value, ast.BinOp) and isinstance(value.op, ast.Add):
            parts = []

            def flat(x):
                if isinstance(x, ast.BinOp) and isinstance(x.op, ast.Add) and is_list(self.typ(x)):
                    flat(x.left)
                    flat(x.right)
                else:
                    parts.append(x)
            flat(value)
            out = [p + f"{ctype_of(et)} py_cat{k}[PY_MAXLIST];", p + f"long long py_cat{k}__len = 0;"]
            for part in parts:
                pt = self.typ(part)
                if is_list(pt):
                    src = self.list_name(part, "concatenation")
                    j = self.new_tmp()
                    out += [p + f"for (long long py_k{j} = 0; py_k{j} < {src}__len; py_k{j}++) {{",
                            p + "    " + cap.format(n=f"py_cat{k}__len + 1"),
                            p + f"    py_cat{k}[py_cat{k}__len++] = {src}[py_k{j}];",
                            p + "}"]
                else:
                    c, t = self.expr(part)
                    out += [p + cap.format(n=f"py_cat{k}__len + 1"),
                            p + f"py_cat{k}[py_cat{k}__len++] = {self.conv(c, t, et)};"]
            j = self.new_tmp()
            return out + [p + f"for (long long py_k{j} = 0; py_k{j} < py_cat{k}__len; py_k{j}++) {name}[py_k{j}] = py_cat{k}[py_k{j}];",
                          p + f"{name}__len = py_cat{k}__len;"]
        # slices
        if isinstance(value, ast.Subscript) and isinstance(value.slice, ast.Slice):
            sl = value.slice
            src = self.list_name(value.value, "slicing")
            step = 1
            if sl.step is not None:
                try:
                    step = const_eval(sl.step, self.mt.consts)
                except Unsupported:
                    raise Unsupported("slice step must be a constant", st)
                if step not in (1, -1):
                    raise Unsupported("only slice steps 1 and -1 are supported", st)
            if step == -1:
                if sl.lower is not None or sl.upper is not None:
                    raise Unsupported("reversed slice with bounds", st)
                return [p + f"{ctype_of(et)} py_rv{k}[PY_MAXLIST];",
                        p + f"for (long long py_k{k} = 0; py_k{k} < {src}__len; py_k{k}++) py_rv{k}[py_k{k}] = {src}[{src}__len - 1 - py_k{k}];",
                        p + f"for (long long py_k{k} = 0; py_k{k} < {src}__len; py_k{k}++) {name}[py_k{k}] = py_rv{k}[py_k{k}];",
                        p + f"{name}__len = {src}__len;"]
            lo = f"py_slice_at({self.expr(sl.lower)[0]}, {src}__len)" if sl.lower is not None else "0"
            hi = f"py_slice_at({self.expr(sl.upper)[0]}, {src}__len)" if sl.upper is not None else f"{src}__len"
            return [p + "{",
                    p + f"    long long py_lo{k} = {lo};",
                    p + f"    long long py_hi{k} = {hi};",
                    p + f"    long long py_m{k} = py_hi{k} > py_lo{k} ? py_hi{k} - py_lo{k} : 0;",
                    p + f"    {ctype_of(et)} py_sl{k}[PY_MAXLIST];",
                    p + f"    for (long long py_k{k} = 0; py_k{k} < py_m{k}; py_k{k}++) py_sl{k}[py_k{k}] = {src}[py_lo{k} + py_k{k}];",
                    p + f"    for (long long py_k{k} = 0; py_k{k} < py_m{k}; py_k{k}++) {name}[py_k{k}] = py_sl{k}[py_k{k}];",
                    p + f"    {name}__len = py_m{k};",
                    p + "}"]
        # comprehensions
        if isinstance(value, (ast.ListComp, ast.SetComp)) or (
                isinstance(value, ast.Call) and isinstance(value.func, ast.Name)
                and value.func.id in ("list", "sorted", "tuple", "set", "frozenset")
                and value.args and isinstance(value.args[0], ast.GeneratorExp)):
            comp = value if isinstance(value, (ast.ListComp, ast.SetComp)) else value.args[0]

            def on_elt(depth):
                c, t = self.expr(comp.elt)
                return [cap.format(n=f"py_cmp{k}__len + 1"), f"py_cmp{k}[py_cmp{k}__len++] = {self.conv(c, t, et)};"]
            out = [p + f"{ctype_of(et)} py_cmp{k}[PY_MAXLIST];", p + f"long long py_cmp{k}__len = 0;"]
            out += [p + x for x in self.comp_loop(comp, on_elt)]
            j = self.new_tmp()
            out += [p + f"for (long long py_k{j} = 0; py_k{j} < py_cmp{k}__len; py_k{j}++) {name}[py_k{j}] = py_cmp{k}[py_k{j}];",
                    p + f"{name}__len = py_cmp{k}__len;"]
            if isinstance(value, ast.Call) and value.func.id == "sorted":
                out.append(p + f"{'py_fsort' if et == 'float' else 'py_sort'}({name}, {name}__len, {self._reverse_kw(value)});")
            return out
        if isinstance(value, ast.Call):
            f = value.func
            if isinstance(f, ast.Name) and f.id in self.mt.funcs:
                ptypes, ret = self.mt.signature(f.id)
                if not is_list(ret):
                    raise Unsupported(f"'{f.id}' does not return a list", st)
                args = self.call_args(f.id, value)
                return [p + f"{self.mt.symbol(f.id)}({', '.join(args + [name, '&' + name + '__len'])});"]
            if isinstance(f, ast.Attribute) and is_obj(self.typ(f.value)):
                return [p + self.method_call(value, [name, "&" + name + "__len"]) + ";"]
            if isinstance(f, ast.Attribute) and f.attr in ("keys", "values") and is_dict(self.typ(f.value)):
                d = self.dict_name(f.value)
                part = "k" if f.attr == "keys" else "v"
                return [p + f"for (long long py_k{k} = 0; py_k{k} < {d}__len; py_k{k}++) {name}[py_k{k}] = {d}__{part}[py_k{k}];",
                        p + f"{name}__len = {d}__len;"]
            src_node = None
            post = []
            if isinstance(f, ast.Name) and f.id in ("list", "sorted", "tuple", "set", "frozenset") and \
                    len(value.args) == 1:
                src_node = value.args[0]
                if f.id == "sorted":
                    post.append(p + f"{'py_fsort' if et == 'float' else 'py_sort'}({name}, {name}__len, {self._reverse_kw(value)});")
                if isinstance(src_node, ast.Call) and isinstance(src_node.func, ast.Name) and \
                        src_node.func.id == "reversed":
                    src_node = ast.copy_location(ast.Subscript(value=src_node.args[0], slice=ast.Slice(
                        step=ast.Constant(-1)), ctx=ast.Load()), src_node)
                    return self._list_assign(name, et, src_node, ind, st) + post
                if isinstance(src_node, ast.Call) and isinstance(src_node.func, ast.Attribute) and \
                        src_node.func.attr in ("keys", "values") and is_dict(self.typ(src_node.func.value)):
                    return self._list_assign(name, et, src_node, ind, st) + post
            elif isinstance(f, ast.Attribute) and f.attr == "copy" and not value.args:
                src_node = f.value
            elif isinstance(f, ast.Attribute) and f.attr in ("strip", "lstrip", "rstrip", "removeprefix",
                                                             "removesuffix") and is_str(self.typ(f.value)):
                return self._trim(name, f.attr, f.value, value.args, p, k, st)
            elif isinstance(f, ast.Attribute) and f.attr in ("upper", "lower", "swapcase") and is_str(self.typ(f.value)):
                src = self.list_name(f.value, f.attr)
                return [p + f"for (long long py_k{k} = 0; py_k{k} < {src}__len; py_k{k}++) {name}[py_k{k}] = py_{f.attr}({src}[py_k{k}]);",
                        p + f"{name}__len = {src}__len;"]
            if src_node is not None:
                return self._copy_from(name, src_node, p, k) + post
        if isinstance(value, (ast.Name, ast.Attribute)) or isinstance(value, ast.IfExp):
            if isinstance(value, ast.IfExp):
                c = self.cond(value.test)
                a = self.list_assign(name, et, value.body, ind + 1, st)
                b = self.list_assign(name, et, value.orelse, ind + 1, st)
                return [p + f"if ({c}) {{"] + a + [p + "} else {"] + b + [p + "}"]
            return self._copy_from(name, value, p, k)
        if self.typ(value) == "char" and et == "char":      # a 1-character str such as chr(x)
            c, _ = self.expr(value)
            return [p + f"{name}[0] = {c}; {name}__len = 1;"]
        raise Unsupported(f"this way of building a list/str/set is not supported: {ast.unparse(value)}", st)

    def _copy_from(self, name, src_node, p, k):
        src = self.list_name(src_node, "list copy")
        if src == name:
            return []
        return [p + f'__CPROVER_assert({src}__len <= PY_MAXLIST, "python list grew past PY_MAXLIST");',
                p + f"for (long long py_k{k} = 0; py_k{k} < {src}__len; py_k{k}++) {name}[py_k{k}] = {src}[py_k{k}];",
                p + f"{name}__len = {src}__len;"]

    def _store_scalar(self, t_node, code, t, st):
        if isinstance(t_node, ast.Name):
            return f"{cname(t_node.id)} = {self.conv(code, t, self.env[t_node.id])};"
        if isinstance(t_node, ast.Subscript):
            bt = self.typ(t_node.value)
            if is_dict(bt):
                d = self.dict_name(t_node.value)
                key, _ = self.expr(t_node.slice)
                return " ".join(self._dict_put(d, key, self.conv(code, t, dict_kv(bt)[1]), dict_kv(bt)[1]))
            return f"{self.subscript(t_node)} = {self.conv(code, t, elem(bt))};"
        if isinstance(t_node, ast.Attribute):
            return f"{self.field(t_node)} = {self.conv(code, t, self.typ(t_node))};"
        raise Unsupported("tuple assignment target", st)

    def tuple_assign(self, st, ind, cmt):
        p = "    " * ind
        tg = st.targets[0]
        if any(isinstance(x, ast.Starred) for x in tg.elts):
            raise Unsupported("starred unpacking (a, *rest = ...) is not supported", st)
        if isinstance(st.value, ast.Tuple) and all(self.is_row(x) for x in list(tg.elts) + list(st.value.elts)):
            return [p + x for x in self.row_swap(st)]
        out = [p + "{" + cmt]
        if not isinstance(st.value, ast.Tuple):
            vt = self.typ(st.value)
            if vt is None or not is_list(vt) or is_set(vt):
                raise Unsupported("unpacking needs a tuple, list or str on the right", st)
            src = self.list_name(st.value, "unpacking")
            if _is_pseudo(st.value, INPUT_SPLIT, INPUT_REST):
                out.append(p + f"    equiv_line_check(EQUIV_SIDE, {src}__len == {len(tg.elts)});")
            out.append(p + f"    if ({src}__len != {len(tg.elts)}) PY_RAISE(4);   "
                           f"/* ValueError: wrong number of values */")
            et = elem(vt)
            k = self.new_tmp()
            for i, t_node in enumerate(tg.elts):
                out.append(p + f"    {ctype_of(et)} py_t{k}_{i} = {src}[{i} < {src}__len ? {i} : 0];")
            for i, t_node in enumerate(tg.elts):
                out.append(p + "    " + self._store_scalar(t_node, f"py_t{k}_{i}", et, st))
            out.append(p + "}")
            return out
        if len(st.value.elts) != len(tg.elts):
            raise Unsupported("tuple assignment needs the same number of values on both sides", st)
        temps = []
        for t_node, v in zip(tg.elts, st.value.elts):
            c, t = self.expr(v)
            k = self.new_tmp()
            out.append(p + f"    {ctype_of(t)} py_t{k} = {c};")
            temps.append((t_node, f"py_t{k}", t))
        for t_node, tmp, t in temps:
            code, pre = self.capture(lambda: self._store_scalar(t_node, tmp, t, st))
            out += [p + "    " + x for x in pre] + [p + "    " + code]
        out.append(p + "}")
        return out


# ----------------------------------------------------------------------------- entry point
RETURN = "__return__"


def translate_python(tree, func, prefix, overrides=None, maxlist=8, text_io=False):
    """-> (C code, Signature, ignored top-level statements). Raises Unsupported.

    text_io: standard input is modelled as text (characters), not as whole numbers."""
    mt = ModuleTranslator(tree, prefix, maxlist)
    mt.text_io = text_io
    if func not in mt.funcs:
        raise Unsupported(f"no function named '{func}'")
    fdef = mt.funcs[func]
    ptypes, ret = mt.signature(func, overrides)
    for a in fdef.args.args:
        t = ptypes[a.arg]
        kind = "set" if is_set(t) else "dict" if is_dict(t) else "object" if is_obj(t) else None
        if kind:
            raise Unsupported(f"parameter '{a.arg}' is a {kind}: the compared function must take numbers, "
                              f"lists, tuples or strings", a)
    if is_obj(ret):
        raise Unsupported(f"the compared function '{func}' returns an object", fdef,
                          "Return the numbers you want compared (for example obj.total) instead of the object.")
    # past a full list the model must stop: carrying on would write outside the array and give nonsense
    code = re.sub(r'__CPROVER_assert\(([^;"]*), "python list grew past PY_MAXLIST"\);',
                  r'{ __CPROVER_assert(\1, "python list grew past PY_MAXLIST"); __CPROVER_assume(\1); }',
                  mt.translate(func, overrides))
    ptypes, ret = mt.sigs[func]
    names = [a.arg for a in fdef.args.args]
    inputs, cparams = python_inputs(names, ptypes, fdef.widths)
    for i in inputs:
        if getattr(i, "tuples", None):
            i.sizes = [f"{i.name}_len", i.tuples]
            if func == py_classes.CALLS:
                i.max_rows = 5          # five calls: enough for most bugs of a cache or a queue
            if i.tuples > 6:
                raise Unsupported("tuples with more than 6 values are not supported", fdef)
    if is_mat(ret):
        e = ret[4:-1]
        sig = Signature("python", func, prefix + func, "matrix", ctype_of(e), inputs, cparams, mt.prototype(func),
                        names, ret_elem_cat=e)
    elif is_list(ret):
        e = elem(ret)
        cparams = cparams + [CParam("__out", "out", -1, ctype_of(e)), CParam("__out__len", "outlen", -1, "long long")]
        sig = Signature("python", func, prefix + func, "array", ctype_of(e), inputs, cparams, mt.prototype(func),
                        names, ret_elem_cat=e, ret_is_str=(e == "char"))
        sig.ret_is_set = is_set(ret)
    else:
        sig = Signature("python", func, prefix + func, None if ret == "none" else ret,
                        None if ret == "none" else ctype_of(ret), inputs, cparams, mt.prototype(func), names)
    sig.name = py_defaults.shown_name(func)
    sig.exc_symbol = prefix + "py_exc_get"
    sig.exit_symbol = prefix + "py_exit_get"
    sig.uses_io = uses_io(tree)
    if func == SCRIPT:
        sig.program = True
        sig.name = "(whole program)"
    return code, sig, mt.ignored
