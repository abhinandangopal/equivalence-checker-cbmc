"""Generate the CBMC equivalence harness.

The harness is a C ``main`` that
1. makes a nondeterministic value for every input (CBMC treats the result of an
   undefined ``nondet_*`` function as "any value"), optionally limited to a range;
   strings get any characters 1..127 and any length 0..MAXN, ending in '\\0';
2. gives each program its own copy of array/string inputs;
3. calls program A's function and program B's function;
4. asserts that the results are equal: the return values, a returned list
   (Python) against the array the other side changed in place, and optionally
   the arrays after the call.

If CBMC proves the assertions for every possible input, the functions are
equivalent (within the input range and length bounds); if not, CBMC returns a
counterexample: concrete inputs on which they differ.
"""
from . import matrix_pair, conditions
from .model import Input

PY_TYPES = ("long long", "double", "_Bool")


def nondet_name(ctype):
    return "nondet_" + ctype.replace("const", "").strip().replace(" ", "_")


def harness_type(a: Input, b: Input):
    """(C type, category, unsigned) of the harness variable for one input: prefer the C side's type."""
    if a.ctype in PY_TYPES and b.ctype not in PY_TYPES:
        a, b = b, a
    ct = a.ctype.replace("const", "").strip()
    cat = a.cat
    if a.cat != b.cat:
        if "float" in (a.cat, b.cat):
            cat, ct = "float", ("double" if a.cat != "float" else ct)
        elif "char" in (a.cat, b.cat):
            cat = "char"
            if ct in PY_TYPES:
                ct = "char"
        else:
            cat = "int"
    if is_stringy(a, b):
        cat, ct = "char", "char"
    if cat == "int" and (a.unsigned or b.unsigned) and (a.ctype in PY_TYPES or b.ctype in PY_TYPES) and \
            a.kind == "scalar":
        # Python has no unsigned numbers: a negative number goes in as it is, and C converts it at the call
        return "long long", cat, False
    return ct, cat, a.unsigned or b.unsigned


def is_stringy(a, b):
    return "string" in (a.kind, b.kind)


def _kinds_ok(a, b):
    if a.kind == b.kind:
        return True
    ks = {a.kind, b.kind}
    return ks == {"string", "array"} and "char" in (a.cat, b.cat)


def result_array_ok(sig):
    return sig.ret_cat is None and any(i.kind in ("array", "string") for i in sig.inputs)


def match_inputs(sa, sb):
    """Check the two signatures can be compared. Returns list of problems."""
    probs = []
    if len(sa.inputs) != len(sb.inputs):
        probs.append(f"A has {len(sa.inputs)} input(s) but B has {len(sb.inputs)}: "
                     f"A = {sa.describe()}, B = {sb.describe()}")
        return probs
    for i, (a, b) in enumerate(zip(sa.inputs, sb.inputs)):
        if not _kinds_ok(a, b):
            probs.append(f"input {i + 1}: '{a.name}' is a {a.kind} in A but '{b.name}' is a {b.kind} in B")
    if matrix_pair.is_matrix_pair(sa, sb):
        return probs or matrix_pair.problems(sa, sb)
    ra, rb = sa.ret_cat, sb.ret_cat
    if "array" in (ra, rb):
        other = sb if ra == "array" else sa
        if other.ret_cat != "array" and not result_array_ok(other):
            probs.append("one function returns a list/str; the other must return one too, or be a void "
                         "function that changes an array/string argument in place")
    elif (ra is None) != (rb is None):
        probs.append("one function returns a value and the other returns nothing (void / None)")
    return probs


