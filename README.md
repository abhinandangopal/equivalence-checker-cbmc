# Program Equivalence Checker (CBMC + Streamlit)

Upload two programs, **C and/or Python** (C–C, C–Python, Python–C, Python–Python). The app compares a function
from each, or the two **whole programs** (C `main` with `scanf`/`printf`, a Python script with
`input()`/`print`), and answers **YES** (equivalent), **NO** (not equivalent, with a counterexample) or
**UNKNOWN**, using the **CBMC** bounded model checker. Return values, exceptions, exit status and everything the
programs print are compared. Every stage of the pipeline is shown in the app.

## Run it

```powershell
cd "C:\Users\ASUS\Desktop\Capstone Project 2"
python -m streamlit run app.py
```

(or double-click `run_app.bat`). The browser opens at http://localhost:8501.
Choose **Use a sample pair** to try the built-in examples, or upload two files.

Run all samples from the command line (end-to-end test):

```powershell
python tests\run_samples.py
```

### Requirements

* Python 3.11 with `streamlit`, `pycparser`, `pandas` (`pip install -r requirements.txt`)
* CBMC 6.x (`cbmc` on PATH, here `C:\Users\ASUS\cbmc\cbmc\bin`)
* 64-bit GCC (here WinLibs). CBMC is run with `--gcc`; the app puts the 64-bit GCC first on PATH itself.
  Other locations can be set with the `EQUIV_CBMC_DIR` / `EQUIV_GCC_DIR` environment variables.

## The pipeline

| # | Stage | What happens | Code |
|---|---|---|---|
| 1 | Upload, detect language | by extension (`.c`, `.py`); otherwise "does it parse as Python?" | `pipeline.detect_language` |
| 2 | Parse | C: `#include` lines replaced by `equiv_prelude.h`, `gcc -E`, then **pycparser**. Python: **ast** | `c_frontend.py`, `py_frontend.py` |
| 3 | Choose functions, match signatures | each function becomes a list of inputs (number, or array + length). `int *a, int n` and `xs: list[int]` both mean "array" | `model.py` |
| 4 | Python → C | type inference + statement-by-statement translation with Python-semantics helpers (see below) | `py_frontend.py` |
| 5 | Rename C symbols | everything a C file defines gets a `progA_`/`progB_` prefix (`main` → `progA_main`) so both programs link together | `c_frontend.build_tu` |
| 6 | Harness | nondeterministic inputs (optionally in a range), a copy of each array for each side, both calls, `__CPROVER_assert(out_A == out_B)` | `harness.py` |
| 7 | CBMC | `cbmc --gcc --LLP64 harness.c progA.c progB.c equiv_models.c --unwind N --unwindset ... --unwinding-assertions --no-standard-checks --trace`. A loop (or recursive function) whose unwinding assertion fails gets a bigger bound (loops x8, recursion x2) and CBMC runs again, up to the size of the input range. If a run does not finish in the time budget, the input range is narrowed ten-fold and CBMC tries again | `cbmc_runner.py`, `pipeline.py` |
| 8 | Verdict | see below; a counterexample is replayed on the real programs (gcc / python) to confirm it | `pipeline.py`, `concrete.py` |

There is **no random testing**: every YES is a CBMC proof and every NO is a CBMC counterexample confirmed on the
real programs.

### How the answer is decided

* **YES**: every equivalence assertion holds **and** every unwinding assertion holds, i.e. all loops were explored
  completely. This is a proof for all inputs in the chosen integer range and array lengths up to the maximum.
* **NO**: CBMC found inputs on which the results differ. The app shows the call (`f(x=3, y=0)`), the inputs,
  and side by side what each program does with them, both in CBMC's model and in a real run of each program
  (for example "returns 0" vs "raises ZeroDivisionError").
* **UNKNOWN**: only when no proof is possible: CBMC did not finish within the time budget even on a narrowed
  range, a loop never stops unwinding (it may not terminate), the Python uses something outside the translated
  subset (the reason and line are shown), or a difference found by CBMC did not happen in the real programs.
* When the range had to be narrowed, the answer says so, e.g. "proved for integers in [-100, 100]".

## Whole programs, input and output

A C file with `main` and a Python file with top-level code (or an `if __name__ == "__main__":` block) can be
compared as whole programs: pick `main` / *whole program* (chosen automatically when a file has no other
functions).

* **Standard input** is modelled as up to *N* whole numbers (sidebar, default 6) in the integer range, laid out on
  lines in every possible way. C `scanf("%d ...")` reads numbers wherever they are; Python `input()` reads one
  line (`int(input())`, `input().split()`, `map(int, input().split())`, `sys.stdin.read().split()`,
  `sys.stdin.readline()`, a line kept as text).
