# Testing the equivalence checker: mutation and metamorphic testing

## 1. Goal

The question is how often the checker gives the right answer. To measure that we need pairs of programs
where the right answer is known before the checker runs. Hand-labelled pairs are a weak basis: in our
earlier test files (179 pairs from four files) many labels turned out to be wrong, because the label
assumed something about the inputs that the code never checks. Section 7 has more on this.

So the test pairs were built in a way that fixes the right answer when the pair is made. Two standard
methods from software testing were used:

* **Mutation testing** (DeMillo, Lipton and Sayward, 1978). A copy of a correct program gets one small fault
  from a *mutation operator*. Each such copy is a *mutant*. A good checker must answer NO
  (not equivalent) for a mutant. The share of mutants it catches is the *mutation score*.
* **Metamorphic testing** (Chen, Cheung and Yiu, 1998). A program is changed by a rule that is known to
  keep its meaning, such as renaming variables. This is a *metamorphic relation*. The checker must answer
  YES for the original and the changed copy.

On top of that, a **bounded exhaustive oracle** gave each pair a second, independent label (section 3.3),
and every case where the two labels disagreed was checked by hand.

## 2. Test material

### 2.1 Seed programs

There are 25 small C functions, written in the style of typical lab exercises (`tests/eval/seeds/`).
Fifteen of them also have a Python version written the way a Python programmer would write it, for
example `sum(a)`, `max(a, b, c)` or `a.count(x)` (`tests/eval/seeds_py/`).

| Group | Seeds |
|---|---|
| Integer functions | abs_val, max3, clamp, sign, gcd, factorial, fib, power, digit_sum, reverse_num, is_prime, leap_year, triangle |
| Array functions that return a value | sum_array, array_max, count_pos, linear_search, count_occ, min_index, is_sorted, second_max, binary_search |
| Array functions that change the array | reverse_array, bubble_sort, prefix_sum |

### 2.2 Metamorphic pairs (meaning kept, expected YES)

The rules were applied by a program (`tests/eval/make_pairs.py`) that works on the C syntax tree
(pycparser), so no pair was edited by hand.

| Rule | What it does | Pairs |
|---|---|---|
| Rename variables | every parameter and local variable gets a new name (`n` becomes `v3_n`) | 25 |
| For loop as while loop | `for (init; cond; step) body` becomes `init; while (cond) { body; step; }` | 25 |
| Swap operands | `a + b` becomes `b + a` (also `*`, `==`, `!=`), and `a < b` becomes `b > a` | 25 |
| Negate if and swap branches | `if (c) X else Y` becomes `if (!(c)) Y else X` | 25 |
| All four rules together | the four rules above, one after the other | 25 |
| C seed vs Python version | the C function against the hand-written Python function | 15 |

### 2.3 Mutant pairs (one fault added, expected NO)

These are the four classic mutation operators. Mutation sites were chosen with a fixed random seed
(2026), so the same mutants are made every time. For each seed, each operator kind was taken once
before any kind was taken twice. There are 5 mutants for each C seed (fewer when the seed has fewer
sites) and 3 for each Python version.

| Operator | Change | C vs C | C vs Python |
|---|---|---|---|
| AOR, arithmetic operator replacement | `+` to `-`, `-` to `+`, `*` to `+`, `/` to `*`, `%` to `/` | 18 | 7 |
| ROR, relational operator replacement | `<` to `<=`, `<=` to `<`, `>` to `>=`, `>=` to `>`, `==` to `!=`, `!=` to `==` | 42 | 8 |
| LCR, logical connector replacement | `&&` to `\|\|`, `\|\|` to `&&` | 7 | 3 |
| CRP, constant replacement | `c` to `c + 1` | 46 | 11 |
| **Total** | | **113** | **29** |

In C vs Python mutant pairs, program A is the C seed and program B is the mutated Python version, so the
pair crosses languages.

In all there are **282 pairs**: 140 metamorphic and 142 mutants.

### 2.4 The oracle