NUMBER_INPUT = '/* C scanf: the next number, ignoring line breaks */\nint equiv_read_tok(int side, long long *v, int must)\n{{\n    int p = equiv_pos[side];\n    if (p >= equiv_ntok) {{\n        if (must && equiv_ref[side]) __CPROVER_assume(0);   /* the reference program needs more input */\n        return -1;\n    }}\n    *v = equiv_tok[p];\n    equiv_pos[side] = p + 1;\n    return 1;\n}}\n/* Python input(): the numbers on the next line, or -1 at the end of the input (EOFError) */\nint equiv_read_line(int side, long long *buf, int cap)\n{{\n    int p = equiv_pos[side];\n    if (p >= equiv_ntok) {{\n        if (equiv_ref[side]) __CPROVER_assume(0);    /* the reference program needs more input */\n        return -1;\n    }}\n    int n = 0;\n    do {{\n        if (n < cap) buf[n] = equiv_tok[p];\n        n++;\n        p++;\n    }} while (p < equiv_ntok && !equiv_nl[p]);\n    equiv_pos[side] = p;\n    return n;\n}}\n/* the line has the numbers the program expects (else Python raises ValueError) */\nvoid equiv_line_check(int side, _Bool ok)\n{{\n    if (equiv_ref[side]) __CPROVER_assume(ok);\n}}\n/* Python sys.stdin.read().split(): all the numbers that are left */\nint equiv_read_rest(int side, long long *buf, int cap)\n{{\n    int n = 0;\n    for (int p = equiv_pos[side]; p < equiv_ntok; p++) {{\n        if (n < cap) buf[n] = equiv_tok[p];\n        n++;\n    }}\n    equiv_pos[side] = equiv_ntok;\n    return n;\n}}\nvoid equiv_make_input(void)\n{{\n    equiv_ntok = nondet_int();\n    __CPROVER_assume(equiv_ntok >= 0 && equiv_ntok <= IO_MAXTOK);\n    for (int k = 0; k < IO_MAXTOK; k++) {{\n        equiv_tok[k] = nondet_long_long();{rng}\n        equiv_nl[k] = k == 0 ? 1 : nondet_bool();\n    }}\n}}\n/* the number model has no text: reading words or characters is not modelled */\nint equiv_read_flt(int side, double *v, int must)\n{{\n    long long t;\n    int r = equiv_read_tok(side, &t, must);\n    if (r == 1) *v = (double)t;\n    return r;\n}}\nint equiv_read_word(int side, char *buf, int must) {{ equiv_unsupported_io(side); return -1; }}\nint equiv_read_char(int side, int must) {{ equiv_unsupported_io(side); return -1; }}\nint equiv_match_char(int side, int c, int must) {{ equiv_unsupported_io(side); return -1; }}\nvoid equiv_skip_ws(int side) {{ }}\nint equiv_getc(int side) {{ equiv_unsupported_io(side); return -1; }}\nint equiv_read_cline(int side, char *buf, int cap, int keep_nl) {{ equiv_unsupported_io(side); return -1; }}\nint equiv_read_text_line(int side, long long *buf, int cap) {{ equiv_unsupported_io(side); return -1; }}\nint equiv_read_text_rest(int side, long long *buf, int cap) {{ equiv_unsupported_io(side); return -1; }}\nint equiv_read_float_line(int side, double *v) {{ equiv_unsupported_io(side); return -1; }}\n_Bool equiv_used_up(int side) {{ return equiv_pos[side] == equiv_ntok; }}\n'
TEXT_INPUT = "/* ---- standard input as text: equiv_nch characters (printable ASCII and line breaks) ---- */\n_Bool equiv_ws(int c) {{ return c == ' ' || c == '\\n'; }}\nint equiv_peekc(int side) {{ return equiv_cpos[side] < equiv_nch ? equiv_ch[equiv_cpos[side]] : -1; }}\nint equiv_getc(int side)\n{{\n    int c = equiv_peekc(side);\n    if (c >= 0) equiv_cpos[side]++;\n    return c;\n}}\nvoid equiv_skip_ws(int side) {{ while (equiv_peekc(side) >= 0 && equiv_ws(equiv_peekc(side))) equiv_cpos[side]++; }}\n/* a failed read: for the reference program this input does not count (it expects other input) */\nint equiv_fail(int side, int must, int r)\n{{\n    if (must && equiv_ref[side]) __CPROVER_assume(0);\n    return r;\n}}\n/* parse optional sign + digits (+ '.' digits if frac) at side's position: 1 ok, 0 no number there */\nint equiv_parse_num(int side, long long *iv, double *dv, int frac)\n{{\n    int p = equiv_cpos[side];\n    long long sign = 1, v = 0, d = 0, scale = 1, fd = 0;\n    if (p < equiv_nch && (equiv_ch[p] == '-' || equiv_ch[p] == '+')) {{ if (equiv_ch[p] == '-') sign = -1; p++; }}\n    while (p < equiv_nch && equiv_ch[p] >= '0' && equiv_ch[p] <= '9') {{ v = v * 10 + (equiv_ch[p] - '0'); p++; d++; }}\n    if (frac && p < equiv_nch && equiv_ch[p] == '.') {{\n        p++;\n        while (p < equiv_nch && equiv_ch[p] >= '0' && equiv_ch[p] <= '9') {{\n            v = v * 10 + (equiv_ch[p] - '0'); scale *= 10; p++; fd++;\n        }}\n    }}\n    if (d + fd == 0) return 0;\n    equiv_cpos[side] = p;\n    *iv = sign * v;\n    *dv = (double)(sign * v) / (double)scale;     /* one correctly rounded division = strtod's result */\n    return 1;\n}}\n/* C scanf %d: skip white space, read a number; -1 at the end of the input, 0 if there is no number */\nint equiv_read_tok(int side, long long *v, int must)\n{{\n    double d;\n    equiv_skip_ws(side);\n    if (equiv_peekc(side) < 0) return equiv_fail(side, must, -1);\n    if (!equiv_parse_num(side, v, &d, 0)) return equiv_fail(side, must, 0);\n    return 1;\n}}\nint equiv_read_flt(int side, double *v, int must)\n{{\n    long long i;\n    equiv_skip_ws(side);\n    if (equiv_peekc(side) < 0) return equiv_fail(side, must, -1);\n    if (!equiv_parse_num(side, &i, v, 1)) return equiv_fail(side, must, 0);\n    return 1;\n}}\n/* %s: skip white space, read a word */\nint equiv_read_word(int side, char *buf, int must)\n{{\n    equiv_skip_ws(side);\n    if (equiv_peekc(side) < 0) return equiv_fail(side, must, -1);\n    int n = 0;\n    while (equiv_peekc(side) >= 0 && !equiv_ws(equiv_peekc(side))) buf[n++] = (char)equiv_getc(side);\n    buf[n] = 0;\n    return 1;\n}}\n/* %c: the next character, white space included */\nint equiv_read_char(int side, int must)\n{{\n    int c = equiv_getc(side);\n    return c < 0 ? equiv_fail(side, must, -1) : c;\n}}\n/* a literal character in a scanf format */\nint equiv_match_char(int side, int c, int must)\n{{\n    int d = equiv_peekc(side);\n    if (d < 0) return equiv_fail(side, must, -1);\n    if (d != c) return equiv_fail(side, must, 0);\n    equiv_cpos[side]++;\n    return 1;\n}}\n/* fgets (keep_nl = 1) / gets: one line; -1 at the end of the input */\nint equiv_read_cline(int side, char *buf, int cap, int keep_nl)\n{{\n    if (equiv_peekc(side) < 0) return -1;\n    int n = 0;\n    while (n < cap - 1 && equiv_peekc(side) >= 0) {{\n        int c = equiv_getc(side);\n        if (c == '\\n') {{ if (keep_nl) buf[n++] = '\\n'; break; }}\n        buf[n++] = (char)c;\n    }}\n    buf[n] = 0;\n    return n;\n}}\n/* Python input(): the characters of the next line (without the line break); -1 at the end (EOFError) */\nint equiv_read_text_line(int side, long long *buf, int cap)\n{{\n    if (equiv_peekc(side) < 0) {{\n        if (equiv_ref[side]) __CPROVER_assume(0);\n        return -1;\n    }}\n    int n = 0;\n    while (equiv_peekc(side) >= 0) {{\n        int c = equiv_getc(side);\n        if (c == '\\n') break;\n        if (n < cap) buf[n] = c; else equiv_cap_hit = 1;\n        n++;\n    }}\n    return n < cap ? n : cap;\n}}\n/* sys.stdin.read(): everything that is left */\nint equiv_read_text_rest(int side, long long *buf, int cap)\n{{\n    int n = 0;\n    while (equiv_peekc(side) >= 0) {{\n        int c = equiv_getc(side);\n        if (n < cap) buf[n] = c; else equiv_cap_hit = 1;\n        n++;\n    }}\n    return n < cap ? n : cap;\n}}\n/* split text into whole numbers: their count, or -2 if a word is not a whole number (Python ValueError) */\nint equiv_split_ints(const long long *t, int n, long long *buf, int cap)\n{{\n    int k = 0, i = 0;\n    while (i < n) {{\n        while (i < n && (t[i] == ' ' || t[i] == '\\n')) i++;\n        if (i >= n) break;\n        long long sign = 1, v = 0, d = 0;\n        if (t[i] == '-' || t[i] == '+') {{ if (t[i] == '-') sign = -1; i++; }}\n        while (i < n && t[i] >= '0' && t[i] <= '9') {{ v = v * 10 + (t[i] - '0'); i++; d++; }}\n        if (d == 0 || (i < n && t[i] != ' ' && t[i] != '\\n')) return -2;\n        if (k < cap) buf[k] = sign * v; else equiv_cap_hit = 1;\n        k++;\n    }}\n    return k < cap ? k : cap;\n}}\n/* Python input() / input().split() / map(int, ...): the whole numbers on the next line;\n * -1 at the end of the input, -2 if the line holds something that is not a whole number */\nint equiv_read_line(int side, long long *buf, int cap)\n{{\n    long long t[IO_MAXCH + 1];\n    int n = equiv_read_text_line(side, t, IO_MAXCH + 1);\n    if (n < 0) return -1;\n    return equiv_split_ints(t, n, buf, cap);\n}}\nint equiv_read_rest(int side, long long *buf, int cap)\n{{\n    long long t[IO_MAXCH + 1];\n    int n = equiv_read_text_rest(side, t, IO_MAXCH + 1);\n    return equiv_split_ints(t, n, buf, cap);\n}}\n/* float(input()): -1 at the end of the input, 0 if the line is not a number */\nint equiv_read_float_line(int side, double *v)\n{{\n    long long t[IO_MAXCH + 1];\n    int n = equiv_read_text_line(side, t, IO_MAXCH + 1);\n    if (n < 0) return -1;\n    int i = 0, j = n;\n    while (i < j && t[i] == ' ') i++;\n    while (j > i && t[j - 1] == ' ') j--;\n    long long sign = 1, iv = 0, scale = 1, d = 0;\n    if (i < j && (t[i] == '-' || t[i] == '+')) {{ if (t[i] == '-') sign = -1; i++; }}\n    while (i < j && t[i] >= '0' && t[i] <= '9') {{ iv = iv * 10 + (t[i] - '0'); i++; d++; }}\n    if (i < j && t[i] == '.') {{\n        i++;\n        while (i < j && t[i] >= '0' && t[i] <= '9') {{ iv = iv * 10 + (t[i] - '0'); scale *= 10; i++; d++; }}\n    }}\n    if (d == 0 || i != j) return 0;\n    *v = (double)(sign * iv) / (double)scale;\n    return 1;\n}}\nvoid equiv_line_check(int side, _Bool ok)\n{{\n    if (equiv_ref[side]) __CPROVER_assume(ok);\n}}\n/* the reference program read all of the input (white space left over does not matter) */\n_Bool equiv_used_up(int side)\n{{\n    for (int p = 0; p < IO_MAXCH; p++)\n        if (p >= equiv_cpos[side] && p < equiv_nch && !equiv_ws(equiv_ch[p])) return 0;\n    return 1;\n}}\nvoid equiv_make_input(void)\n{{\n    equiv_nch = nondet_int();\n    __CPROVER_assume(equiv_nch >= 0 && equiv_nch <= IO_MAXCH);\n    for (int k = 0; k < IO_MAXCH; k++) {{\n        equiv_ch[k] = nondet_char();\n        __CPROVER_assume(equiv_ch[k] == '\\n' || (equiv_ch[k] >= 32 && equiv_ch[k] <= 126));\n    }}\n}}\n"

