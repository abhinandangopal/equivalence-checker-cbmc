"""Bounded exhaustive oracle: the second, independent source of the right answer for every pair.

Both programs are run on EVERY input of a small domain (no sampling) and their outputs are compared:

* one int argument:          every value from -2000 to 2000
* two int arguments:         every pair from -300 to 300
* three int arguments:       every triple from -40 to 40
* an array a with length n:  every length 0..5 and every element value -3..3,
                              with an extra int argument from -4 to 4 when there is one

C programs are compiled with gcc and Python programs run with the normal interpreter. For functions that
change the array, the whole array (and three guard cells after it) is compared too. A program that
crashes, does not stop in 60 seconds, or reads or writes outside the array counts as different.

The oracle is only used to label the evaluation pairs. It never decides an answer in the app.

    python tests/eval/oracle.py          adds "oracle" to every pair in tests/eval/pairs.json
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

from pycparser import c_ast, c_generator, c_parser

HERE = os.path.dirname(os.path.abspath(__file__))
TIME_LIMIT = 60


def c_signature(text, func):
    m = re.search(r"(int|void)\s+" + func + r"\s*\(([^)]*)\)", text)
    ret = m.group(1)
    params = [p.strip() for p in m.group(2).split(",")]
    kinds = ["array" if "[" in p or "*" in p else "int" for p in params]
    return ret, kinds


def domain_text(kinds):
    """The domain as nested loops, in the same order for C and Python."""
    if kinds[0] == "array":
        extra = len(kinds) - 2
        return "array", extra
    return "scalar", len(kinds)


SCALAR_RANGE = {1: 2000, 2: 300, 3: 40}


CHECK = """int g_n, g_oob, g_dummy;
int *eq_chk(int *a, int i) {
    if (i < 0 || i >= g_n) { g_oob = 1; return &g_dummy; }
    return &a[i];
}
"""


def check_bounds(text):
    """Every a[i] on the array parameter goes through eq_chk, which notes an access outside the array."""
    tree = c_parser.CParser().parse(text)
    arrays = set()

    class Params(c_ast.NodeVisitor):
        def visit_FuncDef(self, n):
            for p in (n.decl.type.args.params if n.decl.type.args else []):
                if isinstance(p.type, (c_ast.ArrayDecl, c_ast.PtrDecl)):
                    arrays.add(p.name)

    class Wrap(c_ast.NodeVisitor):
        def generic_visit(self, node):
            for name, child in node.children():
                self.visit(child)
                if isinstance(child, c_ast.ArrayRef) and isinstance(child.name, c_ast.ID) \
                        and child.name.name in arrays:
                    new = c_ast.UnaryOp("*", c_ast.FuncCall(c_ast.ID("eq_chk"),
                                                            c_ast.ExprList([child.name, child.subscript])))
                    set_child(node, name, new)

    Params().visit(tree)
    Wrap().visit(tree)
    return CHECK + c_generator.CGenerator().visit(tree)


def set_child(node, name, new):
    m = re.fullmatch(r"(\w+)\[(\d+)\]", name)
    if m:
        getattr(node, m.group(1))[int(m.group(2))] = new
    else:
        setattr(node, name, new)


def c_harness(text, func, ret, kinds):
    shape, k = domain_text(kinds)
    lines = ["#include <stdio.h>", check_bounds(text), "int main(void) {",
             "  setvbuf(stdout, NULL, _IOFBF, 1 << 20);"]
    call_ret = "int r = " if ret == "int" else ""
    show_ret = 'printf(" %d", r);' if ret == "int" else ""
    if shape == "scalar":
        lim = SCALAR_RANGE[k]
        names = [f"x{i}" for i in range(k)]
        for nm in names:
            lines.append(f"  for (int {nm} = -{lim}; {nm} <= {lim}; {nm}++)")
        lines.append("  {")
        lines.append(f"    {call_ret}{func}({', '.join(names)});")
        lines.append(f"    printf(\"{' '.join(['%d'] * k)} :\", {', '.join(names)}); {show_ret} printf(\"\\n\");")
        lines.append("  }")
    else:
        lines += [
            "  for (int n = 0; n <= 5; n++) {",
            "    int total = 1; for (int i = 0; i < n; i++) total *= 7;",
            "    for (int code = 0; code < total; code++)",
            f"    for (int key = {-4 if k else 0}; key <= {4 if k else 0}; key++) {{",
            "      int a[8]; int c = code;",
            "      for (int i = 0; i < 8; i++) a[i] = 777;",
            "      for (int i = 0; i < n; i++) { a[i] = c % 7 - 3; c /= 7; }",
            "      printf(\"%d %d %d :\", n, code, key); g_n = n; g_oob = 0;",
            f"      {call_ret}{func}(a, n{', key' if k else ''});",
            f"      {show_ret}",
            "      for (int i = 0; i < n + 3; i++) printf(\" %d\", a[i]);",
            "      if (g_oob) printf(\" outside-the-array\");",
            "      printf(\"\\n\");",
            "    }",
            "  }",
        ]
    lines += ["  return 0;", "}"]
    return "\n".join(lines) + "\n"


def py_harness(text, func, ret, kinds):
    shape, k = domain_text(kinds)
    out = [text, "import sys", "w = sys.stdout.write"]
    if shape == "scalar":
        lim = SCALAR_RANGE[k]
        names = [f"x{i}" for i in range(k)]
        ind = ""
        for nm in names:
            out.append(f"{ind}for {nm} in range(-{lim}, {lim} + 1):")
            ind += "    "
        out.append(f"{ind}r = {func}({', '.join(names)})")
        out.append(f"{ind}w(' '.join(map(str, [{', '.join(names)}])) + ' : ' + str(int(r)) + '\\n')")
    else:
        out += [
            "for n in range(6):",
            "    for code in range(7 ** n):",
            f"        for key in range({-4 if k else 0}, {4 if k else 0} + 1):",
            "            a = []",
            "            c = code",
            "            for i in range(n):",
            "                a.append(c % 7 - 3)",
            "                c //= 7",
            "            try:",
            f"                r = {func}(a{', key' if k else ''})",
            "            except IndexError:",
            "                w(f'{n} {code} {key} : outside-the-array\\n')",
            "                continue",
            "            w(f'{n} {code} {key} : ' + str(int(r)) + ''.join(' ' + str(v) for v in a + [777, 777, 777]) + '\\n')",
        ]
    return "\n".join(out) + "\n"


def run_side(path, func, ret, kinds, work, tag):
    text = open(path, encoding="utf-8").read()
    if path.endswith(".py"):
        src = os.path.join(work, tag + ".py")
        open(src, "w", encoding="utf-8").write(py_harness(text, func, ret, kinds))
        cmd = [sys.executable, "-I", src]
    else:
        src = os.path.join(work, tag + ".c")
        exe = os.path.join(work, tag + ".exe")
        open(src, "w", encoding="utf-8").write(c_harness(text, func, ret, kinds))
        cp = subprocess.run(["gcc", "-O0", "-o", exe, src], capture_output=True, text=True)
        if cp.returncode:
            return None, "compile error: " + cp.stderr[:300]
        cmd = [exe]
    try:
        cp = subprocess.run(cmd, capture_output=True, text=True, timeout=TIME_LIMIT)
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
        return out, "did not stop"
    note = "" if cp.returncode == 0 else f"crashed (exit {cp.returncode})"
    return cp.stdout, note


def judge(p):
    a = os.path.join(HERE, p["a"])
    b = os.path.join(HERE, p["b"])
    ret, kinds = c_signature(open(a, encoding="utf-8").read(), p["func"])
    with tempfile.TemporaryDirectory() as work:
        out_a, note_a = run_side(a, p["func"], ret, kinds, work, "a")
        out_b, note_b = run_side(b, p["func"], ret, kinds, work, "b")
    if out_a is None or note_a:
        return dict(oracle="ERROR", oracle_note=f"seed: {note_a}")
    if out_b is None:
        return dict(oracle="ERROR", oracle_note=note_b)
    la, lb = out_a.splitlines(), out_b.splitlines()
    total = len(la)
    for i, line in enumerate(la):
        if i >= len(lb):
            return dict(oracle="NO", oracle_note=f"B {note_b or 'stopped early'} at input {line.split(':')[0].strip()}",
                        inputs=total)
        if lb[i] != line:
            return dict(oracle="NO", oracle_note=f"input {line.split(':')[0].strip()}: A gives "
                        f"{line.split(':')[1].strip()}, B gives {lb[i].split(':', 1)[-1].strip()}", inputs=total)
    if note_b:
        return dict(oracle="NO", oracle_note="B " + note_b, inputs=total)
    return dict(oracle="YES", oracle_note=f"same output on all {total} inputs", inputs=total)


def main():
    path = os.path.join(HERE, "pairs.json")
    pairs = json.load(open(path))
    with ThreadPoolExecutor(8) as ex:
        results = list(ex.map(judge, pairs))
    for p, r in zip(pairs, results):
        p.update(r)
    json.dump(pairs, open(path, "w"), indent=1)
    for p in pairs:
        if p["oracle"] != p["expected"]:
            print(p["id"], p["seed"], p["kind"], p["rule"], p["change"], "->", p["oracle"], p["oracle_note"])
    print("oracle:", {k: sum(1 for p in pairs if p["oracle"] == k) for k in ("YES", "NO", "ERROR")})


if __name__ == "__main__":
    main()
