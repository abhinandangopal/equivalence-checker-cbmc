"""C front end: preprocess with gcc -E, parse with pycparser, rename symbols.

Stages for an uploaded C file:
1. blank out its #include lines and put equiv_prelude.h in front instead
   (CBMC on Windows cannot parse the MinGW headers);
2. run ``gcc -E`` on that text and parse the result with pycparser;
3. list the functions defined in the file and read their signatures;
4. rename every function / global defined in the file with a prefix
   (``progA_``/``progB_``), so both programs, and the harness's own ``main``,
   can be linked into one CBMC run without name clashes.
"""
import copy
import os
import re
import subprocess

from pycparser import c_ast, c_parser

from .config import tool_env, which
from . import matrix_pair
from .model import CParam, Signature, inputs_from_params, cat_of_ctype

HERE = os.path.dirname(os.path.abspath(__file__))
PRELUDE_PATH = os.path.join(HERE, "equiv_prelude.h")

INCLUDE_RE = re.compile(r"^[ \t]*#[ \t]*include\b.*$", re.M)
TOKEN_RE = re.compile(
    r"//[^\n]*|/\*.*?\*/|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|[A-Za-z_]\w*", re.S
)


class CFrontendError(Exception):
    pass


def prelude_text():
    with open(PRELUDE_PATH, encoding="utf-8") as f:
        return f.read()


def strip_includes(src):
    """Blank out #include lines (keeping line numbers). Returns (text, removed)."""
    removed = [m.group(0).strip() for m in INCLUDE_RE.finditer(src)]
    text = INCLUDE_RE.sub(lambda m: "/* " + m.group(0).strip().replace("*/", "") + " -> equiv_prelude.h */", src)
    return text, removed


def preprocess(src, filename):
    """Prelude + source -> gcc -E output (string)."""
    gcc = which("gcc")
    if not gcc:
        raise CFrontendError("gcc was not found on PATH (needed to preprocess C files).")
    body, _ = strip_includes(src)
    text = prelude_text() + f'\n#line 1 "{filename}"\n' + body
    proc = subprocess.run(
        [gcc, "-E", "-x", "c", "-std=gnu11", "-DEQUIV_PARSE_ONLY", "-"],
        input=text, capture_output=True, text=True, env=tool_env(), timeout=60,
    )
    if proc.returncode != 0:
        raise CFrontendError("gcc -E failed:\n" + proc.stderr)
    return proc.stdout


def parse_c(src, filename):
    """Return (ast, preprocessed_text, functions) for a C source string."""
    pre = preprocess(src, filename)
    try:
        ast = c_parser.CParser().parse(pre, filename=filename)
    except Exception as e:  # pycparser raises ParseError
        raise CFrontendError(f"pycparser could not parse {filename}: {e}")
    typedefs = {}
    funcs = []
    for ext in ast.ext:
        if isinstance(ext, c_ast.Typedef):
            typedefs[ext.name] = ext.type
        if isinstance(ext, c_ast.FuncDef) and ext.coord and os.path.basename(str(ext.coord.file)) == filename:
            funcs.append(ext)
    infos = []
    for fd in funcs:
        try:
            sig = c_signature(fd, "", typedefs)
            desc, ok, why = sig.describe(), True, ""
        except CFrontendError as e:
            desc, ok, why = fd.decl.name + "(...)", False, str(e)
        infos.append({"name": fd.decl.name, "line": fd.coord.line, "signature": desc,
                      "supported": ok, "why": why, "node": fd})
    return ast, pre, infos, typedefs


def _resolve(t, typedefs, depth=0):
    """Follow user typedefs to a base IdentifierType name list."""
    if isinstance(t, c_ast.TypeDecl) and isinstance(t.type, c_ast.IdentifierType):
        names = t.type.names
        if len(names) == 1 and names[0] in typedefs and depth < 10:
            return _resolve(typedefs[names[0]], typedefs, depth + 1)
        return t, " ".join(names)
    return t, None


def _type_info(t, typedefs, what):
    """-> (ctype, is_array, const) for a parameter / return type."""
    if isinstance(t, (c_ast.PtrDecl, c_ast.ArrayDecl)):
        base = t.type
        if isinstance(base, (c_ast.PtrDecl, c_ast.ArrayDecl)):
            raise CFrontendError(f"{what}: pointers to pointers / 2-D arrays are not supported")
        node, name = _resolve(base, typedefs)
        if name is None:
            raise CFrontendError(f"{what}: only arrays of int/float/char/bool are supported (no structs)")
        return name, True, "const" in (getattr(base, "quals", []) or [])
    node, name = _resolve(t, typedefs)
    if name is None:
        raise CFrontendError(f"{what}: struct/enum/function-pointer types are not supported")
    return name, False, False