* **Text input**: when a program reads words or characters (`scanf("%s")`, `scanf("%c")`, `getchar`, `fgets`,
  `gets`, literal characters in a `scanf` format such as `"%d,%d"`, Python `input()` kept as text), standard input
  is instead *any text* of up to *N* characters (sidebar, default 8): letters, digits, punctuation, spaces and
  line breaks. `%d`/`int()` then parse the digits exactly like the real functions, `float(input())` and `%f` read
  decimals.
* **Which inputs count** (sidebar): by default only inputs that both programs read completely without running out
  (a program that reads 2 numbers is not expected to handle 5, or one number per line when it reads a line of
  two). It can be set to "program A's inputs", "program B's inputs" or "every input"; then running out of input
  is compared too (`scanf` returns −1, Python raises `EOFError`/`ValueError`). If no input works for both, the
  answer is UNKNOWN with that reason, not a vacuous YES.
* **Output** is recorded item by item (a character, or a number with its format) and compared exactly, so
  `printf("%5.2f", x)` and `f"{x:5.2f}"` or `print(a, b)` and `printf("%d %d\n", a, b)` count as the same text.
  Supported: `printf/puts/putchar/fputs/fprintf(stdout)` with `%d %i %u %ld %lld %x %X %o %c %s %f %e %g` and
  flags/width/precision; Python `print` with `sep`/`end`, f-strings with format specs, `%` formatting,
  `str.format`, `str()`, `"..." * n`, `" ".join(...)`, `print(*xs)`, lists. Trailing spaces at the end of a line
  and blank lines at the end are ignored unless *Compare trailing spaces* is ticked.
* **Exit status**: the value `main` returns; Python exits with 1 on an uncaught exception, or the code given to
  `sys.exit(n)`.
* A program that prints more than the output limit (default 128 items) gives UNKNOWN, never a wrong YES; when
  that happens only for large numbers, the integer range is narrowed and the answer says so.
* Functions (not only whole programs) that print or read input are compared on that too.

## Speed

* **One run first, then all CPU cores.** Each check starts with one CBMC run. If it is not done in 8 seconds, the
  inputs are split into 16 parts (by the first numbers read, or by the input length for text) and CBMC checks all
  parts at the same time, next to one more run on all inputs (whichever finishes first decides). The parts together cover every input, so a YES still covers everything; a difference
  found in any part stops the others at once.
* **Small numbers first for NOs.** Next to every run, the same check restricted to small numbers (or short text)
  runs too. A difference found there is a real one, so most NOs come back in a few seconds.
* **Loop bounds per loop.** The printf/scanf and Python helper models get the bound they need up front; the
  programs' own loops start small and grow only if CBMC says they need more. A difference found before the loops
  are fully unrolled is already real, so the search stops there.
* **Cache.** A YES or NO is saved (in `~/.equiv_cache`) under the programs, the chosen functions, the settings and
  the checker's own code, so checking the same pair again is instant.
* SAT solvers made no difference (MiniSat, CaDiCaL and formula slicing were all measured on the slow pairs).

## How Python is turned into C

See [docs/python_to_c.md](docs/python_to_c.md) (also shown in the app under *How is Python converted to C?*).
In short: parse with `ast`; work out types (from the C side, type hints, or how values are used); map
`int`→`long long`, `float`→`double`, `bool`→`_Bool`, `list`→array + length; then rewrite each statement in C,
using helpers wherever C and Python disagree (`//`, `%`, negative indexes, `min/max/sum/abs/len`, `in`, tuple
assignment, `range` loops). Tuples work as read-only lists, sets as arrays without duplicates, dicts as
key/value arrays, simple classes as structs. Python exceptions (`ZeroDivisionError`, `IndexError`, `KeyError`,
`ValueError`, `raise`, `try`/`except`) are part of the result, and integer overflow in the Python side is
detected (Python ints never overflow). Anything outside the subset gives UNKNOWN with the exact line, the code
around it and a suggestion for how to rewrite it.

## Ways to pick the programs

* **Two programs**: for each program, upload a file or paste the code (the language is detected, or pick C /
  Python). Any combination of C and Python. Pick a function in each. If both files have several
  functions with the same names, **Check all N functions with the same name** checks every pair and shows a table.
* **One program: compare two of its functions**: upload or paste one program and pick two functions in it.
* **Use a sample pair**: the built-in examples below.

## Samples (`samples/`)

