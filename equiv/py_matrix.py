"""Lists of lists of numbers (matrices) in the Python -> C translation.

A matrix m becomes three C variables:

    long long m[PY_ROW * PY_ROW];    the cells; row i starts at m[i * PY_ROW]
    long long m__w[PY_ROW];          the length of every row
    long long m__len;                the number of rows

A row (m[i], or the loop variable of "for row in m") is a pointer to its cells, so changing the row
changes the matrix, as in Python.
"""
import ast
import re

MATRIX_HELPERS = r"""
/* ---- lists of lists: cell (i, j) is m[i * PY_ROW + j] ---- */
#ifndef PY_ROW
#define PY_ROW 6            /* most rows, and most values in a row */
#endif
#define PY_ROOM(n) { __CPROVER_assert((n) <= PY_ROW, "model capacity: a matrix grew past PY_ROW rows or columns"); \
                     __CPROVER_assume((n) <= PY_ROW); }
static long long py_cell(long long i, long long j, const long long *w, long long n) {   /* index of m[i][j] */
    i = py_idx(i, n);
    if (py_exc) return 0;
    return i * PY_ROW + py_idx(j, w[i]);
}
static void py_row_set(long long *m, long long *w, long long i, const long long *src, long long n) {
    PY_ROOM(n);
    for (long long j = 0; j < n; j++) m[i * PY_ROW + j] = src[j];
    w[i] = n;
}
static void py_frow_set(double *m, long long *w, long long i, const double *src, long long n) {
    PY_ROOM(n);
    for (long long j = 0; j < n; j++) m[i * PY_ROW + j] = src[j];
    w[i] = n;
}
"""

COLUMNS = "columns__"           # zip(*m): the columns of m


def is_mat(t):
    return t is not None and t.startswith("mat[")


def mat_of(row_type):
    """The matrix type whose rows have this type."""
    inner = row_type[row_type.index("[") + 1:-1]
    return f"mat[{'int' if inner == 'bool' else inner}]"


def row_type(t):
    return "list[" + t[4:]


def is_num_list(t):
    return t in ("list[int]", "list[float]", "list[bool]", "list[]")


class Forms(ast.NodeTransformer):
    """zip(*m) -> columns__(m), list(map(list, x)) -> [list(r) for r in x], copy.deepcopy(m) -> the same"""
    def visit_Call(self, node):
        self.generic_visit(node)
        f = node.func
        if isinstance(f, ast.Name) and f.id == "zip" and len(node.args) == 1 and isinstance(node.args[0], ast.Starred):
            return ast.copy_location(ast.Call(ast.Name(COLUMNS, ast.Load()), [node.args[0].value], []), node)
        inner = node.args[0] if len(node.args) == 1 else None
        if isinstance(f, ast.Name) and f.id == "list" and isinstance(inner, ast.Call) and \
                isinstance(inner.func, ast.Name):
            if inner.func.id == COLUMNS:
                return inner
            if inner.func.id == "map" and len(inner.args) == 2 and isinstance(inner.args[0], ast.Name) and \
                    inner.args[0].id in ("list", "tuple"):
                return self.row_copies(inner.args[1], node)
        deep = (isinstance(f, ast.Name) and f.id == "deepcopy") or (
            isinstance(f, ast.Attribute) and f.attr == "deepcopy")
        if deep and inner is not None:
            return self.row_copies(inner, node)
        return node

    @staticmethod
    def row_copies(src, node):
        row = ast.Name("row__", ast.Load())
        return ast.copy_location(ast.ListComp(
            ast.Call(ast.Name("list", ast.Load()), [row], []),
            [ast.comprehension(ast.Name("row__", ast.Store()), src, [], 0)]), node)


CELL = re.compile(r"^(.*)\[(py_k\d+)\]$", re.S)


def mat_decls(n, ctype, zero=False):
    return [f"{ctype} {n}[PY_ROW * PY_ROW];", f"long long {n}__w[PY_ROW];",
            f"long long {n}__len{' = 0' if zero else ''};"]


