"""The whole equivalence-checking pipeline, stage by stage.

    upload -> detect language -> parse -> pick functions -> signatures
           -> (Python -> C translation) -> rename C symbols -> harness
           -> CBMC (unwind bounds raised automatically) -> verdict
           (a NO is confirmed by running both real programs on CBMC's inputs)

Every stage is recorded as a ``Stage`` so the UI can show all of it.
"""
import ast
import hashlib
import os
import pickle
import shutil
import re
import tempfile
import time
from dataclasses import dataclass, field
from typing import List, Optional

from . import py_classes
from . import c_frontend, py_frontend, harness, cbmc_runner, concrete, py_defaults, matrix_pair, model, heap_pair, conditions


REC_START = 3      # first recursion depth tried for recursive functions


def _body_after(tu, fname):
    """Text of the definition of fname (to see whether it calls itself)."""
    m = re.search(r"\b%s\s*\([^;{)]*\)\s*\{" % re.escape(fname), tu)
    if not m:
        return ""
    i, depth = m.end(), 1
    while i < len(tu) and depth:
        depth += {"{": 1, "}": -1}.get(tu[i], 0)
        i += 1
    return tu[m.end():i]


@dataclass
class Stage:
    title: str
    status: str = "ok"            # ok | warn | error | info | skip
    text: str = ""                # markdown
    blocks: list = field(default_factory=list)   # (label, language, content)
    table: Optional[list] = None  # list of dicts


@dataclass
class Settings:
    unwind: int = 7                     # starting loop unwind bound (at least max array length + 2)
    max_unwind: int = 0                 # 0 = automatic (enough for every value in the input range)
    maxn: int = 5                       # max array / string length in the harness
    int_range: Optional[tuple] = (-1000, 1000)
    timeout: int = 300                  # total CBMC time budget in seconds
    compare_arrays: bool = True
    maxlist: int = 8                    # capacity of Python lists built inside a function
    auto_narrow: bool = True            # on timeout, retry with a 10x smaller input range
    maxch: int = 8                      # most characters in the standard input when programs read text
    maxtok: int = 6                     # most numbers in the standard input (whole programs / functions that read)
    outmax: int = 128                   # most printed items compared (characters / numbers)
    strict_ws: bool = False             # compare trailing spaces and blank lines at the end too
    input_ref: str = "both"
    use_cache: bool = True              # reuse a YES/NO already proved for the same pair and settings
    tree_keys_only: bool = False        # binary trees: compare only the keys in order, not the shape
    condition: str = ""                 # input condition typed by the user, e.g. "sorted(a) and n >= 0"
    parallel: int = 0                   # CBMC processes for a hard check (0 = one per CPU core, at most 16)             # which inputs count: "both", "A", "B" read them completely, or "none"

    def unwind_cap(self, rng=None):
        if self.max_unwind:
            return self.max_unwind
        if rng:
            return rng[1] - rng[0] + 3
        return 5000


@dataclass
class Program:
    label: str          # "A" or "B"
    filename: str
    source: str
    lang: str = ""      # "c" or "python"
    lang_reason: str = ""
    functions: list = field(default_factory=list)
    error: str = ""
    tree: object = None                 # Python ast.Module or pycparser AST
    preprocessed: str = ""
    typedefs: dict = field(default_factory=dict)
    class_name: str = ""                # a file of classes: the class whose calls are compared
    class_methods: list = field(default_factory=list)


@dataclass
class Result:
    verdict: str = "UNKNOWN"     # EQUIVALENT | NOT EQUIVALENT | UNKNOWN | ERROR
    answer: str = "?"            # YES | NO | ?
    method: str = ""             # "CBMC proof", "CBMC counterexample", ...
    headline: str = ""
    details: str = ""
    stages: List[Stage] = field(default_factory=list)
    counterexample: Optional[list] = None     # input rows
    cex: Optional[dict] = None                # side-by-side view: call, inputs, rows (model / real run)
    errors: List[dict] = field(default_factory=list)   # untranslatable code: file, line, code, reason, fix
    workdir: str = ""
    cached: bool = False                       # read back from the cache (same pair checked before)
    ub_difference: bool = False                # CBMC's difference came from C going outside an array


# ----------------------------------------------------------------------------- loading
def detect_language(filename, source):
    ext = os.path.splitext(filename)[1].lower()
    if ext in (".c", ".h"):
        return "c", f"file extension '{ext}'"
    if ext in (".py", ".pyw"):
        return "python", f"file extension '{ext}'"
    try:
        ast.parse(source)
        return "python", "no known extension; the text parses as Python"
    except SyntaxError:
        return "c", "no known extension; the text is not valid Python, assuming C"


def load_program(label, filename, source):
    p = Program(label, filename, source.replace("\r\n", "\n"))
    p.lang, p.lang_reason = detect_language(filename, p.source)
    try:
        if p.lang == "python":
            made = py_classes.driver(ast.parse(p.source))
            if made:        # only classes: the function that makes the calls is added to the program
                p.source = p.source.rstrip("\n") + "\n\n\n# added by the checker: the same calls on both classes\n" + \
                    made[0]
                p.class_name, p.class_methods = made[1], made[2]
            p.tree = py_frontend.parse_python(p.source, filename)
            p.functions = py_frontend.list_functions(p.tree)
            p.tree = py_defaults.expand(p.tree)         # C has no default parameter values
            nodes = {f.name: f for f in p.tree.body if isinstance(f, ast.FunctionDef)}
            for f in p.functions:
                f["node"] = nodes.get(f["name"], f["node"])
        else:
            p.tree, p.preprocessed, p.functions, p.typedefs = c_frontend.parse_c(p.source, f"prog{label}.c")
    except SyntaxError as e:
        p.error = f"Python syntax error: {e}"
    except c_frontend.CFrontendError as e:
        p.error = str(e)
    if not p.error and not p.functions:
        p.error = "no function definitions found in this file"
    return p


PROGRAM_NAMES = ("main", py_frontend.SCRIPT)


def program_entry(prog):
    """'main' / the script entry if the file can be run as a whole program, else None."""
    for f in prog.functions:
        if f["name"] in PROGRAM_NAMES and (prog.lang == "python" or f["name"] == "main"):
            return f["name"]
    return None


GRAPH_SMALL = 3         # graphs: numbers of nodes, and node numbers, from -3 to 3
SMALL = 5               # largest number tried when an input is the length of a list, or a node of a graph
SINGLE_SLICE = 8        # seconds of the whole CBMC run alone before the inputs are also split across cores


def _calls_in(f):
    """Names of the functions a function calls."""
    node = f.get("node")
    if node is None:
        return set()
    if isinstance(node, ast.AST):
        return {c.func.id for c in ast.walk(node) if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)}
    from pycparser import c_ast

    class V(c_ast.NodeVisitor):
        def __init__(self):
            self.out = set()

        def visit_FuncCall(self, n):
            if isinstance(n.name, c_ast.ID):
                self.out.add(n.name.name)
            self.generic_visit(n)
    v = V()
    v.visit(node)
    return v.out


def _main_functions(prog):
    """The functions in the order they are likely meant to be compared: the ones no other function calls
    (not helpers such as swap or a heap's sift-down) and that are not static come first."""
    funcs = [f for f in prog.functions if f["name"] not in PROGRAM_NAMES]
    called = {n for f in funcs for n in _calls_in(f) if n != f["name"]}
    static = lambda f: "static" in (getattr(getattr(f.get("node"), "decl", None), "storage", None) or [])
    return [f["name"] for f in sorted(funcs, key=lambda f: (f["name"] in called, static(f)))]


def _base_name(n):
    """sum_a / sum_b / sumA / sum_c / sum_p -> sum"""
    return re.sub(r"(_?(a|b|c|p|py|A|B|C|P|1|2|v1|v2|old|new|fast|slow)|[AB12])$", "", n).lower()


def default_function(prog, other=None):
    names = [f["name"] for f in prog.functions]
    plain = [n for n in names if n not in PROGRAM_NAMES]
    mains = _main_functions(prog) if plain else []
    if other is not None:
        other_plain = [f["name"] for f in other.functions if f["name"] not in PROGRAM_NAMES]
        # a file that is only a program (main / top-level code) is compared as a whole program
        if program_entry(prog) and program_entry(other) and (not plain or not other_plain):
            return program_entry(prog)
        other_mains = _main_functions(other) if other_plain else []
        roots = lambda ms, p: [n for n in ms if n not in {c for f in p.functions for c in _calls_in(f)
                                                            if c != f["name"]}]
        mine, theirs = roots(mains, prog), roots(other_mains, other)
        common = [n for n in mine if n in theirs]
        if common:
            return common[0]
        same = [n for n in mine if _base_name(n) in {_base_name(m) for m in theirs}]
        if same:
            return same[0]
        common = [n for n in plain if n in other_plain]
        if common and not mine:
            return common[0]
    return (mains or plain or names or [None])[0]


def show_name(name):
    return "the whole program" if name == py_frontend.SCRIPT else f"{name}()"


# ----------------------------------------------------------------------------- helpers
def _py_node(prog, func):
    return next((f for f in prog.tree.body if isinstance(f, ast.FunctionDef) and f.name == func), None)


def _python_input_count(prog, func):
    """How many inputs a Python function has."""
    f = _py_node(prog, func)
    try:
        return len(py_frontend.python_inputs([a.arg for a in f.args.args], py_frontend.guess_param_types(f),
                                             py_frontend.tuple_widths(f))[0])
    except py_frontend.Unsupported:     # reported when the function itself is translated
        return len(f.args.args)


def _leave_out_defaults(prog, func, other, other_func, other_sig):
    """The version of a Python function without its default parameters, if the other function has fewer inputs."""
    fewer = py_defaults.FEWER + func
    if prog.lang != "python" or _py_node(prog, fewer) is None:
        return func
    n = len(other_sig.inputs) if other_sig else _python_input_count(other, other_func)
    return fewer if n < _python_input_count(prog, func) else func


def _same_lengths(pa, pb, func_a, func_b, sigs, tus, gcc_srcs):
    """f(int a[], int n) next to f(int arr[], int k): k is not a usual name for a length, but it sits where
    the other function has the array's length, so it is read as the length there too."""
    sa, sb = sigs["A"], sigs["B"]
    if getattr(sa, "heap", None) or getattr(sb, "heap", None) or sa.program or sb.program:
        return
    ca, cb = getattr(sa, "cparams", None), getattr(sb, "cparams", None)
    if not ca or not cb or len(ca) != len(cb) or len(sa.inputs) == len(sb.inputs):
        return
    for p, fn, mine, theirs in ((pa, func_a, ca, cb), (pb, func_b, cb, ca)):
        names = [mine[k].name for k in range(1, len(mine)) if theirs[k].role == "len" and mine[k].role == "scalar"
                 and mine[k - 1].role == "array" and theirs[k - 1].role == "array"]
        if not names:
            continue
        model.EXTRA_LEN.update(names)
        try:
            other = pb if p is pa else pa
            sigs[p.label], tus[p.label], _, gcc_srcs[p.label] = _c_side(p, fn, other, func_b if p is pa else func_a)
        finally:
            model.EXTRA_LEN.clear()


