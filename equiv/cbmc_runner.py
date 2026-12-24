"""Run CBMC on harness + both programs and read its verdict."""
import os
import re
import subprocess
import threading
import time

from .config import tool_env, which

RESULT_RE = re.compile(r"^\[(?P<id>[^\]]+)\]\s+(?:line \d+\s+)?(?P<desc>.*?):\s+(?P<status>SUCCESS|FAILURE|ERROR|UNKNOWN)\s*$",
                       re.M)
ASSIGN_RE = re.compile(r"^\s{2}(?P<var>[A-Za-z_][\w$]*)(?P<idx>(?:\[\d+l*\])*)=(?P<val>.*?)(?:\s+\([01 ]+\))?\s*$")


# CBMC models the sizes of int/long the way the C compiler on this machine has them, so a difference it finds
# also shows up when the real programs are compiled and run (long is 32 bits on Windows, 64 bits on Linux)
DATA_MODEL = "--LLP64" if os.name == "nt" else "--LP64"


def case_command(files, lo, hi):
    """Check the values lo..hi one by one (harness_values.c). Loops end by themselves when the value is known."""
    size = str(min(1024, max(64, hi + 8)))
    return ["cbmc", "--gcc", DATA_MODEL, "harness_values.c", *files[1:], "--function", "main", "--unwind", "5000",
            "-D", f"CASE_LO=({lo})", "-D", f"CASE_HI=({hi})", "-D", "EQUIV_KNOWN_VALUES", "-D", "PY_MAXLIST=" + size, "-D", "RETMAX=" + size,
            "--max-field-sensitivity-array-size", "1024",
            "--unwinding-assertions", "--no-standard-checks", "--object-bits", "16", "--trace"]


EXTRA = threading.local()      # flags added to every CBMC run of the current check (EXTRA.flags)


def cbmc_command(files, unwind, unwindset=None, split=None):
    cmd = ["cbmc", "--gcc", DATA_MODEL, *files, "--function", "main", "--unwind", str(unwind)]
    cmd += list(getattr(EXTRA, "flags", ()))
    if split and split.startswith("-D "):       # a part given by the bounds of the harness' loops
        cmd += split.split()
        if "-D OP_" in split:                   # calls to a class: leave out what the results do not depend on
            cmd.append("--slice-formula")
    elif split:
        cmd += ["-D", f"EQUIV_SPLIT=({split})"]
    if unwindset:
        cmd += ["--unwindset", ",".join(f"{k}:{v}" for k, v in sorted(unwindset.items()))]
    return cmd + ["--unwinding-assertions", "--no-standard-checks", "--object-bits", "16", "--trace"]


def loop_id(prop_id):
    """unwindset key for a failed unwinding property: f.unwind.0 -> f.0, f.recursion -> f"""
    if prop_id.endswith(".recursion"):
        return prop_id[: -len(".recursion")]
    if ".unwind." in prop_id:
        fn, _, n = prop_id.rpartition(".unwind.")
        return f"{fn}.{n}"
    return None


def run(workdir, files, unwind, timeout_s=120, unwindset=None, extra=()):
    cmd = cbmc_command(files, unwind, unwindset) + list(extra)
    exe = which("cbmc")
    if not exe:
        return {"cmd": cmd, "returncode": None, "output": "cbmc was not found on PATH.", "timeout": False, "seconds": 0}
    t0 = time.time()
    try:
        p = subprocess.run([exe] + cmd[1:], cwd=workdir, capture_output=True, text=True,
                           env=tool_env(), timeout=max(1, timeout_s))
        out = p.stdout + ("\n" + p.stderr if p.stderr.strip() else "")
        return {"cmd": cmd, "returncode": p.returncode, "output": out, "timeout": False,
                "seconds": time.time() - t0}
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"").decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        return {"cmd": cmd, "returncode": None, "output": out + f"\n*** CBMC timed out after {timeout_s:.0f} s ***",
                "timeout": True, "seconds": time.time() - t0}


