"""Built-in sample pairs (one equivalent and one non-equivalent pair per case)."""
import os

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "samples")

SAMPLES = [
    # (title, file A, file B, function (or "funcA|funcB"), expected)
    ("C vs C: array sum forwards / backwards", "c_c/sum_forward.c", "c_c/sum_backward.c", "sum_array", "YES"),
    ("C vs C: clamp with checks swapped", "c_c/clamp_ok.c", "c_c/clamp_buggy.c", "clamp", "NO"),
    ("C vs Python: digit sum", "c_py/digit_sum.c", "c_py/digit_sum.py", "digit_sum", "YES"),
    ("C vs Python: x % 7 (sign rules differ)", "c_py/remainder.c", "c_py/remainder.py", "remainder7", "NO"),
    ("Python vs C: linear search", "py_c/linear_search.py", "py_c/linear_search.c", "linear_search", "YES"),
    ("Python vs C: average with // and /", "py_c/average.py", "py_c/average.c", "average", "NO"),
    ("Python vs Python: leap year two ways", "py_py/leap_nested.py", "py_py/leap_oneline.py", "is_leap", "YES"),
    ("Python vs Python: clamp with if vs min/max", "py_py/clamp_if.py", "py_py/clamp_minmax.py", "clamp", "NO"),
    ("Python vs Python: generator expression vs loop", "py_py/count_even_generator.py",
     "py_py/count_even_loop.py", "count_even", "YES"),
    ("C vs Python: count vowels in a string", "c_py/count_vowels.c", "c_py/count_vowels.py", "count_vowels", "YES"),
    ("Python vs C: palindrome check", "py_c/palindrome.py", "py_c/palindrome.c", "is_palindrome", "YES"),
    ("Python vs C: sorted() vs bubble sort in place", "py_c/sort.py", "py_c/bubble_sort.c", "sort_list", "YES"),
    ("Python vs C: sorted() vs buggy bubble sort", "py_c/sort.py", "py_c/bubble_sort_buggy.c", "sort_list", "NO"),
    ("Python vs Python: recursive merge sort vs insertion sort", "py_py/merge_sort.py", "py_py/insertion_sort.py",
     "merge_sort", "YES"),
    ("Python vs C: 0+1+...+n loop vs formula", "py_c/triangle.py", "py_c/triangle.c", "tri", "YES"),
    # ---- dicts, sets, tuples, classes
    ("Python vs C: most frequent character, dict vs nested loops", "features/freq_dict.py", "features/freq_loops.c",
     "max_freq", "YES"),
    ("Python vs C: distinct values, set vs loop", "features/distinct_set.py", "features/distinct_loop.c",
     "distinct", "YES"),
    ("Python vs Python: balanced brackets, Stack class vs counter", "features/brackets_class.py",
     "features/brackets_counter.py", "balanced", "YES"),
    # ---- Python's own behaviour: exceptions and big integers
    ("Python vs Python: min/max tuple vs sorted (empty list raises different errors)", "features/minmax_tuple.py",
     "features/minmax_sorted.py", "spread", "NO"),
    ("Python vs Python: try/except ZeroDivisionError vs if b == 0", "features/safe_div_try.py",
     "features/safe_div_if.py", "safe_div", "YES"),
    ("Python vs Python: guarded // vs plain // (ZeroDivisionError)", "features/safe_div_if.py",
     "features/div_plain.py", "safe_div", "NO"),
    ("Python vs C: big multiplication (Python ints never overflow)", "features/scale.py", "features/scale.c",
     "scale", "NO"),
    # ---- two functions from one file
    ("One C file: max of three, nested if vs ternary", "one_file/max3.c", "one_file/max3.c",
     "max3_nested|max3_ternary", "YES"),
    ("One C file: max of three, nested if vs buggy", "one_file/max3.c", "one_file/max3.c",
     "max3_nested|max3_buggy", "NO"),
    ("One Python file: last item, xs[-1] vs xs[len(xs)-1]", "one_file/last_item.py", "one_file/last_item.py",
     "last_negative_index|last_by_length", "YES"),
    # ---- whole programs: the same standard input, compare what they print and their exit status
    ("Programs C vs Python: read n numbers, print sum and max", "programs/sum_n.c", "programs/sum_n.py",
     "main|__script__", "YES"),
    ("Programs C vs Python: average until end of input, % vs f-string", "programs/average.c",
     "programs/average.py", "main|__script__", "YES"),
    ("Programs C vs Python: average with // and no exit code", "programs/average.c",
     "programs/average_buggy.py", "main|__script__", "NO"),
    ("Programs C vs Python: grade from marks, if-chain vs loop over a table", "programs/grade.c",
     "programs/grade.py", "main|__script__", "YES"),
    ("Programs C vs Python: grade from marks with two boundary bugs", "programs/grade.c",
     "programs/grade_buggy.py", "main|__script__", "NO"),
    ("Programs C vs Python: multiplication table, printf vs % formatting", "programs/table.c",
     "programs/table.py", "main|__script__", "YES"),
    ("Programs C vs Python: multiplication table, printf vs f-string widths", "programs/table.c",
     "programs/table_fstring.py", "main|__script__", "YES"),
    ("Programs C vs Python: reverse the digits, arithmetic vs string slicing (differ on '01')",
     "programs/reverse_digits.c", "programs/reverse_digits.py", "main|__script__", "NO"),
    ("Programs C vs C: FizzBuzz, if-chain vs flags", "programs/fizzbuzz.c", "programs/fizzbuzz_flags.c",
     "main|main", "YES"),
    ("Programs C vs Python: FizzBuzz with the tests in the wrong order", "programs/fizzbuzz.c",
     "programs/fizzbuzz_wrong_order.py", "main|__script__", "NO"),
    ("Programs C vs Python: divide, C / and % vs Python with sys.exit(2)", "programs/divide.c",
     "programs/divide.py", "main|__script__", "YES"),
    ("Programs C vs Python: divide, C / vs Python // (rounding differs)", "programs/divide.c",
     "programs/divide_floor.py", "main|__script__", "NO"),
    ("Programs C vs Python: even numbers, one per line, print(*xs)", "programs/evens.c", "programs/evens.py",
     "main|__script__", "YES"),
    ("Programs C vs Python: first n letters, printf %c vs join of chr()", "programs/letters.c",
     "programs/letters.py", "main|__script__", "YES"),
    ("Programs C vs Python: count vowels in a word, scanf %s vs input() (text input)", "programs/vowels.c",
     "programs/vowels.py", "main|__script__", "YES"),
    ("Programs C vs Python: is it a letter, scanf %c vs input()[0] (empty line differs)", "programs/is_letter.c",
     "programs/is_letter.py", "main|__script__", "NO"),
    ("Programs C vs Python: Armstrong number (differs on negative numbers)", "programs/armstrong.c",
     "programs/armstrong.py", "main|__script__", "NO"),
    ("Programs C vs Python: leap year, if-chain vs calendar.isleap", "programs/leap.c", "programs/leap_calendar.py",
     "main|__script__", "YES"),
    ("Programs C vs Python: read and sort numbers, bubble sort vs list.sort()", "programs/sort_input.c",
     "programs/sort_input.py", "main|__script__", "YES"),
    ("Programs C vs Python: swap two decimals, %lf vs float(input())", "programs/swap.c", "programs/swap.py",
     "main|__script__", "YES"),
    ("C vs Python: a function that prints n stars, putchar vs \"*\" * n", "programs/stars.c", "programs/stars.py",
     "stars", "YES"),
    ("Pairs C vs Python: matrix transpose in place, int m[n][n] vs list of lists", "pairs/transpose.c",
     "pairs/transpose.py", "transpose", "YES"),
    ("Pairs C vs Python: matrix transpose that swaps every cell twice", "pairs/transpose.c",
     "pairs/transpose_wrong.py", "transpose", "NO"),
    ("Pairs C vs Python: i % n with any sign (n = 0 fails in both)", "pairs/normalize_index.c",
     "pairs/normalize_index.py", "normalize_index", "NO"),
    ("Pairs C vs Python: modular power (differs for negative numbers)", "pairs/mod_pow.c", "pairs/mod_pow.py",
     "mod_pow", "NO"),
    ("Pairs C vs Python: extended gcd, results through pointers vs a tuple", "pairs/ext_gcd.c",
     "pairs/ext_gcd.py", "ext_gcd", "NO"),
    ("Pairs C vs Python: Fibonacci with a memo (C int overflows)", "pairs/fib_memo.c", "pairs/fib_memo.py",
     "fib", "NO"),
    ("Pairs C vs Python: anagram check with a count table", "pairs/anagram.c", "pairs/anagram.py",
     "is_anagram", "YES"),
    ("Pairs C vs Python: anagram check with a mistake", "pairs/anagram.c", "pairs/anagram_wrong.py",
     "is_anagram", "NO"),
]


def funcs(spec):
    """'f' -> ('f', 'f'); 'f|g' -> ('f', 'g')"""
    a, _, b = spec.partition("|")
    return a, (b or a)


def read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()