def c_signature(fd, symbol, typedefs):
    decl = fd.decl
    ftype = decl.type
    if decl.name == "main":
        return main_signature(fd, symbol)
    if matrix_pair.has_matrix(fd):
        return matrix_pair.signature(fd, symbol, lambda t, what: _type_info(t, typedefs, what),
                                     lambda t: _resolve(t, typedefs)[1], CFrontendError)
    ret_t, ret_arr, _ = _type_info(ftype.type, typedefs, "return type")
    if ret_arr:
        raise CFrontendError("functions that return a pointer/array are not supported")
    params = []
    proto_parts = []
    if ftype.args is not None:
        for k, p in enumerate(ftype.args.params):
            if isinstance(p, c_ast.EllipsisParam):
                raise CFrontendError("variadic functions are not supported")
            ptype = p.type
            if isinstance(p, c_ast.Typename) and isinstance(ptype, c_ast.TypeDecl) and \
                    isinstance(ptype.type, c_ast.IdentifierType) and ptype.type.names == ["void"]:
                continue
            name = getattr(p, "name", None) or f"p{k}"
            ctype, is_arr, const = _type_info(ptype, typedefs, f"parameter '{name}'")
            params.append((name, ctype, is_arr))
            proto_parts.append(("const " if const else "") + ctype + (" *" if is_arr else " ") + name)
    inputs, cparams = inputs_from_params(params)
    ret_cat = None if ret_t == "void" else cat_of_ctype(ret_t)
    proto = f"{ret_t} {symbol or decl.name}({', '.join(proto_parts) or 'void'})"
    return Signature("c", decl.name, symbol or decl.name, ret_cat, None if ret_cat is None else ret_t,
                     inputs, cparams, proto)


def defined_names(ast, filename):
    """Names that the file itself defines at top level (to be renamed)."""
    names = set()
    for ext in ast.ext:
        if not ext.coord or os.path.basename(str(ext.coord.file)) != filename:
            continue
        if isinstance(ext, c_ast.FuncDef):
            names.add(ext.decl.name)
        elif isinstance(ext, c_ast.Decl) and ext.name and not isinstance(ext.type, c_ast.FuncDecl):
            if "extern" not in (ext.storage or []):
                names.add(ext.name)
    return names


def rename(src, mapping):
    """Rename identifiers (not inside strings or comments)."""
    def sub(m):
        tok = m.group(0)
        return mapping.get(tok, tok) if (tok[0].isalpha() or tok[0] == "_") else tok
    return TOKEN_RE.sub(sub, src)


IO_NAMES = {"printf", "puts", "putchar", "scanf", "fprintf", "fputs", "putc", "fputc", "getchar", "gets",
            "fgets", "getc", "fgetc", "sscanf"}


def _blank_strings(src):
    """The source with comments and string/char literals replaced by spaces (same length)."""
    def sub(m):
        tok = m.group(0)
        if tok[0] in "/\"'":
            return "".join("\n" if ch == "\n" else " " for ch in tok)
        return tok
    return TOKEN_RE.sub(sub, src)


def uses_io(src):
    """Does the C source call any input/output function?"""
    return any(re.search(r"\b%s\s*\(" % n, _blank_strings(src)) for n in IO_NAMES)


def mark_unchecked_scanf(src):
    """Rename every scanf call whose result is ignored to equiv_scanf_need.

    A program that ignores scanf's result is only checked on input that really contains the
    numbers it reads; a scanf whose result is used (while (scanf(...) == 1)) may reach the end."""
    plain = _blank_strings(src)
    starts = []
    for m in re.finditer(r"\bscanf\s*\(", plain):
        before = plain[:m.start()].rstrip()
        prev_ok = (not before or before[-1] in ";{})" or re.search(r"\b(else|do)$", before))
        depth, i = 0, m.end() - 1
        while i < len(plain):
            if plain[i] == "(":
                depth += 1
            elif plain[i] == ")":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        after = plain[i + 1:].lstrip()
        if prev_ok and after.startswith(";"):
            starts.append(m.start())
    for pos in reversed(starts):
        src = src[:pos] + "equiv_scanf_need" + src[pos + len("scanf"):]
    return src


