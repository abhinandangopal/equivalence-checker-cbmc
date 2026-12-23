"""Run the two programs for real on concrete inputs.

Used only to confirm a CBMC counterexample: both real programs (compiled with
gcc / run with Python) are executed on the inputs CBMC found, so a NO is never
reported because of a modelling artefact. No random testing is done.
"""
import json
import math
import os
import re
import subprocess
import sys

from .config import tool_env, which

HERE = os.path.dirname(os.path.abspath(__file__))


class RunnerError(Exception):
    pass


# ----------------------------------------------------------------------------- C side
def _c_driver(sig):
    """A main() that reads test cases from stdin, calls the function, prints results."""
    # the test case comes from the file argv[1] and the results go to the file argv[2], so the
    # program's own standard input and output stay free (they are compared too)
    L = ["#include <stdio.h>", "#include <stdint.h>", "#include <stdbool.h>", "#include <stddef.h>", "",
         sig.prototype + ";", "", "int main(int argc, char **argv)", "{", "    int T;",
         "    FILE *in = fopen(argv[1], \"r\");", "    FILE *res = fopen(argv[2], \"w\");",
         '    if (!in || !res || fscanf(in, "%d", &T) != 1) return 1;', "    for (int t = 0; t < T; t++) {"]
    for i, inp in enumerate(sig.inputs):
        et = inp.ctype.replace("const", "").strip()
        if inp.kind == "scalar":
            if inp.cat == "float":
                L.append(f'        double r{i}; fscanf(in, "%lf", &r{i}); {et} v{i} = ({et})r{i};')
            else:
                L.append(f'        long long r{i}; fscanf(in, "%lld", &r{i}); {et} v{i} = ({et})r{i};')
        else:
            L.append(f'        int n{i}; fscanf(in, "%d", &n{i}); {et} v{i}[1025];')
            fmt, tmp = ("%lf", "double") if inp.cat == "float" else ("%lld", "long long")
            L.append(f'        for (int k = 0; k < n{i}; k++) {{ {tmp} x; fscanf(in, "{fmt}", &x); v{i}[k] = ({et})x; }}')
            if inp.kind == "string":
                L.append(f'        v{i}[n{i}] = 0;')
    args = []
    for cp in sig.cparams:
        i = cp.input_index
        if cp.role in ("out", "outlen"):
            args.append("o" if cp.role == "out" else "&on")
            continue
        args.append(f"({cp.ctype})n{i}" if cp.role == "len" else f"v{i}")
    call = f"{sig.symbol}({', '.join(args)})"
    if sig.ret_cat == "array":       # results through pointers, collected by a wrapper
        fmt = "%.17g" if sig.ret_elem_cat == "float" else "%lld"
        L.append(f"        {sig.ret_ctype} o[64]; long long on = 0; {call};")
        L.append(f'        fprintf(res, "RETS"); for (int k = 0; k < on; k++) fprintf(res, " {fmt}", o[k]); '
                 'fprintf(res, "\\n");')
    elif sig.ret_cat is None:
        L.append(f"        {call};")
        L.append('        fprintf(res, "RET none\\n");')
    elif sig.ret_cat == "float":
        L.append(f'        double r = (double){call};')
        L.append('        fprintf(res, "RET %.17g\\n", r);')
    else:
        L.append(f'        long long r = (long long){call};')
        L.append('        fprintf(res, "RET %lld\\n", r);')
    for i, inp in enumerate(sig.inputs):
        if inp.kind in ("array", "string"):
            fmt, cast = ("%.17g", "double") if inp.cat == "float" else ("%lld", "long long")
            L.append(f'        fprintf(res, "ARR"); for (int k = 0; k < n{i}; k++) fprintf(res, " {fmt}", ({cast})v{i}[k]); '
                     f'fprintf(res, "\\n");')
    L += ['        fprintf(res, "END\\n");', "        fflush(res);", "    }", "    fclose(res);", "    return 0;", "}"]
    return "\n".join(L) + "\n"