REF_TEXT = {"both": "input that both programs read completely",
            "A": "input that program A reads completely",
            "B": "input that program B reads completely",
            "none": "any input"}


def io_model(maxtok, outmax, strict, int_range, ref="both", maxch=0):
    """C code of the input/output model: the made-up standard input and the recorded output.

    maxch > 0: standard input is text (any characters, up to maxch of them) instead of whole numbers."""
    lo, hi = int_range if int_range else (None, None)
    rng = f"\n        __CPROVER_assume(equiv_tok[k] >= {lo} && equiv_tok[k] <= {hi});" if lo is not None else ""
    flush = "" if strict else """
    /* trailing spaces at the end of a line, and blank lines at the very end, are not compared */
    for (int k = 0; k < equiv_pend_nl[side]; k++) equiv_item(side, 'c', '\\n', 0, 0);
    for (int k = 0; k < equiv_pend_sp[side]; k++) equiv_item(side, 'c', ' ', 0, 0);
    equiv_pend_nl[side] = 0;
    equiv_pend_sp[side] = 0;"""
    put_char = """    equiv_item(side, 'c', (char)c, 0, 0);""" if strict else """    if (equiv_nout[side] + equiv_pend_sp[side] + equiv_pend_nl[side] >= IO_OUTMAX) {
        /* more output than the model holds, even if it is only spaces and line breaks so far */
        __CPROVER_assert(0, "model capacity: a program prints more than IO_OUTMAX items");
        __CPROVER_assume(0);
    }
    if ((char)c == ' ') { equiv_pend_sp[side]++; return; }
    if ((char)c == '\\n') { equiv_pend_sp[side] = 0; equiv_pend_nl[side]++; return; }
    equiv_flush(side);
    equiv_item(side, 'c', (char)c, 0, 0);"""
    inp = (TEXT_INPUT if maxch else NUMBER_INPUT).replace("{{", "{").replace("}}", "}").replace("{rng}", rng)
    code = f"""/* ---- input / output model ----
 * Standard input: equiv_ntok whole numbers (0..IO_MAXTOK); equiv_nl[k] says that number k starts a new line.
 * Both programs read the same input. What each program prints is recorded as a list of items:
 * 'c' = one character, 'i' = an integer printed with format code fmt, 'f' = a float printed with format fmt.
 * Equal items always print equal text, so equal lists mean equal output.
 * A "reference" program (equiv_ref) defines which inputs count: it never runs out of input, its lines hold the
 * numbers it expects, and it reads everything. The other program is checked on those inputs whatever it does. */
#define IO_MAXTOK {maxtok}
#define IO_MAXCH {max(maxch, 1)}
char equiv_ch[IO_MAXCH + 1];   /* text input: the characters */
int equiv_nch;
int equiv_cpos[2];
#define IO_OUTMAX {outmax}
FILE equiv_files[3];
long long equiv_tok[IO_MAXTOK + 1];
_Bool equiv_nl[IO_MAXTOK + 1];
int equiv_ntok;
int equiv_pos[2];
int equiv_ref[2] = {{ @RA@, @RB@ }};
char equiv_kind[2][IO_OUTMAX];
long long equiv_ival[2][IO_OUTMAX];
double equiv_dval[2][IO_OUTMAX];
int equiv_fmt[2][IO_OUTMAX];
int equiv_nout[2];
int equiv_full[2];          /* printed more than IO_OUTMAX items */
int equiv_cap_hit;          /* a line read as text did not fit in a Python list */
int equiv_unsup[2];         /* used a printf/scanf format the model does not know */
int equiv_pend_nl[2], equiv_pend_sp[2];

void equiv_item(int side, char kind, long long iv, double dv, int fmt)
{{
    int n = equiv_nout[side];
    if (n >= IO_OUTMAX) {{
        /* program A prints more than IO_OUTMAX items: the model is too small (UNKNOWN).
         * program B prints more than A did: they differ. Either way this run stops here. */
        if (side == 0) {{
            __CPROVER_assert(0, "model capacity: program A prints more than IO_OUTMAX items");
            __CPROVER_assume(0);
        }}
        equiv_full[1] = 1;
        __CPROVER_assert(0, "equivalence: both print the same output");
        __CPROVER_assume(0);
    }}
    equiv_kind[side][n] = kind;
    equiv_ival[side][n] = iv;
    equiv_dval[side][n] = dv;
    equiv_fmt[side][n] = fmt;
    equiv_nout[side] = n + 1;
}}
void equiv_flush(int side)
{{{flush}
}}
void equiv_put_char(int side, int c)
{{
{put_char}
}}
void equiv_put_int(int side, long long v, int fmt) {{ equiv_flush(side); equiv_item(side, 'i', v, 0, fmt); }}
void equiv_put_float(int side, double v, int fmt) {{ equiv_flush(side); equiv_item(side, 'f', 0, v, fmt); }}
void equiv_unsupported_io(int side) {{ equiv_unsup[side] = 1; }}

{inp}_Bool equiv_same_item(int k)
{{
    if (equiv_kind[0][k] != equiv_kind[1][k] || equiv_fmt[0][k] != equiv_fmt[1][k]) return 0;
    if (equiv_kind[0][k] == 'f') {{
        union {{ double d; unsigned long long u; }} x, y;     /* same bits: -0.0 and 0.0 print differently */
        x.d = equiv_dval[0][k];
        y.d = equiv_dval[1][k];
        return x.u == y.u || (x.d != x.d && y.d != y.d);
    }}
    return equiv_ival[0][k] == equiv_ival[1][k];
}}
"""
    return code.replace("@RA@", "1" if ref in ("both", "A") else "0").replace(
        "@RB@", "1" if ref in ("both", "B") else "0")


