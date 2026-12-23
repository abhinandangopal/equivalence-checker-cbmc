"""Streamlit app: are two programs (C and/or Python) equivalent? Checked with CBMC.

Run with:   streamlit run app.py
"""
import glob
import os
import sys

import pandas as pd
import streamlit as st


def _forget_old_code():
    """After an update on the server the old equiv modules are still loaded: drop them, so the new ones are used."""
    files = glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), "equiv", "*.py"))
    stamp = sorted((f, os.path.getmtime(f)) for f in files)
    old = sys.modules.get("equiv")
    if old is not None and getattr(old, "loaded_files", None) != stamp:
        for name in [m for m in sys.modules if m == "equiv" or m.startswith("equiv.")]:
            del sys.modules[name]
    return stamp


_stamp = _forget_old_code()
import equiv  # noqa: E402
equiv.loaded_files = _stamp
from equiv import config, pipeline  # noqa: E402
from equiv.samples import SAMPLES, read, funcs  # noqa: E402


@st.cache_resource(show_spinner="Setting up CBMC on the server (first start only, about a minute)...")
def _setup_tools():
    return config.ensure_cbmc()


_setup_problem = _setup_tools()

st.set_page_config(page_title="Equivalence Checker (CBMC)", layout="wide")

ICON = {"ok": "✅", "warn": "⚠️", "error": "❌", "info": "ℹ️", "skip": "⏭️"}
LANG = {"c": "c", "python": "python"}

# ----------------------------------------------------------------------------- sidebar
with st.sidebar:
    st.header("Settings")
    unwind = st.number_input("Starting loop unwind bound", 1, 500, 7,
                             help="How many times CBMC first unrolls each loop / recursive call. Loops that need "
                                  "more are raised automatically (x8 each round) up to the size of the input range.")
    maxn = st.number_input("Max array / string length", 1, 10, 5,
                           help="Arrays, lists and strings given to the functions have any length from 0 to this.")
    restrict = st.checkbox("Limit integer inputs to a range", True,
                           help="Keeps C int overflow out of the comparison. Untick to check every value.")
    c1, c2 = st.columns(2)
    lo = c1.number_input("min", value=-1000, step=100, disabled=not restrict)
    hi = c2.number_input("max", value=1000, step=100, disabled=not restrict)
    auto_narrow = st.checkbox("Narrow the range automatically if CBMC runs out of time", True,
                              help="Retries with a 10x smaller input range, so you still get a proof (for the smaller "
                                   "range) instead of UNKNOWN. The answer says which range was proved.")
    tree_keys = st.checkbox("Trees: compare only the keys in order", False,
                            help="Off: two binary trees are equal only if they have the same shape and keys. On: "
                                 "only the keys, read left to right, are compared (two different but valid "
                                 "search trees with the same keys count as equal).")
    timeout = st.number_input("CBMC time budget (seconds)", 10, 7200, 300,
                              help="Total time for all CBMC runs of one check.")
    compare_arrays = st.checkbox("Also compare arrays after the call", True,
                                 help="Catches functions that modify an input array differently.")

    st.subheader("Input and output")
    maxtok = st.number_input("Most numbers in the standard input", 1, 12, 6,
                             help="Programs that read input (scanf, input(), sys.stdin) get every standard input "
                                  "of up to this many whole numbers, laid out on lines in every possible way.")
    maxch = st.number_input("Most characters, when programs read text", 2, 16, 8,
                            help="Programs that read words or characters (scanf %s / %c, getchar, fgets, input() "
                                 "used as text) get every text of up to this many characters: letters, digits, "
                                 "punctuation, spaces and line breaks.")
    outmax = st.number_input("Most printed items compared", 8, 400, 128,
                             help="Printed output is compared item by item (a character or a number). A program "
                                  "that prints more than this gives UNKNOWN instead of a wrong answer.")
    REFS = {"both": "input both programs read completely", "A": "input program A reads completely",
            "B": "input program B reads completely", "none": "every input"}
    input_ref = st.selectbox("Which inputs count", list(REFS), format_func=REFS.get,
                             help="A program that reads 2 numbers is not expected to handle an input of 5 numbers. "
                                  "By default only inputs that both programs read completely (without running "
                                  "out) are compared. 'Every input' also compares what happens when the input "
                                  "runs out or has extra numbers.")
    strict_ws = st.checkbox("Compare trailing spaces and blank lines too", False,
                            help="Off: 'a b ' and 'a b' at the end of a line count as the same output, like most "
                                 "online judges.")

    st.divider()
    st.subheader("Tools")
    for tool, path in config.tool_status().items():
        if path:
            st.caption(f"✅ {tool}: `{path}`")
        else:
            st.error(f"{tool} not found on PATH" + (f" ({_setup_problem})" if tool == "cbmc" and _setup_problem
                                                    else ""))

settings = pipeline.Settings(unwind=int(unwind), maxn=int(maxn),
                             int_range=(int(lo), int(hi)) if restrict else None,
                             timeout=int(timeout), compare_arrays=compare_arrays, auto_narrow=auto_narrow,
                             maxtok=int(maxtok), maxch=int(maxch), outmax=int(outmax), strict_ws=strict_ws, input_ref=input_ref,
                             tree_keys_only=tree_keys)

