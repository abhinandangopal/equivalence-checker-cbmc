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

from . import c_frontend, py_frontend, harness, cbmc_runner, concrete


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
            p.tree = py_frontend.parse_python(p.source, filename)
            p.functions = py_frontend.list_functions(p.tree)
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


SINGLE_SLICE = 8        # seconds of the whole CBMC run alone before the inputs are also split across cores


def default_function(prog, other=None):
    names = [f["name"] for f in prog.functions]
    plain = [n for n in names if n not in PROGRAM_NAMES]
    if other is not None:
        other_plain = [f["name"] for f in other.functions if f["name"] not in PROGRAM_NAMES]
        # a file that is only a program (main / top-level code) is compared as a whole program
        if program_entry(prog) and program_entry(other) and (not plain or not other_plain):
            return program_entry(prog)
        common = [n for n in plain if n in other_plain]
        if common:
            return common[0]
    return (plain or names or [None])[0]


def show_name(name):
    return "the whole program" if name == py_frontend.SCRIPT else f"{name}()"


# ----------------------------------------------------------------------------- helpers
def _c_side(prog, func):
    node = next(f["node"] for f in prog.functions if f["name"] == func)
    sym = f"prog{prog.label}_{func}"
    sig = c_frontend.c_signature(node, sym, prog.typedefs)
    sig.uses_io = c_frontend.uses_io(prog.source)
    tu, mapping = c_frontend.build_tu(prog.source, f"prog{prog.label}.c", f"prog{prog.label}_", prog.tree,
                                      0 if prog.label == "A" else 1)
    gcc_src = c_frontend.build_gcc_source(prog.source, mapping)
    return sig, tu, mapping, gcc_src


