"""Compare the checker's answers (results.json) with the right answers (pairs.json) and print the tables.

    python tests/eval/summarize.py         prints markdown and writes tests/eval/summary.md

The right answer of a pair is the oracle's label (oracle.py). "Positive" means YES (equivalent).
"""
import json
import os
import statistics

HERE = os.path.dirname(os.path.abspath(__file__))


def pct(a, b):
    return f"{100 * a / b:.1f}%" if b else "-"


def main():
    pairs = json.load(open(os.path.join(HERE, "pairs.json")))
    results = json.load(open(os.path.join(HERE, "results.json")))
    review = json.load(open(os.path.join(HERE, "review.json")))
    for p in pairs:
        p["truth"] = review[p["id"]][0] if p["id"] in review else p["oracle"]
    head = ["# Results of the mutation and metamorphic evaluation\n"]
    head.append(report(pairs, results, "All 282 pairs, four pairs at a time, 120 s budget each", True))
    if os.path.exists(os.path.join(HERE, "rerun.json")):
        rerun = json.load(open(os.path.join(HERE, "rerun.json")))
        again = dict(results)
        for k, v in rerun.items():
            if k != "_about":
                again[k] = dict(results[k], **v, headline="(run again alone)")
        head.append(report(pairs, again, "After running the timed-out pairs again one at a time", False))
    text = "\n".join(head)
    open(os.path.join(HERE, "summary.md"), "w", encoding="utf-8").write(text)
    print(text)


def report(pairs, results, title, full):
    rows = []
    for p in pairs:
        r = results.get(p["id"])
        if r is None:
            continue
        got = r["answer"] if r["answer"] in ("YES", "NO") else "UNKNOWN"
        rows.append(dict(p, got=got, seconds=r["seconds"], headline=r["headline"]))
    out = [f"# {title}\n"]
    w = out.append

    truth_yes = [x for x in rows if x["truth"] == "YES"]
    truth_no = [x for x in rows if x["truth"] == "NO"]
    tp = sum(x["got"] == "YES" for x in truth_yes)
    fn = sum(x["got"] == "NO" for x in truth_yes)
    uy = sum(x["got"] == "UNKNOWN" for x in truth_yes)
    fp = sum(x["got"] == "YES" for x in truth_no)
    tn = sum(x["got"] == "NO" for x in truth_no)
    un = sum(x["got"] == "UNKNOWN" for x in truth_no)
    n = len(rows)
    decided = tp + fn + fp + tn

    w("## Confusion matrix\n")
    w("| Right answer \\ Checker said | YES | NO | UNKNOWN | Total |")
    w("|---|---|---|---|---|")
    w(f"| **YES** (equivalent) | {tp} | {fn} | {uy} | {len(truth_yes)} |")
    w(f"| **NO** (not equivalent) | {fp} | {tn} | {un} | {len(truth_no)} |")
    w(f"| **Total** | {tp + fp} | {fn + tn} | {uy + un} | {n} |\n")

    prec_y = tp / (tp + fp) if tp + fp else 0
    rec_y = tp / len(truth_yes) if truth_yes else 0
    prec_n = tn / (tn + fn) if tn + fn else 0
    rec_n = tn / len(truth_no) if truth_no else 0
    f1_y = 2 * prec_y * rec_y / (prec_y + rec_y) if prec_y + rec_y else 0
    f1_n = 2 * prec_n * rec_n / (prec_n + rec_n) if prec_n + rec_n else 0
    po = (tp + tn) / decided if decided else 0
    pe = ((tp + fp) * (tp + fn) + (fn + tn) * (fp + tn)) / decided ** 2 if decided else 0
    kappa = (po - pe) / (1 - pe) if pe < 1 else 1

    w("## Measures\n")
    w("| Measure | Formula | Value |")
    w("|---|---|---|")
    w(f"| Accuracy (all pairs, UNKNOWN counts as wrong) | (TP + TN) / all | {pct(tp + tn, n)} ({tp + tn}/{n}) |")
    w(f"| Accuracy on decided pairs | (TP + TN) / (YES + NO answers) | {pct(tp + tn, decided)} ({tp + tn}/{decided}) |")
    w(f"| Coverage (pairs decided) | (YES + NO answers) / all | {pct(decided, n)} ({decided}/{n}) |")
    w(f"| Precision of YES (soundness) | TP / (TP + FP) | {pct(tp, tp + fp)} ({tp}/{tp + fp}) |")
    w(f"| Recall of YES | TP / all equivalent | {pct(tp, len(truth_yes))} ({tp}/{len(truth_yes)}) |")
    w(f"| F1 of YES | 2PR / (P + R) | {f1_y:.3f} |")
    w(f"| Precision of NO | TN / (TN + FN) | {pct(tn, tn + fn)} ({tn}/{tn + fn}) |")
    w(f"| Recall of NO (mutation score) | TN / all not equivalent | {pct(tn, len(truth_no))} ({tn}/{len(truth_no)}) |")
    w(f"| F1 of NO | 2PR / (P + R) | {f1_n:.3f} |")
    w(f"| Cohen's kappa (decided pairs) | (po - pe) / (1 - pe) | {kappa:.3f} |\n")
    if not full:
        return "\n".join(out) + "\n"

    w("## By kind of pair\n")
    w("| Kind | Pairs | Right | Wrong | UNKNOWN | Median time | Slowest |")
    w("|---|---|---|---|---|---|---|")
    groups = {}
    for x in rows:
        if x["kind"] == "metamorphic":
            key = f"Metamorphic: {x['rule']} ({x['langs']})"
        elif x["truth"] == "YES":
            key = f"Equivalent mutant ({x['langs']})"
        else:
            key = f"Mutant {x['rule']} ({x['langs']})"
        groups.setdefault(key, []).append(x)
    for key in sorted(groups):
        g = groups[key]
        right = sum(x["got"] == x["truth"] for x in g)
        unk = sum(x["got"] == "UNKNOWN" for x in g)
        times = [x["seconds"] for x in g]
        w(f"| {key} | {len(g)} | {right} | {len(g) - right - unk} | {unk} | {statistics.median(times):.1f} s | "
          f"{max(times):.1f} s |")
    w("")

    times = [x["seconds"] for x in rows]
    q = statistics.quantiles(times, n=10)
    w("## Running time per pair\n")
    w(f"Mean {statistics.mean(times):.1f} s, median {statistics.median(times):.1f} s, 90th percentile "
      f"{q[-1]:.1f} s, slowest {max(times):.1f} s, total {sum(times) / 60:.1f} min.\n")

    bad = [x for x in rows if x["got"] != x["truth"]]
    w("## Pairs where the checker did not give the right answer\n")
    if not bad:
        w("None.\n")
    else:
        w("| Pair | Seed | Kind | Change | Right | Checker | Checker's explanation |")
        w("|---|---|---|---|---|---|---|")
        for x in bad:
            w(f"| {x['id']} | {x['seed']} | {x['kind']} | {x['rule']} {x['change']} | {x['truth']} | {x['got']} | "
              f"{x['headline'][:160].replace('|', '/')} |")
    changed = [x for x in rows if x["truth"] != x["oracle"]]
    if changed:
        w("\n## Labels changed by hand after the run (see review.json)\n")
        w("| Pair | Seed | Oracle said | Right answer | Why |")
        w("|---|---|---|---|---|")
        review = json.load(open(os.path.join(HERE, "review.json")))
        for x in changed:
            w(f"| {x['id']} | {x['seed']} | {x['oracle']} | {x['truth']} | {review[x['id']][1]} |")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    main()
