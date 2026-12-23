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
import math
import re
import subprocess

from pycparser import c_ast, c_parser

from .config import tool_env, which
from . import matrix_pair, heap_pair
from .model import CParam, Signature, inputs_from_params, cat_of_ctype, LEN_NAMES, DIM_NAMES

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

    class Structs(c_ast.NodeVisitor):
        def visit_Struct(self, n):
            if n.name and n.decls is not None:
                typedefs["struct " + n.name] = n
            self.generic_visit(n)
    for ext in ast.ext:
        if not isinstance(ext, c_ast.FuncDef):
            Structs().visit(ext)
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


def _struct_of(t, typedefs, depth=0):
    """(C type text, [(field, ctype)]) when t is a struct whose fields are all numbers, else None."""
    if depth > 10:
        return None
    if isinstance(t, c_ast.TypeDecl) and isinstance(t.type, c_ast.IdentifierType):
        names = t.type.names
        if len(names) == 1 and names[0] in typedefs:
            got = _struct_of(typedefs[names[0]], typedefs, depth + 1)
            return (names[0], got[1]) if got else None
        return None
    if isinstance(t, c_ast.TypeDecl) and isinstance(t.type, c_ast.Struct):
        st = t.type
        if st.decls is None:
            st = typedefs.get("struct " + (st.name or ""))
            if st is None:
                return None
        fields = []
        for d in st.decls:
            if not isinstance(d.type, c_ast.TypeDecl) or d.bitsize is not None:
                return None             # a pointer, an array or a bit field inside the struct
            _, name = _resolve(d.type, typedefs)
            if name is None:
                return None
            fields.append((d.name, name))
        return ("struct " + t.type.name if t.type.name else None), fields
    return None


STRUCT_LEN = {"m", "cap", "capacity", "e", "ne", "nedges", "num_edges", "n_edges", "edge_count", "k"}


def struct_params(fd, typedefs):
    """Pointer parameters to structs made of numbers: [(index, name, ctype, fields, const)]."""
    out = []
    ftype = fd.decl.type
    for k, p in enumerate(ftype.args.params if ftype.args else []):
        if isinstance(p, c_ast.Decl) and isinstance(p.type, (c_ast.PtrDecl, c_ast.ArrayDecl)):
            got = _struct_of(p.type.type, typedefs)
            if got and got[0]:
                out.append((k, p.name, got[0], got[1], "const" in (getattr(p.type.type, "quals", []) or [])))
    return out