def input_used_up(exc=("0", "0")):
    """The reference programs read all of the input (unless they stopped with an exception)."""
    # a reference program that rejects its input (ValueError / EOFError while reading) does not count it either
    return [f"    __CPROVER_assume(!equiv_ref[{i}] || ({exc[i]} ? ({exc[i]} != 4 && {exc[i]} != 15) : "
            f"equiv_used_up({i})));"
            for i in (0, 1)] + [
        '    __CPROVER_assert(!equiv_cap_hit, "model capacity: a line of input read as text is longer than '
        'the list size");',
        "    __CPROVER_assume(!equiv_cap_hit);"]


def output_checks(outmax, indent="    "):
    p = indent
    return [
        f'{p}__CPROVER_assert(!equiv_unsup[0] && !equiv_unsup[1], '
        f'"model capacity: a printf/scanf format that is not modelled");',
        f"{p}/* THE EQUIVALENCE PROPERTY for output: both print the same text */",
        f'{p}__CPROVER_assert(equiv_nout[0] == equiv_nout[1], "equivalence: both print the same output");',
    ] + [f'{p}__CPROVER_assert(!({k} < equiv_nout[0]) || equiv_same_item({k}), '
         f'"equivalence: both print the same output");' for k in range(outmax)]


def generate_program(sa, sb, maxtok=6, outmax=48, int_range=None, strict=False, ref="both", maxch=0):
    """Harness for whole programs: the same standard input, compare what they print and their exit status."""
    L = ["/* Equivalence harness for two whole programs (generated). CBMC checks main() below. */",
         '#include "equiv_prelude.h"', ""]
    L.append(sa.prototype + ";")
    L.append(sb.prototype + ";")
    for sig in (sa, sb):
        if sig.exc_symbol:
            L.append(f"int {sig.exc_symbol}(void);   /* exception raised by the Python program (0 = none) */")
        if sig.exit_symbol:
            L.append(f"int {sig.exit_symbol}(void);  /* the code given to sys.exit() */")
    L += ["int nondet_int(void);", "long long nondet_long_long(void);", "_Bool nondet_bool(void);",
          "char nondet_char(void);", ""]
    L.append(io_model(maxtok, outmax, strict, int_range, ref, maxch))
    body = ["int main(void)", "{", "    equiv_make_input();   /* the same standard input for both programs */",
            '#ifdef EQUIV_SPLIT\n    __CPROVER_assume(EQUIV_SPLIT);   /* this run checks one part of the inputs (set with -D by the app) */\n#endif', ""]
    for side, sig in (("A", sa), ("B", sb)):
        if sig.ret_cat is not None:
            body.append(f"    int status_{side} = (int){sig.symbol}();" +
                        ("   /* main has no return statement: exit status 0 */" if sig.main_no_return else ""))
            if sig.main_no_return:
                body.append(f"    status_{side} = 0;")
        else:
            body.append(f"    {sig.symbol}();")
            body.append(f"    int status_{side} = 0;")
        if sig.exc_symbol:
            body.append(f"    int exc_{side} = {sig.exc_symbol}();")
            body.append(f"    if (exc_{side}) status_{side} = exc_{side} == 16 ? {sig.exit_symbol}() : 1;"
                        "   /* sys.exit(n): n; an uncaught exception: 1 */")
    body.append("")
    body += input_used_up(tuple(f"exc_{x}" if sig.exc_symbol else "0" for x, sig in (("A", sa), ("B", sb))))
    body += output_checks(outmax)
    body.append('    __CPROVER_assert(status_A == status_B, "equivalence: both end with the same exit status");')
    body.append('    __CPROVER_assert(0, "reach: some input is valid for both programs");')
    body += ["    return 0;", "}"]
    return "\n".join(L + body) + "\n"


