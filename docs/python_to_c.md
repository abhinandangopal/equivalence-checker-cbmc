CBMC only understands C, so a Python function is **translated into an equivalent C function** first.
The translator (`equiv/py_frontend.py`) works on Python's own syntax tree:

1. **Parse.** Python's built-in `ast` module turns the file into a tree of nodes
   (`FunctionDef`, `For`, `BinOp`, ...). No code is executed.
2. **Decide the types.** C needs a type for every variable, Python does not.
   * Parameters: if the other program is C, its parameter types are reused, so both sides get identical inputs.
     Otherwise type hints (`x: int`, `xs: list[int]`) are used, and without hints the type is guessed from use
     (`len(xs)`, `xs[i]`, `for v in xs` mean a list; anything else is an int).
   * Local variables: inferred from the values assigned to them, repeated until nothing changes
     (`int + float` is a float, `/` is always a float, comparisons are bools).
   * Mapping: `int` → `long long`, `float` → `double`, `bool` → `_Bool`,
     `list` → a C array plus a length variable `xs__len`. A list followed by a parameter
     named `n`/`len`/`size` gets the list's length.
3. **Rewrite each statement and expression in C**, keeping Python's meaning where C differs:

| Python | C produced | why |
|---|---|---|
| `a // b` | `py_floordiv(a, b)` | Python rounds toward −∞, C toward 0 (`-7 // 2` is −4, not −3) |
| `a % b` | `py_mod(a, b)` | the result takes the sign of `b` in Python (`-1 % 7` is 6) |
| `a / b` | `(double)a / (double)b` | `/` is always real division in Python |
| `x ** 3` | `(x) * (x) * (x)` | small constant powers inline, otherwise `py_pow` |
| `xs[-1]` | `xs[xs__len - 1]` | negative indexes count from the end |
| `len(xs)`, `sum(xs)`, `min`, `max`, `abs`, `x in xs` | `xs__len`, `py_sum(...)`, ... | small helper functions |
| `a, b = b, a + b` | temporaries, then assignment | both right-hand sides are evaluated first |
| `for i in range(a, b, s)` | `for` over a hidden counter | changing `i` in the body must not change the loop |
| `xs.append(v)`, `[0] * n`, `ys = xs[:]` | writes into a fixed-size array | with a capacity check |
| `if x:` / `while xs:` | `x != 0` / `xs__len != 0` | Python truthiness |
| `s: str`, `s[i]`, `for c in s`, `c in "aeiou"` | char-code array + length, `== 97 \|\| ...` | strings are arrays of ASCII codes |
| `c.isdigit()`, `c.upper()`, `s.lower()`, `s.count(c)`, `s.find(c)`, `s.startswith(t)` | `py_isdigit(c)`, loops | Python's (ASCII) rules |
| `s == s[::-1]`, `xs[1:3]`, `xs + ys` | copy loops into temporary arrays | slices clamp like Python |
| `sum(1 for x in xs if x > 0)`, `[x*x for x in xs]`, `any(...)`, `all(...)`, `max(... for ...)` | a C loop with an accumulator | comprehensions become loops |
| `sorted(xs)`, `xs.sort()`, `xs.reverse()`, `xs.pop(i)`, `xs.insert(i, v)` | small helper loops | |
| `round(x)` | `py_round(x)` | Python rounds halves to even (`round(2.5) == 2`) |
| `math.sqrt`, `math.floor`, `math.gcd`, `math.isqrt`, `x ** 0.5` ... | the same models C's `math.h` uses | see below |
| `print(...)` | dropped (comment) | output is not compared, only results |
| `return sorted(xs)` (a list / str) | written into an output array | compared with the other program's list, or with the array a C function sorted in place |

4. **Helper functions** of the same file that the function calls are translated too; module-level numeric
   constants (`LIMIT = 10`) become `static const` values. Every C line carries the original Python as a comment,
   so you can read the translation side by side in stage 4.

