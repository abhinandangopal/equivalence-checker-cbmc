# Results of the mutation and metamorphic evaluation

# All 282 pairs, four pairs at a time, 120 s budget each

## Confusion matrix

| Right answer \ Checker said | YES | NO | UNKNOWN | Total |
|---|---|---|---|---|
| **YES** (equivalent) | 147 | 0 | 4 | 151 |
| **NO** (not equivalent) | 0 | 131 | 0 | 131 |
| **Total** | 147 | 131 | 4 | 282 |

## Measures

| Measure | Formula | Value |
|---|---|---|
| Accuracy (all pairs, UNKNOWN counts as wrong) | (TP + TN) / all | 98.6% (278/282) |
| Accuracy on decided pairs | (TP + TN) / (YES + NO answers) | 100.0% (278/278) |
| Coverage (pairs decided) | (YES + NO answers) / all | 98.6% (278/282) |
| Precision of YES (soundness) | TP / (TP + FP) | 100.0% (147/147) |
| Recall of YES | TP / all equivalent | 97.4% (147/151) |
| F1 of YES | 2PR / (P + R) | 0.987 |
| Precision of NO | TN / (TN + FN) | 100.0% (131/131) |
| Recall of NO (mutation score) | TN / all not equivalent | 100.0% (131/131) |
| F1 of NO | 2PR / (P + R) | 1.000 |
| Cohen's kappa (decided pairs) | (po - pe) / (1 - pe) | 1.000 |

## By kind of pair

| Kind | Pairs | Right | Wrong | UNKNOWN | Median time | Slowest |
|---|---|---|---|---|---|---|
| Equivalent mutant (c-c) | 13 | 13 | 0 | 0 | 5.4 s | 97.2 s |
| Equivalent mutant (c-py) | 1 | 1 | 0 | 0 | 17.9 s | 17.9 s |
| Metamorphic: C seed vs Python version (c-py) | 15 | 15 | 0 | 0 | 17.9 s | 98.3 s |
| Metamorphic: all four rules (c-c) | 25 | 25 | 0 | 0 | 2.6 s | 97.1 s |
| Metamorphic: for loop as while loop (c-c) | 25 | 24 | 0 | 1 | 2.5 s | 685.1 s |
| Metamorphic: negate if and swap branches (c-c) | 25 | 24 | 0 | 1 | 2.7 s | 682.6 s |
| Metamorphic: rename variables (c-c) | 25 | 24 | 0 | 1 | 2.6 s | 685.9 s |
| Metamorphic: swap operands (c-c) | 25 | 24 | 0 | 1 | 2.6 s | 684.7 s |
| Mutant AOR (c-c) | 18 | 18 | 0 | 0 | 3.2 s | 8.4 s |
| Mutant AOR (c-py) | 7 | 7 | 0 | 0 | 1.6 s | 4.3 s |
| Mutant CRP (c-c) | 43 | 43 | 0 | 0 | 3.7 s | 7.8 s |
| Mutant CRP (c-py) | 11 | 11 | 0 | 0 | 3.4 s | 18.7 s |
| Mutant LCR (c-c) | 7 | 7 | 0 | 0 | 2.0 s | 3.9 s |
| Mutant LCR (c-py) | 3 | 3 | 0 | 0 | 1.6 s | 1.6 s |
| Mutant ROR (c-c) | 32 | 32 | 0 | 0 | 3.7 s | 90.3 s |
| Mutant ROR (c-py) | 7 | 7 | 0 | 0 | 4.0 s | 99.7 s |

## Running time per pair

Mean 20.3 s, median 3.5 s, 90th percentile 35.4 s, slowest 685.9 s, total 95.6 min.

## Pairs where the checker did not give the right answer

| Pair | Seed | Kind | Change | Right | Checker | Checker's explanation |
|---|---|---|---|---|---|---|
| 065 | digit_sum | metamorphic | rename variables  | YES | UNKNOWN | CBMC did not finish within the 120 s budget, even on a narrowed input range, so nothing was proved either way. Raise the time budget in the sidebar. |
| 066 | digit_sum | metamorphic | for loop as while loop  | YES | UNKNOWN | CBMC did not finish within the 120 s budget, even on a narrowed input range, so nothing was proved either way. Raise the time budget in the sidebar. |
| 067 | digit_sum | metamorphic | swap operands  | YES | UNKNOWN | CBMC did not finish within the 120 s budget, even on a narrowed input range, so nothing was proved either way. Raise the time budget in the sidebar. |
| 068 | digit_sum | metamorphic | negate if and swap branches  | YES | UNKNOWN | CBMC did not finish within the 120 s budget, even on a narrowed input range, so nothing was proved either way. Raise the time budget in the sidebar. |

## Labels changed by hand after the run (see review.json)

| Pair | Seed | Oracle said | Right answer | Why |
|---|---|---|---|---|
| 239 | abs_val | YES | NO | x = -2147483648: C -x overflows and abs_val returns -2147483648, Python returns 2147483648 |
| 240 | abs_val | YES | NO | same input and reason as 239 (the mutant only changes what happens at x = 0) |
| 241 | abs_val | YES | NO | same input and reason as 239 |
| 248 | digit_sum | YES | NO | n = -2147483648: C -n overflows, n stays negative, the loop does not run and 0 is returned; Python gives 47 |
| 282 | sum_array | YES | NO | a = [-2132749615, -2145387785, -2075692152, 1516376283]: the C sum wraps around at 32 bits, the Python sum does not |

# After running the timed-out pairs again one at a time

## Confusion matrix

| Right answer \ Checker said | YES | NO | UNKNOWN | Total |
|---|---|---|---|---|
| **YES** (equivalent) | 151 | 0 | 0 | 151 |
| **NO** (not equivalent) | 0 | 131 | 0 | 131 |
| **Total** | 151 | 131 | 0 | 282 |

## Measures

| Measure | Formula | Value |
|---|---|---|
| Accuracy (all pairs, UNKNOWN counts as wrong) | (TP + TN) / all | 100.0% (282/282) |
| Accuracy on decided pairs | (TP + TN) / (YES + NO answers) | 100.0% (282/282) |
| Coverage (pairs decided) | (YES + NO answers) / all | 100.0% (282/282) |
| Precision of YES (soundness) | TP / (TP + FP) | 100.0% (151/151) |
| Recall of YES | TP / all equivalent | 100.0% (151/151) |
| F1 of YES | 2PR / (P + R) | 1.000 |
| Precision of NO | TN / (TN + FN) | 100.0% (131/131) |
| Recall of NO (mutation score) | TN / all not equivalent | 100.0% (131/131) |
| F1 of NO | 2PR / (P + R) | 1.000 |
| Cohen's kappa (decided pairs) | (po - pe) / (1 - pe) | 1.000 |

