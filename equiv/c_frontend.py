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
import os
import re
import subprocess

from pycparser import c_ast, c_parser

from .config import tool_env, which
from .model import Signature, inputs_from_params, cat_of_ctype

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


def build_tu(src, filename, prefix, ast, side=0):
    """Text of the translation unit CBMC gets for this C file, plus the rename map."""
    mapping = {n: prefix + n for n in defined_names(ast, filename)}
    body, _ = strip_includes(src)
    body = mark_unchecked_scanf(body)
    body = rename(body, mapping)
    tu = f'#define EQUIV_SIDE {side}\n#include "equiv_prelude.h"\n#line 1 "{filename}"\n' + body
    return tu, mapping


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