Some mutants do not change the meaning. These are *equivalent mutants*. For example, in `max3`,
`if (b > m) m = b;` becomes `if (b >= m) m = b;`, which gives the same result. So a mutant is not
automatically a NO. Every pair was therefore also run through a **bounded exhaustive oracle**
(`tests/eval/oracle.py`). The oracle runs both real programs (C compiled with gcc, Python with the normal
interpreter) on **every** input of a small domain, with no sampling:

* one int argument: every value from -2000 to 2000 (4,001 inputs)
* two int arguments: every pair from -300 to 300 (361,201 inputs)
* three int arguments: every triple from -40 to 40 (531,441 inputs)
* an array with its length: every length 0 to 5 and every element from -3 to 3, plus every extra int
  argument from -4 to 4 (up to 176,472 inputs)

For functions that change the array, the whole array is compared, plus three guard cells after it.
Every array access in the C code is instrumented, so a read or write outside the array counts as a
difference. So do a crash and a program that runs for more than 60 seconds.

The oracle found **16 equivalent mutants**. All 16 were checked by hand, and they are equivalent for every
int. Most change `<` to `<=` (or similar) at a point where both sides give the same value, for example
`x < 0` to `x <= 0` in abs_val, since -0 = 0.

The oracle only uses small numbers, so it cannot see differences that need very large ones. In 5 pairs
the checker answered NO where the oracle said YES. Each was checked by running the real programs on the
checker's counterexample, and in each the checker was right (see 4.3). Those 5 labels were changed to
NO (`tests/eval/review.json`). After this review the right answers are **151 YES and 131 NO**.

## 3. How the checker was run