def _c_side(prog, func, other=None, other_func=None):
    node = next(f["node"] for f in prog.functions if f["name"] == func)
    sym = f"prog{prog.label}_{func}"
    sig = c_frontend.c_signature(node, sym, prog.typedefs)
    sig.uses_io = c_frontend.uses_io(prog.source)
    tu, mapping, marked = c_frontend.build_tu(prog.source, f"prog{prog.label}.c", f"prog{prog.label}_", prog.tree,
                                              0 if prog.label == "A" else 1, prog.typedefs, not sig.program)
    gcc_src = c_frontend.build_gcc_source(prog.source, mapping)
    if sig.wrapper:
        tu += sig.wrapper
        gcc_src += "\n#include <stdlib.h>\n" + sig.wrapper
    if other is not None and other.lang == "python" and other_func != py_frontend.SCRIPT and not sig.program:
        # int f(int a, int b, int *x, int *y) next to a Python f(a, b): x and y are results
        extra = len(sig.inputs) - _python_input_count(other, other_func)
        if extra > 0:
            # f(const int *coins, int m, ...) next to Python f(coins, ...): the int after an array is its length
            unbound = [cp.name for k, cp in enumerate(sig.cparams[:-1]) if cp.role == "array"
                       and not sig.inputs[cp.input_index].has_len and sig.inputs[cp.input_index].kind == "array"
                       and sig.cparams[k + 1].role == "scalar" and sig.inputs[sig.cparams[k + 1].input_index].cat == "int"]
            names = [sig.cparams[[c.name for c in sig.cparams].index(u) + 1].name for u in unbound][:extra]
            if names:
                model.EXTRA_LEN.update(names)
                try:
                    sig2 = c_frontend.c_signature(node, sym, prog.typedefs)
                finally:
                    model.EXTRA_LEN.clear()
                if len(sig2.inputs) - _python_input_count(other, other_func) >= 0:
                    sig2.uses_io = sig.uses_io
                    sig = sig2
                    extra = len(sig.inputs) - _python_input_count(other, other_func)
        if extra > 0 and matrix_pair.is_matrix_pair(sig, sig):
            matrix_pair.drop_outputs(sig, extra)
            extra = 0
        if not sig.program and matrix_pair.is_matrix_pair(sig, sig) and matrix_pair.unknown_size(sig):
            raise c_frontend.CFrontendError(f"parameter '{matrix_pair.unknown_size(sig)}': its size is not given by "
                                            "another parameter (int n, or int rows, int cols)")
        outs = c_frontend.out_params(node, prog.typedefs) if extra > 0 else []
        outs = [o for o in outs if not any(c.role == "len" and sig.inputs[c.input_index].name == o for c in sig.cparams)]
        if extra > 0 and len(outs) == extra:
            sig, wrapper = c_frontend.with_out_params(sig, outs)
            tu += wrapper
            gcc_src += wrapper
        elif extra > 0 and sig.ret_cat is None and c_frontend.out_array(node):
            got = c_frontend.with_out_array(sig, c_frontend.out_array(node))
            if got:
                sig, wrapper = got
                tu += wrapper
                gcc_src += wrapper
    if marked:
        sig.exc_symbol = f"prog{prog.label}_div0_get"
    return sig, tu, mapping, gcc_src


def _py_overrides(prog, func, other_sig):
    """Types for the Python parameters taken from the other (C) function."""
    if other_sig is None or other_sig.lang != "c":
        return None
    f = _py_node(prog, func)
    if f is None:
        return None
    names = [a.arg for a in f.args.args]
    guessed = py_frontend.guess_param_types(f)
    py_inputs, _ = py_frontend.python_inputs(names, guessed)
    def seq(inp):
        if inp.kind == "matrix":
            return f"mat[{'float' if inp.cat == 'float' else 'int'}]"
        return "list[char]" if inp.cat == "char" else f"list[{'float' if inp.cat == 'float' else 'int'}]"
    ov = {}
    if len(py_inputs) == len(other_sig.inputs):
        for pi, oi in zip(py_inputs, other_sig.inputs):
            ov[pi.name] = seq(oi) if oi.kind in ("array", "string", "matrix") else oi.cat
    elif len(names) == len(other_sig.cparams):
        for n, cp in zip(names, other_sig.cparams):
            inp = other_sig.inputs[cp.input_index]
            if cp.role in ("array", "matrix"):
                ov[n] = seq(inp)
            elif cp.role in ("len", "size"):
                ov[n] = "int"
            else:
                ov[n] = inp.cat
    if other_sig.ret_cat == "char":
        ov[py_frontend.RETURN] = "char"
    return ov


def _sig_table(sa, sb):
    rows = []
    for i, (a, b) in enumerate(zip(sa.inputs, sb.inputs)):
        ct, cat, _ = harness.harness_type(a, b)
        rows.append({"input": i + 1,
                     "A parameter": f"{a.name} ({a.kind}, {a.ctype})",
                     "B parameter": f"{b.name} ({b.kind}, {b.ctype})",
                     "harness variable": f"in{i}_{a.name} : {ct}" + ("[MAXN] + length" if a.kind == "array" else "")})
    return rows


def _show_value(v, cat, is_str=False):
    """A value as the user would write it (characters and strings as text)."""
    if isinstance(v, list):
        if is_str or cat == "char":
            return repr("".join(chr(int(c)) for c in v if isinstance(c, (int, float)) and 0 < int(c) < 128))
        return str([_plain(x) for x in v])
    if cat == "char" and isinstance(v, (int, float)) and 0 < int(v) < 128:
        return repr(chr(int(v)))
    if cat == "bool" and isinstance(v, (int, bool)):
        return str(bool(v))
    return str(_plain(v))


def _plain(x):
    if isinstance(x, bool):
        return int(x)
    if isinstance(x, float) and x.is_integer() and abs(x) < 1e15:
        return x
    return x


def _cex_from_trace(vals, sa, sb, maxn):
    """Concrete input case, input rows and what CBMC's model says each side gives."""
    if matrix_pair.is_matrix_pair(sa, sb):
        case, _ = matrix_pair.case_from_trace(vals, sa, sb, cbmc_runner.to_number)
        model = {}
        for side, sig in (("A", sa), ("B", sb)):
            exc = cbmc_runner.to_number(vals.get(f"exc_{side}", "0"))
            model[side] = ("divides by zero" if sig.lang == "c" else f"raises {py_frontend.exc_name(exc)}") if exc else \
                f"returns {vals[f'out_{side}']}" if f"out_{side}" in vals else "gives a different result"
        return case, [{"input": i.name, "value": str(v)} for i, v in zip(sa.inputs, case)], model
    case, rows = [], []
    for i, inp in enumerate(sa.inputs):
        name = f"in{i}_{inp.name}"
        stringy = inp.kind == "string" or sb.inputs[i].kind == "string"
        if inp.kind == "scalar":
            v = cbmc_runner.to_number(vals.get(name, "0"))
            if isinstance(v, bool):
                v = int(v)
            case.append(v)
            rows.append({"input": inp.name, "value": _show_value(v, inp.cat)})
        else:
            ln = cbmc_runner.to_number(vals.get(name + "_len", str(maxn)))
            ln = ln if isinstance(ln, int) else maxn
            arr = vals.get(name, {})
            items = []
            for k in range(ln):
                x = cbmc_runner.to_number(arr.get(k, "0")) if isinstance(arr, dict) else 0
                items.append(int(x) if isinstance(x, bool) else x)
            case.append(items)
            rows.append({"input": inp.name, "value": _show_value(items, inp.cat, stringy)})
    model = {}
    for side, sig in (("A", sa), ("B", sb)):
        exc = cbmc_runner.to_number(vals.get(f"exc_{side}", "0")) if sig.exc_symbol else 0
        if exc:
            model[side] = "crashes (division by zero)" if sig.lang == "c" else \
                f"raises {py_frontend.exc_name(exc)}" if exc != 9 else "returns None"
        elif sig.ret_cat == "array":
            arr = vals.get(f"{side}_ret", {})
            ln = cbmc_runner.to_number(vals.get(f"{side}_ret_len", "0"))
            ln = ln if isinstance(ln, int) else 0
            items = [cbmc_runner.to_number(arr.get(k, "?")) if isinstance(arr, dict) else "?" for k in range(ln)]
            model[side] = "returns " + _show_value(items, sig.ret_elem_cat, sig.ret_is_str)
        elif sig.ret_cat is not None:
            model[side] = "returns " + _show_value(cbmc_runner.to_number(vals.get(f"out_{side}", "?")), sig.ret_cat)
        else:
            arrs = [c for c in sig.cparams if c.role == "array"]
            if arrs:
                v = vals.get(f"{side}_in{arrs[0].input_index}_{sa.inputs[arrs[0].input_index].name}", {})
                n = case[arrs[0].input_index]
                items = [cbmc_runner.to_number(v.get(k, "?")) if isinstance(v, dict) else "?"
                         for k in range(len(n) if isinstance(n, list) else 0)]
                model[side] = "changes the array to " + _show_value(items, sa.inputs[arrs[0].input_index].cat)
            else:
                model[side] = "returns nothing"
    return case, rows, model


def _real_outcome(r, sig):
    if r.get("error"):
        return f"raises {r['exc']}" if r.get("exc") else r["error"]
    if getattr(sig, "heap", None) and sig.ret_cat == "array":
        return heap_pair.result_text(sig.heap, r.get("ret") or [])
    if sig.ret_cat == "array":
        return "returns " + _show_value(r.get("ret") or [], sig.ret_elem_cat, sig.ret_is_str)
    if sig.ret_cat is not None:
        if r.get("ret") is None:
            return "returns None"
        out = "returns " + _show_value(r["ret"], sig.ret_cat)
        return out
    arrs = r.get("arrays") or []
    if arrs:
        first = next((i for i in sig.inputs if i.kind in ("array", "string")), None)
        if first is not None and first.kind == "string":
            return "changes the string to " + _show_value(concrete._result_array(r, sig) or [], "char", True)
        return "changes the array to " + str(arrs[0])
    return "returns nothing"


HANG_SECONDS = 5


def _hangs(R, pa, pb, sa, sb, gcc_srcs, run, unw_f, s):
    """A loop that CBMC could not unwind far enough: on the input of its trace, does one program finish while the
    other runs on and on? -> (case, side that hangs, (other side, what it did)) or None."""
    try:
        trace = cbmc_runner.trace_for(run["output"], unw_f[0]["id"])
        if not trace:
            return None
        case = _cex_from_trace(cbmc_runner.trace_values(trace), sa, sb, s.maxn)[0]
    except Exception:       # noqa: BLE001 - no trace: nothing to run
        return None
    done = {}
    mat = matrix_pair.is_matrix_pair(sa, sb)
    for prog, sig, side in ((pa, sa, "A"), (pb, sb, "B")):
        try:
            if mat and prog.lang == "c":
                dims = _case_sizes(sa, sb, case)
                r = matrix_pair.run_c(sig, gcc_srcs[side], case, dims, R.workdir, side, concrete.RunnerError,
                                      timeout=HANG_SECONDS)
                done[side] = matrix_pair.outcome(sig, r, case, dims)[1]
                continue
            r = _make_runner(prog, sig, gcc_srcs.get(side), R.workdir).run([case], timeout=HANG_SECONDS)[0]
            done[side] = _real_outcome(r, sig)
        except concrete.RunnerError as e:
            if "did not finish" not in str(e):
                return None
            done[side] = None
    hung = [k for k, v in done.items() if v is None]
    if len(hung) != 1:
        return None
    other = "B" if hung[0] == "A" else "A"
    return case, hung[0], (other, done[other])


def _make_runner(prog, sig, gcc_src, workdir):
    if prog.lang == "python":
        return concrete.PySide(sig, prog.source, prog.filename, prog.label)
    return concrete.CSide(sig, gcc_src, workdir, prog.label)


def _merged_inputs(sa, sb):
    out = []
    for a, b in zip(sa.inputs, sb.inputs):
        ct, cat, uns = harness.harness_type(a, b)
        m = type(a)(a.name, a.kind, cat, ct, uns, a.has_len and b.has_len)
        out.append(m)
    return out


def _fmt_case(inputs, case):
    info = next((getattr(i, "heap", None) for i in inputs if getattr(i, "heap", None)), None)
    if info:        # linked nodes: written as nested braces
        shown = [v if i.name == "shape" or (i.name[:1] == "h" and i.name[1:2].isdigit())
                 else _show_value(v, i.cat, i.kind == "string") for i, v in zip(inputs, case)]
        return heap_pair.case_text(info, [i.name for i in inputs], shown)
    return ", ".join(f"{i.name}={_show_value(v, i.cat, i.kind == 'string')}" for i, v in zip(inputs, case))


def _error_info(prog, err):
    """Where and why a Python construct cannot be translated, with the code around it."""
    info = {"program": prog.label, "file": prog.filename, "line": err.lineno, "reason": err.reason,
            "fix": err.hint, "code": "", "context": ""}
    if err.lineno:
        lines = prog.source.splitlines()
        if 0 < err.lineno <= len(lines):
            info["code"] = lines[err.lineno - 1].strip()
            lo, hi = max(1, err.lineno - 2), min(len(lines), err.lineno + 2)
            info["context"] = "\n".join(f"{'>>' if n == err.lineno else '  '} {n:3d} | {lines[n - 1]}"
                                        for n in range(lo, hi + 1))
    return info