def _py_overrides(prog, func, other_sig):
    """Types for the Python parameters taken from the other (C) function."""
    if other_sig is None or other_sig.lang != "c":
        return None
    f = next(fn["node"] for fn in prog.functions if fn["name"] == func)
    names = [a.arg for a in f.args.args]
    guessed = py_frontend.guess_param_types(f)
    py_inputs, _ = py_frontend.python_inputs(names, guessed)
    def seq(inp):
        return "list[char]" if inp.cat == "char" else f"list[{'float' if inp.cat == 'float' else 'int'}]"
    ov = {}
    if len(py_inputs) == len(other_sig.inputs):
        for pi, oi in zip(py_inputs, other_sig.inputs):
            ov[pi.name] = seq(oi) if oi.kind in ("array", "string") else oi.cat
    elif len(names) == len(other_sig.cparams):
        for n, cp in zip(names, other_sig.cparams):
            inp = other_sig.inputs[cp.input_index]
            if cp.role == "array":
                ov[n] = seq(inp)
            elif cp.role == "len":
                ov[n] = "int"
            else:
                ov[n] = inp.cat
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
            model[side] = f"raises {py_frontend.exc_name(exc)}" if exc != 9 else "returns None"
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
    if sig.ret_cat == "array":
        return "returns " + _show_value(r.get("ret") or [], sig.ret_elem_cat, sig.ret_is_str)
    if sig.ret_cat is not None:
        if r.get("ret") is None:
            return "returns None"
        out = "returns " + _show_value(r["ret"], sig.ret_cat)
        return out
    arrs = r.get("arrays") or []
    if arrs:
        return "changes the array to " + str(arrs[0])
    return "returns nothing"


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
    R = _check(pa, pb, func_a, func_b, s)
    # only answers that do not depend on how busy the computer was (not time-outs)
    if key and (R.answer in ("YES", "NO") or R.errors):
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            with open(os.path.join(CACHE_DIR, key + ".pkl"), "wb") as f:
                pickle.dump(R, f)
        except Exception:  # noqa: BLE001
            pass
    return R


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
        for p, fn in ((pa, func_a), (pb, func_b)):
            if p.lang == "c":
                sigs[p.label], tus[p.label], _, gcc_srcs[p.label] = _c_side(p, fn)
    except c_frontend.CFrontendError as e:
        st.append(Stage("3. Function signatures", "error", f"Cannot build a harness for this C function: {e}"))
        return _finish(R, "ERROR", "?", "", "The selected C function's signature is not supported.", str(e))

    translations = {}
    untranslatable = {}
    io_any = any(c_frontend.uses_io(p.source) if p.lang == "c" else py_frontend.uses_io(p.tree) for p in (pa, pb))
    maxlist = max(s.maxlist, s.maxtok) if io_any else s.maxlist
    text_io = io_any and any(reads_text(p) for p in (pa, pb))
    if text_io:
        maxlist = max(maxlist, s.maxch + 1)      # a line of text fits in a Python list
    if any(p.lang == "python" and py_frontend.reads_text_lines(p.tree) for p in (pa, pb)):
        # a line read as text holds numbers written out in digits
        digits = len(str(max(abs(s.int_range[0]), abs(s.int_range[1])))) + 1 if s.int_range else 20
        maxlist = max(maxlist, min(40, 2 * (digits + 1)))     # room for a line of two numbers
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
    for ri, rng in enumerate(ranges):
        if text_io and program:
            used_maxch = maxchs[ri]
            io_cfg["maxch"] = used_maxch
        if program:
            hsrc = harness.generate_program(sa, sb, s.maxtok, s.outmax, rng, s.strict_ws, s.input_ref,
                                            used_maxch if text_io else 0)
        else:
            hsrc, _ = harness.generate(sa, sb, s.maxn, rng, s.compare_arrays, maxlist, io_cfg)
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
        cap = max(s.unwind_cap(rng), base, model_bound)
        parts = harness.split_parts(sa, sb, rng, s.maxn, io_cfg, program, n_parallel) if n_parallel > 1 else []
        unwindset = {}
        if model_bound > base:
            # the loops of the models (printf, scanf, Python helpers) get the bound they need from the start;
            # the programs' own loops start small and grow only if they need to
            if loops is None:
                loops = cbmc_runner.list_loops(R.workdir, files)
            unwindset = {lp: model_bound for lp in loops if not lp.startswith(("progA_", "progB_"))}
            if not loops:
                base = model_bound
        hunts = [c for c in (harness.small_inputs(sa, sb, rng, s.maxn, io_cfg, program, b) for b in (3, 30)) if c]
        # recursion starts shallow (each level of a function that calls itself twice doubles the work)
        unwindset.update({f: REC_START for f in rec_funcs})
        while True:
            run = cbmc_runner.run_portfolio(R.workdir, files, base, range_deadline - time.time(), unwindset,
                                            parts, hunts, SINGLE_SLICE)
            props = cbmc_runner.parse_results(run["output"])
            unw_f = [x for x in props if x["kind"] == "unwind" and x["status"] == "FAILURE"]
            # a counterexample found with loops not yet fully unwound is still a real run of both programs,
            # so stop raising bounds at once (this includes a Python integer that outgrows 64 bits)
            eq_fail = any(x["kind"] in ("equivalence", "pyoverflow") and x["status"] == "FAILURE" for x in props)
            all_hold = run["returncode"] == 0 or (run["returncode"] == 10 and not any(
                x["status"] == "FAILURE" and x["kind"] != "reach" for x in props))
            attempts.append({"run": len(attempts) + 1,
                             "input range": f"[{rng[0]}, {rng[1]}]" if rng else "all values",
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
                    unwindset[lid] = min(cap, cur * 2 if x["id"].endswith(".recursion") else cur * 4)
                    grown = True
            if not grown or time.time() >= range_deadline - 1:
                break
        # printing more than the output limit for large numbers (a loop that prints n stars): smaller numbers
        # may stay inside the limit, so this is retried on the narrower range as well
        too_much_output = not eq_fail and any(x["status"] == "FAILURE" and (x["desc"].startswith("model capacity: program") or
                                                                       "prints more than IO_OUTMAX" in x["desc"])
                                              for x in props)
        if (not run["timeout"] and not too_much_output) or last or time.time() >= deadline - 2:
            break
        narrow_why = "inside the output limit" if too_much_output and not run["timeout"] else "in time"
    used = rng
    if text_io and program and used_maxch != s.maxch:
        narrow_note = (f"CBMC could not finish on inputs of up to {s.maxch} characters {narrow_why}, so the input "
                       f"was shortened to at most {used_maxch} characters.")
    elif used != s.int_range:
        narrow_note = (f"CBMC could not finish on the full input range "
                       f"({'all values' if s.int_range is None else f'[{s.int_range[0]}, {s.int_range[1]}]'}) "
                       f"{narrow_why}, so the range was narrowed to [{used[0]}, {used[1]}].")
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
        if confirmed is True:
            extra = " (Python's integers do not overflow, C's do)" if what == "overflow" else ""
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

    reasons = []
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

    scope = (f"for every input with integers in [{used[0]}, {used[1]}]" if used
             else "for every input") + (f" and arrays/strings of length up to {s.maxn}" if any(
                 i.kind in ("array", "string") for i in sa.inputs) else "")
    exc_note = " (including which exceptions they raise)" if (sa.exc_symbol or sb.exc_symbol) else ""
    st.append(Stage("8. Verdict", "ok", "All equivalence assertions hold and all unwinding assertions pass, so the "
                    "loops were fully explored: this is a proof, not a test." + warn))
    method = "CBMC proof" + (" (narrowed input range)" if narrow_note else "")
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
        ra = _make_runner(pa, sa, gcc_srcs.get("A"), R.workdir).run([case], stdin=stdin or "")[0]
        rb = _make_runner(pb, sb, gcc_srcs.get("B"), R.workdir).run([case], stdin=stdin or "")[0]
    except concrete.RunnerError as e:
        return None, None, f"the real programs could not be run: {e}"
    eq, why = concrete.same_result(ra, rb, sa, sb, s.compare_arrays, stdin is not None, s.strict_ws)
    out = {"A": _real_outcome(ra, sa), "B": _real_outcome(rb, sb)}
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


def _string_literals(prog):
    """The string literals of a program (their length bounds the loops of the printf model)."""
    if prog.lang == "python":
        return [n.value for n in ast.walk(prog.tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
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