class CSide:
    def __init__(self, sig, gcc_source, workdir, label):
        self.sig = sig
        self.workdir = workdir
        self.label = label
        self.src_path = os.path.join(workdir, f"concrete_{label}.c")
        self.drv_path = os.path.join(workdir, f"driver_{label}.c")
        self.exe = os.path.join(workdir, f"run_{label}.exe")
        with open(self.src_path, "w", encoding="utf-8") as f:
            f.write(gcc_source)
        self.driver = _c_driver(sig)
        with open(self.drv_path, "w", encoding="utf-8") as f:
            f.write(self.driver)
        gcc = which("gcc")
        if not gcc:
            raise RunnerError("gcc not found")
        p = subprocess.run([gcc, "-std=gnu11", "-O0", "-fwrapv", "-w", self.src_path, self.drv_path,
                            "-o", self.exe, "-lm"], capture_output=True, text=True, env=tool_env(), timeout=120)
        if p.returncode != 0:
            raise RunnerError(f"gcc could not build program {label} for concrete runs:\n{p.stderr}")

    def run(self, cases, timeout=30, stdin=""):
        """Run each case in its own process (its standard input is `stdin`); results include its output."""
        out = []
        for case in cases:
            out += self._run([case], timeout, stdin)
        return out

    def _run(self, cases, timeout, stdin):
        toks = [str(len(cases))]
        for case in cases:
            for inp, v in zip(self.sig.inputs, case):
                if inp.kind == "scalar":
                    toks.append(_fmt(v, inp.cat))
                else:
                    toks.append(str(len(v)))
                    toks += [_fmt(x, inp.cat) for x in v]
        case_file = os.path.join(self.workdir, f"case_{self.label}.txt")
        res_file = os.path.join(self.workdir, f"result_{self.label}.txt")
        with open(case_file, "w") as f:
            f.write(" ".join(toks) + "\n")
        if os.path.exists(res_file):
            os.remove(res_file)
        try:
            p = subprocess.run([self.exe, case_file, res_file], input=stdin, capture_output=True, text=True,
                               timeout=timeout, env=tool_env())
        except subprocess.TimeoutExpired:
            raise RunnerError(f"program {self.label} did not finish within {timeout} s (infinite loop?)")
        text = open(res_file).read() if os.path.exists(res_file) else ""
        res = []
        cur = None
        for line in text.splitlines():
            parts = line.split()
            if not parts:
                continue
            if parts[0] == "RET":
                cur = {"ret": None if parts[1] == "none" else _num(parts[1]), "arrays": [], "error": None}
            elif parts[0] == "RETS":
                cur = {"ret": [_num(x) for x in parts[1:]], "arrays": [], "error": None}
            elif parts[0] == "ARR" and cur is not None:
                cur["arrays"].append([_num(x) for x in parts[1:]])
            elif parts[0] == "END" and cur is not None:
                cur["out"] = p.stdout
                res.append(cur)
                cur = None
        if len(res) < len(cases):
            err = f"crashed (exit code {p.returncode})"
            res.append({"ret": None, "arrays": None, "error": err, "out": p.stdout})
            # run the remaining cases one by one would be slow; mark them unknown
            while len(res) < len(cases):
                res.append({"ret": None, "arrays": None, "error": "not run (earlier crash)"})
        return res


def _fmt(v, cat):
    if cat == "float":
        return repr(float(v))
    return str(int(v))


def _num(s):
    try:
        return int(s)
    except ValueError:
        try:
            return float(s)
        except ValueError:
            return s