def generate(sa, sb, maxn=5, int_range=None, compare_arrays=True, maxlist=8, io=None, alphabet=None, condition=""):
    """Return the harness C source and a description of the variables.

    io: None, or {"maxtok", "outmax", "strict"} when one of the programs reads input or prints."""
    if any(getattr(s, "heap", None) for s in (sa, sb)):
        condition = ""      # put into the wrappers of the linked nodes already
    if condition and matrix_pair.is_matrix_pair(sa, sb):
        raise conditions.ConditionError("input conditions work for functions on numbers, arrays, strings and "
                                        "linked nodes (not on matrices or rows of structs yet)")
    if matrix_pair.is_matrix_pair(sa, sb):
        return matrix_pair.generate(sa, sb, int_range, compare_arrays, maxlist, harness_type), []
    L = []
    L.append("/* Equivalence harness (generated). CBMC checks main() below. */")
    L.append('#include "equiv_prelude.h"')
    L.append(f"#define MAXN {maxn}      /* largest array / string length considered */")
    L.append(f"#ifndef RETMAX\n#define RETMAX {maxlist}   /* capacity of a list returned by Python */\n#endif")
    L.append("")
    L.append("/* the two functions being compared */")
    L.append(sa.prototype + ";")
    L.append(sb.prototype + ";")
    for sig in (sa, sb):
        if sig.exc_symbol:
            L.append(f"int {sig.exc_symbol}(void);   /* " + ("exception raised by the Python function (0 = none) */"
                     if sig.lang == "python" else "1 if the C function divided by zero (it crashes there) */"))
    L.append("")
    if not io:
        L.append("int equiv_cap_hit;   /* only used by programs that read input */")
    if io:
        L += ["int nondet_int(void);", "long long nondet_long_long(void);", "_Bool nondet_bool(void);",
              "char nondet_char(void);"]
        L.append(io_model(io["maxtok"], io["outmax"], io["strict"], int_range, io.get("ref", "both"),
                          io.get("maxch", 0)))
    decls = {"int nondet_int(void);"}
    body = []
    vars_ = []   # (input index, harness var, len var or None, kind)
    for i, (a, b) in enumerate(zip(sa.inputs, sb.inputs)):
        ct, cat, uns = harness_type(a, b)
        nd = nondet_name(ct)
        decls.add(f"{ct} {nd}(void);")
        name = f"in{i}_{a.name}"
        both_c = a.ctype not in PY_TYPES and b.ctype not in PY_TYPES
        lo, hi = (int_range if int_range else (None, None))
        if uns and lo is not None:
            lo = max(lo, 0)

        def restrict(v):
            out = []
            choices = getattr(a, "choices", None)
            if choices:         # a number that picks one of a few cases (the shape of linked nodes)
                return [f"    __CPROVER_assume({v} >= 0 && {v} < {choices});"]
            if cat == "float":
                # EQUIV_ALL_VALUES: a quick extra run with every value, NaN and infinity included
                out.append("#ifndef EQUIV_ALL_VALUES")
                out.append(f"    __CPROVER_assume({v} == {v});   /* not NaN */")
                if lo is not None:
                    out.append(f"    __CPROVER_assume({v} >= {lo} && {v} <= {hi});")
                else:
                    out.append(f"    __CPROVER_assume({v} > -1e300 && {v} < 1e300);  /* finite */")
                out.append("#endif")
            elif cat == "char" and both_c and a.kind == "scalar":
                pass        # a C char holds any byte: -128..127 (or 0..255 when unsigned)
            elif cat == "char":
                out.append(f"    __CPROVER_assume({v} >= 1 && {v} <= 127);   /* ASCII, not '\\0' */")
            elif cat == "int" and lo is not None:
                out += ["#ifndef EQUIV_ALL_VALUES", f"    __CPROVER_assume({v} >= {lo} && {v} <= {hi});", "#endif"]
            return out

        if a.kind == "scalar":
            body.append(f"    /* input {i + 1}: {a.name} ({cat}) */")
            body.append(f"    {ct} {name} = {nd}();")
            body += restrict(name)
            vars_.append((i, name, None, "scalar"))
        elif is_stringy(a, b):
            body.append(f"    /* input {i + 1}: {a.name} (string of length 0..MAXN) */")
            body.append(f"    char {name}[MAXN + 1];")
            for k in range(maxn + 1):
                body.append(f"    {name}[{k}] = " + ("equiv_pick(nondet_char());" if alphabet else
                                                       "(char)(nondet_char() & 127);"))
                body += restrict(f"{name}[{k}]")
            decls.add("char nondet_char(void);")
            body.append(f"    int {name}_len = nondet_int();")
            body.append(f"    __CPROVER_assume({name}_len >= 0 && {name}_len <= MAXN);")
            body.append(f"    {name}[{name}_len] = 0;   /* C strings end in '\\0' */")
            vars_.append((i, name, f"{name}_len", "string"))
        else:
            fixed = not (a.has_len and b.has_len)
            body.append(f"    /* input {i + 1}: {a.name} (array of {cat}, length 0..MAXN) */")
            body.append(f"    {ct} {name}[MAXN];")
            for k in range(maxn):
                body.append(f"    {name}[{k}] = {nd}();")
                body += restrict(f"{name}[{k}]")
            body.append(f"    int {name}_len = nondet_int();")
            if fixed:
                body.append(f"    __CPROVER_assume({name}_len == MAXN);  /* one side has no length parameter */")
            else:
                body.append(f"    __CPROVER_assume({name}_len >= 0 && {name}_len <= MAXN);")
            vars_.append((i, name, f"{name}_len", "array"))
        body.append("")
    if condition:
        names = {}
        for (i, var, lenvar, kind), a, b in zip(vars_, sa.inputs, sb.inputs):
            for nm in (a.name, b.name):
                names.setdefault(nm, (var, lenvar, kind))
        body.append(f"    /* the input condition given by the user: {condition.strip()} */")
        body.append(f"    __CPROVER_assume({conditions.translate(condition, names, maxn)});")
        body.append("")

    copies = {}
    calls = []
    for side, sig in (("A", sa), ("B", sb)):
        args, pre = [], []
        for cp in sig.cparams:
            if cp.role == "out":
                args.append(f"{side}_ret")
                continue
            if cp.role == "outlen":
                args.append(f"&{side}_ret_len")
                continue
            _, var, lenvar, kind = vars_[cp.input_index]
            if cp.role == "scalar":
                args.append(f"({cp.ctype}){var}")
            elif cp.role == "len":
                args.append(f"({cp.ctype}){lenvar}")
            else:
                copy = f"{side}_{var}"
                et = cp.ctype.replace("const", "").strip()
                if copy not in [p[0] for p in pre]:
                    pre.append((copy, et, var, lenvar, kind))
                args.append(copy)
        copies[side] = pre
        for copy, et, var, lenvar, kind in pre:
            size = "MAXN + 1" if kind == "string" else "MAXN"
            n = maxn + 1 if kind == "string" else maxn
            body.append(f"    /* program {side} gets its own copy of {var} */")
            if sig.lang == "c" and kind == "array" and lenvar and not io:
                # with EQUIV_EXACT_LEN exactly as long as the array: a C program that reads past its end is caught
                # (undefined behaviour). Not by default: CBMC is much slower on an array of unknown size.
                body.append("#ifdef EQUIV_EXACT_LEN")
                body.append(f"    {et} *{copy} = malloc(sizeof({et}) * ({lenvar} > 0 ? {lenvar} : 0));")
                for k in range(n):
                    body.append(f"    if ({k} < {lenvar}) {copy}[{k}] = ({et}){var}[{k}];")
                body.append("#else")
                body.append(f"    {et} {copy}[{size}];")
                for k in range(n):
                    body.append(f"    {copy}[{k}] = ({et}){var}[{k}];")
                body.append("#endif")
                continue
            body.append(f"    {et} {copy}[{size}];")
            for k in range(n):
                body.append(f"    {copy}[{k}] = ({et}){var}[{k}];")
        if sig.ret_cat == "array":
            body.append(f"    /* list returned by program {side} */")
            body.append(f"    {sig.ret_ctype} {side}_ret[RETMAX];")
            body.append(f"    long long {side}_ret_len = 0;")
        calls.append((side, sig, args))
    body.append("")
    if io:
        body.append("    equiv_make_input();   /* standard input, in case the functions read it */")
    body.append('#ifdef EQUIV_SPLIT\n    __CPROVER_assume(EQUIV_SPLIT);   /* this run checks one part of the inputs (set with -D by the app) */\n#endif')
    for side, sig, args in calls:
        if sig.ret_cat in (None, "array"):
            body.append(f"    {sig.symbol}({', '.join(args)});")
        else:
            body.append(f"    {sig.ret_ctype} out_{side} = {sig.symbol}({', '.join(args)});")
    body.append("")

    exc = any(sig.exc_symbol for sig in (sa, sb))
    if exc:
        body.append("    /* failing is part of the result: both must raise the same exception, or neither "
                    "(a C division by zero = ZeroDivisionError) */")
        for side, sig in (("A", sa), ("B", sb)):
            body.append(f"    int exc_{side} = {sig.exc_symbol + '()' if sig.exc_symbol else '0'};")
        body.append("#ifdef EQUIV_NO_UB\n    __CPROVER_assume(exc_A != 90 && exc_B != 90);   "
                    "/* only inputs where no C program goes outside an array */\n#endif")
        if io:
            body += input_used_up(("exc_A", "exc_B"))
        body.append('    __CPROVER_assert(exc_A == exc_B, "equivalence: both raise the same exception (or neither does)");')
    elif io:
        body += input_used_up()
    checks = []
    def array_asserts(what):
        out = []
        for (ca, _, var, lenvar, kind), (cb, _, _, _, _) in zip(copies["A"], copies["B"]):
            if kind == "string":
                continue   # Python strings cannot change; C changes are checked via a returned str
            for k in range(maxn):
                out.append(f'    __CPROVER_assert(!({k} < {lenvar}) || {ca}[{k}] == {cb}[{k}], '
                           f'"equivalence: array {var} is equal after the call");')
        return out

    ra, rb = sa.ret_cat, sb.ret_cat
    if "array" in (ra, rb):
        def result(side, sig):
            if sig.ret_cat == "array":
                return f"{side}_ret", f"{side}_ret_len", maxlist
            copy, _, var, lenvar, kind = copies[side][0]
            if kind == "string":        # a C string changed in place ends at its first '\0' now
                checks.append(f"    long long {copy}_n = 0;")
                checks.extend(f"    if ({copy}_n == {k} && {copy}[{k}] != 0) {copy}_n = {k + 1};"
                              for k in range(maxn + 1))
                return copy, f"{copy}_n", maxn + 1
            return copy, lenvar, (maxn + 1 if kind == "string" else maxn)
        xa, la, na = result("A", sa)
        xb, lb, nb = result("B", sb)
        checks.append("    /* THE EQUIVALENCE PROPERTY: the resulting lists/strings are equal */")
        checks.append(f'    __CPROVER_assert({la} == {lb}, "equivalence: results have the same length");')
        for k in range(min(na, nb)):
            checks.append(f'    __CPROVER_assert(!({k} < {la}) || {xa}[{k}] == {xb}[{k}], '
                        f'"equivalence: results are equal element by element");')
        if na != nb:
            m = min(na, nb)
            checks.append(f'    __CPROVER_assert({la} <= {m}, "equivalence: results are equal element by element");')
        if ra == rb == "array" and compare_arrays:
            checks += array_asserts("after")
    elif ra is not None and rb is not None:
        cats = {ra, rb}
        if "bool" in cats and cats != {"bool"} and "float" not in cats:
            cond = "(out_A != 0) == (out_B != 0)"
            note = "one side returns a bool: compare truth values"
        elif "float" in cats:
            cond = "((double)out_A == (double)out_B) || (out_A != out_A && out_B != out_B)"
            note = "floats: equal, or both NaN"
        else:
            cond = "(long long)out_A == (long long)out_B"
            note = "integers / characters"
        checks.append(f"    /* THE EQUIVALENCE PROPERTY ({note}) */")
        checks.append(f'    __CPROVER_assert({cond}, "equivalence: return values of A and B are equal");')
        if compare_arrays:
            checks += array_asserts("after")
    else:
        checks.append("    /* THE EQUIVALENCE PROPERTY: void functions, compare the arrays they changed */")
        checks += array_asserts("after")
        for (ca, _, var, lenvar, kind), (cb, _, _, _, _) in zip(copies["A"], copies["B"]):
            if kind == "string":
                for k in range(maxn + 1):
                    checks.append(f'    __CPROVER_assert({ca}[{k}] == {cb}[{k}], '
                                f'"equivalence: string {var} is equal after the call");')
    if exc:
        body.append("    if (exc_A == 0 && exc_B == 0) {   /* values only matter when nothing was raised */")
        body += ["    " + c for c in checks]
        body.append("    }")
    else:
        body += checks
    if io:
        body.append("")
        body += output_checks(io["outmax"])
        body.append('    __CPROVER_assert(0, "reach: some input is valid for both programs");')
    body.append("    return 0;")
    L.append("/* CBMC: an undefined nondet_* function returns an arbitrary value */")
    L += sorted(decls)
    L.append("")
    if alphabet:        # four characters
        a, b, c, d = (ord(x) for x in alphabet)
        L.append(f"/* only the characters {alphabet!r} */")
        L.append(f"static char equiv_pick(char k) {{ k = k & 3; return k == 0 ? {a} : k == 1 ? {b} : k == 2 ? {c} : {d}; }}")
        L.append("")
    L.append("int main(void)")
    L.append("{")
    L += body
    L.append("}")
    return "\n".join(L) + "\n", vars_