def struct_signature(fd, symbol, typedefs, structs):
    """f(int n, int m, const Edge *edges, int src) is checked through a wrapper that takes each field of the
    structs as its own array: f__s(int n, const int *edges_u, int m, const int *edges_v, ...). The wrapper fills
    an array of exactly m structs (so reading past its end is caught), calls f and copies the fields back. The
    length is a neighbouring int parameter (m, n, cap, ...); without one, the pointer is one struct."""
    ftype = fd.decl.type
    plist = [p for p in ftype.args.params]
    infos = []
    for p in plist:
        ctype, is_arr, const = _type_info(p.type, typedefs, f"parameter '{p.name}'") \
            if p.name not in [s[1] for s in structs] else (None, True, False)
        infos.append((p.name, ctype, is_arr, const))
    ret_t, ret_arr, _ = _type_info(ftype.type, typedefs, "return type")
    if ret_arr:
        raise CFrontendError("functions that return a pointer/array are not supported")
    taken, lens = set(), {}
    for k, name, ctype, fields, const in structs:
        for j in (k + 1, k - 1):
            if 0 <= j < len(infos) and j not in taken and not infos[j][2] and infos[j][1] and \
                    cat_of_ctype(infos[j][1]) == "int" and \
                    (infos[j][0].lower() in LEN_NAMES | DIM_NAMES | STRUCT_LEN or
                     infos[j][0].lower() in (f"{name}_len", f"n_{name}", f"num_{name}", f"{name}_count")):
                taken.add(j)
                lens[k] = j
                break
    proto_parts, call, before, after = [], [], [], []
    by_index = {s[0]: s for s in structs}
    mats = []
    all_names = {x[0] for x in infos}
    rename = {}         # a length the matrix model does not know by name (cap) is called rows in the wrapper
    for j in taken:
        if infos[j][0].lower() not in DIM_NAMES:
            rename[j] = next(x for x in ("rows", "nrows", "m", "r") if x not in all_names)
            all_names.add(rename[j])
    for k, (name, ctype, is_arr, const) in enumerate(infos):
        if k in taken:
            call.append(rename.get(k, name))
            continue
        if k in by_index:
            _, _, stype, fields, sconst = by_index[k]
            cats = {cat_of_ctype(t) for _, t in fields}
            et = "double" if "float" in cats else "long long" if any("long" in t for _, t in fields) else "int"
            proto_parts.append(f"{et} (*{name})[{len(fields)}]")
            n = rename.get(lens[k], infos[lens[k]][0]) if k in lens else "1"
            if k in lens:
                proto_parts.append(f"{infos[lens[k]][1]} {n}")
                mats.append(name)
            before.append(f"    {stype} *{name}__s = malloc(sizeof({stype}) * ({n} > 0 ? {n} : 0));")
            sets = " ".join(f"{name}__s[equiv_i].{f} = {name}[equiv_i][{j}];" for j, (f, _) in enumerate(fields))
            before.append(f"    for (int equiv_i = 0; equiv_i < {n}; equiv_i++) {{ {sets} }}")
            if not sconst:
                back = " ".join(f"{name}[equiv_i][{j}] = {name}__s[equiv_i].{f};" for j, (f, _) in enumerate(fields))
                after.append(f"    for (int equiv_i = 0; equiv_i < {n}; equiv_i++) {{ {back} }}")
            call.append(name + "__s")
            continue
        if is_arr:      # a pointer with no length next to it: one value (int *out)
            proto_parts.append(f"{ctype} {name}[1]")
        else:
            proto_parts.append(f"{ctype} {name}")
        call.append(name)
    ret_cat = None if ret_t == "void" else cat_of_ctype(ret_t)
    fname = symbol or fd.decl.name
    wsym = fname + "__s"
    proto = f"{ret_t} {wsym}({', '.join(proto_parts) or 'void'})"
    try:
        wfd = c_parser.CParser().parse(proto + " {}", filename="wrapper.c").ext[0]
    except Exception as e:      # noqa: BLE001
        raise CFrontendError(f"struct parameters: {e}")
    sig = matrix_pair.signature(wfd, wsym, lambda t, what: _type_info(t, typedefs, what),
                                lambda t: _resolve(t, typedefs)[1], CFrontendError)
    for i in sig.inputs:
        if i.name in mats:
            i.tuples = True     # a list of records: checked like the edges of a graph, every small size in turn
    res = [f"    {fname}({', '.join(call)});"] if ret_t == "void" else \
        [f"    {ret_t} equiv_r = {fname}({', '.join(call)});"]
    code = ["", "/* the structs come in as rows of numbers, one per struct: the wrapper builds the structs, calls the "
            "function and copies the fields back */", sig.prototype + " {", *before, *res, *after,
            *([] if ret_t == "void" else ["    return equiv_r;"]), "}", ""]
    sig.wrapper = "\n".join(code)
    return sig


def c_signature(fd, symbol, typedefs):
    decl = fd.decl
    ftype = decl.type
    if decl.name == "main":
        return main_signature(fd, symbol)
    resolve = lambda t: _resolve(t, typedefs)[1]
    if heap_pair.has_heap(fd, typedefs, resolve):
        try:
            return heap_pair.signature(fd, symbol, typedefs, resolve, lambda t, what: _type_info(t, typedefs, what))
        except heap_pair.HeapError as e:
            raise CFrontendError(str(e))
    structs = struct_params(fd, typedefs)
    if structs:
        return struct_signature(fd, symbol, typedefs, structs)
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