# ----------------------------------------------------------------------------- Python side
class PySide:
    def __init__(self, sig, source, filename, label):
        self.sig = sig
        self.source = source
        self.filename = filename
        self.label = label

    def _args(self, case):
        args = []
        for pname in self.sig.py_params:
            cp = next(c for c in self.sig.cparams if c.name == pname)
            v = case[cp.input_index]
            if cp.role == "len":
                args.append(len(v))
            elif cp.role == "rows":
                args.append(len(v))
            elif cp.role == "cols":
                args.append(len(v[0]))
            elif cp.role == "matrix":
                num = float if self.sig.inputs[cp.input_index].cat == "float" else int
                args.append([[num(x) for x in row] for row in v])
            elif cp.role == "array":
                inp = self.sig.inputs[cp.input_index]
                if inp.kind == "string":
                    args.append("".join(chr(int(c)) for c in v))
                else:
                    args.append([float(x) if inp.cat == "float" else int(x) for x in v])
            else:
                inp = self.sig.inputs[cp.input_index]
                args.append(bool(v) if inp.cat == "bool" else float(v) if inp.cat == "float" else
                            chr(int(v)) if inp.cat == "char" else int(v))
        return args

    def run(self, cases, timeout=30, stdin=""):
        payload = {"source": self.source, "filename": self.filename, "func": self.sig.name,
                   "cases": [self._args(c) for c in cases], "stdin": stdin,
                   "tuples": [k for k, n in enumerate(self.sig.py_params) for c in self.sig.cparams
                              if c.name == n and c.role == "matrix"
                              and getattr(self.sig.inputs[c.input_index], "tuples", None)]}
        try:
            p = subprocess.run([sys.executable, "-I", os.path.join(HERE, "py_runner.py")],
                               input=json.dumps(payload), capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise RunnerError(f"program {self.label} did not finish within {timeout} s (infinite loop?)")
        if p.returncode != 0:
            raise RunnerError(f"python runner failed: {p.stderr[-2000:]}")
        data = json.loads(p.stdout)
        if isinstance(data, dict):
            raise RunnerError(f"program {self.label} could not be loaded: {data['fatal']}")
        if self.sig.ret_cat == "char":
            for r in data:
                if isinstance(r.get("ret"), list) and len(r["ret"]) == 1:
                    r["ret"] = r["ret"][0]
        return data


# ----------------------------------------------------------------------------- whole programs
def normalize_output(text, strict=False):
    """What the harness compares: trailing spaces on a line and blank lines at the end do not count."""
    text = text.replace("\r\n", "\n")
    if strict:
        return text
    return "\n".join(line.rstrip(" ") for line in text.split("\n")).rstrip("\n")


EXC_LINE = re.compile(r"^(\w+(?:\.\w+)*)(?::|$)")


class CProgram:
    """A C program with main(), built from the original source with the real headers."""
    def __init__(self, source, workdir, label):
        self.label = label
        src = os.path.join(workdir, f"program_{label}.c")
        self.exe = os.path.join(workdir, f"program_{label}.exe")
        with open(src, "w", encoding="utf-8") as f:
            f.write(source)
        gcc = which("gcc")
        if not gcc:
            raise RunnerError("gcc not found")
        p = subprocess.run([gcc, "-std=gnu11", "-O0", "-fwrapv", "-w", src, "-o", self.exe, "-lm"],
                           capture_output=True, text=True, env=tool_env(), timeout=120)
        if p.returncode != 0:
            raise RunnerError(f"gcc could not build program {label}:\n{p.stderr}")

    def run(self, stdin, timeout=30):
        try:
            p = subprocess.run([self.exe], input=stdin, capture_output=True, text=True, timeout=timeout,
                               env=tool_env())
        except subprocess.TimeoutExpired:
            raise RunnerError(f"program {self.label} did not finish within {timeout} s (infinite loop?)")
        code = p.returncode
        crashed = code < 0 or code > 255
        return {"out": p.stdout, "status": code, "exc": None,
                "error": f"crashed (exit code {code})" if crashed else None}


class PyProgram:
    """A Python script run as a program."""
    def __init__(self, source, workdir, label):
        self.label = label
        self.path = os.path.join(workdir, f"program_{label}.py")
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(source)

    def run(self, stdin, timeout=30):
        try:
            p = subprocess.run([sys.executable, "-I", "-X", "utf8", self.path], input=stdin, capture_output=True,
                               text=True, timeout=timeout, encoding="utf-8")
        except subprocess.TimeoutExpired:
            raise RunnerError(f"program {self.label} did not finish within {timeout} s (infinite loop?)")
        exc = None
        if p.returncode != 0 and "Traceback" in p.stderr:
            last = (p.stderr.strip().splitlines() or [""])[-1]
            m = EXC_LINE.match(last)
            exc = m.group(1).split(".")[-1] if m else "error"
        return {"out": p.stdout, "status": p.returncode, "exc": exc,
                "error": f"raises {exc}" if exc else None}


def same_program_result(ra, rb, strict=False):
    oa, ob = normalize_output(ra["out"], strict), normalize_output(rb["out"], strict)
    if oa != ob:
        return False, "they print different output"
    if ra["status"] != rb["status"]:
        return False, f"exit status {ra['status']} vs {rb['status']}"
    return True, ""


# ----------------------------------------------------------------------------- comparing
def _result_array(r, sig):
    if sig.ret_cat == "array":
        return r.get("ret")
    arrs = r.get("arrays") or []
    if not arrs:
        return None
    first = next((i for i in sig.inputs if i.kind in ("array", "string")), None)
    if first is not None and first.kind == "string" and sig.lang == "c" and 0 in arrs[0]:
        return arrs[0][:arrs[0].index(0)]      # a C string ends at its first '\0'
    return arrs[0]


def _num_eq(a, b):
    if isinstance(a, float) or isinstance(b, float):
        try:
            return a == b or (math.isnan(a) and math.isnan(b))
        except TypeError:
            return False
    return a == b


def same_result(ra, rb, sa, sb, compare_arrays=True, io=False, strict=False):
    """-> (equal: bool, reason). Same rules as the harness."""
    if io and normalize_output(ra.get("out") or "", strict) != normalize_output(rb.get("out") or "", strict):
        return False, "they print different output"
    if ra.get("error") or rb.get("error"):
        if ra.get("error") and rb.get("error"):
            ea, eb = ra.get("exc"), rb.get("exc")
            if ea and eb and ea != eb:
                return False, f"A raises {ea}, B raises {eb}"
            return True, "both failed"
        return False, f"A: {ra.get('error') or 'ok'} / B: {rb.get('error') or 'ok'}"
    # a Python function that falls off the end returns None
    for r, sig in ((ra, sa), (rb, sb)):
        if sig.ret_cat is not None and r.get("ret") is None:
            other = rb if r is ra else ra
            osig = sb if r is ra else sa
            if osig.ret_cat is not None and other.get("ret") is None:
                return True, "both return None"
            return False, "one function returns None"
    if "array" in (sa.ret_cat, sb.ret_cat):
        xa, xb = _result_array(ra, sa), _result_array(rb, sb)
        if xa is None or xb is None or len(xa) != len(xb) or not all(_num_eq(p, q) for p, q in zip(xa, xb)):
            return False, "resulting lists differ"
        return True, ""
    if sa.ret_cat is not None and sb.ret_cat is not None:
        a, b = ra["ret"], rb["ret"]
        cats = {sa.ret_cat, sb.ret_cat}
        if "bool" in cats and "float" not in cats and cats != {"bool"}:
            eq = bool(a) == bool(b)
        else:
            eq = _num_eq(a, b)
        if not eq:
            return False, "return values differ"
    if compare_arrays or sa.ret_cat is None:
        if (ra.get("arrays") or []) != (rb.get("arrays") or []):
            return False, "arrays differ after the call"
    return True, ""