def _chunks(lo, hi, n):
    """Split [lo, hi] into at most n intervals of (nearly) equal size."""
    n = max(1, min(n, hi - lo + 1))
    step = (hi - lo + 1) / n
    bounds = [lo + round(step * k) for k in range(n)] + [hi + 1]
    return [(bounds[k], bounds[k + 1] - 1) for k in range(n) if bounds[k] <= bounds[k + 1] - 1]


def one_number(sa, sb, io, program):
    """(C variable, C type, category) when the only input is one whole number or character, else None."""
    if program or io or len(sa.inputs) != 1 or sa.inputs[0].kind != "scalar":
        return None
    ct, cat, _ = harness_type(sa.inputs[0], sb.inputs[0])
    return (f"in0_{sa.inputs[0].name}", ct, cat) if cat in ("int", "char") else None


def by_value(src, var, ctype):
    """The same harness, but the programs run once for every value from CASE_LO to CASE_HI.

    With a known value CBMC works out loops and recursion exactly, so this is a proof for these values."""
    start = src.index("#ifdef EQUIV_SPLIT")
    main = src.index("int main(void)\n")
    end = src.rindex("    return 0;")
    head, body, rest = src[main:start], src[start:end], src[end:]
    return (src[:main] + f"static void equiv_one({ctype} {var})\n{{\n" + body + "}\n\n" + head +
            f"    __CPROVER_assume({var} >= CASE_LO && {var} <= CASE_HI);\n"
            f"    for (int k = CASE_LO; k <= CASE_HI; k++)\n"
            f"        if ({var} == k) {{ equiv_one(({ctype})k); return 0; }}\n" + rest)