def parse_results(output):
    """List of {id, desc, status, kind} for every property CBMC reported.

    The output of a split run holds every part's results: a property fails if it fails in any part."""
    props = []
    seen = {}
    for m in RESULT_RE.finditer(output):
        pid, desc, status = m.group("id"), m.group("desc"), m.group("status")
        if desc.startswith("equivalence:"):
            kind = "equivalence"
        elif desc.startswith("reach:"):
            kind = "reach"
        elif ".unwind." in pid or pid.endswith(".recursion"):
            kind = "unwind"
        elif ".overflow." in pid:
            kind = "pyoverflow"       # only translated Python is checked for overflow
        elif ".no-body." in pid:
            kind = "no-body"
        elif "PY_MAXLIST" in desc or "python list grew" in desc or desc.startswith("model capacity"):
            kind = "capacity"
        else:
            kind = "other"
        if pid in seen:
            old = seen[pid]
            if status == "FAILURE" or (status != "SUCCESS" and old["status"] == "SUCCESS"):
                old["status"] = status
            continue
        seen[pid] = {"id": pid, "desc": desc, "status": status, "kind": kind}
        props.append(seen[pid])
    return props


def trace_for(output, prop_id):
    """Text of the counterexample trace of one property."""
    start = output.find(f"Trace for {prop_id}:")
    if start < 0:
        return ""
    nxt = output.find("\nTrace for ", start + 10)
    end_marks = [i for i in (nxt, output.find("\n** ", start)) if i > 0]
    end = min(end_marks) if end_marks else len(output)
    return output[start:end]


def trace_values(trace):
    """Last value of every variable assigned in a trace: {name: value or {idx: value}}."""
    vals = {}
    for line in trace.splitlines():
        m = ASSIGN_RE.match(line)
        if not m:
            continue
        var, idx, val = m.group("var"), m.group("idx"), m.group("val").strip()
        if idx:
            nums = tuple(int(x) for x in re.findall(r"\d+", idx))
            key = nums[0] if len(nums) == 1 else nums
            d = vals.get(var)
            if not isinstance(d, dict):
                d = {}
            if not val.startswith("{"):
                d[key] = val
            vals[var] = d
        elif val.startswith("{"):
            items = [x.strip() for x in val.strip("{} ").split(",") if x.strip()]
            vals[var] = {k: v for k, v in enumerate(items)}
        else:
            vals[var] = val
    return vals


def to_number(v):
    if v is None:
        return None
    v = str(v).strip()
    if v in ("TRUE", "true"):
        return True
    if v in ("FALSE", "false"):
        return False
    if len(v) >= 3 and v[0] == "'" and v[-1] == "'":
        # CBMC prints a char as a C character constant: 'G', '\n', '\0', '\377'. A C char is signed here.
        body = v[1:-1]
        simple = {"n": 10, "t": 9, "r": 13, "a": 7, "b": 8, "f": 12, "v": 11, "\\": 92, "'": 39, '"': 34, "?": 63}
        if len(body) == 1:
            code = ord(body)
        elif body[0] == "\\" and body[1:] in simple:
            code = simple[body[1:]]
        elif re.fullmatch(r"\\[0-7]{1,3}", body):
            code = int(body[1:], 8)
        elif re.fullmatch(r"\\x[0-9a-fA-F]+", body):
            code = int(body[2:], 16)
        else:
            return v
        return code - 256 if 128 <= code < 256 else code
    v2 = re.sub(r"(ll|l|u|ul|ull|f)$", "", v, flags=re.I)
    try:
        return int(v2)
    except ValueError:
        try:
            return float(v2)
        except ValueError:
            return v