# ----------------------------------------------------------------------------- main entry
CACHE_DIR = os.path.join(os.path.expanduser("~"), ".equiv_cache")
_HERE = os.path.dirname(os.path.abspath(__file__))


def _cache_key(pa, pb, func_a, func_b, s):
    """Same programs, functions, settings and checker code -> same key."""
    h = hashlib.sha256()
    for name in sorted(os.listdir(_HERE)):
        if name.endswith((".py", ".h", ".c")):
            with open(os.path.join(_HERE, name), "rb") as f:
                h.update(name.encode() + f.read())
    settings = {k: v for k, v in sorted(vars(s).items()) if k not in ("parallel", "use_cache")}
    h.update(repr((pa.filename, pa.source, pb.filename, pb.source, func_a, func_b, settings)).encode())
    return h.hexdigest()


def check(pa: Program, pb: Program, func_a: str, func_b: str, s: Settings) -> Result:
    """Check a pair; a YES or NO already proved for the same pair and settings is read back from the cache."""
    key = None
    if s.use_cache:
        try:
            key = _cache_key(pa, pb, func_a, func_b, s)
            path = os.path.join(CACHE_DIR, key + ".pkl")
            if os.path.exists(path):
                with open(path, "rb") as f:
                    R = pickle.load(f)
                R.cached = True
                return R
        except Exception:  # noqa: BLE001 - a broken cache must never break a check
            key = None
    R = _check_pair(pa, pb, func_a, func_b, s)
    if R.answer == "NO" and getattr(R, "tree_pair", False) and not s.tree_keys_only:
        R.headline += (" (The trees are compared node by node, shape included. If only the keys matter, turn on "
                       "'Trees: compare only the keys in order' in the sidebar.)")
    if R.answer in ("YES", "?") and func_a == default_function(pa, pb) and func_b == default_function(pb, pa) \
            and not s.condition.strip():        # a condition is written for the chosen functions only
        R = _check_other_pairs(pa, pb, func_a, func_b, s, R)
    # only answers that do not depend on how busy the computer was (not time-outs)
    if key and (R.answer in ("YES", "NO") or R.errors):
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            with open(os.path.join(CACHE_DIR, key + ".pkl"), "wb") as f:
                pickle.dump(R, f)
        except Exception:  # noqa: BLE001
            pass
    return R


def _uses_exact_len(R):
    """Does the harness of this check have arrays that can be made exactly as long as the input?"""
    try:
        with open(os.path.join(R.workdir, "harness.c"), encoding="utf-8") as f:
            return "EQUIV_EXACT_LEN" in f.read()
    except (OSError, TypeError):
        return False


def _check_pair(pa, pb, func_a, func_b, s):
    try:
        R = _check(pa, pb, func_a, func_b, s)
    except conditions.ConditionError as e:
        R = Result()
        R.stages.append(Stage("Input condition", "error", f"The input condition `{s.condition}` cannot be used: {e}."))
        return _finish(R, "ERROR", "?", "", "The input condition cannot be used.", str(e))
    if R.answer == "NO" and not R.ub_difference and _uses_exact_len(R):
        # the difference may come from reading past the end of an array (the real run then reads leftover
        # memory, which can also differ): look again with arrays exactly as long as the inputs
        cbmc_runner.EXTRA.flags = ["-D", "EQUIV_EXACT_LEN"]
        try:
            R2 = _check(pa, pb, func_a, func_b, s)
        finally:
            cbmc_runner.EXTRA.flags = []
        if R2.answer == "NO" or R2.ub_difference:
            R2.ub_difference = R2.ub_difference or ""
            R = R2
    if R.ub_difference:
        R = _check_without_ub(pa, pb, func_a, func_b, s, R)
    if R.answer == "YES":
        R = _check_aliased(pa, pb, func_a, func_b, s, R)
    return R


def other_pairs(pa, pb, func_a, func_b):
    """The other functions of the two files that go together (seg_query_a / seg_query_b next to seg_build_a /
    seg_build_b): main functions with the same name, or the same name apart from an _a / _b ending."""
    def roots(p):
        called = {c for f in p.functions for c in _calls_in(f) if c != f["name"]}
        ok = {f["name"] for f in p.functions if f.get("supported", True)}
        return [n for n in _main_functions(p) if n not in called and n in ok]
    if pa.class_methods or pb.class_methods or program_entry(pa) or program_entry(pb):
        return []
    ra, rb = roots(pa), roots(pb)
    out = []
    for n in ra:
        if n == func_a:
            continue
        m = n if n in rb else next((x for x in rb if _base_name(x) == _base_name(n) and x != func_b), None)
        if m and m != func_b and m not in [y for _, y in out]:
            out.append((n, m))
    return out[:4]


def _check_other_pairs(pa, pb, func_a, func_b, s, R):
    """Both files have more functions that go together: they are equivalent only if every pair is."""
    pairs = other_pairs(pa, pb, func_a, func_b)
    if not pairs:
        return R
    done = [(func_a, func_b, R)]
    for fa, fb in pairs:
        try:
            r = _check_pair(pa, pb, fa, fb, s)
        except Exception:       # noqa: BLE001 - that pair is left unknown
            continue
        done.append((fa, fb, r))
        if r.answer == "NO":
            r.headline = (f"{show_name(fa)} and {show_name(fb)} differ (the files have {len(pairs) + 1} pairs of "
                          f"functions; {show_name(func_a)} / {show_name(func_b)} gave {R.answer}). " + r.headline)
            return r
    listing = "; ".join(f"{show_name(a)} / {show_name(b)}: {r.answer}" for a, b, r in done)
    if all(r.answer == "YES" for _, _, r in done):
        R.headline = R.headline + f" Every pair of functions in the two files was checked ({listing})."
        return R
    unknown = next(r for _, _, r in done if r.answer != "YES")
    unknown.headline = f"Not every pair of functions could be decided ({listing}). " + unknown.headline
    return unknown


def _check_without_ub(pa, pb, func_a, func_b, s, R):
    """CBMC's difference was on an input where a C program reads or writes outside an array (undefined
    behaviour, so the real programs could not show it). Check again with only the inputs where no C program
    does that."""
    cbmc_runner.EXTRA.flags = ["-D", "EQUIV_NO_UB", "-D", "EQUIV_EXACT_LEN"]
    try:
        R2 = _check(pa, pb, func_a, func_b, s)
    finally:
        cbmc_runner.EXTRA.flags = []
    note = (f"On {R.ub_difference} a C program reads or writes outside an array (undefined behaviour), so those "
            "inputs are left out: ") if R.ub_difference != "some inputs" else \
        ("Inputs on which a C program reads or writes outside an array (undefined behaviour) are left out: ")
    if R2.answer == "NO":
        R2.headline = note + "on the others the programs still differ. " + R2.headline
        return R2
    if R2.answer == "YES":
        R2.headline = R2.headline + (f" Inputs on which a C program reads or writes outside an array (undefined "
                                     f"behaviour, for example {R.ub_difference}) are left out.")
        return R2
    return R


ALIAS = "__same"


def _alias_wrapper(prog, func):
    """f(int *x, int *y) -> (names of x and y, C source of f__same(int *x) that calls f(x, x)), or None.

    Two pointer parameters of the same type (without a length: pointers to one variable) may point to the same
    variable when the function is called; the separate copies the harness gives them never do."""
    from pycparser import c_ast, c_generator
    node = next((f["node"] for f in prog.functions if f["name"] == func), None)
    if node is None or node.decl.type.args is None:
        return None
    params = [p for p in node.decl.type.args.params if isinstance(p, c_ast.Decl)]
    sig = c_frontend.c_signature(node, "x", prog.typedefs)
    single = [c.name for c in sig.cparams if c.role == "array" and not sig.inputs[c.input_index].has_len
              and sig.inputs[c.input_index].kind == "array" and "const" not in c.ctype]
    gen = c_generator.CGenerator()
    ptrs = [p for p in params if p.name in single and isinstance(p.type, c_ast.PtrDecl)]
    pair = next(((x, y) for k, x in enumerate(ptrs) for y in ptrs[k + 1:]
                 if gen.visit(x.type) == gen.visit(y.type)), None)
    if pair is None:
        return None
    x, y = pair
    decl = [gen.visit(p) for p in params if p is not y]
    args = [x.name if p is y else p.name for p in params]
    ret = gen.visit(node.decl.type.type)
    call = f"{func}({', '.join(args)})"
    body = f"{call};" if ret.strip() == "void" else f"return {call};"
    return (x.name, y.name), f"\n{ret} {func}{ALIAS}({', '.join(decl)}) {{ {body} }}\n"


def _check_aliased(pa, pb, func_a, func_b, s, R):
    """After a YES for two C functions with pointer parameters: are they still equal when the pointers point to
    the same variable (swap(&v, &v))?"""
    if pa.lang != "c" or pb.lang != "c":
        return R
    try:
        wa, wb = _alias_wrapper(pa, func_a), _alias_wrapper(pb, func_b)
        if not wa or not wb:
            return R
        qa = load_program("A", pa.filename, pa.source + wa[1])
        qb = load_program("B", pb.filename, pb.source + wb[1])
        if qa.error or qb.error:
            return R
        R2 = _check(qa, qb, func_a + ALIAS, func_b + ALIAS, s)
    except Exception:       # noqa: BLE001 - the answer for separate variables stands
        return R
    if R2.answer != "NO":
        return R
    x, y = wa[0]
    R2.headline = (f"When {x} and {y} point to the same variable (a call like {func_a}(&v, &v)), the functions "
                   f"differ. {R2.headline} (Here {x} stands for both.) For two different variables they give the "
                   "same result.")
    R2.stages = R.stages + [Stage("9. Pointers to the same variable", "ok",
                                  f"Calls where `{x}` and `{y}` are the same pointer were checked separately: "
                                  f"`{func_a}{ALIAS}` calls `{func_a}({x}, {x})`.")] + R2.stages
    return R2


