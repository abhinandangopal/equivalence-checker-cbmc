# Accuracy on the labelled test pairs

All 179 labelled pairs from the four test files were run again on 23 December 2026 with a 90 second
budget per pair (the app's default is 300 s, so a few UNKNOWNs here become answers in the app).

| Test set | Pairs | Same as label | Different from label | UNKNOWN | Not supported |
|---|---|---|---|---|---|
| 30 C-C pairs | 29 | 14 | 3 | 11 | 1 |
| 60 C-Python pairs | 60 | 28 | 17 | 15 | 0 |
| 40 mixed pairs | 40 | 23 | 9 | 8 | 0 |
| 50 mixed pairs | 50 | 32 | 7 | 9 | 2 |
| **Total** | **179** | **97** | **36** | **43** | **3** |

## What "different from label" means

For every NO that disagrees with an EQUIVALENT label, the app found a concrete input and then ran both real
programs on it: they really do give different results. So these are not wrong answers. The label assumes
something about the input that the code does not check. The usual reasons:

* **Negative numbers** (Gray code, next power of two, parity, Hamming distance, GCD, Josephus, happy number,
  modular power with a negative modulus). C and Python treat `>>`, `%` and `/` differently on negative values.
* **Overflow** (climbing stairs for n = 50, house robber, prefix sums, Manhattan distance, Dijkstra relax,
  two sum). C `int` wraps around at 2^31, Python integers do not.
* **Empty or unsorted arrays** (Boyer-Moore on an array with no majority, disjoint check on unsorted arrays,
  stock profit on an empty array).
* **Different but valid results** (BST deletion with successor vs predecessor gives two different trees with
  the same keys, union by rank vs size gives different parent arrays).

The new **input condition** box lets you state the assumption, and then the answer matches the label:

| Pair | Condition typed | Answer |
|---|---|---|
| Boyer-Moore majority vote | `has_majority(a)` | YES |
| Disjoint sorted arrays | `sorted(a) and sorted(b)` | YES |
| Minimum window sum | `all(x > 0 for x in a) and target > 0` | YES (numbers up to 10) |
| Next power of two | `n >= 0` | YES |
| Hamming distance | `a >= 0 and b >= 0` | YES |
| Euclid's GCD | `a >= 0 and b >= 0` | YES (numbers up to 10) |
| Climbing stairs | `0 <= n <= 40` | YES |
| BST deletion | `bst(root)` and "Trees: compare only the keys in order" | YES |

Some stay NO with the condition, and the new counterexample shows why (Gray code for n above 2^32, `>>` by
128 or more places, modular power with a negative base).

The seven YES answers on pairs labelled NOT EQUIVALENT are proofs within the limits the answer states. The
difference in those pairs only shows up outside them: after a second call (default mutable argument), after
the result is changed later (shallow vs deep copy, `[[0]*n]*m`), for arrays longer than 5 (binary search
midpoint overflow), or in running time only (bubble sort early exit).

## What is still UNKNOWN

* 29 pairs time out or need deeper loops than allowed: sorting (merge sort, quicksort), dynamic programming over 2D tables (LCS, knapsack,
  grid paths), KMP, sieve, matrix products, game of life. A bigger time budget helps some of them.
* 12 pairs use Python features the translator does not support yet: `str.split`, `" ".join`, `iter()`,
  generators (`yield`), lambdas in a list, dict arguments, `is`.
* 2 pairs got a difference from the CBMC model of `memmove` / pointer subtraction that the real programs
  did not show, so the app says UNKNOWN instead of a wrong NO.