def free_memory_gb():
    """Free physical memory in GB (None if unknown)."""
    try:
        if os.name == "nt":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("len", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                            ("avail", ctypes.c_ulonglong), ("tpage", ctypes.c_ulonglong),
                            ("apage", ctypes.c_ulonglong), ("tvirt", ctypes.c_ulonglong),
                            ("avirt", ctypes.c_ulonglong), ("aext", ctypes.c_ulonglong)]
            m = MS()
            m.len = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.avail / 2 ** 30
        free = os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 2 ** 30
        try:
            with open("/proc/meminfo") as f:
                for line in f:
                    if line.startswith("MemAvailable:"):
                        free = int(line.split()[1]) / 2 ** 20
        except OSError:
            pass
        # in a container (Streamlit Cloud) the real limit is the cgroup's, not the host's
        for lim, cur in (("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory.current"),
                         ("/sys/fs/cgroup/memory/memory.limit_in_bytes",
                          "/sys/fs/cgroup/memory/memory.usage_in_bytes")):
            try:
                limit = open(lim).read().strip()
                used = int(open(cur).read().strip())
                if limit != "max" and int(limit) < 2 ** 50:
                    free = min(free, (int(limit) - used) / 2 ** 30)
                    break
            except (OSError, ValueError):
                continue
        return free
    except Exception:  # noqa: BLE001
        return None


def _memory_cap(gb):
    """preexec_fn for Linux: CBMC stops with 'out of memory' instead of the whole app being killed."""
    if os.name == "nt" or gb is None:
        return None

    def cap():
        import resource
        b = int(gb * 2 ** 30)
        resource.setrlimit(resource.RLIMIT_AS, (b, b))
    return cap


def process_memory_gb(pid):
    """Memory a running process uses, in GB (None if unknown)."""
    try:
        import psutil
        return psutil.Process(pid).memory_info().rss / 2 ** 30
    except Exception:  # noqa: BLE001
        pass
    if os.name == "nt":
        try:
            out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True,
                                 text=True, timeout=10).stdout
            kb = re.findall(r'"([\d,.]+) K"', out)
            return int(re.sub(r"[,.]", "", kb[0])) / 2 ** 20 if kb else None
        except Exception:  # noqa: BLE001
            return None
    return None


ALL_VALUES = "-D EQUIV_ALL_VALUES"
PRODUCTS = 10000        # number of the extra run with EQUIV_SHARED_PRODUCTS