OOB_MACRO = """static _Bool equiv_oob;      /* the program read or wrote outside an array (C undefined behaviour) */
#ifdef EQUIV_NO_UB      /* only the inputs where the program stays inside its arrays */
static void *equiv_chk(void *p, unsigned long long n) { __CPROVER_assume(__CPROVER_r_ok(p, n)); return p; }
#else
static void *equiv_chk(void *p, unsigned long long n) { if (!__CPROVER_r_ok(p, n)) equiv_oob = 1; return p; }
#endif
#define EQUIV_CHK(p) ((__typeof__(p))equiv_chk((void *)(p), sizeof(*(p))))
/* p->x for a plain variable p: no function call, so it also works inside recursion */
#ifdef EQUIV_NO_UB
#define EQUIV_CHKP(p) (__CPROVER_assume(__CPROVER_r_ok((p), sizeof(*(p)))), (p))
#else
#define EQUIV_CHKP(p) ((__CPROVER_r_ok((p), sizeof(*(p))) || (equiv_oob = 1)), (p))
#endif
#ifdef EQUIV_NO_UB
#define EQUIV_VLA(n) ({ long long equiv_n = (n); __CPROVER_assume(equiv_n >= 0); equiv_n < 1 ? 1 : equiv_n; })
#else
#define EQUIV_VLA(n) ({ long long equiv_n = (n); if (equiv_n < 0) equiv_oob = 1; equiv_n < 1 ? 1 : equiv_n; })
#endif
"""
OOB_CODE = 90       # the "exception" code of an access outside an array