def _check(pa: Program, pb: Program, func_a: str, func_b: str, s: Settings) -> Result:
    R = Result()
    R.workdir = tempfile.mkdtemp(prefix="equiv_")
    shutil.copy(c_frontend.PRELUDE_PATH, os.path.join(R.workdir, "equiv_prelude.h"))
    shutil.copy(os.path.join(os.path.dirname(c_frontend.PRELUDE_PATH), "equiv_models.c"),
                os.path.join(R.workdir, "equiv_models.c"))
    st = R.stages

    # ---- stage 1: inputs
    st.append(Stage("1. Upload and language detection", "ok",
                    f"* **A** = `{pa.filename}` -> **{pa.lang.upper()}** ({pa.lang_reason})\n"
                    f"* **B** = `{pb.filename}` -> **{pb.lang.upper()}** ({pb.lang_reason})\n"
                    f"* Case: **{pa.lang.upper()} vs {pb.lang.upper()}**"))

    # ---- stage 2: parsing
    blocks = []
    text = []
    for p, fn in ((pa, func_a), (pb, func_b)):
        names = ", ".join(f"`{f['name']}`" for f in p.functions)
        if p.lang == "c":
            text.append(f"* **{p.label}** (C): `#include` lines replaced by `equiv_prelude.h`, preprocessed with "
                        f"`gcc -E`, parsed with **pycparser**. Functions found: {names}")
            node = next(f["node"] for f in p.functions if f["name"] == fn)
            blocks.append((f"{p.label}: pycparser AST of {fn}()", "text", _short(_c_ast_dump(node))))
        else:
            text.append(f"* **{p.label}** (Python): parsed with Python's **ast** module. Functions found: {names}")
            node = next(f["node"] for f in p.functions if f["name"] == fn)
            if node is None:      # the whole script
                node = ast.Module(body=py_frontend.script_statements(p.tree), type_ignores=[])
            blocks.append((f"{p.label}: Python AST of {show_name(fn)}", "text", _short(ast.dump(node, indent=2))))
    text.append(f"* Comparing **A: {show_name(func_a)}** with **B: {show_name(func_b)}**")
    st.append(Stage("2. Parsing", "ok", "\n".join(text), blocks))

    # ---- stage 3: signatures
    sigs, tus, gcc_srcs = {}, {}, {}
    try:
        for p, fn, o, ofn in ((pa, func_a, pb, func_b), (pb, func_b, pa, func_a)):
            if p.lang == "c":
                sigs[p.label], tus[p.label], _, gcc_srcs[p.label] = _c_side(p, fn, o, ofn)
        if pa.lang == pb.lang == "c":
            _same_lengths(pa, pb, func_a, func_b, sigs, tus, gcc_srcs)
    except c_frontend.CFrontendError as e:
        st.append(Stage("3. Function signatures", "error", f"Cannot build a harness for this C function: {e}"))
        return _finish(R, "ERROR", "?", "", "The selected C function's signature is not supported.", str(e))
    for lbl, sg in sigs.items():
        if getattr(sg, "heap", None) and sg.heap["keys_mode"]:
            R.tree_pair = True
            if s.tree_keys_only:
                sg.heap["keys_only"] = True
                tus[lbl] = tus[lbl].replace("/* EQUIV_KEYS_MODE */", "#define EQUIV_KEYS_ONLY", 1)
                gcc_srcs[lbl] = gcc_srcs[lbl].replace("/* EQUIV_KEYS_MODE */", "#define EQUIV_KEYS_ONLY", 1)
    if s.condition.strip():
        for lbl, sg in sigs.items():
            if getattr(sg, "heap", None):
                tus[lbl] = heap_pair.add_condition(sg, s.condition, tus[lbl])

    if not any(fn == py_frontend.SCRIPT for fn in (func_a, func_b)):
        full_a, full_b = func_a, func_b
        func_a = _leave_out_defaults(pa, full_a, pb, full_b, sigs.get("B"))
        func_b = _leave_out_defaults(pb, full_b, pa, full_a, sigs.get("A"))
    translations = {}
    untranslatable = {}
    io_any = any(c_frontend.uses_io(p.source) if p.lang == "c" else py_frontend.uses_io(p.tree) for p in (pa, pb))
    maxlist = max(s.maxlist, s.maxtok) if io_any else s.maxlist
    maxlist = max([maxlist] + [getattr(sg, "ser_len", 0) for sg in sigs.values()])   # linked nodes written out
    text_io = io_any and any(reads_text(p) for p in (pa, pb))
    if text_io:
        maxlist = max(maxlist, s.maxch + 1)      # a line of text fits in a Python list
    if any(p.lang == "python" and py_frontend.reads_text_lines(p.tree) for p in (pa, pb)):
        # a line read as text holds numbers written out in digits
        digits = len(str(max(abs(s.int_range[0]), abs(s.int_range[1])))) + 1 if s.int_range else 20
        maxlist = max(maxlist, min(40, 2 * (digits + 1)))     # room for a line of two numbers
    # a table with a fixed size in the source, such as [0] * 256, must fit in a translated list
    maxlist = max([maxlist] + [n for p in (pa, pb) if p.lang == "python" for n in _list_sizes(p.tree)])
    if any(p.lang == "python" and re.search(r"\.extend\(|\+=", p.source) for p in (pa, pb)):
        maxlist = max(maxlist, 2 * s.maxn)      # two input lists joined together
    for p, fn, other in ((pa, func_a, pb), (pb, func_b, pa)):
        if p.lang != "python":
            continue
        try:
            ov = _py_overrides(p, fn, sigs.get(other.label)) if fn != py_frontend.SCRIPT else None
            code, sig, ignored = py_frontend.translate_python(p.tree, fn, f"prog{p.label}_", ov, maxlist, text_io)
            code = f"#define EQUIV_SIDE {0 if p.label == 'A' else 1}\n" + code
            translations[p.label] = (code, ignored, ov)
            sigs[p.label] = sig
        except py_frontend.Unsupported as e:
            untranslatable[p.label] = e
            R.errors.append(_error_info(p, e))
    if untranslatable:
        lines = []
        for info in R.errors:
            where = f"line {info['line']}" if info["line"] else "the function"
            lines.append(f"* **{info['program']}** (`{info['file']}`), {where}: {info['reason']}")
            if info["code"]:
                lines.append(f"  * code: `{info['code']}`")
            lines.append(f"  * how to fix: {info['fix']}")
        st.append(Stage("4. Python -> C translation", "error", "\n".join(lines) +
                        "\n\nCBMC only reads C, so without a translation nothing can be proved.",
                        [(f"{i['program']}: {i['file']} around line {i['line']}", "text", i["context"])
                         for i in R.errors if i["context"]]))
        first = R.errors[0]
        where = f" (program {first['program']}, line {first['line']}: `{first['code']}`)" if first["line"] else ""
        return _finish(R, "UNKNOWN", "?", "", "The Python program uses something the translator does not support"
                       + where + f": {first['reason']}. How to fix: {first['fix']}", "")
    sa, sb = sigs["A"], sigs["B"]
    program = sa.program or sb.program
    if sa.program != sb.program:
        probs = ["one side is a whole program (C `main` / Python top-level code) and the other is a single "
                 "function: pick `main` / *whole program* on both sides, or a function on both sides"]
    elif program:
        probs = []
    else:
        probs = harness.match_inputs(sa, sb)
    if program:
        sig_text = ("Both sides are **whole programs**: they get the same standard input (whole numbers, "
                    f"at most {s.maxtok} of them, laid out on lines), and what they print and their exit status "
                    "are compared. C `scanf` reads numbers; Python `input()` reads a line.")
    else:
        sig_text = (f"* **A**: `{sa.describe()}`\n* **B**: `{sb.describe()}`\n\n"
                    "Each function is reduced to a list of *inputs* (a number, or an array with its length). "
                    "An `int n` / `len` parameter right after an array is read as that array's length.")
        if io_any:
            sig_text += ("\n\nA program reads standard input or prints, so the harness also gives both the same "
                         "standard input and compares what they print.")
    if probs:
        st.append(Stage("3. Function signatures and input matching", "error",
                        sig_text + "\n\n**The two functions cannot be compared:**\n" +
                        "\n".join(f"* {x}" for x in probs)))
        return _finish(R, "ERROR", "?", "", "The two functions take different inputs.", "\n".join(probs))
    st.append(Stage("3. Function signatures and input matching", "ok", sig_text,
                    table=None if program else _sig_table(sa, sb)))

    # ---- stage 4: Python -> C
    if pa.lang == "python" or pb.lang == "python":
        blocks, lines, status = [], [], "ok"
        for lbl in ("A", "B"):
            if lbl in translations:
                code, ignored, ov = translations[lbl]
                tus[lbl] = code
                lines.append(f"* **{lbl}**: translated to C" +
                             (f" (parameter types taken from the C program: `{ov}`)" if ov else
                              " (types from hints / inference)"))
                if ignored:
                    lines.append(f"  * top-level statements ignored (not part of the function): "
                                 + "; ".join(f"`{x}`" for x in ignored[:5]))
                blocks.append((f"{lbl}: generated C", "c", code))
        st.append(Stage("4. Python -> C translation", status, "\n".join(lines), blocks))
    else:
        st.append(Stage("4. Python -> C translation", "skip", "Both programs are C: nothing to translate."))

    # ---- stage 5: C translation units
    blocks = []
    for p in (pa, pb):
        path = os.path.join(R.workdir, f"prog{p.label}.c")
        with open(path, "w", encoding="utf-8") as f:
            f.write(tus[p.label])
        if p.lang == "c":
            blocks.append((f"prog{p.label}.c (from {p.filename}, symbols renamed with prog{p.label}_)", "c",
                           tus[p.label]))
    st.append(Stage("5. C programs given to CBMC", "ok",
                    "Every function and global defined in a C file is renamed with a `progA_` / `progB_` prefix "
                    "(and its `main` becomes `progA_main`), so both programs and the harness link together. "
                    "Translated Python is already prefixed.", blocks))

    # ---- stages 6 + 7: harness and CBMC. Loop bounds are raised automatically; if CBMC runs out of
    # time on the full input range, the range is narrowed (x10) and CBMC tries again.
    ranges = [s.int_range]
    numeric = any(i.cat in ("int", "float") for i in sa.inputs) or io_any
    io_cfg = {"maxtok": s.maxtok, "outmax": s.outmax, "strict": s.strict_ws, "ref": s.input_ref,
              "maxch": s.maxch if text_io else 0} if io_any else None
    longest = max([len(x) for p in (pa, pb) for x in _string_literals(p)] + [0])
    if program and text_io:
        # text input: the input range does not apply; the input gets shorter instead
        ranges = [s.int_range]
        maxchs = [m for m in (s.maxch, s.maxch - 2, s.maxch - 4) if m >= 2] if s.auto_narrow else [s.maxch]
        ranges = ranges * len(maxchs)
    elif s.auto_narrow and numeric:
        r = s.int_range or (-1000, 1000)
        if s.int_range is None:
            ranges.append(r)
        while (r[1] - r[0]) // 10 >= 20 and len(ranges) < 4:
            r = (r[0] // 10 if r[0] < 0 else r[0], r[1] // 10 if r[1] > 0 else r[1])
            ranges.append(r)
    small = tuple(max(-SMALL, min(SMALL, x)) for x in s.int_range or (-SMALL, SMALL))
    can_shrink = s.auto_narrow and numeric and not io_any and small not in ranges and small[0] < small[1]
    graph = s.auto_narrow and not io_any and matrix_pair.is_matrix_pair(sa, sb) and bool(matrix_pair.smallest(sa, sb))
    if graph:
        # lists of pairs are mostly the edges of a graph: the number of nodes is one of the inputs, and a list
        # of that length does not fit in the model for large numbers. Every small graph is checked, one
        # number of nodes and one number of edges per CBMC run
        ranges = [tuple(max(-GRAPH_SMALL, min(GRAPH_SMALL, x)) for x in s.int_range or (-GRAPH_SMALL, GRAPH_SMALL))]
        can_shrink = False
        if pa.class_methods and pa.class_methods == pb.class_methods:
            for x in sa.inputs + sb.inputs:     # calls to a class: which method each call goes to
                if getattr(x, "max_rows", None):
                    x.ops = len(pa.class_methods)
    heap = next((sg.heap for sg in (sa, sb) if getattr(sg, "heap", None)), None)
    if heap and s.auto_narrow and not io_any:
        # linked nodes: small numbers are enough to make every shape of up to `pool` nodes (they are also the
        # node numbers), and the keys in them can still be in any order
        ranges = [r for r in ranges if r[1] - r[0] <= 200] or ranges[-1:]
        ranges = [tuple(max(-GRAPH_SMALL, min(GRAPH_SMALL, x)) for x in s.int_range or (-GRAPH_SMALL, GRAPH_SMALL))]
        can_shrink = False
    # text inputs: if any character at all takes too long, all texts made of four characters are checked
    alphabet = None
    letters = ""
    if not program and s.auto_narrow and any(harness.is_stringy(a, b) for a, b in zip(sa.inputs, sb.inputs)):
        for ch in "".join(_text_literals(pa) + _text_literals(pb))[:2] + "abA0 ":
            if ch not in letters and " " <= ch <= "~":
                letters += ch
        letters = letters[:4]
        ranges.append(ranges[-1])
    files = ["harness.c", "progA.c", "progB.c", "equiv_models.c"]
    rec_funcs = sorted({m for lbl in ("A", "B") for m in re.findall(
        r"\b(prog[AB]_\w+)\s*\([^;{)]*\)\s*\{", tus[lbl]) if re.search(r"\b%s\s*\(" % m, _body_after(tus[lbl], m))})
    deadline = time.time() + s.timeout
    # parts for a slow check: about half the CPU threads, so the whole run and the small-number runs next to
    # them still get a core each
    n_parallel = min(16, s.parallel or max(1, (os.cpu_count() or 1) // 2) or 1)
    attempts = []
    narrow_note = ""
    narrow_why = "in time"
    loops = None
    used_maxch = s.maxch
    edge_found = False      # a difference outside the range, found by the run with every value
    outgrown = None         # an input where a Python integer does not fit in the 64-bit model
    settled = False         # decided value by value, without the runs below
    proved = None           # (lo, hi, run) proved value by value
    one = harness.one_number(sa, sb, io_cfg, program)
    both_c = pa.lang == pb.lang == "c"
    vrange = ((0, 255) if any(x.inputs[0].unsigned for x in (sa, sb)) else (-128, 127)) if one and one[2] == "char" \
        and both_c else (1, 127) if one and one[2] == "char" else next((r for r in ranges if r), None)
    if one and vrange:
        lo, hi = vrange
        if any(x.inputs[0].unsigned for x in (sa, sb)) and (both_c or all(x.inputs[0].unsigned for x in (sa, sb))):
            lo = max(lo, 0)
        hsrc, _ = harness.generate(sa, sb, s.maxn, vrange if one[2] == "int" else ranges[0], s.compare_arrays, maxlist,
                                   io_cfg, condition=s.condition)
        with open(os.path.join(R.workdir, "harness_values.c"), "w", encoding="utf-8") as f:
            f.write(harness.by_value(hsrc, one[0], one[1]))
        steps = [-20, 21, 41, 51, 61, 81, 101, 151, 301, 501, 751, 1001]     # small values first: the quickest
        groups = [(max(lo, a), min(hi, b - 1)) for a, b in zip(steps, steps[1:])] + \
            [(max(lo, 1001), hi), (lo, min(hi, -21))]
        v = cbmc_runner.run_values(R.workdir, files, [g for g in groups if g[0] <= g[1]],
                                   min(60, 0.35 * s.timeout), one[0])
        rng, props = vrange, []
        # the values that were all proved, without a gap, around the smallest group
        a = b = None
        for x, y in v["proved"]:
            if x <= max(lo, min(hi, 0)) <= y:
                a, b = x, y
        if a is not None:
            for x, y in v["proved"]:
                b = y if x == b + 1 else b
            for x, y in reversed(v["proved"]):
                a = x if y == a - 1 else a
            proved = (a, b, v["run"])
        run = v["found"]
        if run is None and v["overflow"]:
            case = [v["overflow"][0]]
            _, differs, _ = _confirm(R, pa, pb, sa, sb, gcc_srcs, case, s)
            if differs is not False:
                run = v["overflow"][1]
            else:
                outgrown = case
                if proved:
                    run, rng = proved[2], proved[:2]
        elif run is None and proved and proved[0] <= lo and proved[1] >= hi and (s.int_range or one[2] == "char"):
            run = proved[2]
            rng = s.int_range
        settled = run is not None
        if settled and run["returncode"] == 0 and one[2] == "int" and rng:
            # proved for the range: a quick run with every value (INT_MIN, ...); a difference there counts only
            # if the real programs show it too
            hall, _ = harness.generate(sa, sb, s.maxn, None, s.compare_arrays, maxlist, io_cfg, condition=s.condition)
            with open(os.path.join(R.workdir, "harness_all.c"), "w", encoding="utf-8") as f:
                f.write(hall)
            er = cbmc_runner.run(R.workdir, ["harness_all.c"] + files[1:], 66, min(20, 0.15 * s.timeout),
                                 extra=["-D", "EQUIV_ALL_VALUES"])
            bad = [x for x in cbmc_runner.parse_results(er["output"]) if x["kind"] == "equivalence"
                   and x["status"] == "FAILURE"] if er["returncode"] == 10 else []
            if bad:
                try:
                    ecase = _cex_from_trace(cbmc_runner.trace_values(cbmc_runner.trace_for(er["output"], bad[0]["id"])),
                                            sa, sb, s.maxn)[0]
                    _, differs, _ = _confirm(R, pa, pb, sa, sb, gcc_srcs, ecase, s)
                except Exception:       # noqa: BLE001 - the answer for the range stands
                    differs = None
                if differs is True:
                    run = dict(er, parts=1, decided_by="a run with every value")
                    edge_found = True
                    with open(os.path.join(R.workdir, "harness_values.c"), "w", encoding="utf-8") as f:
                        f.write(hall)
        if settled:
            hsrc = open(os.path.join(R.workdir, "harness_values.c"), encoding="utf-8").read()
            props = cbmc_runner.parse_results(run["output"])
            base, cap = 5000, 5000
            attempts.append({"run": 1, "input range": f"[{rng[0]}, {rng[1]}]" if rng else "all values", "unwind": base,
                             "per-loop bounds": "-", "seconds": round(run["seconds"], 1),
                             "parallel parts": run["parts"], "decided by": run["decided_by"],
                             "result": "all properties hold" if run["returncode"] == 0 else "difference found"})
        elif proved:        # nothing to gain from ranges that are already proved
            ranges = [r for r in ranges if r is None or r[0] < proved[0] or r[1] > proved[1]] or ranges[:1]
    if settled:
        ranges = []
    for ri, rng in enumerate(ranges):
        if text_io and program:
            used_maxch = maxchs[ri]
            io_cfg["maxch"] = used_maxch
        if program:
            hsrc = harness.generate_program(sa, sb, s.maxtok, s.outmax, rng, s.strict_ws, s.input_ref,
                                            used_maxch if text_io else 0)
        else:
            alphabet = letters if letters and ri == len(ranges) - 1 else None
            hsrc, _ = harness.generate(sa, sb, s.maxn, rng, s.compare_arrays, maxlist, io_cfg, alphabet, s.condition)
        with open(os.path.join(R.workdir, "harness.c"), "w", encoding="utf-8") as f:
            f.write(hsrc)
        last = ri == len(ranges) - 1
        # leave time for the narrower ranges: this range may use 60% of what is left
        range_deadline = deadline if last else time.time() + 0.45 * (deadline - time.time())
        base = max(s.unwind, s.maxn + 2)
        if text_io:     # loops over the characters of the input
            base = max(base, (used_maxch if program else s.maxch) + 2)
        if any(p.lang == "python" for p in (pa, pb)):
            # translated Python copies and compares string literals with loops
            base = max(base, max([len(x) for p in (pa, pb) if p.lang == "python" for x in _string_literals(p)]
                                 + [0]) + 2)
        model_bound = base
        if io_any:      # printf/scanf walk through their format strings; reading walks through the input
            model_bound = max(base, longest + 2, s.maxtok + 2)
        if any(p.lang == "python" for p in (pa, pb)):
            model_bound = max(model_bound, maxlist + 1)    # Python helpers walk over lists of up to maxlist items
        fixed = sorted({n + 2 for p in (pa, pb) for n in _fixed_bounds(p)})     # loops with a fixed length
        cap = max([s.unwind_cap(rng), base, model_bound] + fixed)
        parts = harness.split_parts(sa, sb, rng, s.maxn, io_cfg, program, n_parallel) if n_parallel > 1 else []
        if graph:
            parts = matrix_pair.graph_parts(sa, sb, rng)
            if pa.class_methods and pa.class_methods == pb.class_methods:
                parts = matrix_pair.class_parts(sa, sb, len(pa.class_methods), rng)
            base = max(s.unwind, GRAPH_SMALL + 5)
        if heap and not io_any:
            # one CBMC run for each shape of the linked nodes: the links are then known, only numbers vary
            k = next(i for i, x in enumerate(sa.inputs) if x.name == "shape")
            parts = [f"-D EQUIV_SHAPE={j} -D EQUIV_SPLIT=(in{k}_shape=={j})" for j in range(heap["shapes"])]
        unwindset = {}
        if model_bound > base:
            # the loops of the models (printf, scanf, Python helpers) get the bound they need from the start;
            # the programs' own loops start small and grow only if they need to
            if loops is None:
                loops = cbmc_runner.list_loops(R.workdir, files)
            unwindset = {lp: model_bound for lp in loops if not lp.startswith(("progA_", "progB_"))}
            if not loops:
                base = model_bound
        hunts = [] if graph else \
            [c for c in (harness.small_inputs(sa, sb, rng, s.maxn, io_cfg, program, b) for b in (3, 30)) if c]
        if rng and not program and not io_any and not matrix_pair.is_matrix_pair(sa, sb) and alphabet is None:
            hunts.append(cbmc_runner.ALL_VALUES)        # INT_MIN, NaN, ...: values outside the range
        # recursion starts shallow (each level of a function that calls itself twice doubles the work)
        unwindset.update({f: REC_START for f in rec_funcs})
        products = matrix_pair.is_matrix_pair(sa, sb) and any(
            "EQUIV_PRODUCT(" in open(os.path.join(R.workdir, f), encoding="utf-8").read() for f in ("progA.c", "progB.c"))
        while True:
            run = cbmc_runner.run_portfolio(R.workdir, files, base, range_deadline - time.time(), unwindset,
                                            parts, hunts, SINGLE_SLICE, products, parts_only=graph or bool(heap))
            if run.get("edge_output"):
                # the range is proved, and the run with every value found a difference: it counts only if
                # the real programs show it too (else it is C undefined behaviour, such as an overflow)
                eprops = cbmc_runner.parse_results(run["edge_output"])
                bad = next(x for x in eprops if x["kind"] == "equivalence" and x["status"] == "FAILURE")
                try:
                    ecase = _cex_from_trace(cbmc_runner.trace_values(cbmc_runner.trace_for(run["edge_output"], bad["id"])),
                                            sa, sb, s.maxn)[0]
                    _, differs, _ = _confirm(R, pa, pb, sa, sb, gcc_srcs, ecase, s)
                except Exception:       # noqa: BLE001 - the answer for the range stands
                    differs = None
                if differs is True:
                    run["output"], run["returncode"] = run["edge_output"], 10
                    run["decided_by"] = "a run with every value"
                    edge_found = True
            props = cbmc_runner.parse_results(run["output"])
            unw_f = [x for x in props if x["kind"] == "unwind" and x["status"] == "FAILURE"]
            # a counterexample found with loops not yet fully unwound is still a real run of both programs,
            # so stop raising bounds at once (this includes a Python integer that outgrows 64 bits)
            eq_fail = any(x["kind"] in ("equivalence", "pyoverflow") and x["status"] == "FAILURE" for x in props)
            all_hold = run["returncode"] == 0 or (run["returncode"] == 10 and not any(
                x["status"] == "FAILURE" and x["kind"] != "reach" for x in props))
            attempts.append({"run": len(attempts) + 1,
                             "input range": (f"[{rng[0]}, {rng[1]}]" if rng else "all values") +
                             (f", characters {alphabet!r}" if alphabet else ""),
                             "unwind": base,
                             "per-loop bounds": ", ".join(f"{k}:{v}" for k, v in sorted(unwindset.items())
                                                          if k.startswith(("progA_", "progB_"))) or "-",
                             "seconds": round(run["seconds"], 1),
                             "parallel parts": run.get("parts") or 1,
                             "decided by": run.get("decided_by", "-"),
                             "result": "out of memory" if run.get("out_of_memory") else
                             "timeout" if run["timeout"] else
                             ("difference found" if eq_fail else
                              (f"{len(unw_f)} loop(s) need more unwinding" if unw_f else
                               ("all properties hold" if all_hold else f"exit {run['returncode']}")))})
            if run["timeout"] or eq_fail or not unw_f or run["returncode"] not in (0, 10):
                break
            grown = False
            for x in unw_f:
                lid = cbmc_runner.loop_id(x["id"])
                cur = unwindset.get(lid, base)
                if lid and cur < cap:
                    if x["id"].endswith(".recursion"):
                        new = cur * 2
                    else:       # straight to the next fixed loop length in the source, if there is one
                        new = max(cur * 4, next((n for n in fixed if n > cur), 0))
                    unwindset[lid] = min(cap, new)
                    grown = True
            if not grown or time.time() >= range_deadline - 1:
                break
        # printing more than the output limit for large numbers (a loop that prints n stars): smaller numbers
        # may stay inside the limit, so this is retried on the narrower range as well
        too_much_output = not eq_fail and any(x["status"] == "FAILURE" and (x["desc"].startswith("model capacity: program") or
                                                                       "prints more than IO_OUTMAX" in x["desc"])
                                              for x in props)
        only_overflow = eq_fail and not program and not io_any and rng and s.auto_narrow and not any(
            x["kind"] == "equivalence" and x["status"] == "FAILURE" for x in props)
        if only_overflow and time.time() < deadline - 2:
            # the model stops where a Python integer outgrows 64 bits. If the real programs agree there, the
            # inputs below it can still be checked
            bad = next(x for x in props if x["kind"] == "pyoverflow" and x["status"] == "FAILURE")
            case = _cex_from_trace(cbmc_runner.trace_values(cbmc_runner.trace_for(run["output"], bad["id"])),
                                   sa, sb, s.maxn)[0]
            _, differs, _ = _confirm(R, pa, pb, sa, sb, gcc_srcs, case, s)
            if differs is False:
                if ri + 1 < len(ranges):
                    outgrown = case
                    continue
        lists_full = not eq_fail and not io_any and not unw_f and s.auto_narrow and any(
            x["status"] == "FAILURE" and x["kind"] == "capacity" and (
                "grew past" in x["desc"]) for x in props)
        if lists_full and time.time() < deadline - 2:
            # a list whose length is one of the inputs ([0] * n) does not fit in the model: try small numbers
            if can_shrink and not letters:
                ranges[ri + 1:] = [small]
                can_shrink = False
            if ri + 1 < len(ranges) and not letters:
                narrow_why = "without a list outgrowing the model"
                continue
        if (not run["timeout"] and not too_much_output) or last or time.time() >= deadline - 2:
            break
        narrow_why = "inside the output limit" if too_much_output and not run["timeout"] else "in time"
    if graph and pa.class_methods and run["timeout"] and run.get("parts_proved") and s.auto_narrow:
        # out of time on the longest sequences of calls: every shorter sequence may still be proved
        proved = set(run["parts_proved"])
        calls_of = lambda p: int(re.search(r"-D LO_dim_\w+?=(\d+)", p).group(1))
        most_calls = max(calls_of(p) for p in parts)
        best = next((d for d in range(most_calls - 1, 2, -1)
                     if all(p in proved for p in parts if calls_of(p) <= d)), None)
        if best:
            run = dict(run, timeout=False, returncode=0, output=run["proved_text"],
                       decided_by=f"every sequence of up to {best} calls")
            props = cbmc_runner.parse_results(run["output"])
            eq_fail = False
            for x in sa.inputs + sb.inputs:
                if getattr(x, "max_rows", None):
                    x.max_rows = best
            attempts.append({"run": len(attempts) + 1, "input range": f"[{rng[0]}, {rng[1]}]", "unwind": base,
                             "per-loop bounds": "-", "seconds": 0, "parallel parts": len(proved),
                             "decided by": run["decided_by"],
                             "result": f"all properties hold for up to {best} calls ({most_calls} did not finish)"})
    used = rng
    if one and one[2] == "char" and settled:
        pass
    elif outgrown is not None and used != s.int_range:
        narrow_note = (f"For larger numbers (for example {_fmt_case(sa.inputs, outgrown)}) a Python integer grows past "
                       f"64 bits, which the C model cannot represent, so the proof covers [{used[0]}, {used[1]}].")
    elif text_io and program and used_maxch != s.maxch:
        narrow_note = (f"CBMC could not finish on inputs of up to {s.maxch} characters {narrow_why}, so the input "
                       f"was shortened to at most {used_maxch} characters.")
    elif graph and used != s.int_range and any(getattr(x, "max_rows", 0) for x in sa.inputs):
        narrow_note = (f"The two classes get the same sequence of calls ({', '.join(pa.class_methods)}), and the results "
                       f"of the calls are compared. Every sequence of up to "
                       f"{max(matrix_pair.largest(sa, sb).values())} calls is checked, with numbers from {used[0]} "
                       f"to {used[1]} (the object is made with each of these numbers too), one CBMC run for each "
                       f"number of calls. Longer sequences are not covered.")
    elif heap and used != s.int_range:
        if heap["pool"] == 1:
            narrow_note = (f"The input is a {heap['struct']} struct: every value of its fields from {used[0]} to "
                           f"{used[1]} is checked (a buffer inside it holds up to {heap_pair.BUF} numbers). After "
                           f"the call, the whole struct is compared field by field.")
        else:
            narrow_note = (f"The inputs are linked nodes ({heap['struct']}): every structure of up to {heap['pool']} "
                           f"nodes (lists and trees, no shared nodes, {heap['shapes']} shapes, one CBMC run each) is "
                           f"checked, with numbers from {used[0]} to {used[1]} in them. After the call, everything "
                           f"reachable from the pointers is compared node by node. Larger structures are not covered.")
    elif graph and used != s.int_range:
        narrow_note = (f"The inputs look like a graph (a number and a list of pairs), so every small case is checked: "
                       f"numbers from {used[0]} to {used[1]} (also as node numbers in the pairs) and lists of 0 to "
                       f"{matrix_pair.MAX_SIDE} pairs, one CBMC run for each number of nodes and of pairs. Larger "
                       f"graphs are not covered.")
    elif used != s.int_range:
        narrow_note = (f"CBMC could not finish on the full input range "
                       f"({'all values' if s.int_range is None else f'[{s.int_range[0]}, {s.int_range[1]}]'}) "
                       f"{narrow_why}, so the range was narrowed to [{used[0]}, {used[1]}].")
    if alphabet:
        narrow_note = (narrow_note + " " if narrow_note else "") + (
            f"CBMC could not finish in time with every character, so the texts were limited to the four characters "
            f"{', '.join(repr(c) for c in alphabet)}.")
    if edge_found:
        narrow_note = (narrow_note + " " if narrow_note else "") + (
            "The range was proved equal, but a quick extra run with every value (also outside the range) found the "
            "difference below, and running both programs confirmed it.")
    rng_txt = f"integers limited to [{used[0]}, {used[1]}]" if used else "all integer values"
    if program and text_io:
        h_text = (f"Nondeterministic standard input: any text of 0..{used_maxch} characters (letters, digits, "
                  "punctuation, spaces and line breaks), the same for both programs. Only "
                  f"{harness.REF_TEXT[s.input_ref]} counts. Both programs run, and assertions require the same "
                  "printed output" + ("" if s.strict_ws else " (trailing spaces and blank lines at the end are ignored)")
                  + " and the same exit status. A last assertion that must FAIL checks that at least one such input "
                    "exists.")
    elif program:
        h_text = (f"Nondeterministic standard input: 0..{s.maxtok} whole numbers ({rng_txt}) on any number of lines, "
                  f"the same for both programs. Only {harness.REF_TEXT[s.input_ref]} counts. Both programs run, and "
                  "assertions require the same printed output"
                  + ("" if s.strict_ws else " (trailing spaces and blank lines at the end are ignored)")
                  + " and the same exit status. A last assertion that must FAIL checks that at least one such input "
                    "exists.")
    else:
        h_text = (f"Nondeterministic inputs ({rng_txt}; characters 1..127; arrays and strings of length "
                  f"0..{s.maxn}), both functions are called on the same inputs, and assertions require equal "
                  "results." + (f" Standard input is up to {s.maxtok} numbers and the printed output is compared "
                                "too." if io_any else ""))
    st.append(Stage("6. Equivalence harness", "ok", h_text + (f"\n\n**{narrow_note}**" if narrow_note else ""),
                    [("harness.c", "c", hsrc)]))
    cmd = " ".join(run["cmd"])
    ptable = [{"property": x["id"], "kind": x["kind"], "description": x["desc"], "status": x["status"]} for x in props]
    st.append(Stage("7. CBMC bounded model checking", "ok" if run["returncode"] in (0, 10) else "error",
                    "Loops start with an unwind bound of "
                    f"{base}. When CBMC reports that a loop (or recursive function) needs more, only that loop's "
                    f"bound is raised (x4, up to {cap}, enough for every input value in the range) and CBMC runs "
                    "again. If a run does not finish in time, the input range is narrowed ten-fold and CBMC tries "
                    f"again. Total budget {s.timeout} s.\n\nLast command:\n```\n{cmd}\n```\n"
                    f"Exit code: `{run['returncode']}` (0 = all properties hold, 10 = some property fails).",
                    [("raw CBMC output (last run)", "text", run["output"])], table=attempts))
    if ptable:
        st.append(Stage("7b. CBMC properties (last run)", "info", "", table=ptable))

    if run.get("out_of_memory"):
        return _finish(R, "UNKNOWN", "?", "CBMC",
                       "CBMC ran out of memory on this computer, even on a narrowed input range, so nothing was "
                       "proved either way. Lower 'Max array / string length' or the number range in the sidebar, "
                       "or run the checker on a computer with more memory.", "")
    if run["timeout"]:
        return _finish(R, "UNKNOWN", "?", "CBMC",
                       f"CBMC did not finish within the {s.timeout} s budget, even on a narrowed input range, so "
                       "nothing was proved either way. Raise the time budget in the sidebar.", "")
    reach = [x for x in props if x["kind"] == "reach"]
    if reach and reach[0]["status"] == "SUCCESS" and not run["timeout"] and run["returncode"] in (0, 10) and \
            not [x for x in props if x["kind"] == "unwind" and x["status"] == "FAILURE"]:
        st.append(Stage("8. Verdict", "warn", "No standard input of the allowed size is read completely by "
                        "both programs, so there is nothing to compare."))
        return _finish(R, "UNKNOWN", "?", "CBMC",
                       "No input works for both programs: there is no standard input (up to "
                       f"{s.maxtok} numbers) that {harness.REF_TEXT[s.input_ref].replace('input that ', '')}. "
                       "They probably expect the input in different layouts (for example one number per line vs "
                       "all numbers on one line). Change 'Which inputs count' in the sidebar, or the programs.", "")
    if run["returncode"] not in (0, 10) or not props:
        st[-1].status = "error"
        return _finish(R, "ERROR", "?", "CBMC", "CBMC could not process the programs (see raw output in stage 7).",
                       run["output"][-3000:])

    fails = lambda k: [x for x in props if x["kind"] == k and x["status"] == "FAILURE"]
    eq_f, unw_f, nob_f, cap_f, oth_f, ovf_f = (fails("equivalence"), fails("unwind"), fails("no-body"),
                                               fails("capacity"), fails("other"), fails("pyoverflow"))
    warn = ""
    if oth_f:
        warn = "\n\nOther properties failed (shown for information, they do not decide equivalence):\n" + \
               "\n".join(f"* `{x['id']}`: {x['desc']}" for x in oth_f)

    # a difference (eq_f), or a Python integer that would not fit in 64 bits (ovf_f): replay on the real programs
    for failed, what in ((eq_f, "difference"), (ovf_f, "overflow")):
        if not failed:
            continue
        trace = cbmc_runner.trace_for(run["output"], failed[0]["id"])
        vals = cbmc_runner.trace_values(trace)
        if program:
            case, in_rows, model = [], [], {}
        else:
            case, in_rows, model = _cex_from_trace(vals, sa, sb, s.maxn)
        stdin = None
        if io_any:
            stdin = _stdin_from_trace(vals, text_io)
            if stdin or program:
                in_rows.append({"input": "standard input", "value": repr(stdin)})
            for i, (side, sig) in enumerate((("A", sa), ("B", sb))):
                printed = "prints " + repr(_render_output(vals, i))
                if program:
                    exc = cbmc_runner.to_number(vals.get(f"exc_{side}", "0")) if sig.exc_symbol else 0
                    status = cbmc_runner.to_number(vals.get(f"status_{side}", "0"))
                    model[side] = printed + (f", then raises {py_frontend.exc_name(exc)}" if exc and exc != 16
                                             else f", exit status {status}")
                else:
                    model[side] = model[side] + "; " + printed
        real, confirmed, why = _confirm(R, pa, pb, sa, sb, gcc_srcs, case, s, stdin, program)
        real_printed = real.pop("printed", None) if real else None
        if program:
            case_txt = f"standard input {stdin!r}"
            call_a, call_b = f"A: {pa.filename} < {stdin!r}", f"B: {pb.filename} < {stdin!r}"
        else:
            case_txt = _fmt_case(sa.inputs, case) + (f", standard input {stdin!r}" if io_any else "")
            if pa.class_methods and pa.class_methods == pb.class_methods:
                case_txt = _calls_text(pa, case) or case_txt
            call_a = f"A: {sa.name}({_fmt_case(sa.inputs, case)})"
            call_b = f"B: {sb.name}({_fmt_case(sb.inputs, case)})"
        if what == "overflow":
            m = re.match(r"prog([AB])_", failed[0]["id"])
            for side in ("A", "B"):
                if m and m.group(1) == side:
                    model[side] = "a Python int grows past 64 bits (the C model stops here)"
                elif "?" in model[side]:
                    model[side] = "(not reached in CBMC's trace)"
        rows = [{"": "CBMC model", "Program A": model["A"], "Program B": model["B"]}]
        if real:
            rows.append({"": "real program run", "Program A": real["A"], "Program B": real["B"]})
        R.counterexample = in_rows
        R.cex = {"calls": [call_a, call_b], "inputs": in_rows, "rows": rows, "confirmed": confirmed,
                 "kind": what, "why": why, "stdin": stdin,
                 "printed": real_printed if real_printed else
                 ({"A": _render_output(vals, 0), "B": _render_output(vals, 1)} if stdin is not None else None)}
        if what == "difference":
            intro = (f"CBMC found inputs on which the two functions disagree (property `{failed[0]['id']}`: "
                     f"{failed[0]['desc']}).")
        else:
            intro = (f"In the translated Python, a result does not fit in a 64-bit integer (`{failed[0]['id']}`: "
                     f"{failed[0]['desc']}). Python integers never overflow, so the 64-bit model is not exact here.")
        table = [{"": r[""], "A": r["Program A"], "B": r["Program B"]} for r in rows]
        st.append(Stage("8. Counterexample", "ok",
                        intro + " Both real programs were then run on these inputs."
                        f"\n\n* inputs: {case_txt}" + warn,
                        [("counterexample trace (from CBMC)", "text", trace)], table=table))
        ub_sides = [x for x in "AB" if cbmc_runner.to_number(vals.get(f"exc_{x}", "0")) == c_frontend.OOB_CODE]
        py_fine = [x for x, p in (("A", pa), ("B", pb)) if p.lang == "python" and
                   cbmc_runner.to_number(vals.get(f"exc_{x}", "0")) == 0]
        if ub_sides and py_fine:
            # C goes outside its array where the Python program gives a value (a[-1] is the last item in
            # Python): a real difference, not a failure on both sides
            c_side = ub_sides[0]
            return _finish(R, "NOT EQUIVALENT", "NO", "CBMC counterexample",
                           f"On {case_txt} program {c_side} (C) reads or writes outside its array (undefined "
                           f"behaviour, the real program may return anything or crash), while program {py_fine[0]} "
                           f"(Python) {(real or {}).get(py_fine[0]) or model.get(py_fine[0])}.", "")
        c_fine = [x for x, p in (("A", pa), ("B", pb)) if p.lang != "python" and x not in ub_sides and
                  cbmc_runner.to_number(vals.get(f"exc_{x}", "0")) == 0]
        if len(ub_sides) == 1 and c_fine and not program:
            # only one C program goes outside its array, the other one gives a normal result: that is a bug in
            # the first program on this input (it may return anything or crash), so the two are not the same
            c_side, other = ub_sides[0], c_fine[0]
            return _finish(R, "NOT EQUIVALENT", "NO", "CBMC counterexample",
                           f"On {case_txt} program {c_side} reads or writes outside its array (undefined "
                           f"behaviour, the real program may return anything or crash), while program {other} stays "
                           f"inside it and {(real or {}).get(other) or model.get(other)}.", "")
        if ub_sides and "EQUIV_NO_UB" not in (getattr(cbmc_runner.EXTRA, "flags", None) or []):
            R.ub_difference = case_txt          # the real run means little there: look for a difference without it
        if confirmed is True:
            extra = " (Python's integers do not overflow, C's do)" if what == "overflow" else ""
            if ub_sides:
                extra += (f" (on this input program {' and '.join(ub_sides)} goes outside an array, which is "
                          "undefined behaviour in C)")
            return _finish(R, "NOT EQUIVALENT", "NO", "CBMC counterexample (confirmed by running both programs)",
                           f"The programs differ on {case_txt}: A {real['A']}, "
                           f"B {real['B']}{extra}.", "")
        if what == "overflow":
            if confirmed is False:
                return _finish(R, "UNKNOWN", "?", "CBMC",
                               f"On {case_txt} a Python value grows past 64 bits, which the C model "
                               "cannot represent. The real programs agree on that input, but nothing can be proved "
                               "for such inputs. Limit the input range in the sidebar.", "")
            return _finish(R, "UNKNOWN", "?", "CBMC",
                           "A Python value can grow past 64 bits, and the real programs could not be run to check.",
                           "")
        if confirmed is not True and any("equiv_oob" in t for t in tus.values()):
            R.ub_difference = case_txt
        if confirmed is False:
            return _finish(R, "UNKNOWN", "?", "CBMC",
                           f"CBMC reported a difference on {case_txt} that did not happen when the "
                           f"real programs were run ({why or 'both agree'}). This comes from a modelled library "
                           "function (e.g. sqrt) or from C undefined behaviour (such as dividing by zero, where "
                           "Python raises an exception), so no answer is given.", "")
        if nob_f:
            return _finish(R, "UNKNOWN", "?", "CBMC",
                           "CBMC found a difference, but it depends on a library function without a model and the "
                           "real programs could not be run to confirm it.",
                           "\n".join(f"* {x['desc']}" for x in nob_f))
        return _finish(R, "NOT EQUIVALENT", "NO", "CBMC counterexample",
                       f"The programs differ on {case_txt}: A {model['A']}, B {model['B']}.", "")

    if unw_f and not program and not io_any and not eq_f:
        hang = _hangs(R, pa, pb, sa, sb, gcc_srcs, run, unw_f, s)
        if hang:
            case, side, other = hang
            st.append(Stage("8. Counterexample", "ok",
                            f"A loop needed more unwinding than the maximum on {_fmt_case(sa.inputs, case)}. Both real "
                            f"programs were run on that input: program {other[0]} finished ({other[1]}), program "
                            f"{side} did not finish within {HANG_SECONDS} s."))
            R.counterexample = [{"input": i.name, "value": _show_value(v, i.cat, i.kind == 'string')}
                                for i, v in zip(sa.inputs, case)]
            return _finish(R, "NOT EQUIVALENT", "NO", "CBMC + running both programs",
                           f"On {_fmt_case(sa.inputs, case)} program {side} never stops (it was still running after "
                           f"{HANG_SECONDS} s), while program {other[0]} {other[1]}.", "")
    reasons = []
    if unw_f and "EQUIV_NO_UB" not in (getattr(cbmc_runner.EXTRA, "flags", None) or []) and any("equiv_oob;" in t for t in tus.values()):
        R.ub_difference = "some inputs"     # the loop may only run on through memory outside an array: look again
    if unw_f:
        reasons.append(f"some loops/recursion still need more unwinding than the maximum ({cap}) - they may not "
                       "terminate for some inputs, or the maximum is too small")
    cap_io = [x for x in cap_f if x["desc"].startswith("model capacity")]
    cap_py = [x for x in cap_f if not x["desc"].startswith("model capacity")]
    if cap_io:
        reasons.append("for some inputs a program prints more than the output limit, or reads a longer line than "
                       "the input limit (raise 'Most printed items compared' / lower 'Most numbers in the standard "
                       "input' in the sidebar): " + "; ".join(sorted({x['desc'] for x in cap_io})))
    if cap_py:
        reasons.append("a list grew beyond the maximum list size, or a math function was called too often: " +
                       "; ".join(sorted({x['desc'] for x in cap_py})))
    if nob_f:
        reasons.append("the code calls library functions CBMC has no model for: " +
                       ", ".join(sorted({x['desc'].replace('no body for callee ', '') for x in nob_f})))
    if reasons:
        st.append(Stage("8. Verdict", "warn", "No difference was found, but the proof is incomplete:\n" +
                        "\n".join(f"* {r}" for r in reasons) + warn))
        return _finish(R, "UNKNOWN", "?", "CBMC (bounded, incomplete)",
                       "CBMC found no difference, but could not finish the proof: " + "; ".join(reasons) + ".", "")

    has_int = any(i.cat in ("int", "float") for i in sa.inputs) or not letters
    scope = (f"for every input with integers in [{used[0]}, {used[1]}]" if used and has_int
             else "for every input" if not alphabet else "for every text made of the four characters listed below") + (f" and arrays/strings of length up to {s.maxn}" if any(
                 i.kind in ("array", "string") for i in sa.inputs) and not matrix_pair.is_matrix_pair(sa, sb) else "")
    if matrix_pair.is_matrix_pair(sa, sb):
        scope += " and " + matrix_pair.size_text(sa, sb)
    if s.condition.strip():
        scope += f" for which the condition `{s.condition.strip()}` holds"
    exc_note = " (including which exceptions they raise)" if any(
        x.exc_symbol and x.lang == "python" for x in (sa, sb)) else ""
    if any(x.exc_symbol and x.lang == "c" and "equiv_div0;" in tus.get(lbl, "") for x, lbl in ((sa, "A"), (sb, "B"))):
        exc_note += " (a division by zero counts as the same failure on both sides)"
    if len(tus) == 2 and all("equiv_oob;" in t for t in tus.values()):
        narrow_note = (narrow_note + " " if narrow_note else "") + (
            "Inputs on which both C programs read or write outside an array (undefined behaviour) count as the same "
            "failure.")
    st.append(Stage("8. Verdict", "ok", "All equivalence assertions hold and all unwinding assertions pass, so the "
                    "loops were fully explored: this is a proof, not a test." + warn))
    method = "CBMC proof" + (" (four characters only)" if alphabet else " (narrowed input range)" if narrow_note else "")
    if program and text_io:
        return _finish(R, "EQUIVALENT", "YES", method,
                       f"CBMC proved the two programs print the same output and end the same way{exc_note} for "
                       f"every standard input of up to {used_maxch} characters (any letters, digits, punctuation, "
                       f"spaces and line breaks) that is "
                       f"{harness.REF_TEXT[s.input_ref].replace('input that ', 'what ')}." +
                       (f" {narrow_note}" if narrow_note else ""), "")
    if program:
        nums = f"numbers in [{used[0]}, {used[1]}]" if used else "numbers"
        return _finish(R, "EQUIVALENT", "YES", method,
                       f"CBMC proved the two programs print the same output and end the same way{exc_note} for "
                       f"every standard input of up to {s.maxtok} whole {nums}, on any lines, that is "
                       f"{harness.REF_TEXT[s.input_ref].replace('input that ', 'what ')}." +
                       (f" {narrow_note}" if narrow_note else ""), "")
    reads = any(re.search(r"\b(scanf|getchar|fgets|gets|input|stdin)\b", p.source) for p in (pa, pb))
    io_note = (", print the same output" + ((f" (standard input: up to {s.maxch} characters)" if text_io else
                                             f" (standard input: up to {s.maxtok} numbers)") if reads else "")
               if io_any else "")
    return _finish(R, "EQUIVALENT", "YES", method,
                   f"CBMC proved the functions give the same result{exc_note}{io_note} {scope}." +
                   (f" {narrow_note}" if narrow_note else ""), "")


def _calls_text(prog, case):
    """The calls of a counterexample for two classes, as code: c = LRUCache(2); c.put(0, 3); c.get(0)."""
    try:
        c = py_classes.main_class(ast.parse(prog.source))
        methods = py_classes.public_methods(c)
        names = sorted(methods)
        init = [str(v) for v in case[:-1]]
        steps = []
        for row in case[-1]:
            row = [int(x) for x in row]
            m = methods[names[row[0] % len(names)]]
            k = len(m.args.args) - 1 - len(m.args.defaults)
            steps.append(f"{m.name}({', '.join(str(x) for x in row[1:1 + k])})")
        return f"{c.name}({', '.join(init)}), then " + ", ".join(steps) if steps else ""
    except Exception:       # noqa: BLE001 - the plain view is still right
        return ""


def _case_sizes(sa, sb, case):
    """The value of every size parameter in a concrete case with matrices."""
    dims = {}
    for v, labels in zip(case, matrix_pair.shapes(sa, sb)[0]):
        for name, n in zip(labels or [], [len(v), len(v[0]) if v and isinstance(v[0], list) else 0] if labels else []):
            if isinstance(name, str) and (n or name not in dims):
                dims[name] = n
    for s in (sa, sb):
        for c in s.cparams:
            if c.role == "size":
                dims.setdefault(c.name, 1)
    return dims


def _confirm(R, pa, pb, sa, sb, gcc_srcs, case, s, stdin=None, program=False):
    """Run both real programs on the counterexample. -> ({A, B} outcomes or None, True/False/None, reason)"""
    try:
        if program:
            res = {}
            for p in (pa, pb):
                runner = (concrete.CProgram if p.lang == "c" else concrete.PyProgram)(p.source, R.workdir, p.label)
                res[p.label] = runner.run(stdin)
            eq, why = concrete.same_program_result(res["A"], res["B"], s.strict_ws)
            out = {k: _program_outcome(r, s.strict_ws) for k, r in res.items()}
            out["printed"] = {k: r["out"] for k, r in res.items()}
            return out, (not eq), why
        if matrix_pair.is_matrix_pair(sa, sb):
            dims = _case_sizes(sa, sb, case)
            got = []
            for p, sig in ((pa, sa), (pb, sb)):
                r = _make_runner(p, sig, None, R.workdir).run([case])[0] if p.lang == "python" else \
                    matrix_pair.run_c(sig, gcc_srcs[p.label], case, dims, R.workdir, p.label, concrete.RunnerError)
                got.append(matrix_pair.outcome(sig, r, case, dims))
            eq, ta, tb = matrix_pair.same(*got)
            return {"A": ta, "B": tb}, (not eq), ""
        got = {}
        for p, sig in ((pa, sa), (pb, sb)):
            try:
                got[p.label] = _make_runner(p, sig, gcc_srcs.get(p.label), R.workdir).run(
                    [case], stdin=stdin or "", timeout=HANG_SECONDS * 2)[0]
            except concrete.RunnerError as e:
                if "did not finish" not in str(e):
                    raise
                got[p.label] = None
        if (got["A"] is None) != (got["B"] is None):        # one of them never stops
            out = {k: (_real_outcome(r, sig) if r is not None else
                       f"never stops (still running after {HANG_SECONDS * 2} s)")
                   for (k, r), sig in zip(got.items(), (sa, sb))}
            return out, True, "one program never stops"
        if got["A"] is None:
            return None, None, "neither program finished"
        ra, rb = got["A"], got["B"]
    except concrete.RunnerError as e:
        return None, None, f"the real programs could not be run: {e}"
    eq, why = concrete.same_result(ra, rb, sa, sb, s.compare_arrays, stdin is not None, s.strict_ws)
    out = {"A": _real_outcome(ra, sa), "B": _real_outcome(rb, sb)}
    if why == "arrays differ after the call":       # the same result, but the arrays it was given differ
        names = [i.name for i in sa.inputs if i.kind != "scalar"]
        for k, r in (("A", ra), ("B", rb)):
            arrs = r.get("arrays") or []
            if names and "changes the array" not in out[k]:
                out[k] += ", and leaves " + ", ".join(f"{n} = {v}" for n, v in zip(names, arrs))
    if stdin is not None:
        for k, r in (("A", ra), ("B", rb)):
            out[k] += "; prints " + repr(concrete.normalize_output(r.get("out") or "", s.strict_ws))
        out["printed"] = {"A": ra.get("out") or "", "B": rb.get("out") or ""}
    return out, (not eq), why


def _program_outcome(r, strict):
    text = "prints " + repr(concrete.normalize_output(r["out"], strict))
    if r.get("exc"):
        return text + f", then raises {r['exc']}"
    if r.get("error"):
        return text + f", then {r['error']}"
    return text + f", exit status {r['status']}"


TEXT_READ_C = re.compile(r"\b(getchar|fgets|gets|getc|fgetc)\s*\(")
SCANF_TEXT = re.compile(r"%\*?\d*(?:s|c|\[)")


def reads_text(prog):
    """Does the program read words or characters (not only whole numbers)?"""
    if prog.lang == "python":
        return py_frontend.reads_text_lines(prog.tree)
    if TEXT_READ_C.search(prog.source):
        return True
    for m in re.finditer(r"\bscanf\s*\(\s*\"((?:\\.|[^\"\\])*)\"", prog.source):
        f = m.group(1)
        if SCANF_TEXT.search(f) or re.search(r"[^%\s\w]|%%", re.sub(r"%\*?\d*[hlLzj]*[a-zA-Z]", "", f)):
            return True     # words, characters, or literal characters to match
    return False


def _stdin_from_trace(vals, text=False):
    """The standard input of a counterexample, as text."""
    if text:
        n = cbmc_runner.to_number(vals.get("equiv_nch", "0"))
        n = n if isinstance(n, int) and not isinstance(n, bool) else 0
        chars = vals.get("equiv_ch") or {}
        return "".join(_item_char(chars.get(k, "' '")) if isinstance(chars, dict) else " " for k in range(n))
    n = cbmc_runner.to_number(vals.get("equiv_ntok", "0"))
    n = n if isinstance(n, int) and not isinstance(n, bool) else 0
    toks, nls = vals.get("equiv_tok") or {}, vals.get("equiv_nl") or {}
    parts = []
    for k in range(n):
        v = cbmc_runner.to_number(toks.get(k, "0")) if isinstance(toks, dict) else 0
        if k:
            nl = cbmc_runner.to_number(nls.get(k, "0")) if isinstance(nls, dict) else 0
            parts.append("\n" if nl in (True, 1) else " ")
        parts.append(str(int(v)) if isinstance(v, (int, float)) else "0")
    return "".join(parts) + ("\n" if n else "")


def _item_char(v):
    if isinstance(v, str) and len(v) >= 3 and v[0] == "'":
        try:
            return ast.literal_eval(v)
        except (ValueError, SyntaxError):
            return v[1:-1]
    v = cbmc_runner.to_number(v)
    return chr(int(v) & 0xFF) if isinstance(v, (int, float)) else "?"


def _render_item(kind, iv, dv, fmt):
    """The text one recorded item prints (same rules as printf / Python formatting)."""
    if kind == "c":
        return chr(int(iv) & 0xFF)
    prec1, width, flags, conv = fmt % 64, (fmt // 64) % 64, (fmt // 4096) % 16, fmt // 65536
    fl = ("-" if flags & 1 else "") + ("0" if flags & 2 else "") + ("+" if flags & 4 else "") + \
        (" " if flags & 8 else "")
    w = str(width) if width else ""
    pr = f".{prec1 - 1}" if prec1 else ""
    try:
        if kind == "i":
            letter = {0: "d", 1: "d", 2: "x", 3: "X", 4: "o"}.get(conv, "d")
            v = int(iv) % (1 << 64) if conv else int(iv)
            return ("%" + fl + w + pr + letter) % v
        if conv == 13:
            return ("%" + ("-" if flags & 1 else "") + w + "s") % repr(float(dv))
        letter = {8: "f", 9: "e", 10: "E", 11: "g", 12: "G"}.get(conv, "f")
        return ("%" + fl + w + pr + letter) % float(dv)
    except (TypeError, ValueError):
        return "?"


def _render_output(vals, side):
    """What CBMC's model says program `side` (0 = A, 1 = B) prints."""
    nout = cbmc_runner.to_number((vals.get("equiv_nout") or {}).get(side, "0"))
    nout = nout if isinstance(nout, int) and not isinstance(nout, bool) else 0
    kinds, ivs, dvs, fmts = (vals.get(n) or {} for n in ("equiv_kind", "equiv_ival", "equiv_dval", "equiv_fmt"))
    out = []
    for k in range(nout):
        kind = _item_char(kinds.get((side, k), "'c'"))
        iv = cbmc_runner.to_number(ivs.get((side, k), "0"))
        dv = cbmc_runner.to_number(dvs.get((side, k), "0"))
        fmt = cbmc_runner.to_number(fmts.get((side, k), "0"))
        out.append(_render_item(kind, iv if isinstance(iv, (int, float)) else 0,
                                dv if isinstance(dv, (int, float)) else 0.0, fmt if isinstance(fmt, int) else 0))
    return "".join(out)


MAX_TABLE = 1024        # largest fixed-size Python list the translation makes room for


def _const_values(tree):
    """Names that are assigned exactly once, to a whole number: {name: value}."""
    seen, count = {}, {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            count[n.id] = count.get(n.id, 0) + 1
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name) and \
                isinstance(n.value, ast.Constant) and type(n.value.value) is int:
            seen[n.targets[0].id] = n.value.value
    return {k: v for k, v in seen.items() if count.get(k) == 1}


def _const_int(node, env):
    """Value of a constant whole-number expression, or None."""
    if isinstance(node, ast.Constant) and type(node.value) is int:
        return node.value
    if isinstance(node, ast.Name):
        return env.get(node.id)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult)):
        a, b = _const_int(node.left, env), _const_int(node.right, env)
        if a is None or b is None:
            return None
        return a + b if isinstance(node.op, ast.Add) else a - b if isinstance(node.op, ast.Sub) else a * b
    return None


def _list_sizes(tree):
    """Sizes of the fixed-size lists a Python program builds: [0] * 256, [.. for i in range(26)], literals."""
    env, out = _const_values(tree), []
    for n in ast.walk(tree):
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Mult):
            for lst, k in ((n.left, n.right), (n.right, n.left)):
                if isinstance(lst, ast.List):
                    v = _const_int(k, env)
                    out.append(len(lst.elts) * v if v else 0)
        elif isinstance(n, (ast.ListComp, ast.SetComp, ast.DictComp)):
            out += _range_sizes([n.generators[0].iter], env)
        elif isinstance(n, (ast.List, ast.Tuple, ast.Set)):
            out.append(len(n.elts))
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and 8 < len(n.value) <= 64 and \
                n.value in _used_texts(tree):
            out.append(len(n.value))        # a str literal such as "abcdefghijklmnopqrstuvwxyz"
    return [n for n in out if 0 < n <= MAX_TABLE]


def _used_texts(tree):
    """str literals that are values (not docstrings or messages of exceptions)."""
    skip = {id(c) for n in ast.walk(tree) if isinstance(n, (ast.Raise, ast.Assert)) for c in ast.walk(n)}
    skip |= {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef, ast.Module))
             and n.body and isinstance(n.body[0], ast.Expr)}
    return {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
            and id(n) not in skip}


