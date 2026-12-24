"""Build the evaluation pairs, whose right answer is known before the checker runs.

Two kinds of pairs are made from the seed programs in seeds/ (C) and seeds_py/ (Python):

* Metamorphic pairs (expected YES). The seed is compared with a copy changed by a rule that keeps
  the meaning: renaming variables, rewriting for loops as while loops, swapping the operands of
  + * == != and turning a < b into b > a, swapping the branches of an if with the condition negated,
  and all four together. A C seed is also compared with its hand written Python version.

* Mutant pairs (expected NO). The seed is compared with a copy that has one small fault put in by a
  mutation operator: arithmetic operator replacement (AOR), relational operator replacement (ROR),
  logical connector replacement (LCR) and constant replacement (CRP, c becomes c + 1). Some mutants
  happen to mean the same as the seed (equivalent mutants), so every mutant is also run through the
  bounded exhaustive oracle in oracle.py before it is labelled.

    python tests/eval/make_pairs.py          writes tests/eval/pairs/ and tests/eval/pairs.json
"""
import ast
import copy
import json
import os
import random
import shutil

from pycparser import c_ast, c_generator, c_parser

HERE = os.path.dirname(os.path.abspath(__file__))
SEEDS = os.path.join(HERE, "seeds")
SEEDS_PY = os.path.join(HERE, "seeds_py")
OUT = os.path.join(HERE, "pairs")

C_MUTANTS_PER_SEED = 5
PY_MUTANTS_PER_SEED = 3
RNG_SEED = 2026          # fixed, so the same pairs are made every time

AOR = {"+": "-", "-": "+", "*": "+", "/": "*", "%": "/"}
ROR = {"<": "<=", "<=": "<", ">": ">=", ">=": ">", "==": "!=", "!=": "=="}
LCR = {"&&": "||", "||": "&&"}
FLIP = {"<": ">", ">": "<", "<=": ">=", ">=": "<="}

gen = c_generator.CGenerator()


def parse_c(text):
    return c_parser.CParser().parse(text)


def c_text(tree):
    return gen.visit(tree) + "\n"


# ---------------------------------------------------------------- C rules that keep the meaning

def pure(node):
    """True when evaluating the expression has no side effect (so its operands may be swapped)."""
    bad = []

    class V(c_ast.NodeVisitor):
        def visit_FuncCall(self, n):
            bad.append(n)

        def visit_Assignment(self, n):
            bad.append(n)

        def visit_UnaryOp(self, n):
            if n.op in ("++", "--", "p++", "p--"):
                bad.append(n)
            self.generic_visit(n)
    V().visit(node)
    return not bad


def rule_rename(tree):
    names = {}

    class Collect(c_ast.NodeVisitor):
        def visit_FuncDef(self, n):
            self.generic_visit(n.body)
            if n.decl.type.args:
                for p in n.decl.type.args.params:
                    names.setdefault(p.name, None)

        def visit_Decl(self, n):
            if n.name and not isinstance(n.type, c_ast.FuncDecl):
                names.setdefault(n.name, None)
            self.generic_visit(n)
    Collect().visit(tree)
    new = {old: f"v{k}_{old[:1]}" for k, old in enumerate(sorted(names))}

    class Rename(c_ast.NodeVisitor):
        def visit_ID(self, n):
            n.name = new.get(n.name, n.name)

        def visit_Decl(self, n):
            if n.name in new:
                n.name = new[n.name]
                t = n.type
                while not isinstance(t, c_ast.TypeDecl):
                    t = t.type
                t.declname = n.name
            self.generic_visit(n)
    Rename().visit(tree)
    return tree


def has_continue(node):
    found = []

    class V(c_ast.NodeVisitor):
        def visit_Continue(self, n):
            found.append(n)
    V().visit(node)
    return bool(found)


