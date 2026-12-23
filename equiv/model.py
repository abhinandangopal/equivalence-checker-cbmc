"""Language-independent description of a function's interface.

Both a C function and a (translated) Python function are described as a list
of abstract *inputs* plus what it returns. The harness generator only works
with this description, which is what lets it compare C with C, C with Python
and Python with Python.

Input kinds:
  scalar  - one number / bool / char
  array   - array of numbers with a length (C: ``int *a, int n``; Python: ``list``)
  string  - text (C: ``char *s`` ending in '\\0'; Python: ``str``)

Return kinds (``ret_cat``): "int", "float", "bool", "char", None (void / no
return value) or "array" (a Python function that returns a list or str).
"""
from dataclasses import dataclass, field
from typing import List, Optional

# Names of an integer parameter that, when it directly follows an array
# parameter, is treated as that array's length: f(int *a, int n), f(xs, n).
LEN_NAMES = {"n", "len", "length", "size", "count", "num", "sz", "cnt", "len_", "length_"}
EXTRA_LEN = set()       # more names read as the length of the array before them (set for one signature)

# ... and the number of rows / columns when it follows a matrix: f(int **m, int rows, int cols)
DIM_NAMES = LEN_NAMES | {"m", "r", "c", "rows", "cols", "row", "col", "nrows", "ncols", "h", "w", "height", "width",
                         "dim", "order"}


@dataclass
class Input:
    """One abstract input of the function being compared."""
    name: str            # display name (taken from the parameter name)
    kind: str            # "scalar", "array" or "string"
    cat: str             # "int", "float", "bool" or "char" (element category for arrays)
    ctype: str           # C type of the scalar / of the array element
    unsigned: bool = False
    has_len: bool = True  # array only: does the function receive its length?


@dataclass
class CParam:
    """One C-level parameter of the function as it is called from the harness."""
    name: str
    role: str            # "scalar", "array", "len", "out" (returned list), "outlen"
    input_index: int     # which Input it is fed from (-1 for out/outlen)
    ctype: str           # scalar type, or element type for arrays


@dataclass
class Signature:
    lang: str                      # "c" or "python"
    name: str                      # original function name
    symbol: str                    # name of the function inside the TU given to CBMC
    ret_cat: Optional[str]         # see module docstring
    ret_ctype: Optional[str]       # C type of the return value (element type for "array")
    inputs: List[Input] = field(default_factory=list)
    cparams: List[CParam] = field(default_factory=list)
    prototype: str = ""            # C prototype using `symbol`
    py_params: List[str] = field(default_factory=list)  # Python parameter names (Python only)
    ret_elem_cat: Optional[str] = None                   # element category when ret_cat == "array"
    ret_is_str: bool = False                              # Python function returns a str
    exc_symbol: Optional[str] = None                      # Python only: int f(void) giving the exception code
    ret_is_set: bool = False                              # Python function returns a set (compared sorted)
    main_no_return: bool = False                          # C main that can end without a return (exit 0)
    uses_io: bool = False                                 # reads standard input or prints
    exit_symbol: Optional[str] = None                     # Python only: int f(void) giving the sys.exit() code
    outs: List[str] = field(default_factory=list)         # C only: pointer parameters returned as extra results
    program: bool = False                                 # a whole program (C main / Python script)
    wrapper: str = ""                                     # C only: code of a wrapper that `symbol` names

    def describe(self):
        def one(i):
            if i.kind == "string":
                return f"{i.name}: string"
            if i.kind == "array":
                lens = [c.name for c in self.cparams if c.role == "len" and self.inputs[c.input_index] is i
                        and not c.name.endswith("__len")]
                extra = f", length {lens[0]}" if lens else ("" if i.has_len else " (fixed length)")
                return f"{i.name}: array of {i.cat}{extra}"
            if i.kind == "matrix":
                return f"{i.name}: matrix of {i.cat}"
            return f"{i.name}: {i.cat}"
        if self.ret_cat is None and self.outs:
            ret = "result in " + ", ".join(self.outs)
        elif self.ret_cat == "matrix":
            ret = f"matrix of {self.ret_elem_cat}"
        elif self.ret_cat == "array":
            ret = "str" if self.ret_is_str else f"list of {self.ret_elem_cat}"
            if self.outs:
                ret = "results through " + ", ".join("*" + o for o in self.outs) + " (after the return value, if any)"
        else:
            ret = self.ret_cat or "void"
        return f"{self.name}(" + ", ".join(one(i) for i in self.inputs) + f") -> {ret}"


def cat_of_ctype(ctype):
    t = ctype.replace("const", "").replace("volatile", "").strip()
    if t in ("double", "float", "long double"):
        return "float"
    if t in ("_Bool", "bool"):
        return "bool"
    if t in ("char", "signed char", "unsigned char"):
        return "char"
    return "int"


def is_unsigned(ctype):
    t = ctype.replace("const", "").strip()
    return t.startswith("unsigned") or t.startswith("uint") or t == "size_t"


def inputs_from_params(params):
    """Group (name, ctype, is_array) C parameters into abstract inputs.

    An integer parameter whose name is in LEN_NAMES (or ``<array>_len``/``n_<array>``)
    and that directly follows an array parameter is that array's length.
    A ``char *`` without such a length is a '\\0'-terminated string.
    Returns (inputs, cparams).
    """
    inputs, cparams = [], []
    i = 0
    while i < len(params):
        name, ctype, is_array = params[i]
        if is_array:
            idx = len(inputs)
            nxt = params[i + 1] if i + 1 < len(params) else None
            binds = (
                nxt is not None and not nxt[2] and cat_of_ctype(nxt[1]) == "int"
                and (nxt[0].lower() in LEN_NAMES or nxt[0] in EXTRA_LEN or nxt[0].lower() in
                     {f"{name}_len", f"n_{name}", f"{name}_size", f"len_{name}", f"n{name}", f"{name}n", f"{name}_n",
                      f"len{name}", f"{name}len", f"size_{name}", f"{name}_count", f"num_{name}", f"{name}size"})
            )
            cat = cat_of_ctype(ctype)
            kind = "string" if (cat == "char" and not binds) else "array"
            inputs.append(Input(name, kind, cat, ctype, is_unsigned(ctype), has_len=binds or kind == "string"))
            cparams.append(CParam(name, "array", idx, ctype))
            if binds:
                cparams.append(CParam(nxt[0], "len", idx, nxt[1]))
                i += 1
        else:
            idx = len(inputs)
            inputs.append(Input(name, "scalar", cat_of_ctype(ctype), ctype, is_unsigned(ctype)))
            cparams.append(CParam(name, "scalar", idx, ctype))
        i += 1
    return inputs, cparams