# ---- division by zero: the real program crashes, CBMC on its own would carry on with an arbitrary value
def _file_nodes(ast, filename):
    return [e for e in ast.ext if e.coord and os.path.basename(str(e.coord.file)) == filename]


def _children(node):
    kids = [c for _, c in node.children()]
    if isinstance(node, c_ast.DoWhile):     # pycparser lists the condition first, the source has it last
        kids = [node.stmt, node.cond]
    return kids


class _IntTypes:
    """Which expressions are certainly whole numbers (float division by zero does not crash)."""
    def __init__(self, nodes, typedefs):
        self.typedefs = typedefs
        self.kinds = {}
        for n in nodes:
            self._collect(n)

    def _collect(self, n):
        if isinstance(n, c_ast.Decl) and n.name:
            self.kinds.setdefault(n.name, set()).add(self._kind(n.type))
        for c in _children(n):
            self._collect(c)

    def _kind(self, t, depth=0):
        while isinstance(t, (c_ast.PtrDecl, c_ast.ArrayDecl, c_ast.FuncDecl)):
            t = t.type
        if isinstance(t, c_ast.Typename):
            return self._kind(t.type, depth)
        _, name = _resolve(t, self.typedefs)
        if name is None:
            return "other"
        return "float" if cat_of_ctype(name) == "float" else "int"

    def is_int(self, e):
        if isinstance(e, c_ast.Constant):
            return "int" in e.type or e.type == "char"
        if isinstance(e, c_ast.ID):
            return self.kinds.get(e.name) == {"int"}
        if isinstance(e, c_ast.ArrayRef):
            return self.is_int(e.name)
        if isinstance(e, c_ast.StructRef):
            return self.is_int(e.field)
        if isinstance(e, c_ast.FuncCall):
            return self.is_int(e.name) or (isinstance(e.name, c_ast.ID) and
                                           e.name.name in ("abs", "labs", "strlen", "EQUIV_PRODUCT"))
        if isinstance(e, c_ast.Cast):
            return self._kind(e.to_type) == "int"
        if isinstance(e, c_ast.UnaryOp):
            return e.op in ("sizeof", "!") or self.is_int(e.expr)
        if isinstance(e, c_ast.BinaryOp):
            return e.op in ("<", ">", "<=", ">=", "==", "!=", "&&", "||", "%") or \
                (self.is_int(e.left) and self.is_int(e.right))
        if isinstance(e, c_ast.TernaryOp):
            return self.is_int(e.iftrue) and self.is_int(e.iffalse)
        if isinstance(e, c_ast.Assignment):
            return self.is_int(e.lvalue)
        return False


def _divisions(node, types, out):
    """In source order, for every / and %: is it certainly a whole-number division?"""
    if isinstance(node, c_ast.BinaryOp):
        _divisions(node.left, types, out)
        if node.op in ("/", "%"):
            out.append(types.is_int(node.left) and types.is_int(node.right))
        _divisions(node.right, types, out)
    elif isinstance(node, c_ast.Assignment):
        _divisions(node.lvalue, types, out)
        if node.op in ("/=", "%="):
            out.append(types.is_int(node.lvalue) and types.is_int(node.rvalue))
        _divisions(node.rvalue, types, out)
    else:
        for c in _children(node):
            _divisions(c, types, out)


C_TOK = re.compile(r"[A-Za-z_]\w*|\.?\d(?:[eEpP][+-]|[\w.])*|<<=|>>=|\+\+|--|->|&&|\|\||[-+*/%&|^<>=!]=|<<|>>|\S")
NUM_LIT = re.compile(r"(?:0[xX][0-9a-fA-F]+|\d+)[uUlL]*$")