def _range_sizes(nodes, env):
    out = []
    for c in nodes:
        if isinstance(c, ast.Call) and isinstance(c.func, ast.Name) and c.func.id == "range":
            vals = [_const_int(a, env) for a in c.args]
            if vals and None not in vals and (len(vals) < 3 or vals[2] != 0):
                out.append(len(range(*vals)))
    return out


def _fixed_bounds(prog):
    """Loop lengths written in the source (for i < 256, range(26), [0] * 256, int cnt[256])."""
    if prog.lang == "python":
        env = _const_values(prog.tree)
        out = _list_sizes(prog.tree) + _range_sizes([n.iter for n in ast.walk(prog.tree) if isinstance(n, ast.For)], env)
    else:
        src = re.sub(r"/\*.*?\*/|//[^\n]*", " ", prog.source, flags=re.S)
        out = [int(x) for x in re.findall(r"\[\s*(\d{1,6})\s*\]", src)]
        out += [int(x) for x in re.findall(r"#\s*define\s+\w+\s+\(?(\d{1,6})\)?\s*$", src, flags=re.M)]
        for head in re.findall(r"\b(?:for|while)\s*\(([^{}\n]*)", src):
            out += [int(x) for x in re.findall(r"[<>]=?\s*(\d{1,6})\b", head)]
    return [n for n in out if 0 < n <= 5000]