**Math functions.** `floor`, `ceil`, `trunc`, `round`, `fabs`, `isqrt` and `gcd` are modelled exactly.
`sqrt`, `pow`, `exp`, `log`, `sin`, `cos` ... are modelled as *uninterpreted functions*: CBMC may choose any
result that respects true facts about the function (`sqrt(x) >= 0`, monotone, ...), but the same argument always
gives the same result in both programs. So if both programs compute `sqrt(a*a + b*b)` the equivalence is proved
for the real `sqrt` too. If a difference is found, it is replayed on the real programs before NO is reported.

**Tuples, sets, dicts and classes.**

| Python | C produced |
|---|---|
| `t = (a, b)`, `x: tuple[int, int]`, `return lo, hi`, `q, r = divmod(a, b)` | a read-only list (array + length); unpacking checks the count (ValueError) |
| `s = set(xs)`, `{x for ...}`, `s.add(x)`, `x in s`, `a \| b`, `a & b`, `a - b`, `a ^ b`, `len(s)` | an array without duplicates; a returned set is sorted so results compare |
| `d = {}`, `d[k] = v`, `d[k]` (KeyError), `d.get(k, 0)`, `k in d`, `del d[k]`, `d.pop(k)`, `for k, v in d.items()` | two arrays (keys, values) in insertion order, like Python 3.7+ |
| `class Stack:` with `__init__` and methods, `s = Stack()`, `s.push(3)`, `self.items.append(x)` | a `struct`; objects are pointers, so `b = a` shares the object exactly like Python |

Dict keys are ints or single characters, values are numbers. The compared function itself takes numbers,
lists, tuples or strings (sets, dicts and objects are built inside it).

**Python's own behaviour.**

* **Exceptions are results.** `ZeroDivisionError`, `IndexError` (bad index, `pop()` from an empty list),
  `KeyError`, `ValueError` (`min([])`, `list.index`, `math.sqrt(-1)`), `AssertionError`, and any `raise X(...)`
  are recorded. After a statement that raises, the translated code stops (or jumps to the matching
  `except`). The harness then requires: **both raise the same exception, or neither does, and then the values
  are equal.** So `min(xs)` (ValueError on `[]`) and `sorted(xs)[0]` (IndexError) are reported as different.
  `try` / `except E` / `except (E1, E2)` / `except Exception` / `else` and bare `raise` are supported; `finally` is not.
* **Integers never overflow.** CBMC checks every signed operation of the translated Python
  (`#pragma CPROVER check enable "signed-overflow"`). If a Python value could grow past 64 bits, both real
  programs are run on that input: if they differ (Python gives the big number, C wraps around), the answer is
  NO; otherwise it is UNKNOWN, because 64-bit C cannot represent the Python value.
* **None.** A function that can end without `return` (Python returns `None`) counts as its own result.

**What is not translated:** lists of lists / of strings / of objects, dicts with str keys, `None` as a value,
`is None`, inheritance and special methods other than `__init__`, generators (`yield`), lambdas and `key=`,
`with`, `finally`, global variables (in a script, names assigned once at the top are constants), substrings searched with `in`, and imports other than `math`.
The app does **not** guess for those and does **not** test randomly: it answers **UNKNOWN**, shows the exact
line with the code around it, and says what to change.

**Input and output.** A Python script (top-level code, or the `if __name__ == "__main__":` block) becomes one C
function, `__script__`, so it can be compared with a C `main`. Before translating, reading forms are rewritten:
`input()` / `sys.stdin.readline()` read one line of numbers, `input().split()` and `map(int, ...)` give a list of
them, `sys.stdin.read().split()` reads everything left. `int(input())` checks the line holds exactly one number
(otherwise `ValueError`, as in Python); running out of input raises `EOFError`. `print(...)` is translated into
calls that record the printed text item by item: strings character by character, numbers with their format
(`{x:5.2f}`, `%3d`, `{:>4}`, `repr` of floats for plain `print(x)`), so the harness can compare it with what C's
`printf` produced. `sys.exit(n)` becomes a `SystemExit` exception carrying the exit code.


**Known gaps:** set iteration order is modelled as insertion order (Python's order for ints can differ; the
result of `sum`, `len`, `in`, `sorted(...)` does not depend on it). `b = a` for lists and dicts copies instead of
sharing (objects are shared correctly). Comparing two programs that both divide by a *variable* is slow
(about a minute): proving two 64-bit dividers equal is hard for the SAT solver.