def mark_divisions(src, ast, filename, typedefs):
    """Wrap the divisor of whole-number divisions in EQUIV_NZ(), which records a division by zero.

    Returns (text, True if anything was wrapped). If the operators in the text cannot be matched with the
    parsed program (for example a division inside a macro), the text is returned unchanged."""
    nodes = _file_nodes(ast, filename)
    flags = []
    types = _IntTypes(nodes, typedefs)
    for n in nodes:
        _divisions(n, types, flags)
    if not flags:
        return src, False
    # comments become spaces; character and string literals become one word of the same length
    plain = TOKEN_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)) if m.group(0)[0] == "/" else
                         "_" * len(m.group(0)) if m.group(0)[0] in "\"'" else m.group(0), src)
    plain = re.sub(r"(?m)^[ \t]*#(?:[^\n]*\\\n)*[^\n]*", lambda m: re.sub(r"[^\n]", " ", m.group(0)), plain)
    toks = [(m.group(0), m.start(), m.end()) for m in C_TOK.finditer(plain)]
    ops = [i for i, t in enumerate(toks) if t[0] in ("/", "%", "/=", "%=")]
    if len(ops) != len(flags):
        return src, False

    def close(i):
        """Index just after the bracket group that starts at token i."""
        depth = 0
        while i < len(toks):
            if toks[i][0] in "([{":
                depth += 1
            elif toks[i][0] in ")]}":
                depth -= 1
                if depth == 0:
                    return i + 1
            i += 1
        return i

    def operand_end(i):
        """Index just after the cast-expression that starts at token i."""
        while i < len(toks) and toks[i][0] in ("+", "-", "!", "~", "*", "&", "++", "--"):
            i += 1
        if i < len(toks) and toks[i][0] == "(":
            j = close(i)
            words = [t[0] for t in toks[i + 1:j - 1]]
            is_type = words and all(re.match(r"[A-Za-z_]\w*$|\*$", w) for w in words) and \
                (words[0] in C_TYPE_WORDS or words[0] in typedefs)
            if is_type:
                return operand_end(j)
            i = j
        else:
            i += 1
        while i < len(toks):
            if toks[i][0] in ("(", "["):
                i = close(i)
            elif toks[i][0] in (".", "->"):
                i += 2
            elif toks[i][0] in ("++", "--"):
                i += 1
            else:
                break
        return i

    inserts = []
    for i, whole in zip(ops, flags):
        if not whole or i + 1 >= len(toks):
            continue
        if toks[i][0] in ("/", "%"):
            j = operand_end(i + 1)
        else:
            j = i + 1
            while j < len(toks) and toks[j][0] not in (";", ",", ")", "]", "}"):
                j = close(j) if toks[j][0] in "([{" else j + 1
        lit = NUM_LIT.match(toks[i + 1][0]) if j == i + 2 else None
        if lit and int(re.sub(r"[uUlL]+$", "", toks[i + 1][0]), 0 if "x" in toks[i + 1][0].lower() else 10) != 0:
            continue            # a constant other than 0
        inserts.append((toks[i + 1][1], " EQUIV_NZ("))
        inserts.append((toks[j - 1][2], ")"))
    if not inserts:
        return src, False
    # at the same place: closing brackets before opening ones
    for pos, text in sorted(inserts, key=lambda x: (x[0], x[1] == ")"), reverse=True):
        src = src[:pos] + text + src[pos:]
    return src, True


C_TYPE_WORDS = {"int", "long", "short", "char", "unsigned", "signed", "float", "double", "_Bool", "bool", "const",
                "size_t", "int8_t", "int16_t", "int32_t", "int64_t", "uint8_t", "uint16_t", "uint32_t", "uint64_t"}

DIV_ZERO_MACRO = """static _Bool equiv_div0;     /* the program divided a whole number by zero: the real one crashes there */
#define EQUIV_NZ(d) ({ __typeof__(d) equiv_d = (d); if (equiv_d == 0) { equiv_div0 = 1; equiv_d = 1; } equiv_d; })
"""


def out_params(fd, typedefs):
    """Pointer parameters the function only writes through (int *x with *x = ...): extra results."""
    ftype = fd.decl.type
    if ftype.args is None:
        return []
    ptrs = [p.name for p in ftype.args.params if isinstance(p, c_ast.Decl) and isinstance(p.type, c_ast.PtrDecl)
            and "const" not in (getattr(p.type.type, "quals", None) or [])]
    state = {n: {"write": False, "read": False} for n in ptrs}

    def deref(e):
        """x when e is *x or x[0]."""
        if isinstance(e, c_ast.UnaryOp) and e.op == "*" and isinstance(e.expr, c_ast.ID):
            return e.expr.name
        if isinstance(e, c_ast.ArrayRef) and isinstance(e.name, c_ast.ID) and \
                isinstance(e.subscript, c_ast.Constant) and e.subscript.value == "0":
            return e.name.name
        return None

    def walk(n):
        if isinstance(n, c_ast.Assignment) and n.op == "=" and deref(n.lvalue) in state:
            state[deref(n.lvalue)]["write"] = True
            walk(n.rvalue)
            return
        if isinstance(n, c_ast.FuncCall) and isinstance(n.name, c_ast.ID) and n.name.name == fd.decl.name and n.args:
            for k, a in enumerate(n.args.exprs):    # passed on to itself in the same place
                same = isinstance(a, c_ast.ID) and a.name in state and k < len(ftype.args.params) and \
                    ftype.args.params[k].name == a.name
                if same:
                    state[a.name]["write"] = True
                else:
                    walk(a)
            return
        if isinstance(n, c_ast.ID) and n.name in state:
            state[n.name]["read"] = True
        for c in _children(n):
            walk(c)

    walk(fd.body)
    # a value read back after it was written (*x = 1; ... *x + 2) is still only a result, but telling the two
    # apart needs the order of the statements, so those parameters stay ordinary inputs
    return [n for n in ptrs if state[n]["write"] and not state[n]["read"]]