# ----------------------------------------------------------------------------- header
st.title("Program Equivalence Checker")
st.markdown(
    "Upload two programs (**C** or **Python**, any combination). The app compares two functions, or two whole "
    "programs (C `main` with `scanf`/`printf`, a Python script with `input()`/`print`), and asks the **CBMC** "
    "bounded model checker whether they give the same result and print the same output for **every** input. "
    "Answer: **YES** (proved), **NO** (with a counterexample), or **UNKNOWN**."
)
st.caption("Pipeline:  upload → detect language → parse (pycparser / ast) → choose functions → "
           "Python→C translation → rename C symbols → equivalence harness → CBMC (loop bounds raised "
           "automatically) → verdict (a NO is replayed on the real programs to confirm it)")

with st.expander("How is Python converted to C?"):
    st.markdown(open(os.path.join(os.path.dirname(__file__), "docs", "python_to_c.md"), encoding="utf-8").read())

# ----------------------------------------------------------------------------- inputs
TWO, ONE, SAMPLE = "Two programs", "One program: compare two of its functions", "Use a sample pair"
mode = st.radio("Programs", [TWO, ONE, SAMPLE], horizontal=True)
files = {}
expected = None
single = False


def program_input(col, label, key):
    """Upload a file or paste the code. Returns (filename, text) or None."""
    how = col.radio(f"{label}", ["Upload a file", "Paste code"], horizontal=True, key=f"how{key}")
    if how == "Upload a file":
        f = col.file_uploader(f"{label} (.c or .py)", type=["c", "py", "h", "txt"], key=f"up{key}",
                              label_visibility="collapsed")
        return (f.name, f.getvalue().decode("utf-8", errors="replace")) if f else None
    lang = col.selectbox("Language", ["Detect automatically", "C", "Python"], key=f"lang{key}")
    text = col.text_area(f"{label} code", height=300, key=f"code{key}", label_visibility="collapsed",
                         placeholder="Paste the C or Python code here, then press Ctrl+Enter")
    if not text.strip():
        return None
    ext = {"C": ".c", "Python": ".py"}.get(lang, "")
    return (f"pasted_{key}{ext}", text)


if mode == TWO:
    u1, u2 = st.columns(2)
    pa = program_input(u1, "Program A", "A")
    pb = program_input(u2, "Program B", "B")
    if pa and pb:
        files = {"A": pa, "B": pb}
elif mode == ONE:
    p1 = program_input(st, "Program with at least two functions", "S")
    if p1:
        files = {"A": p1, "B": p1}
        single = True
else:
    titles = [s[0] for s in SAMPLES]
    pick = st.selectbox("Sample pair", titles)
    title, ra, rb, func, expected = SAMPLES[titles.index(pick)]
    files = {"A": (os.path.basename(ra), read(ra)), "B": (os.path.basename(rb), read(rb))}
    single = ra == rb
    sample_funcs = funcs(func)
    st.caption(f"Expected answer for this sample: **{expected}**")

if not files:
    st.info("Upload or paste both programs to start (or choose “Use a sample pair”).")
    st.stop()

progs = {k: pipeline.load_program(k, *files[k]) for k in ("A", "B")}
chosen = {}
if single:
    p = progs["A"]
    st.subheader(f"Program: `{p.filename}`")
    st.caption(f"Detected language: **{p.lang.upper()}** ({p.lang_reason})")
    st.code(p.source, language=LANG[p.lang], line_numbers=True)
    if p.error:
        st.error(p.error)
        st.stop()
    names = [f["name"] for f in p.functions]
    if len(names) < 2:
        st.error("This file has only one function: give a program with two functions to compare.")
        st.stop()
    c1, c2 = st.columns(2)
    sig = lambda n, p=p: next(f["signature"] for f in p.functions if f["name"] == n)
    ia, ib = 0, 1
    if mode == SAMPLE:
        ia, ib = names.index(sample_funcs[0]), names.index(sample_funcs[1])
    chosen["A"] = c1.selectbox("Function A", names, index=ia, key=f"sfA{p.filename}", format_func=sig)
    chosen["B"] = c2.selectbox("Function B", names, index=ib, key=f"sfB{p.filename}", format_func=sig)
else:
    cols = st.columns(2)
    for col, k in zip(cols, ("A", "B")):
        p = progs[k]
        other = progs["B" if k == "A" else "A"]
        with col:
            st.subheader(f"Program {k}: `{p.filename}`")
            st.caption(f"Detected language: **{p.lang.upper()}** ({p.lang_reason})")
            st.code(p.source, language=LANG[p.lang], line_numbers=True)
            if p.error:
                st.error(p.error)
                continue
            names = [f["name"] for f in p.functions]
            default = pipeline.default_function(p, other if not other.error else None)
            chosen[k] = st.selectbox(f"Function to compare in {k}", names, index=names.index(default),
                                     key=f"fn{k}", format_func=lambda n, p=p: next(f["signature"] for f in p.functions
                                                                                    if f["name"] == n))