class MatrixMixin:
    """Matrix parts of FuncTranslator (which provides env, pre, typ, expr, list_name, ...)."""
    Unsupported = Exception         # set by py_frontend

    # ---------------------------------------------------------------- rows
    def is_row(self, e):
        """Is e an expression m[i] with m a matrix?"""
        return isinstance(e, ast.Subscript) and not isinstance(e.slice, ast.Slice) and is_mat(self.typ(e.value))

    def find_row_names(self):
        """Variables that stand for a row of a matrix (row = m[i], for row in m): they become pointers."""
        rows, other, mats, again = {}, {}, set(), {}
        for n in ast.walk(self.f):
            if isinstance(n, ast.For):
                for name, t in self._iter_types(n.target, n.iter):
                    (rows if is_num_list(t) else other)[name] = n
            if not isinstance(n, (ast.Assign, ast.AnnAssign)):
                continue
            for tg in getattr(n, "targets", None) or [n.target]:
                if isinstance(tg, ast.Name) and is_mat(self.env.get(tg.id)):
                    if tg.id in mats:
                        again[tg.id] = n
                    mats.add(tg.id)
                elif isinstance(tg, ast.Name):
                    (rows if n.value is not None and self.is_row(n.value) else other)[tg.id] = n
                elif isinstance(tg, (ast.Tuple, ast.List)):
                    for x in tg.elts:
                        if isinstance(x, ast.Name):
                            other[x.id] = n
        for r, st in rows.items():
            if r in other or r in self.params:
                raise self.Unsupported(f"'{r}' is used both for a row of a matrix and for another value", st,
                                       "Use a different variable name for the row, or copy it: row = list(m[i]).")
        if rows and again:
            k = next(iter(again))
            raise self.Unsupported(f"matrix '{k}' gets a new value while rows of a matrix have names of their own",
                                   again[k], "Use a new variable name for the new matrix.")
        self.row_names = set(rows)

    def row_bind(self, name, base, index, et, declare):
        """Point a row variable at row `index` of matrix `base`."""
        d1, d2 = (f"{self.ctype(et)} *", "long long ") if declare else ("", "")
        return f"{d1}{name} = &{base}[({index}) * PY_ROW]; {d2}{name}__len = {base}__w[{index}];"

    def row_pointer(self, e):
        """C name of a pointer to row e = m[i] (with __len); where its length is kept is remembered."""
        t = self.typ(e.value)
        base = self.mat_name(e.value)
        i, ti = self.expr(e.slice)
        if ti not in ("int", "bool"):
            raise self.Unsupported("list index must be an int", e)
        k = self.new_tmp()
        self.pre.append(f"long long py_ri{k} = py_idx({i}, {base}__len);")
        self.pre.append(self.row_bind(f"py_row{k}", base, f"py_ri{k}", t[4:-1], True))
        self.row_home[f"py_row{k}"] = f"{base}__w[py_ri{k}]"
        return f"py_row{k}"

    # ---------------------------------------------------------------- matrices
    def mat_name(self, e):
        """C name of the matrix e (built in a temporary when it is not a variable)."""
        if isinstance(e, ast.Name):
            return self.cname(e.id)
        t = self.typ(e)
        name = f"py_mt{self.new_tmp()}"
        lines = mat_decls(name, self.ctype(t[4:-1]), True) + self.mat_assign(name, t, e, e)
        self.pre += lines
        return name

    def mat_type(self, e):
        """Type of a list display whose items are lists of numbers, else None."""
        if isinstance(e, (ast.List, ast.Tuple)) and e.elts:
            ts = [self.typ(x) for x in e.elts]
            if all(is_num_list(t) for t in ts):
                r = "list[]"
                for t in ts:
                    r = self.join(r, t, e)
                return mat_of(r if r != "list[]" else "list[int]")
        return None

    def _fresh_row(self, value, st):
        """A row stored in a matrix must be a new list: one list under two names would change together."""
        if self.is_row(value):
            raise self.Unsupported(f"storing the row '{ast.unparse(value)}' again: both rows would be the same list",
                                   st, "Store a copy: list(row) or row[:].")
        if not isinstance(value, ast.Name):
            return
        name = value.id
        for n in ast.walk(self.f):
            for field in ("body", "orelse"):
                block = getattr(n, field, None)
                if not isinstance(block, list) or st not in block:
                    continue
                at = block.index(st)
                made = any(isinstance(t, ast.Name) and t.id == name for s in block[:at]
                           if isinstance(s, (ast.Assign, ast.AnnAssign))
                           for t in (s.targets if isinstance(s, ast.Assign) else [s.target]))
                used = any(isinstance(x, ast.Name) and x.id == name for s in block[at + 1:] for x in ast.walk(s))
                if made and not used and name not in self.row_names:
                    return
        raise self.Unsupported(f"the list '{name}' is stored in a matrix and may be changed later under its old name",
                               st, f"Store a copy: list({name}) or {name}[:].")

    def _put_row(self, name, t, index, value, st, fresh=True):
        """Lines that store the list `value` as row `index`."""
        if fresh:
            self._fresh_row(value, st)
        if not is_num_list(self.typ(value)):
            raise self.Unsupported("a row of a matrix must be a list of numbers", st)

        def go():
            plain = isinstance(value, ast.Name) and self.typ(value) == row_type(t)
            return self.list_name(value) if plain else self.materialize(value, t[4:-1])
        src, pre = self.capture(go)
        fn = "py_frow_set" if t == "mat[float]" else "py_row_set"
        return ["{"] + ["    " + x for x in pre] + [f"    {fn}({name}, {name}__w, {index}, {src}, {src}__len);", "}"]

    def mat_assign(self, name, t, value, st):
        """Lines that store the matrix `value` in `name`."""
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and value.func.attr == "copy" and \
                not value.args and is_mat(self.typ(value.func.value)):
            value = Forms.row_copies(value.func.value, value)   # m.copy(): the same rows (as values)
        vt = self.typ(value)
        if vt == "list[]":
            return [f"{name}__len = 0;"]
        if not is_mat(vt):
            raise self.Unsupported(f"'{ast.unparse(value)}' is not a list of lists", st)
        k = self.new_tmp()
        out, new = [], name
        if name in [self.cname(n.id) for n in ast.walk(value) if isinstance(n, ast.Name)]:
            new = f"py_nm{k}"           # the new matrix is made from the old one
            out += mat_decls(new, self.ctype(t[4:-1]), True)
        if isinstance(value, (ast.List, ast.Tuple)):
            out.append(f"PY_ROOM({len(value.elts)});")
            for i, row in enumerate(value.elts):
                out += self._put_row(new, t, i, row, st)
            out.append(f"{new}__len = {len(value.elts)};")
        elif isinstance(value, ast.ListComp):
            n = f"py_nr{k}"
            columns = isinstance(value.generators[0].iter, ast.Call) and \
                getattr(value.generators[0].iter.func, "id", "") == COLUMNS
            if self.is_row(value.elt) or (isinstance(value.elt, ast.Name) and not columns):
                raise self.Unsupported("a new matrix that shares its rows with another list", st,
                                       "Copy the rows: [row[:] for row in m].")

            def on_elt(depth):
                return [f"PY_ROOM({n} + 1);"] + self._put_row(new, t, n, value.elt, st, fresh=False) + [f"{n}++;"]
            out.append(f"long long {n} = 0;")
            out += self.comp_loop(value, on_elt)
            out.append(f"{new}__len = {n};")
        elif isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == COLUMNS:
            src, pre = self.capture(lambda: self.mat_name(value.args[0]))
            i, j, n = f"py_i{k}", f"py_j{k}", f"py_nc{k}"
            out += pre + [f"long long {n} = {src}__len > 0 ? {src}__w[0] : 0;",
                          f"for (long long {i} = 1; {i} < {src}__len; {i}++) if ({src}__w[{i}] < {n}) {n} = {src}__w[{i}];",
                          f"for (long long {j} = 0; {j} < {n}; {j}++) {{",
                          f"    for (long long {i} = 0; {i} < {src}__len; {i}++) "
                          f"{new}[{j} * PY_ROW + {i}] = {src}[{i} * PY_ROW + {j}];",
                          f"    {new}__w[{j}] = {src}__len;", "}", f"{new}__len = {n};"]
        elif isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id in self.mt.funcs:
            args = self.call_args(value.func.id, value) + [new, new + "__w", "&" + new + "__len"]
            out.append(f"{self.mt.symbol(value.func.id)}({', '.join(args)});")
        elif isinstance(value, ast.Subscript) and isinstance(value.slice, ast.Slice):
            out += self._mat_slice(new, value, k, st)
        elif isinstance(value, ast.Name) and isinstance(st, ast.Return):
            out += self._mat_copy(new, self.cname(value.id), k)
        elif isinstance(value, ast.Name):
            raise self.Unsupported("two names for the same matrix (a change through one would show in the other)", st,
                                   "Copy it: b = [row[:] for row in a].")
        else:
            raise self.Unsupported(f"this way of building a list of lists is not supported: {ast.unparse(value)}", st)
        if new != name:
            out += self._mat_copy(name, new, k)
        return ["{"] + ["    " + x for x in out] + ["}"]

    @staticmethod
    def _mat_copy(name, src, k):
        i, j = f"py_ci{k}", f"py_cj{k}"
        return [f"for (long long {i} = 0; {i} < {src}__len; {i}++) {{",
                f"    for (long long {j} = 0; {j} < {src}__w[{i}]; {j}++) "
                f"{name}[{i} * PY_ROW + {j}] = {src}[{i} * PY_ROW + {j}];",
                f"    {name}__w[{i}] = {src}__w[{i}];", "}", f"{name}__len = {src}__len;"]

    def _mat_slice(self, name, value, k, st):
        """m[::-1] used at once or returned: the rows in reverse order. Other slices would share rows with m."""
        sl = value.slice
        back = sl.lower is None and sl.upper is None and sl.step is not None and ast.unparse(sl.step) == "-1"
        if not back or isinstance(st, (ast.Assign, ast.AnnAssign)):
            raise self.Unsupported("a slice of a list of lists shares its rows with the original", st,
                                   "Copy the rows: [row[:] for row in m].")
        src, pre = self.capture(lambda: self.mat_name(value.value))
        i, j, r = f"py_si{k}", f"py_sj{k}", f"py_sr{k}"
        return pre + [f"for (long long {i} = 0; {i} < {src}__len; {i}++) {{",
                      f"    long long {r} = {src}__len - 1 - {i};",
                      f"    for (long long {j} = 0; {j} < {src}__w[{r}]; {j}++) "
                      f"{name}[{i} * PY_ROW + {j}] = {src}[{r} * PY_ROW + {j}];",
                      f"    {name}__w[{i}] = {src}__w[{r}];", "}", f"{name}__len = {src}__len;"]

    def mat_method(self, v, st):
        """m.append(row), m.reverse(), m.pop() as statements."""
        m, recv = v.func.attr, v.func.value
        if not isinstance(recv, ast.Name):
            raise self.Unsupported(f"method call '{ast.unparse(v)}'", st)
        name, t = self.cname(recv.id), self.env[recv.id]
        fn = "py_frow_set" if t == "mat[float]" else "py_row_set"
        if m == "reverse" and not v.args:
            k = self.new_tmp()
            tmp, a = f"py_rv{k}", f"py_a{k}"
            return ["{"] + ["    " + x for x in mat_decls(tmp, self.ctype(t[4:-1])) + self._mat_copy(tmp, name, k) + [
                f"for (long long {a} = 0; {a} < {name}__len; {a}++) {fn}({name}, {name}__w, {a}, "
                f"&{tmp}[({name}__len - 1 - {a}) * PY_ROW], {tmp}__w[{name}__len - 1 - {a}]);"]] + ["}"]
        if recv.id in self.params:
            raise self.Unsupported(f"{m}() on a list parameter is not supported (it would change the caller's list)", st,
                                   "Copy the parameter first and change the copy.")
        if m == "append" and len(v.args) == 1:
            return [f"PY_ROOM({name}__len + 1);"] + self._put_row(name, t, f"{name}__len", v.args[0], st) + \
                [f"{name}__len = {name}__len + 1;"]
        if m == "pop" and not v.args:
            return [f"if ({name}__len == 0) PY_RAISE(2); else {name}__len = {name}__len - 1;"]
        raise self.Unsupported(f"list method '{m}' on a list of lists is not supported", st)

    def row_swap(self, st):
        """m[i], m[j] = m[j], m[i]"""
        tg, vals = list(st.targets[0].elts), list(st.value.elts)
        same = len({ast.unparse(x.value) for x in tg + vals}) == 1 and isinstance(tg[0].value, ast.Name)
        if not same or sorted(ast.unparse(x.slice) for x in tg) != sorted(ast.unparse(x.slice) for x in vals):
            raise self.Unsupported("rows can only be swapped inside one matrix (m[i], m[j] = m[j], m[i])", st)
        base, t = self.cname(tg[0].value.id), self.typ(tg[0].value)
        fn = "py_frow_set" if t == "mat[float]" else "py_row_set"
        out, tmps = ["{"], []
        for x in vals:
            k = self.new_tmp()
            i, _ = self.expr(x.slice)
            out += [f"    long long py_si{k} = py_idx({i}, {base}__len), py_sn{k} = {base}__w[py_si{k}];",
                    f"    {self.ctype(t[4:-1])} py_sw{k}[PY_ROW];",
                    f"    for (long long py_j = 0; py_j < py_sn{k}; py_j++) py_sw{k}[py_j] = "
                    f"{base}[py_si{k} * PY_ROW + py_j];"]
            tmps.append(k)
        for x, k in zip(tg, tmps):
            i, _ = self.expr(x.slice)
            out.append(f"    {fn}({base}, {base}__w, py_idx({i}, {base}__len), py_sw{k}, py_sn{k});")
        return out + ["}"]