| Case | Pair | Expected |
|---|---|---|
| C vs C | `c_c/sum_forward.c` / `c_c/sum_backward.c` | YES |
| C vs C | `c_c/clamp_ok.c` / `c_c/clamp_buggy.c` | NO (when lo > hi) |
| C vs Python | `c_py/digit_sum.c` / `c_py/digit_sum.py` | YES |
| C vs Python | `c_py/remainder.c` / `c_py/remainder.py` | NO (`-1 % 7` is −1 in C, 6 in Python) |
| Python vs C | `py_c/linear_search.py` / `py_c/linear_search.c` | YES |
| Python vs C | `py_c/average.py` / `py_c/average.c` | NO (`//` vs `/` on negatives) |
| Python vs Python | `py_py/leap_nested.py` / `py_py/leap_oneline.py` | YES |
| Python vs Python | `py_py/clamp_if.py` / `py_py/clamp_minmax.py` | NO (when lo > hi) |
| Python vs Python | `py_py/count_even_generator.py` / `py_py/count_even_loop.py` | YES (generator expression vs loop) |
| C vs Python | `c_py/count_vowels.c` / `c_py/count_vowels.py` | YES (strings) |
| Python vs C | `py_c/palindrome.py` / `py_c/palindrome.c` | YES (`s == s[::-1]` vs two pointers) |
| Python vs C | `py_c/sort.py` / `py_c/bubble_sort.c` | YES (returned list vs in-place sort) |
| Python vs C | `py_c/sort.py` / `py_c/bubble_sort_buggy.c` | NO |
| Python vs Python | `py_py/merge_sort.py` / `py_py/insertion_sort.py` | YES (recursion + slices) |
| Python vs C | `py_c/triangle.py` / `py_c/triangle.c` | YES (loop up to 1000 iterations, bound raised automatically) |
| Python vs C | `features/freq_dict.py` / `features/freq_loops.c` | YES (dict) |
| Python vs C | `features/distinct_set.py` / `features/distinct_loop.c` | YES (set) |
| Python vs Python | `features/brackets_class.py` / `features/brackets_counter.py` | YES (class Stack) |
| Python vs Python | `features/minmax_tuple.py` / `features/minmax_sorted.py` | NO (on `[]` one raises ValueError, the other IndexError) |
| Python vs Python | `features/safe_div_try.py` / `features/safe_div_if.py` | YES (`try/except ZeroDivisionError`) |
| Python vs Python | `features/safe_div_if.py` / `features/div_plain.py` | NO (ZeroDivisionError when b = 0) |
| Python vs C | `features/scale.py` / `features/scale.c` | NO (Python ints never overflow, C wraps) |
| one C file | `one_file/max3.c`: `max3_nested` / `max3_ternary` | YES |
| one C file | `one_file/max3.c`: `max3_nested` / `max3_buggy` | NO |
| one Python file | `one_file/last_item.py`: `xs[-1]` / `xs[len(xs)-1]` | YES (both raise IndexError on `[]`) |
| programs C vs Python | `programs/sum_n.c` / `programs/sum_n.py` | YES (read n, then n numbers) |
| programs C vs Python | `programs/average.c` / `programs/average.py` | YES (read until end of input, `%.2f` vs f-string, exit code 1) |
| programs C vs Python | `programs/average.c` / `programs/average_buggy.py` | NO (`//` and no exit code) |
| programs C vs Python | `programs/grade.c` / `programs/grade.py` | YES (prompt, if-chain vs loop over a table) |
| programs C vs Python | `programs/grade.c` / `programs/grade_buggy.py` | NO (two boundary bugs) |
| programs C vs Python | `programs/table.c` / `programs/table.py`, `table_fstring.py` | YES (`%3d` widths vs `%` and f-strings) |
| programs C vs Python | `programs/reverse_digits.c` / `programs/reverse_digits.py` | NO (input `01`: C reads the number 1 and prints 1, Python reverses the text and prints 10) |
| programs C vs C | `programs/fizzbuzz.c` / `programs/fizzbuzz_flags.c` | YES |
| programs C vs Python | `programs/fizzbuzz.c` / `programs/fizzbuzz_wrong_order.py` | NO (prints Fizz at 15) |
| programs C vs Python | `programs/divide.c` / `programs/divide.py` | YES (`sys.exit(2)` = `return 2`) |
| programs C vs Python | `programs/divide.c` / `programs/divide_floor.py` | NO (C `/` rounds toward zero, `//` down) |
| programs C vs Python | `programs/evens.c` / `programs/evens.py` | YES (one number per line, `print(*xs)`) |
| programs C vs Python | `programs/letters.c` / `programs/letters.py` | YES (`%c` vs `"".join(chr(...))`) |
| programs C vs Python | `programs/vowels.c` / `programs/vowels.py` | YES (text input: `%s` vs `input()`) |
| programs C vs Python | `programs/is_letter.c` / `programs/is_letter.py` | NO (an empty line: C prints, Python raises IndexError) |
| programs C vs Python | `programs/armstrong.c` / `programs/armstrong.py` | NO (−1: C says Armstrong, Python not) |
| programs C vs Python | `programs/leap.c` / `programs/leap_calendar.py` | YES (`calendar.isleap`) |
| programs C vs Python | `programs/sort_input.c` / `programs/sort_input.py` | YES (bubble sort vs `list.sort()`) |
| programs C vs Python | `programs/swap.c` / `programs/swap.py` | YES (`%.2lf` vs `%.2f`) |
| C vs Python | `programs/stars.c` / `programs/stars.py` | YES on [-100, 100] (a function that prints; narrowed automatically to stay inside the output limit) |
| C vs Python | `pairs/transpose.c` / `pairs/transpose.py` | YES for matrices of 1 to 3 rows and columns |
| C vs Python | `pairs/transpose.c` / `pairs/transpose_wrong.py` | NO |
| C vs Python | `pairs/matmul.c` / `pairs/matmul.py` | YES for matrices of 1 to 3 rows and columns |
| C vs Python | `pairs/matmul.c` / `pairs/matmul_wrong.py` | NO |
| C vs Python | `pairs/normalize_index.c` / `pairs/normalize_index.py` | NO (`%` with negative numbers) |
| C vs Python | `pairs/mod_pow.c` / `pairs/mod_pow.py` | NO (negative numbers) |
| C vs Python | `pairs/ext_gcd.c` / `pairs/ext_gcd.py` | NO (negative numbers) |
| C vs Python | `pairs/fib_memo.c` / `pairs/fib_memo.py` | NO (the C `int` overflows) |
| C vs Python | `pairs/anagram.c` / `pairs/anagram.py` | YES for texts made of four characters (all characters take too long) |
| C vs Python | `pairs/anagram.c` / `pairs/anagram_wrong.py` | NO |

