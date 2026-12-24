"""Run the checker on every evaluation pair and save its answer and running time.

    python tests/eval/run_eval.py               all pairs, 4 at a time
    python tests/eval/run_eval.py 4 120         4 at a time, 120 s budget per pair

Results go to tests/eval/results.json (one entry per pair id), written after every pair, so a
stopped run can be continued: pairs that already have a result are skipped.
"""
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)

WORKERS = int(sys.argv[1]) if len(sys.argv) > 1 else 4
BUDGET = int(sys.argv[2]) if len(sys.argv) > 2 else 120


def run_one(p):
    from equiv import pipeline
    fa = os.path.join(HERE, p["a"])
    fb = os.path.join(HERE, p["b"])
    t0 = time.time()
    pa = pipeline.load_program("A", os.path.basename(fa), open(fa, encoding="utf-8").read())
    pb = pipeline.load_program("B", os.path.basename(fb), open(fb, encoding="utf-8").read())
    if pa.error or pb.error:
        return dict(answer="ERROR", verdict="LOAD", headline=pa.error or pb.error, seconds=time.time() - t0)
    s = pipeline.Settings(use_cache=False, timeout=BUDGET, parallel=4)
    r = pipeline.check(pa, pb, p["func"], p["func"], s)
    cex = ""
    if r.cex:
        cex = " | ".join(str(row) for row in r.cex.get("rows", [])[:3])
    return dict(answer=r.answer, verdict=r.verdict, method=r.method, headline=r.headline, cex=cex,
                seconds=round(time.time() - t0, 1))


def main():
    pairs = json.load(open(os.path.join(HERE, "pairs.json")))
    out_path = os.path.join(HERE, "results.json")
    results = json.load(open(out_path)) if os.path.exists(out_path) else {}
    todo = [p for p in pairs if p["id"] not in results]
    print(f"{len(todo)} pairs to run, {WORKERS} at a time, {BUDGET} s each", flush=True)
    with ProcessPoolExecutor(WORKERS) as ex:
        futs = {ex.submit(run_one, p): p for p in todo}
        for f in as_completed(futs):
            p = futs[f]
            try:
                res = f.result()
            except Exception as e:      # a crash in the checker is recorded, not hidden
                res = dict(answer="ERROR", verdict="CRASH", headline=repr(e)[:300], seconds=0)
            results[p["id"]] = res
            json.dump(results, open(out_path, "w"), indent=1)
            print(f"{p['id']} {p['seed']:14} {p['kind']:11} {p['rule']:28} expected {p['oracle']:3} "
                  f"got {res['answer']:7} {res['seconds']:6.1f}s", flush=True)


if __name__ == "__main__":
    main()