def rule_for_to_while(tree):
    def fix(block):
        if not isinstance(block, c_ast.Compound) or not block.block_items:
            return
        items = []
        for st in block.block_items:
            if isinstance(st, c_ast.For) and not has_continue(st.stmt):
                body = st.stmt if isinstance(st.stmt, c_ast.Compound) else c_ast.Compound([st.stmt])
                body = c_ast.Compound(list(body.block_items or []) + ([st.next] if st.next else []))
                fix(body)
                loop = c_ast.While(st.cond or c_ast.Constant("int", "1"), body)
                head = []
                if isinstance(st.init, c_ast.DeclList):
                    head = list(st.init.decls)
                elif st.init is not None:
                    head = [st.init]
                items.append(c_ast.Compound(head + [loop]) if head else loop)
            else:
                walk(st)
                items.append(st)
        block.block_items = items

    def walk(node):
        if isinstance(node, c_ast.Compound):
            fix(node)
            return
        for _, child in node.children():
            walk(child)
    walk(tree)
    return tree


def rule_commute(tree):
    class V(c_ast.NodeVisitor):
        def visit_BinaryOp(self, n):
            self.generic_visit(n)
            if pure(n.left) and pure(n.right):
                if n.op in ("+", "*", "==", "!="):
                    n.left, n.right = n.right, n.left
                elif n.op in FLIP:
                    n.left, n.right, n.op = n.right, n.left, FLIP[n.op]
    V().visit(tree)
    return tree


def rule_if_swap(tree):
    class V(c_ast.NodeVisitor):
        def visit_If(self, n):
            self.generic_visit(n)
            empty = c_ast.Compound([])
            n.cond = c_ast.UnaryOp("!", n.cond)
            n.iftrue, n.iffalse = (n.iffalse or empty), n.iftrue
    V().visit(tree)
    return tree


def rule_all(tree):
    for r in (rule_for_to_while, rule_commute, rule_if_swap, rule_rename):
        tree = r(tree)
    return tree


C_RULES = [("rename variables", rule_rename), ("for loop as while loop", rule_for_to_while),
           ("swap operands", rule_commute), ("negate if and swap branches", rule_if_swap),
           ("all four rules", rule_all)]


# ---------------------------------------------------------------- C mutation operators

def c_sites(tree):
    sites = []

    class V(c_ast.NodeVisitor):
        def visit_BinaryOp(self, n):
            for op_name, table in (("AOR", AOR), ("ROR", ROR), ("LCR", LCR)):
                if n.op in table:
                    sites.append((op_name, n, table[n.op]))
            self.generic_visit(n)

        def visit_Constant(self, n):
            if n.type == "int":
                sites.append(("CRP", n, str(int(n.value) + 1)))
    V().visit(tree)
    return sites


def c_mutants(text, rng, count):
    tree = parse_c(text)
    sites = c_sites(tree)
    picked = pick(list(range(len(sites))), [s[0] for s in sites], rng, count)
    out = []
    for k in picked:
        t = parse_c(text)
        op_name, node, new = c_sites(t)[k]
        old = node.op if op_name != "CRP" else node.value
        if op_name == "CRP":
            node.value = new
        else:
            node.op = new
        out.append((op_name, f"{old} -> {new}", c_text(t)))
    return out


def pick(indexes, kinds, rng, count):
    """Pick mutation sites, one of each operator kind first, then the rest at random (fixed seed)."""
    by_kind = {}
    for i, k in zip(indexes, kinds):
        by_kind.setdefault(k, []).append(i)
    chosen = []
    for k in sorted(by_kind):
        chosen.append(rng.choice(by_kind[k]))
    rest = [i for i in indexes if i not in chosen]
    rng.shuffle(rest)
    chosen = chosen[:count] + rest[:max(0, count - len(chosen))]
    return sorted(chosen)


# ---------------------------------------------------------------- Python mutation operators

PY_AOR = {ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.Add, ast.FloorDiv: ast.Mult, ast.Mod: ast.FloorDiv}
PY_ROR = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Eq: ast.NotEq, ast.NotEq: ast.Eq}
PY_LCR = {ast.And: ast.Or, ast.Or: ast.And}
PY_SYM = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.FloorDiv: "//", ast.Mod: "%", ast.Lt: "<",
          ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=", ast.Eq: "==", ast.NotEq: "!=", ast.And: "and",
          ast.Or: "or"}


