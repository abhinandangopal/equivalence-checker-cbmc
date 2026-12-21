"""Run a Python function on a list of argument tuples (used in a subprocess).

stdin: JSON {"source", "filename", "func", "cases": [[arg, ...], ...]}
stdout: JSON list of {"ret", "arrays", "error"}
"""
import io
import json
import sys


def main():
    data = json.load(sys.stdin)
    real_stdout = sys.stdout
    sys.stdout = io.StringIO()          # prints while the module loads are not part of the result
    results = []
    try:
        ns = {"__name__": "__equiv_module__"}
        exec(compile(data["source"], data["filename"], "exec"), ns)
        fn = ns[data["func"]]
        for case in data["cases"]:
            args = [list(a) if isinstance(a, list) else a for a in case]
            for i in data.get("tuples", ()):        # a list of pairs
                args[i] = [tuple(x) for x in args[i]]
            out = io.StringIO()
            sys.stdout = out                # what the function prints is compared
            sys.stdin = io.StringIO(data.get("stdin", ""))
            try:
                r = fn(*args)
                if isinstance(r, (set, frozenset)):
                    r = sorted(r)           # sets are compared sorted (as in the translated C)
                elif isinstance(r, tuple):
                    r = list(r)
                if isinstance(r, str):
                    r = [ord(c) for c in r]
                elif isinstance(r, list):
                    r = [ord(x) if isinstance(x, str) else x for x in r]
                elif not (r is None or isinstance(r, (int, float, bool))):
                    r = repr(r)
                arrays = [[ord(c) for c in a] if isinstance(a, str) else a
                          for a in args if isinstance(a, (list, str))]
                results.append({"ret": r, "arrays": arrays, "error": None, "out": out.getvalue()})
            except Exception as e:  # noqa: BLE001 - user code may raise anything
                results.append({"ret": None, "arrays": None, "error": f"{type(e).__name__}: {e}",
                                "exc": type(e).__name__, "out": out.getvalue()})
    except Exception as e:  # noqa: BLE001
        results = {"fatal": f"{type(e).__name__}: {e}"}
    sys.stdout = real_stdout
    print(json.dumps(results))


if __name__ == "__main__":
    sys.setrecursionlimit(10000)
    main()