def mark_array_accesses(src, ast, filename):
    """Wrap every a[i] in the functions as (*EQUIV_CHK(&a[i])), which records an access outside the array.

    Returns (text, True if anything was wrapped). The places come from the parsed program (line and column of
    each a[i]); if one of them does not match the text (a macro on that line), the text is returned unchanged."""
    refs, vlas, arrows = [], [], []

    class V(c_ast.NodeVisitor):
        def visit_ArrayRef(self, n):
            refs.append(n)
            self.generic_visit(n)

        def visit_StructRef(self, n):
            if n.type == "->" and isinstance(n.name, c_ast.ID):
                arrows.append(n.name)       # p->x: p must point to a whole struct (not NULL, not freed)
            self.generic_visit(n)

        def visit_Decl(self, n):
            t = n.type
            while isinstance(t, c_ast.ArrayDecl):       # int cnt[max_v + 1]: a negative size is undefined too
                if t.dim is not None and not isinstance(t.dim, c_ast.Constant):
                    vlas.append(t.dim)
                t = t.type
            self.generic_visit(n)
    for e in _file_nodes(ast, filename):
        if isinstance(e, c_ast.FuncDef):
            V().visit(e.body)
    if not refs and not vlas and not arrows:
        return src, False
    lines = src.split("\n")
    starts = [0]
    for ln in lines:
        starts.append(starts[-1] + len(ln) + 1)
    plain = TOKEN_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)) if m.group(0)[0] == "/" else
                         "_" * len(m.group(0)) if m.group(0)[0] in "\"'" else m.group(0), src)

    def pos(coord):
        if coord is None or not coord.line or not coord.column or coord.line > len(lines):
            return None
        return starts[coord.line - 1] + coord.column - 1

    def first(node):
        """The coordinate of the leftmost token of an expression."""
        while True:
            if isinstance(node, (c_ast.ArrayRef,)):
                node = node.name
            elif isinstance(node, c_ast.BinaryOp):
                node = node.left
            elif isinstance(node, c_ast.StructRef):
                node = node.name
            elif isinstance(node, c_ast.FuncCall):
                node = node.name
            else:
                return node

    def close(i):
        depth = 0
        while i < len(plain):
            if plain[i] == "[":
                depth += 1
            elif plain[i] == "]":
                depth -= 1
                if depth == 0:
                    return i + 1
            i += 1
        return None

    def by_order(r, base):
        """A macro earlier on the line (INT_MAX) moves the columns: find a[ by its place among the a[...] of
        that line instead, and the bracket group by how deep the reference is (m[i][j] is the second)."""
        depth, x = 1, r.name
        while isinstance(x, c_ast.ArrayRef):
            depth, x = depth + 1, x.name
        if not isinstance(x, c_ast.ID):
            return None
        line = base.coord.line
        same = sorted({(q_base.coord.column, id(q_base)) for q in refs for q_base in [first(q.name)]
                       if isinstance(q_base, c_ast.ID) and q_base.name == base.name and q_base.coord.line == line})
        nth = [c for c, _ in same].index(base.coord.column)
        text = plain[starts[line - 1]:starts[line]]
        hits = [m.start() for m in re.finditer(r"(?<![\w.])" + re.escape(base.name) + r"\s*\[", text)]
        if len(hits) != len(same):
            return None
        b = starts[line - 1] + hits[nth]
        k = plain.index("[", b)
        for _ in range(depth):
            e = close(k)
            if e is None:
                return None
            nxt = re.match(r"\s*\[", plain[e:])
            if _ < depth - 1:
                if not nxt:
                    return None
                k = e + nxt.end() - 1
        return b, e

    inserts = []
    for r in refs:
        base = first(r.name)
        if not isinstance(base, c_ast.ID):
            return src, False
        b = pos(base.coord)
        if b is None or plain[b:b + len(base.name)] != base.name:
            got = by_order(r, base)
            if got is None:
                return src, False
            b, e = got
            inserts.append((b, "(*EQUIV_CHK(&", e - b))
            inserts.append((e, "))", e - b))
            continue
        sub = first(r.subscript)
        s = pos(sub.coord) if sub is not None else None
        if s is None:
            return src, False
        k = plain.rfind("[", b, s)
        if k < 0:
            return src, False
        e = close(k)
        if e is None:
            return src, False
        inserts.append((b, "(*EQUIV_CHK(&", e - b))
        inserts.append((e, "))", e - b))
    for idn in arrows:
        b = pos(idn.coord)
        if b is None or plain[b:b + len(idn.name)] != idn.name or not re.match(r"\s*->", plain[b + len(idn.name):]):
            continue        # moved by a macro on the line: leave this one unchecked
        e = b + len(idn.name)
        inserts.append((b, "EQUIV_CHKP(", e - b))
        inserts.append((e, ")", e - b))
    for d in vlas:
        f = first(d)
        s = pos(f.coord) if f is not None else None
        if s is None:
            return src, False
        k = plain.rfind("[", 0, s)
        e = close(k) if k >= 0 else None
        if e is None:
            return src, False
        inserts.append((k + 1, "EQUIV_VLA(", e - k))
        inserts.append((e - 1, ")", e - k))
    # opening brackets: the widest first; closing brackets: the narrowest first
    closing = lambda t: t in ("))", ")")
    for p, text, width in sorted(inserts, key=lambda x: (x[0], not closing(x[1]), -x[2] if not closing(x[1]) else x[2]),
                                 reverse=True):
        src = src[:p] + text + src[p:]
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
        return _with_unsized_out(sig, out, k)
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


OUT_CAP = 40        # room for a result array whose length no parameter gives