def py_sites(tree):
    sites = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.BinOp, ast.AugAssign)) and type(node.op) in PY_AOR:
            sites.append(("AOR", node, None))
        elif isinstance(node, ast.Compare):
            for j, op in enumerate(node.ops):
                if type(op) in PY_ROR:
                    sites.append(("ROR", node, j))
        elif isinstance(node, ast.BoolOp):
            sites.append(("LCR", node, None))
        elif isinstance(node, ast.Constant) and type(node.value) is int:
            sites.append(("CRP", node, None))
    return sites


def py_mutants(text, rng, count):
    sites = py_sites(ast.parse(text))
    picked = pick(list(range(len(sites))), [s[0] for s in sites], rng, count)
    out = []
    for k in picked:
        tree = ast.parse(text)
        op_name, node, j = py_sites(tree)[k]
        if op_name == "AOR":
            old = type(node.op)
            node.op = PY_AOR[old]()
            change = f"{PY_SYM[old]} -> {PY_SYM[PY_AOR[old]]}"
        elif op_name == "ROR":
            old = type(node.ops[j])
            node.ops[j] = PY_ROR[old]()
            change = f"{PY_SYM[old]} -> {PY_SYM[PY_ROR[old]]}"
        elif op_name == "LCR":
            old = type(node.op)
            node.op = PY_LCR[old]()
            change = f"{PY_SYM[old]} -> {PY_SYM[PY_LCR[old]]}"
        else:
            change = f"{node.value} -> {node.value + 1}"
            node.value += 1
        out.append((op_name, change, ast.unparse(tree) + "\n"))
    return out


# ---------------------------------------------------------------- write everything

def main():
    if os.path.isdir(OUT):
        shutil.rmtree(OUT)
    os.makedirs(OUT)
    rng = random.Random(RNG_SEED)
    pairs = []

    def add(kind, rule, seed, lang_a, text_a, lang_b, text_b, expected, change=""):
        pid = f"{len(pairs) + 1:03d}"
        d = os.path.join(OUT, pid)
        os.makedirs(d)
        fa = os.path.join(d, f"a_{seed}.{lang_a}")
        fb = os.path.join(d, f"b_{seed}.{lang_b}")
        open(fa, "w", encoding="utf-8").write(text_a)
        open(fb, "w", encoding="utf-8").write(text_b)
        pairs.append(dict(id=pid, kind=kind, rule=rule, change=change, seed=seed, langs=f"{lang_a}-{lang_b}",
                          a=os.path.relpath(fa, HERE), b=os.path.relpath(fb, HERE), func=seed,
                          expected=expected))

    for name in sorted(os.listdir(SEEDS)):
        seed = name[:-2]
        text = open(os.path.join(SEEDS, name), encoding="utf-8").read()
        for rule, fn in C_RULES:
            changed = c_text(fn(parse_c(text)))
            add("metamorphic", rule, seed, "c", text, "c", changed, "YES")
        for op_name, change, mutated in c_mutants(text, rng, C_MUTANTS_PER_SEED):
            add("mutant", op_name, seed, "c", text, "c", mutated, "NO", change)

    for name in sorted(os.listdir(SEEDS_PY)):
        seed = name[:-3]
        text_c = open(os.path.join(SEEDS, seed + ".c"), encoding="utf-8").read()
        text_py = open(os.path.join(SEEDS_PY, name), encoding="utf-8").read()
        add("metamorphic", "C seed vs Python version", seed, "c", text_c, "py", text_py, "YES")
        for op_name, change, mutated in py_mutants(text_py, rng, PY_MUTANTS_PER_SEED):
            add("mutant", op_name, seed, "c", text_c, "py", mutated, "NO", change)

    json.dump(pairs, open(os.path.join(HERE, "pairs.json"), "w"), indent=1)
    kinds = {}
    for p in pairs:
        kinds[(p["kind"], p["langs"])] = kinds.get((p["kind"], p["langs"]), 0) + 1
    print(len(pairs), "pairs", kinds)


if __name__ == "__main__":
    main()