if progs["A"].error or progs["B"].error:
    st.stop()

common = [] if single else [f["name"] for f in progs["A"].functions
                            if f["name"] in {g["name"] for g in progs["B"].functions}
                            and f["name"] not in pipeline.PROGRAM_NAMES]
settings.condition = st.text_input(
    "Input condition (optional)", key="condition", placeholder="for example: sorted(a) and n >= 0",
    help="Only inputs for which this holds are checked, and a YES says so. Write it like Python, with the "
         "parameter names: and / or / not, < <= == != >= >, + - * // %, len(a), a[i], x in a, min, max, abs, "
         "sum(a), a.count(v), sorted(a), strictly_sorted(a), descending(a), distinct(a), has_majority(a), "
         "all(x >= 0 for x in a), any(x == k for x in a).")
b1, b2 = st.columns([3, 2]) if len(common) >= 2 else (st.container(), None)
if b1.button("Check equivalence", type="primary", use_container_width=True):
    with st.spinner("Running the pipeline (CBMC may take a while)..."):
        st.session_state["result"] = pipeline.check(progs["A"], progs["B"], chosen["A"], chosen["B"], settings)
        st.session_state["result_key"] = (files["A"], files["B"], chosen["A"], chosen["B"])
if b2 is not None and b2.button(f"Check all {len(common)} functions with the same name", use_container_width=True):
    rows = []
    bar = st.progress(0.0)
    for i, name in enumerate(common):
        r = pipeline.check(progs["A"], progs["B"], name, name, settings)
        rows.append({"function": name, "answer": r.answer, "decided by": r.method, "details": r.headline})
        bar.progress((i + 1) / len(common))
    st.session_state["batch"] = (files["A"], files["B"], rows)

batch = st.session_state.get("batch")
if batch and batch[:2] == (files["A"], files["B"]):
    st.subheader("All functions with the same name")
    st.dataframe(pd.DataFrame(batch[2]), use_container_width=True, hide_index=True)

R = st.session_state.get("result")
if R is None or st.session_state.get("result_key") != (files["A"], files["B"], chosen["A"], chosen["B"]):
    st.stop()

# ----------------------------------------------------------------------------- verdict
st.divider()
if R.answer == "YES":
    st.success(f"## YES: the programs are equivalent\n{R.headline}")
elif R.answer == "NO":
    st.error(f"## NO: the programs are NOT equivalent\n{R.headline}")
else:
    st.warning(f"## UNKNOWN ({R.verdict.lower()})\n{R.headline}")
st.caption(f"Decided by: **{R.method or 'n/a'}**" +
           (" (this pair was checked before with the same settings: the saved answer is shown)" if R.cached else ""))
if R.cex:
    st.markdown("### Counterexample: the input that tells them apart")
    for c in R.cex["calls"]:
        st.code(c, language="python")
    left, right = st.columns([1, 2])
    with left:
        st.markdown("**Input**")
        st.dataframe(pd.DataFrame(R.cex["inputs"]), hide_index=True, use_container_width=True)
    with right:
        st.markdown("**What each program does with it**")
        st.dataframe(pd.DataFrame(R.cex["rows"]), hide_index=True, use_container_width=True)
    if R.cex.get("stdin") is not None:
        st.markdown("**Standard input**")
        st.code(R.cex["stdin"] or "(empty)", language="text")
        if R.cex.get("printed"):
            oa, ob = st.columns(2)
            oa.markdown("**A prints**")
            oa.code(R.cex["printed"]["A"] or "(nothing)", language="text")
            ob.markdown("**B prints**")
            ob.code(R.cex["printed"]["B"] or "(nothing)", language="text")
    if R.cex["confirmed"] is True:
        st.caption("Both real programs were run on this input and really behave differently.")
    elif R.cex["confirmed"] is False:
        st.caption("The real programs agree on this input, so CBMC's difference is not trusted (answer UNKNOWN).")
if R.errors:
    st.markdown("### What could not be translated")
    for e in R.errors:
        where = f"line {e['line']}" if e["line"] else "the function"
        st.markdown(f"**Program {e['program']}** (`{e['file']}`), {where}: {e['reason']}")
        if e["context"]:
            st.code(e["context"], language="text")
        st.info(f"How to fix: {e['fix']}")
if R.details:
    with st.expander("Details"):
        st.code(R.details, language="text")

# ----------------------------------------------------------------------------- pipeline stages
st.divider()
st.header("Pipeline, stage by stage")
st.caption(f"All generated files are in `{R.workdir}`")
for s in R.stages:
    important = s.status in ("error", "warn") or s.title[0] in "68"
    with st.expander(f"{ICON.get(s.status, '')} {s.title}", expanded=important):
        if s.text:
            st.markdown(s.text)
        if s.table:
            st.dataframe(pd.DataFrame(s.table), use_container_width=True, hide_index=True)
        for label, lang, content in s.blocks:
            st.markdown(f"**{label}**")
            st.code(content, language=None if lang == "text" else lang, line_numbers=(lang == "c"))