def _with_unsized_out(sig, out, k):
    """void f(int n, long long *out): out has no length parameter. The function is run twice, on a buffer
    filled with two different values; the items it wrote are the ones that changed in either run (a written
    item cannot equal both fill values), so the result is out[0..last written]."""
    if any(c.role == "len" for c in sig.cparams if c.input_index == k):
        return None
    new_inputs = [x for i, x in enumerate(sig.inputs) if i != k]
    idx = lambda i: new_inputs.index(sig.inputs[i])
    new_cparams, call = [], []
    et_out = next(c.ctype for c in sig.cparams if c.name == out).replace("const", "").strip()
    for cp in sig.cparams:
        if cp.name == out:
            call.append("equiv_buf")
            continue
        new_cparams.append(CParam(cp.name, cp.role, idx(cp.input_index), cp.ctype))
        call.append(cp.name)
    cat = sig.inputs[k].cat
    et = "double" if cat == "float" else "long long"
    params = [f"{c.ctype}{' *' if c.role == 'array' else ' '}{c.name}" for c in new_cparams] + \
        [f"{et} *equiv_out", "long long *equiv_out_len"]
    name = sig.symbol + "__filled"
    proto = f"void {name}({', '.join(params)})"
    code = ["", f"/* '{out}' is only written: it is the result; the items written are the ones that changed */",
            proto + " {",
            f"    {et_out} equiv_buf[{OUT_CAP}], equiv_buf2[{OUT_CAP}];",
            # written out without loops, so that they need no unwinding
            "    " + " ".join(f"equiv_buf[{i}] = 7;" for i in range(OUT_CAP)),
            f"    {sig.symbol}({', '.join(call)});",
            "    " + " ".join(f"equiv_buf2[{i}] = equiv_buf[{i}]; equiv_buf[{i}] = 9;" for i in range(OUT_CAP)),
            f"    {sig.symbol}({', '.join(call)});",
            "    long long equiv_n = 0;",
            *[f"    if (equiv_buf2[{i}] != 7 || equiv_buf[{i}] != 9) equiv_n = {i + 1};" for i in range(OUT_CAP)],
            *[f"    if ({i} < equiv_n) equiv_out[{i}] = ({et})equiv_buf2[{i}];" for i in range(OUT_CAP)],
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
    oob = False
    if div_zero:
        try:
            src2, oob = mark_array_accesses(src, ast, filename)
        except Exception:       # noqa: BLE001 - without the marks, accesses outside arrays are not recorded
            src2, oob = src, False
        if oob:
            src = src2
        src, marked = mark_divisions(src, ast, filename, typedefs or {})
    body, _ = strip_includes(src)
    body = mark_unchecked_scanf(body)
    body = rename(body, mapping)
    body = fold_float_constants(body)
    tu = f'#define EQUIV_SIDE {side}\n#include "equiv_prelude.h"\n' + (DIV_ZERO_MACRO if marked else "") + \
        (OOB_MACRO if oob else "") + f'#line 1 "{filename}"\n' + body
    if marked or oob:
        div = "equiv_div0" if marked else "0"
        out = f"equiv_oob ? {OOB_CODE} : " if oob else ""
        tu += (f"\nint {prefix}div0_get(void) {{ return {div} ? 1 : {out}0; }}   "
               f"/* 1 = Python's ZeroDivisionError, {OOB_CODE} = outside an array */\n")
    return tu, mapping, marked or oob


_FLT = r"(?:\d+\.\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?|\d+[eE][+-]?\d+)"
_FOLD = re.compile(r"(?<=[(=,])(\s*)(" + _FLT + r")\s*([*/])\s*(" + _FLT + r")(?=\s*[);,])|"
                   r"(?<=\breturn)(\s+)(" + _FLT + r")\s*([*/])\s*(" + _FLT + r")(?=\s*;)")


def fold_float_constants(text):
    """(3.14159265358979323846 / 180.0) -> (0.017453292519943295). CBMC leaves such a division between two
    constants to the solver inside functions, which makes a proof about x * (pi / 180) very slow. Only a
    product or quotient of two double constants alone between brackets, after = or , or return is folded,
    so the value is exactly what the C program computes (IEEE double, round to nearest)."""
    plain = TOKEN_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)) if m.group(0)[0] in "/\"'" else m.group(0),
                         text)
    out, last = [], 0
    for m in _FOLD.finditer(plain):
        g = [x for x in m.groups() if x is not None]
        sp, x, op, y = g
        try:
            v = float(x) * float(y) if op == "*" else float(x) / float(y)
        except ZeroDivisionError:
            continue
        if not math.isfinite(v) or v == 0:
            continue
        out.append(text[last:m.start()] + sp + repr(v))
        last = m.end()
    return "".join(out) + text[last:]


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
