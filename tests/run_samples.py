"""Run every sample pair through the full pipeline and print the verdicts.

    python tests/run_samples.py              all of them
    python tests/run_samples.py digit        only titles that contain "digit"
    python tests/run_samples.py 2/3          the second third (to run three at the same time)
"""
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from equiv import pipeline                    # noqa: E402
from equiv.samples import SAMPLES, read, funcs      # noqa: E402


def main():
    ok = True
    only = sys.argv[1] if len(sys.argv) > 1 else ""      # optional: run only titles containing this text
    part = re.fullmatch(r"(\d+)/(\d+)", only)
    for k, (title, fa, fb, func, expected) in enumerate(SAMPLES):
        if part and k % int(part.group(2)) != int(part.group(1)) - 1 or not part and only not in title:
            continue
        t0 = time.time()
        pa = pipeline.load_program("A", os.path.basename(fa), read(fa))
        pb = pipeline.load_program("B", os.path.basename(fb), read(fb))
        if pa.error or pb.error:
            print(f"[ERROR] {title}: {pa.error or pb.error}")
            ok = False
            continue
        fa_, fb_ = funcs(func)
        r = pipeline.check(pa, pb, fa_, fb_, pipeline.Settings(use_cache=False))
        exp = expected.split()[0]
        good = r.answer == exp
        ok &= good
        print(f"[{'PASS' if good else 'FAIL'}] {title}: {r.answer} ({r.verdict}, {r.method}) "
              f"expected {expected}  [{time.time() - t0:.1f}s]", flush=True)
        print(f"        {r.headline}")
        if r.cex:
            print(f"        {r.cex['rows'][-1]}")
        if not good:
            for s in r.stages:
                print(f"   -- {s.title} [{s.status}]\n{s.text}")
            print(r.details)
    print("ALL PASS" if ok else "SOME FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