def out_array(fd):
    """The one non-const array parameter the function only fills in (out[i] = ...), never reads: a result."""
    ftype = fd.decl.type
    if ftype.args is None:
        return None
    ptrs = [p.name for p in ftype.args.params if isinstance(p, c_ast.Decl) and isinstance(p.type, c_ast.PtrDecl)
            and "const" not in (getattr(p.type.type, "quals", None) or [])]
    state = {n: {"write": False, "read": False} for n in ptrs}

    def walk(n):
        if isinstance(n, c_ast.Assignment) and n.op == "=" and isinstance(n.lvalue, c_ast.ArrayRef) and \
                isinstance(n.lvalue.name, c_ast.ID) and n.lvalue.name.name in state:
            state[n.lvalue.name.name]["write"] = True
            walk(n.lvalue.subscript)
            walk(n.rvalue)
            return
        if isinstance(n, c_ast.ID) and n.name in state:
            state[n.name]["read"] = True
        for c in _children(n):
            walk(c)

    walk(fd.body)
    outs = [n for n in ptrs if state[n]["write"] and not state[n]["read"]]
    return outs[0] if len(outs) == 1 else None


def with_out_array(sig, out):
    """void f(const int *a, int *out, int n): a wrapper that returns out[0..n) as a list. The length of `out`
    is the length of the input array, which takes it over."""
    k = next(i for i, x in enumerate(sig.inputs) if x.name == out)
    lens = [c for c in sig.cparams if c.role == "len" and c.input_index == k]
    if not lens:
        return None
    arrays = [i for i, x in enumerate(sig.inputs) if x.kind == "array" and i != k]
    if len(arrays) != 1 or sig.inputs[arrays[0]].has_len:
        return None
    src = sig.inputs[arrays[0]]
    src.has_len = True
    new_inputs = [x for i, x in enumerate(sig.inputs) if i != k]
    idx = lambda i: new_inputs.index(sig.inputs[i])
    new_cparams, call = [], []
    et_out = next(c.ctype for c in sig.cparams if c.name == out).replace("const", "").strip()
    for cp in sig.cparams:
        if cp.name == out:
            call.append("equiv_buf")
            continue
        if cp.role == "len" and cp.input_index == k:
            new_cparams.append(CParam(cp.name, "len", idx(arrays[0]), cp.ctype))
        else:
            new_cparams.append(CParam(cp.name, cp.role, idx(cp.input_index), cp.ctype))
        call.append(cp.name)
    n = lens[0].name
    cat = sig.inputs[k].cat
    et = "double" if cat == "float" else "long long"
    params = [f"{c.ctype}{' *' if c.role == 'array' else ' '}{c.name}" for c in new_cparams] + \
        [f"{et} *equiv_out", "long long *equiv_out_len"]
    name = sig.symbol + "__filled"
    proto = f"void {name}({', '.join(params)})"
    code = ["", f"/* '{out}' is only written: it is the result, with as many items as the input */", proto + " {",
            f"    {et_out} equiv_buf[({n} > 0 ? {n} : 0) + 1];",
            f"    {sig.symbol}({', '.join(call)});",
            f"    long long equiv_n = {n} < 0 ? 0 : {n};",
            f"    for (long long i = 0; i < equiv_n; i++) equiv_out[i] = ({et})equiv_buf[i];",
            "    *equiv_out_len = equiv_n;", "}", ""]
    new = Signature("c", sig.name, name, "array", et, new_inputs,
                    new_cparams + [CParam("equiv_out", "out", -1, et), CParam("equiv_out_len", "outlen", -1, "long long")],
                    proto, ret_elem_cat=cat)
    new.uses_io = sig.uses_io
    return new, "\n".join(code)