def split_parts(sa, sb, int_range, maxn, io, program, nparts=16):
    """Conditions that divide the inputs into parts checked at the same time (together they cover all inputs).

    Splits on the first two numbers the programs get: scalar inputs, array lengths, or the first numbers of
    the standard input."""
    if not program and matrix_pair.is_matrix_pair(sa, sb):
        return []
    cands = []      # (C expression, lo, hi)
    lo, hi = int_range if int_range else (None, None)
    if not program:
        for i, (a, b) in enumerate(zip(sa.inputs, sb.inputs)):
            ct, cat, uns = harness_type(a, b)
            name = f"in{i}_{a.name}"
            if a.kind == "scalar" and cat == "int":
                cands.append((name, max(lo, 0) if uns and lo is not None else lo, hi))
            elif a.kind != "scalar" and (is_stringy(a, b) or (a.has_len and b.has_len)):
                cands.append((f"{name}_len", 0, maxn))
    maxch = io.get("maxch", 0) if isinstance(io, dict) else 0
    if maxch:
        cands += [("equiv_nch", 0, maxch), ("equiv_ch[0]", 10, 126)]
    elif io or program:
        cands += [("equiv_tok[0]", lo, hi), ("equiv_tok[1]", lo, hi)]
    cands = cands[:2]
    if not cands:
        return []
    per = nparts if len(cands) == 1 else int(nparts ** 0.5)
    pieces = []
    for expr, a, b in cands:
        if a is None:       # no range: split by sign and size
            pieces.append([f"{expr} < -1000", f"{expr} >= -1000 && {expr} < 0", f"{expr} >= 0 && {expr} < 1000",
                           f"{expr} >= 1000"])
        else:
            pieces.append([f"{expr} >= {x} && {expr} <= {y}" for x, y in _chunks(a, b, per)])
    if len(pieces) == 1:
        return pieces[0]
    return [f"{p} && {q}" for p in pieces[0] for q in pieces[1]]