## Limits worth knowing

* Text input is short (8 characters by default) and has no tabs or non-ASCII characters. `main(argc, argv)`,
  files and command-line arguments are not supported.
* Supported C parameter types: integers, `char`, `bool`, `float`/`double`, 1-D arrays/pointers of those, and
  `char *` strings, `int *x` used to return a result, and 2-D arrays (`int m[n][n]`, `int m[][3]`, `int **m`)
  whose sizes are given by other parameters, structs of numbers (rows such as edges), and pointers to struct
  nodes (linked lists, binary trees, tries, a queue struct with a buffer).
* Linked nodes: every list of up to 6 nodes and every tree of up to 4 nodes is checked, one CBMC run per shape,
  with small numbers in them. After the call, everything reachable from the pointers is compared node by node
  (or, with "Trees: compare only the keys in order", only the keys of a binary tree). Shared nodes and cycles
  in the input are not made.
* Input conditions: the "Input condition" box takes a Python-style expression over the parameter names, such
  as `sorted(a) and n >= 0`, `has_majority(a)`, `all(x > 0 for x in a)` or, for linked nodes, `bst(root)` and
  `sorted(head)`. Only inputs where it holds are checked, and a YES says so. The accuracy on the labelled test
  pairs, with and without conditions, is in `docs/accuracy_report.md`.
  A second test, by mutation and metamorphic testing on 282 pairs whose right answer is known, is in
  `docs/testing_report.md` (scripts in `tests/eval/`).
* Matrices are checked with 1 to 3 rows and columns, all rows of the same length.
* Division by zero in C counts as a crash. It matches Python's `ZeroDivisionError`.
* If a text function is too hard with every character, only texts made of four characters are checked. The answer
  says so.
* CBMC on Windows cannot parse the MinGW system headers, so `equiv/equiv_prelude.h` stands in for them: exact
  models of `abs`, `floor`, `ceil`, `round`, `ctype.h` (`isdigit`, `toupper`, ...), `string.h` (`strlen`,
  `strcmp`, `strcpy`, ...), `malloc`, `memset`, and uninterpreted-function models of `sqrt`, `pow`, `exp`, `log`,
  `sin`, `cos` ... in `equiv/equiv_models.c`. `printf`/`scanf` use the input/output model described above.
* Bounded: arrays/strings up to *Max array length*; loop bounds are raised automatically up to what the input range
  needs.
* Hard arithmetic is slow for CBMC: chains of divisions (Euclid's gcd proves only on [-100, 100] in 5 minutes) and
  especially floating-point formulas (`sqrt(a*a + b*b)` in both programs does not finish in 15 minutes, because
  proving two floating-point multipliers equal is very hard for a SAT solver). Two programs that both divide by a
  variable (`a // b`) take about a minute for the same reason. Such pairs end as UNKNOWN; the range is narrowed automatically, and the time budget can be raised in the sidebar.