def run_portfolio(workdir, files, unwind, timeout_s, unwindset, parts=(), hunts=(), split_after=8.0,
                  products=False, parts_only=False):
    """Check all inputs with one CBMC run, and use the other CPU cores to get the answer sooner.

    * the whole run starts at once, with `hunts` next to it: the same check on small inputs only (a subset,
      so a difference found there is real, but finishing proves nothing);
    * if the whole run is not done after `split_after` seconds, the hunts stop and `parts` start: conditions
      that together cover every input, each checked by its own CBMC run.
    * with `products`, one more run treats x * y as an unknown number that is the same in both programs
      (EQUIV_PRODUCT in equiv_prelude.h): if everything holds there it holds, otherwise that run is ignored.
    The answer comes from whichever settles first: a difference found by any run, the whole run finishing,
    or every part finishing (a property holds if it holds in every part).
    With `parts_only` there is no whole run: the parts (smallest first) are the check, as many at a time as
    the memory allows, one after the other on a small server."""
    exe = which("cbmc")
    t0 = time.time()
    base_cmd = cbmc_command(files, unwind, unwindset)
    if not exe:
        return {"cmd": base_cmd, "returncode": None, "output": "cbmc was not found on PATH.", "timeout": False,
                "seconds": 0, "parts": 1}
    with open(os.path.join(workdir, "cbmc_command.txt"), "a", encoding="utf-8") as f:
        f.write(" ".join(base_cmd) + "\n")
    parts, hunts = list(parts), list(hunts)
    # 0 = whole, 1..P = parts, then the hunts
    conds = ["1"] + parts + hunts
    P = len(parts)
    is_part = lambda i: 1 <= i <= P
    is_hunt = lambda i: P < i < PRODUCTS
    # a hunt with every value (EQUIV_ALL_VALUES): a difference there is kept apart from the answer for the
    # range, as the caller checks it by running the programs first
    is_edge = lambda i: is_hunt(i) and conds[i].startswith(ALL_VALUES)
    edge = None
    edge_wait = None
    free = free_memory_gb()
    slots = max(2, int((free - 1.5) / 1.0)) if free is not None else 1 + max(P, len(hunts))
    low_memory = free is not None and free < 4.0
    if parts_only and parts:
        hunts = []
        conds = ["1"] + parts
        # how many parts fit is decided as they run, from the memory that is really free (see below)
        slots = max(1, (os.cpu_count() or 2) - 1)
    elif low_memory:
        # a small server: only the whole run, with a memory cap so it cannot take the app down with it
        hunts, slots, P = [], 1, 0
        conds = ["1"] + [c for c in conds if c.startswith(ALL_VALUES)]     # the run with every value goes last
    cap_gb = max(0.5, free - 0.4) if low_memory else None
    capped = lambda i: i in (0, PRODUCTS) or parts_only
    procs, done = {}, {}

    def start(i):
        cmd = cbmc_command(files, unwind, unwindset, None if i in (0, PRODUCTS) else conds[i])
        if i == PRODUCTS:
            cmd += ["-D", "EQUIV_SHARED_PRODUCTS"]
        out = open(os.path.join(workdir, f"cbmc_run{i}.txt"), "w", encoding="utf-8", errors="replace")
        try:
            # the helper runs get a lower priority, so they never slow the whole run down much
            flags = subprocess.BELOW_NORMAL_PRIORITY_CLASS if (i not in (0, PRODUCTS) and os.name == "nt") else 0
            proc = subprocess.Popen([exe] + cmd[1:], cwd=workdir, stdout=out, stderr=subprocess.STDOUT,
                                    env=tool_env(), creationflags=flags,
                                    preexec_fn=_memory_cap(cap_gb if capped(i) else None))
        except OSError:
            out.close()
            return False
        procs[i] = (proc, out)
        return True

    def stop(i):
        proc, out = procs.pop(i)
        proc.kill()
        proc.wait()
        out.close()

    queue = ([PRODUCTS] if products else []) + [0] + [P + 1 + k for k in range(len(hunts))]
    split = shared = False
    if parts_only and P:
        queue, split = list(range(1, P + 1)), True
    found, outcome = None, None
    last_start = 0.0
    while True:
        while queue and len(procs) < slots:
            if parts_only and procs:
                # one more part at a time, only while 1.5 GB stays free and the last one has had a moment
                # to grow, so the parts never push the computer into swapping
                free_now = free_memory_gb()
                if time.time() - last_start < 0.6 or (free_now is not None and free_now < 1.5):
                    break
            if not start(queue[0]):
                break
            queue.pop(0)
            last_start = time.time()
            if parts_only:
                break
        for i in list(procs):
            proc, out = procs[i]
            if proc.poll() is None:
                continue
            procs.pop(i)
            out.close()
            text = open(out.name, encoding="utf-8", errors="replace").read()
            if i == PRODUCTS:
                if proc.returncode == 0:
                    done[0] = (0, text)
                    shared = True
                    break
                continue
            done[i] = (proc.returncode, text)
            if is_edge(i):
                if proc.returncode == 10 and any(x["status"] == "FAILURE" and x["kind"] == "equivalence"
                                                 for x in parse_results(text)):
                    edge = text
                continue
            if proc.returncode == 10 and any(x["status"] == "FAILURE" and x["kind"] in ("equivalence", "pyoverflow")
                                             for x in parse_results(text)):
                found = i
                break
        if found is not None:
            outcome = "found"
            break
        edges = [i for i in range(len(conds)) if is_edge(i)]
        if 0 in done and done[0][0] == 0 and edge is None and edges and not all(i in done for i in edges) and \
                (edge_wait is None or time.time() < edge_wait) and time.time() - t0 < timeout_s:
            # the range is proved: give the run with every value a few more seconds
            if edge_wait is None:
                edge_wait = time.time() + 12
                queue = [i for i in edges if i not in procs and i not in done]
            time.sleep(0.2)
            continue
        if 0 in done:
            rc0, text0 = done[0]
            if rc0 not in (0, 10) and (rc0 < 0 or "bad_alloc" in text0 or "ut of memory" in text0
                                       or "memory" in text0.lower()[-300:]):
                outcome = "memory"
            else:
                outcome = "whole"
            break
        if split and all(i in done for i in range(1, P + 1)):
            outcome = "parts"
            break
        if parts_only and P and any(i in done and done[i][0] not in (0, 10) for i in range(1, P + 1)):
            bad = next(i for i in range(1, P + 1) if i in done and done[i][0] not in (0, 10))
            done[0] = done[bad]
            outcome = "memory" if done[bad][0] < 0 or "memory" in done[bad][1].lower()[-300:] else "whole"
            break
        if not split and P and time.time() - t0 > split_after:
            split = True
            for i in [i for i in procs if is_hunt(i) and not is_edge(i)]:
                stop(i)                                  # their cores go to the parts
            # each part needs about as much memory as the whole run uses now: start only as many as fit,
            # so the whole run is never pushed into swapping (that once made it 2.5x slower)
            used = process_memory_gb(procs[0][0].pid) if 0 in procs else None
            free = free_memory_gb()
            if used and free is not None:
                fit = int((free - 1.0) / (used * 1.3))
                slots = 1 + max(0, fit)
            if slots >= 3:
                queue = list(range(1, P + 1))
            else:
                split = False
                P = 0                                    # not enough memory: the whole run carries on alone
        if time.time() - t0 > timeout_s:
            outcome = "timeout"
            break
        if not procs and not queue:
            outcome = "timeout"
            break
        try:
            time.sleep(0.2)
        except OSError:
            pass
    for i in list(procs):
        stop(i)
    if outcome == "found":
        keep = [found]
    elif outcome in ("whole", "memory"):
        keep = [0]
    else:
        keep = [i for i in sorted(done) if is_part(i)]
    output = "\n".join(done[i][1] for i in keep)
    codes = [done[i][0] for i in keep]
    if outcome == "found":
        rc = 10
    elif outcome in ("timeout", "memory"):
        rc = None
    elif any(c not in (0, 10) for c in codes):
        rc = next(c for c in codes if c not in (0, 10))
    else:
        rc = 10 if 10 in codes else 0
    if outcome == "timeout":
        output += f"\n*** CBMC timed out after {timeout_s:.0f} s ***"
    if outcome == "memory":
        output += "\n*** CBMC ran out of memory on this server ***"
    return {"cmd": base_cmd, "returncode": rc, "output": output, "timeout": outcome in ("timeout", "memory"),
            "edge_output": edge if outcome == "whole" and rc == 0 else None,
            "out_of_memory": outcome == "memory",
            "parts_proved": [conds[i] for i in sorted(done) if is_part(i) and done[i][0] == 0],
            "proved_text": next((done[i][1] for i in sorted(done) if is_part(i) and done[i][0] == 0), ""),
            "seconds": time.time() - t0, "parts": (P if split else 1),
            "decided_by": {"found": "small inputs" if found is not None and is_hunt(found) else
                           ("a part" if found is not None and is_part(found) else "the whole run"),
                           "whole": "the run with shared products" if shared else "the whole run",
                           "parts": f"all {P} parts",
                           "timeout": "-", "memory": "-"}[outcome]}