def small_inputs(sa, sb, int_range, maxn, io, program, bound):
    """A condition that keeps every whole-number input in [-bound, bound]: a small part of the inputs where
    CBMC finds most differences quickly (a difference found there is a real one)."""
    lo, hi = int_range if int_range else (None, None)
    maxch = io.get("maxch", 0) if isinstance(io, dict) else 0
    if maxch:       # text input: short inputs
        return f"equiv_nch <= {min(maxch - 1, 2 if bound < 10 else 5)}" if program and maxch > 2 else None
    if lo is not None and hi - lo <= 2 * bound:
        return None
    a_, b_ = (-bound if lo is None else max(lo, -bound)), (bound if hi is None else min(hi, bound))
    exprs = []
    if not program:
        for i, (a, b) in enumerate(zip(sa.inputs, sb.inputs)):
            ct, cat, uns = harness_type(a, b)
            if cat != "int":
                continue
            name = f"in{i}_{a.name}"
            if a.kind == "scalar":
                exprs.append(name)
            elif a.kind == "matrix":
                exprs += [f"{name}[{r * matrix_pair.STRIDE + c}]" for r in range(matrix_pair.MAX_SIDE)
                          for c in range(matrix_pair.MAX_SIDE)]
            elif matrix_pair.is_matrix_pair(sa, sb):
                exprs += [f"{name}[{k}]" for k in range(matrix_pair.MAX_SIDE)]
            elif not is_stringy(a, b):
                exprs += [f"{name}[{k}]" for k in range(maxn)]
    if io or program:
        exprs += [f"equiv_tok[{k}]" for k in range(io["maxtok"] if isinstance(io, dict) else 6)]
    if not exprs:
        return None
    return " && ".join(f"{e} >= {a_} && {e} <= {b_}" for e in exprs)