* The checker version is the current app code, with the two fixes from section 5.
* Each pair has a 120 s time budget (the app's default is 300 s). The default input range applies:
  integers in [-1000, 1000] and arrays up to length 5.
* There is no input condition and no setting changed by hand. The cache is off, so every answer is a
  fresh CBMC run.
* Four pairs ran at the same time on a 16-core laptop (Windows 11, CBMC 6.11, gcc 16.2).
* The script is `tests/eval/run_eval.py`. Answers and times are in `tests/eval/results.json`, and the
  tables are made by `tests/eval/summarize.py`.

Here "positive" means YES (equivalent):

* TP = YES on an equivalent pair, FP = YES on a non-equivalent pair
* TN = NO on a non-equivalent pair, FN = NO on an equivalent pair
* An UNKNOWN answer is neither right nor wrong. It is counted against coverage, and against the plain
  accuracy over all pairs.

## 4. Results

### 4.1 Confusion matrix (main run, all 282 pairs)

| Right answer \ Checker said | YES | NO | UNKNOWN | Total |
|---|---|---|---|---|
| **YES** (equivalent) | 147 | 0 | 4 | 151 |
| **NO** (not equivalent) | 0 | 131 | 0 | 131 |
| **Total** | 147 | 131 | 4 | 282 |

### 4.2 Measures

| Measure | Formula | Value |
|---|---|---|
| Accuracy over all pairs (UNKNOWN counts as wrong) | (TP + TN) / all | **98.6%** (278/282) |
| Accuracy on decided pairs | (TP + TN) / (YES + NO answers) | **100%** (278/278) |
| Coverage (pairs given a YES or NO) | (YES + NO) / all | 98.6% (278/282) |
| Precision of YES (soundness: no wrong YES) | TP / (TP + FP) | **100%** (147/147) |
| Recall of YES | TP / equivalent pairs | 97.4% (147/151) |
| F1 of YES | 2PR / (P + R) | 0.987 |
| Precision of NO (no false alarm) | TN / (TN + FN) | 100% (131/131) |
| Recall of NO = mutation score | TN / non-equivalent pairs | **100%** (131/131) |
| F1 of NO | 2PR / (P + R) | 1.000 |
| Cohen's kappa (agreement with the right answer) | (po - pe) / (1 - pe) | 1.000 |

The checker gave **no wrong answer**. All four UNKNOWNs are the same seed, digit_sum (renamed, while
loop, swapped operands, negated if). They ran out of the 120 s budget while three other pairs were
running at the same time. Run again one at a time with the same 120 s budget, all four were proved YES
in 36 to 40 s each. With those four re-runs every measure above is 100%.

### 4.3 Results by kind of pair

| Kind of pair | Pairs | Right | Wrong | UNKNOWN | Median time |
|---|---|---|---|---|---|
| Metamorphic: rename variables (C-C) | 25 | 24 | 0 | 1 | 2.6 s |
| Metamorphic: for loop as while loop (C-C) | 25 | 24 | 0 | 1 | 2.5 s |
| Metamorphic: swap operands (C-C) | 25 | 24 | 0 | 1 | 2.6 s |
| Metamorphic: negate if and swap branches (C-C) | 25 | 24 | 0 | 1 | 2.7 s |
| Metamorphic: all four rules (C-C) | 25 | 25 | 0 | 0 | 2.6 s |
| Metamorphic: C seed vs Python version | 15 | 15 | 0 | 0 | 17.9 s |
| Mutant AOR (C-C / C-Python) | 18 / 7 | 18 / 7 | 0 | 0 | 3.2 s / 1.6 s |
| Mutant ROR (C-C / C-Python) | 32 / 7 | 32 / 7 | 0 | 0 | 3.7 s / 4.0 s |
| Mutant LCR (C-C / C-Python) | 7 / 3 | 7 / 3 | 0 | 0 | 2.0 s / 1.6 s |
| Mutant CRP (C-C / C-Python) | 43 / 11 | 43 / 11 | 0 | 0 | 3.7 s / 3.4 s |
| Equivalent mutants (C-C / C-Python) | 13 / 1 | 13 / 1 | 0 | 0 | 5.4 s / 17.9 s |

(The mutant rows count only the mutants that really change the meaning. The 14 that do not are in the last row.)

A result worth pointing out: in 3 of the 15 "C seed vs Python version" pairs, the Python version that
we wrote by hand is not really equivalent to the C seed. The checker found this, and running the real
programs confirms it:

| Seed | Input found by the checker | C gives | Python gives | Reason |
|---|---|---|---|---|
| abs_val | x = -2147483648 | -2147483648 | 2147483648 | `-x` overflows in C |
| digit_sum | n = -2147483648 | 0 | 47 | `-n` overflows in C, so the loop never runs |
| sum_array | a = [-2132749615, -2145387785, -2075692152, 1516376283] | -542485973 | -4837453269 | the C sum wraps at 32 bits |

The oracle with its small numbers, and we ourselves when writing the Python versions, both missed these.
Two abs_val mutants inherit the same difference, which makes 5 changed labels in total.

### 4.4 Time per pair

* Mean 20.3 s, median 3.5 s, 90th percentile 35.4 s.
* The whole run of 282 pairs took about 95 minutes of checker time, at four pairs at a time.
* Most mutants are caught in 2 to 4 s, because CBMC finds a counterexample quickly. Proving YES takes
  longer.
* Under load, the four digit_sum pairs ran past their 120 s budget (about 685 s each) before giving
  UNKNOWN. The budget is not strictly kept when the machine is busy, which is a known weakness (section 6).

## 5. Bugs found by this testing and fixed

The first run (before the fixes) showed two real faults in the checker. Both were fixed, and the full run
above was made after the fix.

1. **A YES when only one program reads outside its array.** For mutants such as `i < n` to `i <= n` in
   count_occ, count_pos and bubble_sort, or `n <= 0` to `n < 0` in array_max, the checker answered YES and
   left out the inputs where the mutant reads `a[n]`. This is undefined behaviour in C, and it is a real
   bug in the mutant. Now, if exactly one C program goes outside its array and the other gives a normal
   result, the answer is NO, for example: *"On a=[] program B reads or writes outside its array, while
   program A stays inside it and returns 0."* When both programs go outside the array on the same input,
   that input still counts as the same failure on both sides.
2. **A renamed length parameter was not recognised.** With `f(int a[], int n)` against
   `f(int v0_a[], int v3_n)`, the second `int` was not read as the array's length, because the checker
   recognises lengths by name (`n`, `len`, `size`, ...). The answer was "the functions take different
   inputs". Now, when one function has the length at a position and the other has an `int` right after an
   array at the same position, that `int` is read as the length too. In the part of the first run that
   had finished, all 10 renamed pairs with an array failed this way.

After the fixes, the 63 built-in samples were run again: 62 pass. The one that fails, the slow LRU cache
classes, also fails on the code from before the fixes (it runs out of time), so it is not caused by them.

## 6. Limits of this evaluation (threats to validity)

* **Small programs.** The seeds are short lab-style functions with loops, conditions and arrays up to
  length 5. Harder programs (sorting algorithms, 2D dynamic programming, string parsing) are slower, and
  more often end in UNKNOWN. Section 7 covers them.
* **Single faults.** Each mutant has one small change. Real student mistakes can be bigger. A single
  small change is, however, the hardest kind of fault to see, since the mutant differs from the original
  on only a few inputs.
* **A YES is a proof within limits.** The checker proves a YES for integers in [-1000, 1000] and arrays
  up to length 5 (it says so in every answer). A difference that only appears outside these limits would
  be missed. The oracle uses even smaller limits, so it cannot catch such a miss either. For C against
  Python the checker does look at the whole int range for overflow, which is how it found the 5 cases in
  4.3.
* **The oracle is also bounded.** That is why every disagreement between the oracle and the checker was
  checked by hand by running the real programs, and why all 16 equivalent mutants were checked by hand
  too.
* **Machine load.** Times depend on the computer and on what else runs at the same time (see 4.4).

## 7. The earlier hand-labelled test files

For comparison, the 179 pairs from the four test files given earlier (30 C-C, 60 C-Python, 40 mixed,
50 mixed) were run on 23 December 2026 with a 90 s budget (`docs/accuracy_report.md`):

| Test set | Pairs | Same as label | Different from label | UNKNOWN | Not supported |
|---|---|---|---|---|---|
| 30 C-C pairs | 29 | 14 | 3 | 11 | 1 |
| 60 C-Python pairs | 60 | 28 | 17 | 15 | 0 |
| 40 mixed pairs | 40 | 23 | 9 | 8 | 0 |
| 50 mixed pairs | 50 | 32 | 7 | 9 | 2 |
| **Total** | **179** | **97** | **36** | **43** | **3** |

For each of the 36 differences, either the checker's counterexample was run on both real programs and
they really give different results (negative numbers, int overflow, empty or unsorted arrays), or the YES
holds within the stated limits. So these are mostly wrong labels, not wrong answers. With an input
condition such as `n >= 0` or `sorted(a)`, the answers match the labels. The 43 UNKNOWNs are mainly
timeouts on sorting and 2D dynamic programming, plus Python features the translator does not support yet.
This run was made before the fixes in section 5.

## 8. How to repeat the test

```
python tests/eval/make_pairs.py      # writes the 282 pairs to tests/eval/pairs/ and pairs.json
python tests/eval/oracle.py          # labels every pair with the exhaustive oracle
python tests/eval/run_eval.py 4 120  # runs the checker, 4 pairs at a time, 120 s each
python tests/eval/summarize.py       # prints the tables and writes tests/eval/summary.md
```

CBMC and gcc must be on the PATH. Every file used is in the repository, under `tests/eval/`.

## References

* R. A. DeMillo, R. J. Lipton, F. G. Sayward. Hints on test data selection: help for the practicing
  programmer. IEEE Computer 11(4), 1978.
* Y. Jia, M. Harman. An analysis and survey of the development of mutation testing. IEEE Transactions on
  Software Engineering 37(5), 2011.
* T. Y. Chen, S. C. Cheung, S. M. Yiu. Metamorphic testing: a new approach for generating next test
  cases. Technical Report HKUST-CS98-01, 1998.
* S. Segura, G. Fraser, A. B. Sanchez, A. Ruiz-Cortés. A survey on metamorphic testing. IEEE Transactions
  on Software Engineering 42(9), 2016.
* D. Kroening, M. Tautschnig. CBMC: C Bounded Model Checker. TACAS 2014.