def run_values(workdir, files, ranges, timeout_s, var):
    """Check a function of one number value by value, several ranges of values at the same time.

    -> {"found": run result with a difference or None, "overflow": (value, run result) or None,
        "proved": [(lo, hi), ...], "run": a run result for the ranges that were proved}"""
    exe = which("cbmc")
    t0 = time.time()
    free = free_memory_gb()
    low = free is not None and free < 4.0
    slots = 1 if low else max(1, min((os.cpu_count() or 2) // 2, int((free or 4) - 1.5)))
    cap_gb = max(0.5, free - 0.4) if low else None
    queue, procs, proved, texts = list(ranges), {}, [], []
    found, overflow, count, cmd = None, None, 0, None

    def result(rc, text, cmd):
        return {"cmd": cmd, "returncode": rc, "output": text, "timeout": False, "out_of_memory": False,
                "seconds": time.time() - t0, "parts": max(1, count), "decided_by": "every value on its own"}

    while exe and (queue or procs) and found is None and time.time() - t0 < timeout_s:
        while queue and len(procs) < slots:
            lo, hi = queue.pop(0)
            cmd = case_command(files, lo, hi)
            out = open(os.path.join(workdir, f"cbmc_values{count}.txt"), "w", encoding="utf-8", errors="replace")
            procs[(lo, hi)] = (subprocess.Popen([exe] + cmd[1:], cwd=workdir, stdout=out, stderr=subprocess.STDOUT,
                                                env=tool_env(), preexec_fn=_memory_cap(cap_gb)), out, cmd)
            count += 1
        for key in list(procs):
            if key not in procs:        # stopped just now, because smaller numbers already outgrow the model
                continue
            proc, out, cmd = procs[key]
            if proc.poll() is None:
                continue
            procs.pop(key)
            out.close()
            text = open(out.name, encoding="utf-8", errors="replace").read()
            bad = [x for x in parse_results(text) if x["status"] == "FAILURE" and x["kind"] != "reach"]
            if proc.returncode == 0 or (proc.returncode == 10 and not bad):
                proved.append(key)
                texts.append((key, text, cmd))
            elif any(x["kind"] == "equivalence" for x in bad):
                found = result(10, text, cmd)
                break
            elif any(x["kind"] == "pyoverflow" for x in bad):
                x = next(x for x in bad if x["kind"] == "pyoverflow")
                v = to_number(trace_values(trace_for(text, x["id"])).get(var, "?"))
                if isinstance(v, int) and key[0] <= v <= key[1] and (overflow is None or abs(v) < abs(overflow[0])):
                    overflow = (v, result(10, text, cmd))
                    if v > 0:       # larger numbers outgrow the model too; check the ones below
                        queue = [(a, min(b, v - 1)) for a, b in queue if a < v]
                        for k in [k for k in procs if k[0] >= v]:
                            procs[k][0].kill()
                            procs[k][0].wait()
                            procs.pop(k)[1].close()
                        if key[0] < v:
                            queue.insert(0, (key[0], v - 1))
        time.sleep(0.1)
    for proc, out, _ in procs.values():
        proc.kill()
        proc.wait()
        out.close()
    run_ = result(0, "\n".join(t for _, t, _ in texts), texts[0][2]) if texts else None
    return {"found": found, "overflow": overflow, "proved": sorted(proved), "run": run_}


LOOP_RE = re.compile(r"^Loop (\S+):", re.M)


def list_loops(workdir, files):
    """Loop ids (function.n) of the whole program, from cbmc --show-loops."""
    exe = which("cbmc")
    if not exe:
        return []
    try:
        p = subprocess.run([exe, "--gcc", DATA_MODEL, *files, "--function", "main", "--show-loops"], cwd=workdir,
                           capture_output=True, text=True, env=tool_env(), timeout=120)
    except subprocess.TimeoutExpired:
        return []
    return LOOP_RE.findall(p.stdout)