def with_out_params(sig, outs):
    """The signature of a wrapper that returns [return value, *out1, *out2, ...], and the wrapper's C code."""
    new_inputs, new_cparams, call, decls = [], [], [], []
    vals = [] if sig.ret_cat is None else ["equiv_r"]
    cats = [] if sig.ret_cat is None else [sig.ret_cat]
    for cp in sig.cparams:
        if cp.role == "array" and cp.name in outs:
            decls.append(f"    {cp.ctype.replace('const', '').strip()} {cp.name};")
            call.append("&" + cp.name)
            vals.append(cp.name)
            cats.append(sig.inputs[cp.input_index].cat)
            continue
        inp = sig.inputs[cp.input_index]
        if not any(inp is x for x in new_inputs):
            new_inputs.append(inp)
        idx = next(i for i, x in enumerate(new_inputs) if x is inp)
        new_cparams.append(CParam(cp.name, cp.role, idx, cp.ctype))
        call.append(cp.name)
    cat = "float" if "float" in cats else "int"
    et = "double" if cat == "float" else "long long"
    params = [f"{c.ctype}{' *' if c.role == 'array' else ' '}{c.name}" for c in new_cparams] + \
        [f"{et} *equiv_out", "long long *equiv_out_len"]
    name = sig.symbol + "__results"
    proto = f"void {name}({', '.join(params)})"
    code = ["", "/* the return value and what is written through the pointers, together, like a Python tuple */",
            proto + " {"] + decls
    fcall = f"{sig.symbol}({', '.join(call)})"
    code.append(f"    {fcall};" if sig.ret_cat is None else f"    {sig.ret_ctype} equiv_r = {fcall};")
    code += [f"    equiv_out[{i}] = ({et}){v};" for i, v in enumerate(vals)]
    code += [f"    *equiv_out_len = {len(vals)};", "}", ""]
    new = Signature("c", sig.name, name, "array", et, new_inputs,
                    new_cparams + [CParam("equiv_out", "out", -1, et), CParam("equiv_out_len", "outlen", -1, "long long")],
                    proto, ret_elem_cat=cat)
    new.uses_io = sig.uses_io
    new.outs = list(outs)
    return new, "\n".join(code)


def build_tu(src, filename, prefix, ast, side=0, typedefs=None, div_zero=False):
    """Text of the translation unit CBMC gets for this C file, the rename map, and whether it records
    divisions by zero."""
    mapping = {n: prefix + n for n in defined_names(ast, filename)}
    marked = False
    tree = copy.deepcopy(ast)
    types = _IntTypes(_file_nodes(ast, filename), typedefs or {})
    fixed = matrix_pair.fixed_rows(src, _file_nodes(tree, filename), types.is_int)
    if fixed is not None:
        src, ast = fixed, tree
    if div_zero:
        src, marked = mark_divisions(src, ast, filename, typedefs or {})
    body, _ = strip_includes(src)
    body = mark_unchecked_scanf(body)
    body = rename(body, mapping)
    tu = f'#define EQUIV_SIDE {side}\n#include "equiv_prelude.h"\n' + (DIV_ZERO_MACRO if marked else "") + \
        f'#line 1 "{filename}"\n' + body
    if marked:
        tu += f"\nint {prefix}div0_get(void) {{ return equiv_div0; }}   /* 1 = Python's ZeroDivisionError */\n"
    return tu, mapping, marked


def build_gcc_source(src, mapping):
    """Original source (real headers) with the same renaming, for concrete runs."""
    return rename(src, mapping)


def main_signature(fd, symbol):
    """main() is compared as a whole program: standard input in, printed output and exit status out."""
    ftype = fd.decl.type
    params = [p for p in (ftype.args.params if ftype.args else [])
              if not (isinstance(p, c_ast.Typename) and getattr(p.type.type, "names", None) == ["void"])]
    if params:
        raise CFrontendError("main(argc, argv) reads command-line arguments, which are not modelled; "
                             "use int main(void) and read the input with scanf")
    body = fd.body.block_items or []
    no_return = not (body and isinstance(body[-1], c_ast.Return))
    sig = Signature("c", "main", symbol or "main", "int", "int", [], [], f"int {symbol or 'main'}(void)")
    sig.main_no_return = no_return
    sig.program = True
    return sig