def _text_literals(prog):
    """The characters and strings a program mentions."""
    if prog.lang == "python":
        docs = {id(n.body[0].value) for n in ast.walk(prog.tree) if isinstance(n, (ast.FunctionDef, ast.Module))
                and n.body and isinstance(n.body[0], ast.Expr)}
        return [n.value for n in ast.walk(prog.tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
                and id(n) not in docs]
    return [m.group(1) for m in re.finditer(r"'([^'\\\n])'", prog.source)]


def _string_literals(prog):
    """The string literals of a program (their length bounds the loops of the printf model)."""
    if prog.lang == "python":      # messages of exceptions are never copied
        skip = {id(c) for n in ast.walk(prog.tree) if isinstance(n, (ast.Raise, ast.Assert)) for c in ast.walk(n)}
        skip |= {id(n.body[0].value) for n in ast.walk(prog.tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef,
                 ast.Module)) and n.body and isinstance(n.body[0], ast.Expr)}
        return [n.value for n in ast.walk(prog.tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
                and id(n) not in skip]
    return [m.group(0) for m in re.finditer(r'"(?:\\.|[^"\\\n])*"', prog.source)]


def _finish(R, verdict, answer, method, headline, details):
    R.verdict, R.answer, R.method, R.headline, R.details = verdict, answer, method, headline, details
    return R


def _short(text, n=6000):
    return text if len(text) <= n else text[:n] + f"\n... ({len(text) - n} more characters)"


def _c_ast_dump(node):
    import io
    buf = io.StringIO()
    node.show(buf=buf, attrnames=True, nodenames=True)
    return buf.getvalue()
