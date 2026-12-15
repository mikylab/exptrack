"""
exptrack/cli/inspect_cmds.py — Read-only inspection commands

ls, show, timeline, diff, compare, history, export, verify
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from .. import config as cfg
from ..core import get_db
from ..core.param_study import MISSING as _MISSING
from ..core.param_study import params_differ
from ..core.primary_metric import goal_for_key
from ..core.utils import is_user_param_key, json_dumps
from .formatting import (
    STATUS_C,
    STATUS_I,
    C,
    G,
    M,
    R,
    W,
    Y,
    bold,
    col,
    confirm,
    die,
    dim,
    fmt_dt,
    fmt_dur,
)

# How many artifacts `exptrack show` lists before summarising the rest. Lower
# than the export cap: a terminal has a screenful, not a page.
ARTIFACT_SHOW_LIMIT = 15


def _fmt_g(value, width: int = 10) -> str:
    """Right-aligned 4-sig-fig number, or a padded '--' when the value is None.

    A metric can carry a NULL value (a hand-edited or legacy DB — the normal
    log_metric path coerces via float()), and a `:.4g` format spec crashes on
    None. Mirrors the `--` the query/export layer already renders for None.
    """
    return f"{value:>{width}.4g}" if value is not None else f"{'--':>{width}}"


def _delta_is_better(key: str, delta: float) -> bool:
    """Whether a metric moving by *delta* is an improvement for *key*.

    One rule for every CLI delta: `compare` coloured green-when-bigger and
    `watch` hardcoded the opposite, so the same falling loss read as a
    regression on one surface and an improvement on the other. Green means
    better, not bigger.
    """
    return (delta < 0) if goal_for_key(key) == "min" else (delta > 0)


def _artifact_limit(args) -> int:
    """`--max-artifacts`, defaulting to the shared export cap when not given."""
    from ..core.queries import ARTIFACT_LIST_LIMIT
    n = getattr(args, "max_artifacts", None)
    return ARTIFACT_LIST_LIMIT if n is None else n


def _since_iso(spec: str) -> str:
    """``"7d"`` / ``"24h"`` / an ISO date → an ISO lower bound, or ``""``.

    Accepts the same ``Nd`` shape `clean --older-than` uses, plus ``Nh`` and a
    literal date, because "this week's runs" is one of the two ways a set is
    actually described and neither the CLI nor the dashboard could express it.
    """
    from datetime import datetime, timezone

    from ..core.utils import parse_age
    spec = (spec or "").strip()
    if not spec:
        return ""
    delta = parse_age(spec)
    if delta is not None:
        return (datetime.now(timezone.utc) - delta).isoformat()
    try:
        return datetime.fromisoformat(spec).isoformat()
    except ValueError:
        die(f"Invalid --since: '{spec}'. Use 7d, 24h, or a date like 2026-08-01.")


def _parse_param_filters(specs) -> list:
    """``["lr=0.01", "opt=adam"]`` → ``[("lr", "0.01"), ("opt", "adam")]``."""
    out = []
    for spec in specs:
        if "=" not in str(spec):
            die(f"Invalid --param: '{spec}'. Use --param key=value.")
        k, v = str(spec).split("=", 1)
        k = k.strip()
        if not k:
            die(f"Invalid --param: '{spec}'. Use --param key=value.")
        out.append((k, v.strip()))
    return out


def _param_keys(experiments) -> set:
    """Setting names on these runs, as the metric columns compare them."""
    from ..core.utils import is_user_param_key
    return {k.lstrip("-") for e in experiments for k in (e.get("params") or {})
            if is_user_param_key(k)}


def _metric_columns(metric_keys: list, experiments, n: int = 3) -> list:
    """The metrics `ls` shows as columns: ones that are not also a setting's
    name first. A logged `lr` is the scheduler's last value (`0.000`), and as a
    column headed LR it read as the learning rate the run was started with."""
    shadows = _param_keys(experiments)
    return sorted(metric_keys, key=lambda k: k in shadows)[:n]


def _metric_header(key: str, shadows: set) -> str:
    """A metric's column header; one that shares a setting's name says it was
    logged, so it is not read as the setting."""
    if key in shadows:
        return (key.upper()[:6] + " LOG")[:10]
    return key.upper()[:10]


_LS_NAME_MAX = 48


def _fit_name(name: str, width: int) -> str:
    """*name* in *width* columns; a longer one keeps its head and its tail
    (the id suffix and the last settings), eliding the middle."""
    if len(name) <= width:
        return name
    tail = width // 3
    return name[:width - tail - 1] + "…" + name[-tail:]


def cmd_ls(args):
    from ..core.queries import list_experiments
    conn = get_db()
    tag_filter = getattr(args, "tag", None) or ""
    status_filter = getattr(args, "status", None) or ""
    study_filter = getattr(args, "study", None) or ""
    script_filter = getattr(args, "script", None) or ""
    since = _since_iso(getattr(args, "since", "") or "")
    param_filters = _parse_param_filters(getattr(args, "param", None) or [])
    experiments = list_experiments(conn, limit=args.n, status=status_filter,
                                  tag=tag_filter, study=study_filter,
                                  script=script_filter, since=since,
                                  param_filters=param_filters)

    if not experiments:
        print(dim("No experiments found."), file=sys.stderr); return

    # JSON output mode
    if getattr(args, "json_output", False):
        out = []
        for exp in experiments:
            # Flatten metrics dict values for JSON
            metrics = {}
            for k, v in exp.get("metrics", {}).items():
                metrics[k] = v["value"] if isinstance(v, dict) else v
            out.append({
                "id": exp["id"], "name": exp["name"], "status": exp["status"],
                "created_at": exp["created_at"], "duration_s": exp["duration_s"],
                "git_branch": exp["git_branch"], "tags": exp.get("tags", []),
                "studies": exp.get("studies", []), "metrics": metrics,
                "params": exp.get("params", {}),
            })
        print(json_dumps(out, indent=2, default=str))
        return

    # Build dynamic metric columns from returned data
    metric_keys: list[str] = []
    for exp in experiments:
        for k in exp.get("metrics", {}):
            if k not in metric_keys:
                metric_keys.append(k)
    shown_m = _metric_columns(metric_keys, experiments)
    shadows = _param_keys(experiments)

    # Header
    # As wide as the longest name, up to the 40-char name budget plus its id:
    # a fixed 30 cut `12.11.26_train_modelresnet_lr0.03_23fd` to
    # `..._modelresnet_lr0`, dropping exactly the part that tells runs apart.
    name_w = max(4, min(_LS_NAME_MAX, max(len(e["name"] or "") for e in experiments)))
    cols =  [(6,"ID"),(name_w,"NAME"),(8,"STATUS"),(12,"STARTED"),(7,"TIME"),(10,"BRANCH")]
    cols += [(11, _metric_header(k, shadows)) for k in shown_m]
    hdr = "  ".join(bold(col(h.ljust(w), W)) for w, h in cols)
    print(); print(hdr); print(dim("-" * (sum(w for w, _ in cols) + 2 * (len(cols) - 1))))

    for exp in experiments:
        sc = STATUS_C.get(exp["status"], W)
        si = STATUS_I.get(exp["status"], "?")
        tags = exp.get("tags", [])
        m = exp.get("metrics", {})
        mvals = []
        for k in shown_m:
            if k in m:
                v = m[k]["value"] if isinstance(m[k], dict) else m[k]
                mvals.append(_fmt_g(v, 0).strip() if v is not None else dim("--"))
            else:
                mvals.append(dim("--"))

        vals = [
            col(exp["id"][:6], C),
            _fit_name(exp["name"] or "", name_w),
            col(f"{si} {exp['status']}", sc),
            fmt_dt(exp["created_at"]),
            fmt_dur(exp["duration_s"]),
            dim(exp["git_branch"] or "--"),
            *mvals,
        ]

        line = "  ".join(str(v).ljust(w) for v, (w, _) in zip(vals, cols))
        print(line)
        if tags:
            print("  " + dim("   tags: " + " ".join(f"#{t}" for t in tags)))
    print()
    from .tidy_cmds import print_nudge
    print_nudge(conn)


def cmd_show(args):
    from ..core.queries import get_experiment_detail
    conn = get_db()
    exp = get_experiment_detail(conn, args.id)
    if not exp:
        die(f"Not found: {args.id}")

    if getattr(args, "json_output", False):
        # Strip large git_diff from JSON output, keep diff_lines count
        out = dict(exp)
        out.pop("git_diff", None)
        print(json_dumps(out, indent=2, default=str))
        return

    print()
    print(bold(col(f"  {STATUS_I.get(exp['status'],'')} {exp['name']}", W)))
    print(dim(f"  id={exp['id']}  project={exp.get('project') or '--'}  status={exp['status']}"))
    print()

    def sec(t): print(bold(col(f"  -- {t} ", C)) + dim("-"*32))

    sec("Info")
    studies = exp.get("studies", [])
    stage_str = "--"
    if exp.get("stage") is not None:
        stage_str = str(exp["stage"])
        if exp.get("stage_name"):
            stage_str += f" ({exp['stage_name']})"
    for k, v in [("Created", fmt_dt(exp["created_at"])),
                 ("Duration", fmt_dur(exp["duration_s"])),
                 ("Script", exp.get("script") or "--"),
                 ("Command", exp.get("command") or "--"),
                 ("Branch", exp.get("git_branch") or "--"),
                 ("Commit", exp.get("git_commit") or "--"),
                 ("Diff lines", str(exp.get("diff_lines", 0)) + " lines"),
                 ("Host", exp.get("hostname") or "--"),
                 ("Python", exp.get("python_ver") or "--"),
                 ("Output dir", exp.get("output_dir") or "--"),
                 ("Notes", exp.get("notes") or "--"),
                 ("Tags", ", ".join(exp.get("tags", [])) or "--"),
                 ("Studies", ", ".join(studies) or "--"),
                 ("Stage", stage_str)]:
        print(f"    {col(k+':', Y):<22} {v}")
    pkgs = (exp.get("environment") or {}).get("packages") or {}
    if pkgs:
        print(f"    {col('Packages:', Y):<22} "
              + ", ".join(f"{k} {v}" for k, v in pkgs.items()))
    print()

    if exp.get("status") == "failed":
        _print_failure(exp, sec)
    _print_changed_since_previous(conn, exp, sec)

    params = exp.get("params", {})
    if params:
        sec("Params")
        for k, v in params.items():
            if is_user_param_key(k):
                print(f"    {col(k, M):<30} {v}")
        print()

    metrics = exp.get("metrics", [])
    if metrics:
        sec("Metrics")
        print(f"    {'KEY':<24} {'LAST':>10} {'MIN':>10} {'MAX':>10} {'STEPS':>6}")
        print(dim("    " + "-"*62))
        for m in metrics:
            print(f"    {col(m['key'], G):<32} {_fmt_g(m['last'])}"
                  f" {_fmt_g(m['min'])} {_fmt_g(m['max'])} {m['n']:>6}")
        print()

    artifacts = exp.get("artifacts", [])
    if artifacts:
        from ..core.queries import summarize_artifacts
        # A checkpoint-per-epoch run has thousands of these; printed flat they
        # push the params and metrics the command exists to show off-screen.
        limit = getattr(args, "max_artifacts", None)
        limit = ARTIFACT_SHOW_LIMIT if limit is None else limit
        s = summarize_artifacts(artifacts, limit)
        sec(f"Outputs ({s['total']})")
        if s["omitted"]:
            types = ", ".join(f"{n} {k}" for k, n in s["by_type"])
            print(f"    {dim(types)}")
            for d, n in s["by_dir"][:5]:
                print(f"    {dim(f'{n:>6} in {d}')}")
            print()
        for a in s["shown"]:
            exists = "[ok]" if Path(a["path"]).exists() else dim("[missing]")
            seq_info = ""
            if a.get("timeline_seq"):
                seq_info = dim(f"  @seq={a['timeline_seq']}")
            print(f"    {col(a['label'] or 'file', Y):<30} {a['path']}  {exists}{seq_info}")
        if s["omitted"]:
            print(dim(f"    … and {s['omitted']} more "
                      f"(--max-artifacts 0 to list them all)"))
        print()

    # Show timeline summary if --timeline flag
    if getattr(args, "timeline", False):
        _print_timeline(conn, exp["id"])


_FAILURE_TAIL_LINES = 6


def _print_changed_since_previous(conn, exp, sec):
    """What this run changed against the run it is compared with — the same
    line `exptrack run` prints when it ends and the dashboard's "vs previous"
    strip (`diff_runs` / `format_run_delta`), so it is still there to read
    after the terminal is gone."""
    from ..core.queries import diff_runs, format_run_delta, get_previous_run
    try:
        prev = get_previous_run(conn, exp["id"])
        line = format_run_delta(diff_runs(conn, prev["id"], exp["id"]), prev) if prev else ""
    except Exception:
        line = ""
    if not line:
        return
    sec("Changed since previous")
    print(f"    {line}")
    print()


def _print_failure(exp, sec):
    """Why a failed run failed, on its page: the last lines of the traceback
    (where the file + line and the message are), or the short error, or that
    it was stopped on purpose. It used to say only `status=failed` and leave
    the reason in stderr.log."""
    params = exp.get("params", {}) or {}
    tb = (exp.get("error") or "").rstrip()
    short = params.get("error")
    sec("Error")
    if params.get("_interrupted"):
        print(f"    {col('Interrupted (Ctrl-C)', Y)} — stopped on purpose, not a crash")
    elif tb:
        lines = tb.splitlines()
        if len(lines) > _FAILURE_TAIL_LINES:
            print(dim("    …"))
        for line in lines[-_FAILURE_TAIL_LINES:]:
            print(f"    {col(line, R)}")
    elif short:
        print(f"    {col(str(short), R)}")
    else:
        print(dim("    No error was recorded (killed, or marked failed by `stale`)"))
    out_dir = exp.get("output_dir")
    if out_dir and not params.get("_interrupted"):
        log = Path(out_dir) / "stderr.log"
        if log.exists():
            print(dim(f"    full output: {log}"))
    print()


def cmd_recap(args):
    """What you ran lately, per script — for whoever kept no notes."""
    from ..core.recap import build_recap, render_recap
    spec = getattr(args, "since", "") or "7d"
    since = _since_iso(spec)
    if not since:
        die(f"Can't read --since {spec!r}: use 7d, 24h or a date like 2026-08-01.")
    conn = get_db()
    rec = build_recap(conn, since)
    fmt = getattr(args, "format", "text")
    from ..core.utils import parse_age
    period = f"the last {spec}" if parse_age(spec) else f"runs since {spec}"
    text = (json_dumps(rec, indent=2, default=str) + "\n" if fmt == "json"
            else render_recap(rec, markdown=fmt == "markdown", period=period))
    out = getattr(args, "output", None)
    if out:
        if Path(out).exists() and not confirm(f"{out} exists. Overwrite? [y/N] ",
                                              getattr(args, "yes", False)):
            return
        Path(out).write_text(text, encoding="utf-8")
        print(col(f"Wrote {out}", G), file=sys.stderr)
    else:
        print(text, end="")


def cmd_timeline(args):
    """Show the execution timeline for an experiment."""
    conn = get_db()
    exp = conn.execute("SELECT id, name FROM experiments WHERE id LIKE ?",
                       (args.id + "%",)).fetchone()
    if not exp:
        die(f"Not found: {args.id}")
    print()
    print(bold(f"  Timeline: {exp['name']}"))
    _print_timeline(conn, exp["id"], verbose=not args.compact,
                    event_filter=args.type)


def _print_timeline(conn, exp_id, verbose=True, event_filter=None):
    """Print the execution timeline for an experiment."""
    where = "WHERE exp_id=?"
    params = [exp_id]
    if event_filter:
        where += " AND event_type=?"
        params.append(event_filter)

    rows = conn.execute(
        f"SELECT * FROM timeline {where} ORDER BY seq", params
    ).fetchall()

    if not rows:
        print(dim("  No timeline events recorded.")); return

    print(dim("  " + "-"*76))

    ICONS = {
        "cell_exec": col(">>", C),
        "var_set": col("=", M),
        "artifact": col("[]", G),
        "metric": col("#", Y),
        "observational": dim(".."),
    }

    # Track variable state as we walk the timeline
    var_state = {}

    for r in rows:
        seq = r["seq"]
        etype = r["event_type"]
        icon = ICONS.get(etype, " ")
        ts = fmt_dt(r["ts"])
        key = r["key"] or ""
        val_raw = r["value"]

        if etype == "cell_exec":
            try:
                info = json.loads(val_raw) if val_raw else {}
            except Exception:
                info = {}
            preview = info.get("source_preview", "")[:60]
            flags = []
            if info.get("code_is_new"): flags.append(col("NEW", G))
            if info.get("code_changed"): flags.append(col("EDITED", Y))
            if info.get("is_rerun"): flags.append(dim("rerun"))
            flag_str = " ".join(flags)
            print(f"\n  {icon} seq={seq:<4} {ts}  {col(key, C)}  {flag_str}")
            if verbose and preview:
                first_line = preview.splitlines()[0][:70] if preview else ""
                print(dim(f"             {first_line}"))
            if verbose and r["source_diff"]:
                try:
                    diff_data = json.loads(r["source_diff"])
                    for entry in diff_data[:10]:
                        op = entry.get("op", "=")
                        line = entry.get("line", "")
                        if op == "+":
                            print(col(f"             + {line[:70]}", G))
                        elif op == "-":
                            print(col(f"             - {line[:70]}", R))
                except (json.JSONDecodeError, TypeError):
                    pass

        elif etype == "observational":
            try:
                info = json.loads(val_raw) if val_raw else {}
            except Exception:
                info = {}
            preview = info.get("source_preview", "")[:60]
            first_line = preview.splitlines()[0][:70] if preview else ""
            print(dim(f"  {icon} seq={seq:<4} {ts}  {first_line}"))

        elif etype == "var_set":
            try:
                val = json.loads(val_raw) if val_raw else ""
            except Exception:
                val = val_raw
            prev_raw = r["prev_value"]
            var_state[key] = val

            val_str = str(val)[:50]
            if prev_raw:
                try:
                    prev = json.loads(prev_raw)
                except Exception:
                    prev = prev_raw
                print(f"  {icon} seq={seq:<4} {ts}  {col(key, M)} = {val_str}  {dim(f'(was: {str(prev)[:30]})')}")
            else:
                print(f"  {icon} seq={seq:<4} {ts}  {col(key, M)} = {val_str}")

        elif etype == "artifact":
            try:
                val = json.loads(val_raw) if val_raw else ""
            except Exception:
                val = val_raw
            print(f"  {icon} seq={seq:<4} {ts}  {col('artifact:', G)} {key}  -> {str(val)[:50]}")
            if verbose:
                ctx_vars = {k: v for k, v in var_state.items()
                            if not str(v).startswith("(") and k[0] != "_"}
                if ctx_vars:
                    ctx_str = ", ".join(f"{k}={str(v)[:15]}" for k, v in
                                        list(ctx_vars.items())[:6])
                    print(dim(f"             context: {ctx_str}"))

        elif etype == "metric":
            try:
                val = json.loads(val_raw) if val_raw else ""
            except Exception:
                val = val_raw
            print(f"  {icon} seq={seq:<4} {ts}  {col(key, Y)} = {val}")

    print()
    print(dim(f"  {len(rows)} events total"))
    print()


def cmd_diff(args):
    conn = get_db()
    from ..core.queries import find_experiment
    exp = find_experiment(conn, args.id, "name, git_diff, git_commit, git_branch")
    if not exp:
        die(f"Not found: {args.id}")
    from ..core.db import resolve_git_diff
    diff = resolve_git_diff(conn, exp["git_diff"])
    from ..core.db import DIFF_UNAVAILABLE, is_diff_sentinel
    from ..core.git import CAPTURE_FAILED, NO_COMMITS
    if getattr(args, "patch", False):
        # The raw diff and nothing else, so `exptrack diff <id> --patch >
        # run.patch && git apply run.patch` reproduces the run's working tree
        # on top of its commit. Anything that is not a diff is an error on
        # stderr, never text a later `git apply` would choke on.
        if not diff or is_diff_sentinel(diff) or diff.startswith("[compacted"):
            die(f"No patch for this run: {diff or 'no uncommitted changes were captured'}")
        body = (diff.rstrip("\n") + "\n").encode("utf-8")
        out = getattr(args, "output", None)
        if out:
            # Bytes, not text: Windows' text mode would write CRLF, and
            # PowerShell 5's `>` re-encodes to UTF-16 — either corrupts the
            # patch for `git apply`. `-o` is the redirect-proof path.
            Path(out).write_bytes(body)
            print(dim(f"Wrote {out}. Apply it with: git apply {out}"), file=sys.stderr)
        else:
            sys.stdout.flush()
            sys.stdout.buffer.write(body)
            sys.stdout.buffer.flush()
        return
    if diff == NO_COMMITS:
        print(col("  The repository had no commits yet when this run started.", Y))
        print(dim("  (Nothing to diff against — not a capture failure, and not a clean tree.)")); return
    if diff == CAPTURE_FAILED:
        print(col("  Uncommitted changes could not be captured for this run.", Y))
        print(dim("  (git diff failed at capture time — this is NOT the same as a clean tree.)")); return
    if diff == DIFF_UNAVAILABLE:
        print(col("  The stored diff for this run is no longer available.", Y))
        print(dim("  (The run references a deduplicated diff whose body is gone — "
                  "again, NOT the same as a clean tree.)")); return
    if not diff:
        print(dim("No uncommitted changes were captured for this run."))
        print(dim(f"  (All changes were committed at {exp['git_commit'] or '???'})")); return
    print(bold(f"\n  Uncommitted changes: {exp['name']}  [{exp['git_branch']}@{exp['git_commit']}]"))
    from ..core.git import commit_web_url
    from ..core.queries import _export_git_web
    url = commit_web_url(_export_git_web(), exp["git_commit"] or "")
    if url:
        print(dim(f"  {url}"))
    print(dim("  exptrack diff <id> --patch -o run.patch  writes a file `git apply` takes") + "\n")
    if diff.startswith("[compacted"):
        print(col(f"  {diff}", Y))
        print(dim(f"  To recover: git diff {exp['git_commit']}~1 {exp['git_commit']}"))
        print(); return
    for line in diff.splitlines():
        if   line.startswith("+") and not line.startswith("+++"): print(col(line, G))
        elif line.startswith("-") and not line.startswith("---"): print(col(line, R))
        elif line.startswith("@@"):                               print(col(line, C))
        elif line.startswith(("diff ", "index ")):               print(dim(line))
        else:                                                      print(line)
    print()


def _compare_many(conn, ids):
    """N-way comparison: one column per run, params and metrics as rows.

    Only *varying* params are shown — with five runs the constant ones fill the
    screen with the context you already know. Metric rows mark the best value
    per row using the shared polarity rule, so "green means better" holds here
    too.

    Built on ``get_multi_compare``, the same payload the dashboard's Multi
    Compare renders, so the two surfaces cannot answer "how do these N runs
    differ" differently — and so the CLI reports alias merges, which its own
    assembly of this table did not.
    """
    from ..core.queries import (
        get_multi_compare,
        resolve_experiment_rows,
        varying_param_keys,
    )

    rows = resolve_experiment_rows(conn, ids, "id, name")
    known = {r["id"] for r in rows}
    for raw in ids:
        if not any(rid.startswith(raw) or rid == raw for rid in known):
            die(f"Not found: {raw}")

    exps = get_multi_compare(conn, [r["id"] for r in rows])
    resolved = [e["id"] for e in exps]
    names = [e["name"] for e in exps]
    params_by_exp = {e["id"]: e["params"] for e in exps}
    metrics = {e["id"]: e["metrics"] for e in exps}
    varying = varying_param_keys(exps)
    metric_keys = sorted({k for m in metrics.values() for k in m})
    merged = {}
    for e in exps:
        for canon, spellings in (e.get("merged_metric_keys") or {}).items():
            merged.setdefault(canon, set()).update(spellings)

    w = 18
    print()
    print("  " + "".ljust(22) + "".join(bold(col(n[:16].ljust(w), C)) for n in names))
    print(dim("  " + "-" * (22 + w * len(resolved))))

    # The script is the first thing that differs in a model bake-off and is not
    # a param, so it would otherwise not appear at all — leaving a table that
    # says two runs differ only in `lr` when they ran different models.
    scripts = [e["script"] for e in exps]
    if len({s for s in scripts}) > 1:
        print(bold(col("  Script", C)))
        cells = [Path(sc).name[:16].ljust(w) if sc else dim("--").ljust(w)
                 for sc in scripts]
        print(f"  {'script':<22}" + "".join(cells))
        print()

    if varying:
        print(bold(col("  Params (varying only)", Y)))
        for k in varying:
            cells = []
            for e in resolved:
                v = params_by_exp.get(e, {}).get(k)
                cells.append((dim("--") if v is None else str(v))[:16].ljust(w))
            print(f"  {k[:20]:<22}" + "".join(cells))
        print()
    else:
        print(dim("  No parameters vary across these runs."))
        print()

    if metric_keys:
        print(bold(col("  Metrics (last)", G)))
        for k in metric_keys:
            vals = [metrics[e].get(k) for e in resolved]
            nums = [v for v in vals if isinstance(v, (int, float))]
            best = None
            if len(nums) > 1 and min(nums) != max(nums):
                best = min(nums) if goal_for_key(k) == "min" else max(nums)
            cells = []
            for v in vals:
                if v is None:
                    cells.append(dim("--").ljust(w))
                    continue
                text = f"{v:.4g}"
                cells.append(col(text.ljust(w), G) if v == best else text.ljust(w))
            print(f"  {k[:20]:<22}" + "".join(cells))
        # A merge the user cannot see is indistinguishable from a metric that
        # was silently dropped — the rule metric_alias states, which only the
        # dashboard was keeping.
        for canon, spellings in sorted(merged.items()):
            others = sorted(s for s in spellings if s != canon)
            if others:
                print(dim(f"  {canon}: merged from {', '.join(others)}"))
        print()
    else:
        print(dim("  No metrics logged on these runs."))
        print()


def cmd_vs_reference(args):
    """Every run in the set measured against the pinned reference.

    The shape cross-model evaluation usually wants and the one surface the
    reference feature never had: `exptrack reference` pins the run everything
    is measured against, but the only way to *read* that comparison was one run
    at a time, on the dashboard's vs-reference strip.
    """
    from ..core import reference as ref
    from ..core.queries import get_latest_metrics, get_latest_metrics_batch, list_experiments

    conn = get_db()
    r = ref.resolve(conn)
    if not r:
        die("No reference pinned. Set one with `exptrack reference <id>`.")
    if r.get("stale"):
        # Stated, never silently absent — the whole point of the stale marker.
        die(f"The pinned reference is unavailable ({r['stale']}): {r['id'][:8]}. "
            f"Restore it, or pin another with `exptrack reference <id>`.")

    ids = getattr(args, "ids", None) or []
    if ids:
        rows = [_find_run_or_die(conn, i) for i in ids]
    else:
        rows = list_experiments(conn, limit=args.n,
                                script=getattr(args, "script", "") or "",
                                study=getattr(args, "study", "") or "")
    base = get_latest_metrics(conn, r["id"])
    keys = sorted(base)
    if not keys:
        die(f"The reference '{r['name']}' logged no metrics to compare against.")

    where = "this project" if r.get("source") == "project" else f"study '{r.get('study')}'"
    print()
    print(bold(col(f"  vs reference: {r['name']}  ({where})", W)))
    print(dim("  " + "-" * 76))
    header = "  " + "NAME".ljust(34) + "".join(k[:12].rjust(14) for k in keys[:4])
    print(bold(col(header, W)))

    others = [row for row in rows if row["id"] != r["id"]]
    latest = get_latest_metrics_batch(conn, [row["id"] for row in others])
    for row in others:
        mine = latest.get(row["id"], {})
        cells = []
        for k in keys[:4]:
            v, b = mine.get(k), base.get(k)
            if v is None or b is None:
                cells.append(dim("--").rjust(14))
                continue
            d = v - b
            if not d:
                cells.append("=".rjust(14))
                continue
            text = f"{'+' if d > 0 else ''}{d:.4g}"
            cells.append(col(text.rjust(14), G if _delta_is_better(k, d) else R))
        print("  " + row["name"][:32].ljust(34) + "".join(cells))
    if len(keys) > 4:
        print()
        print(dim(f"  Showing 4 of {len(keys)} metrics the reference logged."))
    print()


def _find_run_or_die(conn, prefix):
    from ..core.queries import AmbiguousPrefixError, find_experiment
    try:
        row = find_experiment(conn, prefix, columns="id, name")
    except AmbiguousPrefixError as e:
        die(str(e))
    if not row:
        die(f"Not found: {prefix}")
    return row


def cmd_top(args):
    """Rank the project's runs by their primary metric.

    The whole ranking layer (top_runs / best_so_far / pareto_front) was
    dashboard-only, so the SLURM and SSH audience — the people most likely to
    have a hundred runs and no browser — had no way to ask "which run won".
    """
    from ..core.leaderboard import top_runs
    from ..core.queries import list_experiments

    conn = get_db()
    rows = list_experiments(conn, limit=args.n, script=getattr(args, "script", "") or "",
                            study=getattr(args, "study", "") or "")
    if not rows:
        print(dim("No experiments found.")); return

    result = top_runs(conn, [r["id"] for r in rows],
                      limit=args.limit,
                      rank_by="best" if getattr(args, "best", False) else "final",
                      include_running=getattr(args, "include_running", False),
                      include_failed=not getattr(args, "exclude_failed", False))
    metric = result.get("metric") or {}
    key, goal, source = metric.get("key"), metric.get("goal"), metric.get("source")
    if not key:
        print(dim("No metric to rank by — log one, or set "
                  "`exptrack primary-metric <key>`.")); return

    how = f" ({source})" if source else ""
    if not getattr(args, "per_run", False) and _print_top_configs(conn, rows, args, how):
        return
    print()
    print(bold(col(f"  Ranked by {key} — {goal}imize{how}", W)))
    print(dim("  " + "-" * 74))
    for i, r in enumerate(result.get("runs", []), 1):
        val = r.get("value")
        cfg = ", ".join(f"{k}={v}" for k, v in list((r.get("params") or {}).items())[:3])
        print(f"  {i:>2}. {col(r['id'][:6], C)}  {_fmt_g(val)}  "
              f"{r['name'][:34]:<36}{dim(cfg[:40])}")
    unscored = result.get("unscored") or []
    if unscored:
        # Counted separately, never dropped to make the list look complete.
        print()
        print(dim(f"  {len(unscored)} run(s) never logged {key} and are not ranked."))
    print()


def _print_top_configs(conn, rows, args, how: str) -> bool:
    """`top` with seeds averaged: one line per configuration, mean ± spread
    over its seeds. Prints nothing and returns False when no configuration ran
    more than once, so a set without repeats keeps the per-run list."""
    from ..core.leaderboard import top_configs
    res = top_configs(conn, [r["id"] for r in rows], limit=args.limit,
                      rank_by="best" if getattr(args, "best", False) else "final",
                      include_running=getattr(args, "include_running", False),
                      include_failed=not getattr(args, "exclude_failed", False))
    if not res["has_repeats"]:
        return False
    key, goal = res["metric"]["key"], res["metric"]["goal"]
    print()
    print(bold(col(f"  Ranked by {key} — {goal}imize{how}, repeats averaged", W)))
    print(dim("  " + "-" * 74))
    shown = [repr(sorted(c["params"].items())) for c in res["configs"]]
    for i, c in enumerate(res["configs"], 1):
        spread = f"{_fmt_g(c['mean']).strip()} ± {_fmt_g(c['std']).strip()}" if c["n"] > 1 \
            else _fmt_g(c["mean"]).strip()
        reps = (f"{c['n']} {'seeds' if c.get('seeded') else 'runs'}" if c["n"] > 1
                else "1 run")
        cfg = ", ".join(f"{k}={v}" for k, v in list(c["params"].items())[:3]) or "--"
        if shown.count(shown[i - 1]) > 1:
            # Same settings as another line: kept apart because the code or
            # the data differs, which is the point of keeping them apart.
            cfg = "(other code/data) " + cfg
        print(f"  {i:>2}. {spread:<20} {dim(reps):<18} {cfg[:34]:<36}"
              f"{dim('best ' + c['best_id'][:6])}")
    if res["n_configs"] > len(res["configs"]):
        print(dim(f"  … {res['n_configs'] - len(res['configs'])} more configurations (-l N)"))
    if res["unscored"]:
        print(dim(f"  {res['unscored']} run(s) never logged {key} and are not ranked."))
    print(dim("  --per-run lists each run instead."))
    print()
    return True


def _compare_document(conn, ids, fmt: str, basis: str):
    """`compare --format markdown|html`: the document the dashboard's Copy makes.

    Same payload (`get_multi_compare` + `varying_param_keys`) and the same
    renderer as the dashboard's Compare Copy/Export, so a comparison pasted
    from the terminal and one pasted from the browser are the same tables.
    """
    from ..core.export_render import (
        format_comparison_markdown,
        html_document,
        markdown_to_html,
    )
    from ..core.queries import get_multi_compare, resolve_experiment_rows, varying_param_keys

    rows = resolve_experiment_rows(conn, ids, "id, name")
    known = [r["id"] for r in rows]
    for raw in ids:
        if not any(rid.startswith(raw) for rid in known):
            die(f"Not found: {raw}")
    # In the order asked for, as the dashboard lays its columns out.
    order = {rid: next(i for i, raw in enumerate(ids) if rid.startswith(raw)) for rid in known}
    exps = sorted(get_multi_compare(conn, known, rank_by=basis),
                  key=lambda e: order.get(e["id"], len(ids)))
    from ..core.queries import compare_run_code
    code = compare_run_code(conn, exps[0]["id"], exps[1]["id"]) if len(exps) == 2 else None
    md = format_comparison_markdown(exps, varying_param_keys(exps), basis, code=code)
    if fmt == "html":
        print(html_document(f"Comparison of {len(exps)} runs", markdown_to_html(md)), end="")
    else:
        print(md, end="")


def cmd_compare(args):
    from ..core.queries import get_experiment_detail, get_latest_metrics, get_vars_at_seq
    conn = get_db()

    seq1 = getattr(args, "seq1", None)
    seq2 = getattr(args, "seq2", None)

    if seq1 is not None and seq2 is not None:
        _compare_within(conn, args.id1, int(seq1), int(seq2))
        return

    extra = [i for i in (getattr(args, "ids", None) or []) if i]
    fmt = getattr(args, "format", "table") or "table"
    if fmt != "table":
        if not args.id2:
            die("A comparison needs at least two experiment IDs.")
        _compare_document(conn, [args.id1, args.id2, *extra], fmt,
                          "best" if getattr(args, "best", False) else "final")
        return
    if extra:
        # Three or more runs is the shape a sweep or a model bake-off actually
        # has; the pairwise-only form meant the terminal could never answer
        # "how do these five compare", which the dashboard has done since 1.1.
        _compare_many(conn, [args.id1, args.id2, *extra])
        return

    e1 = get_experiment_detail(conn, args.id1)
    e2 = get_experiment_detail(conn, args.id2)
    if not e1: die(f"Not found: {args.id1}")
    if not e2: die(f"Not found: {args.id2}")

    p1, p2 = e1["params"], e2["params"]
    m1 = get_latest_metrics(conn, e1["id"])
    m2 = get_latest_metrics(conn, e2["id"])

    print()
    print(f"  {'':26} {bold(col(e1['name'][:26], C)):<36} {bold(col(e2['name'][:26], M))}")
    print(dim("  " + "-" * 82))

    if p1 or p2:
        print(bold(col("  Params", Y)))
        for k in sorted(set(p1) | set(p2)):
            if not is_user_param_key(k):
                continue
            v1 = str(p1.get(k, dim("--")))
            v2 = str(p2.get(k, dim("--")))
            # Normalized equality (the rule param_study groups by), so `0.01`
            # captured as a float and as a string is one setting, not a diff.
            differs = params_differ(p1.get(k, _MISSING), p2.get(k, _MISSING))
            marker = col("  < differs", Y) if differs else ""
            print(f"  {k:<26} {v1:<30} {v2:<30}{marker}")
        print()

    v1 = get_vars_at_seq(conn, e1["id"])
    v2 = get_vars_at_seq(conn, e2["id"])
    if v1 or v2:
        print(bold(col("  Variables (final state)", M)))
        for k in sorted(set(v1) | set(v2)):
            sv1 = str(v1.get(k, dim("--")))[:30]
            sv2 = str(v2.get(k, dim("--")))[:30]
            marker = col("  < differs", Y) if v1.get(k) != v2.get(k) else ""
            print(f"  {k:<26} {sv1:<30} {sv2:<30}{marker}")
        print()

    if m1 or m2:
        print(bold(col("  Metrics (last)", G)))
        for k in sorted(set(m1) | set(m2)):
            sv1 = f"{m1[k]:.4g}" if m1.get(k) is not None else dim("--")
            sv2 = f"{m2[k]:.4g}" if m2.get(k) is not None else dim("--")
            marker = ""
            if m1.get(k) is not None and m2.get(k) is not None:
                d = m2[k] - m1[k]          # movement from the first run to the second
                if d:
                    # Green means *better*, not bigger: a loss falling 0.9 -> 0.5
                    # is an improvement and must not render red.
                    better = _delta_is_better(k, d)
                    marker = col(f"  {'+' if d > 0 else '-'}{abs(d):.3g}",
                                 G if better else R)
            print(f"  {k:<26} {sv1:<30} {sv2:<30}{marker}")
        print()


def _compare_within(conn, exp_id_prefix, seq1, seq2):
    """Compare variable state, metrics, and artifacts at two timeline points."""
    from ..core.queries import find_experiment, get_timeline_events, get_vars_at_seq
    exp = find_experiment(conn, exp_id_prefix, "id, name")
    if not exp:
        die(f"Not found: {exp_id_prefix}")

    eid = exp["id"]
    lo, hi = min(seq1, seq2), max(seq1, seq2)
    v1 = get_vars_at_seq(conn, eid, seq=lo)
    v2 = get_vars_at_seq(conn, eid, seq=hi)

    print()
    print(bold(f"  Within-experiment comparison: {exp['name']}"))
    print(f"  {'':26} {bold(col('Point A (#' + str(lo) + ')', C)):<36} {bold(col('Point B (#' + str(hi) + ')', M))}")
    print(dim("  " + "-" * 82))

    for s, label in [(lo, C), (hi, M)]:
        row = conn.execute(
            "SELECT event_type, key, value FROM timeline WHERE exp_id=? AND seq=?",
            (eid, s)).fetchone()
        if row:
            try:
                info = json.loads(row["value"]) if row["value"] else {}
            except (json.JSONDecodeError, TypeError):
                info = {}
            if isinstance(info, dict):
                preview = info.get("source_preview", row["key"] or "")[:50]
            else:
                preview = str(info)[:50]
            print(f"  {col(f'#{s}', label)}: {row['event_type']} - {preview}")
    print()

    # Variables comparison
    all_keys = sorted(set(v1) | set(v2))
    changed_count = sum(1 for k in all_keys if v1.get(k) != v2.get(k))
    if all_keys:
        print(bold(col("  Variables", M)) + dim(f"  ({changed_count} changed / {len(all_keys)} total)"))
        for k in all_keys:
            sv1 = str(v1.get(k, dim("--")))[:30]
            sv2 = str(v2.get(k, dim("--")))[:30]
            if v1.get(k) != v2.get(k):
                # Show delta for numeric values
                delta = ""
                try:
                    n1, n2 = float(v1[k]), float(v2[k])
                    d = n2 - n1
                    delta = col(f"  {'+'if d>0 else ''}{d:.4g}", G if d < 0 else R)
                except (ValueError, TypeError, KeyError):
                    delta = col("  < changed", Y)
                print(f"  {col(k, Y):<34} {sv1:<30} {sv2:<30}{delta}")
            else:
                print(dim(f"  {k:<26} {sv1:<30} {sv2:<30}"))
        print()
    else:
        print(dim("  No variable state recorded at these points."))
        print()

    # Metrics between the two points
    events = get_timeline_events(conn, eid)
    metric_events = [e for e in events if e["event_type"] == "metric" and lo <= e["seq"] <= hi]
    if metric_events:
        print(bold(col(f"  Metrics between #{lo} and #{hi}", G)) + dim(f"  ({len(metric_events)} logged)"))
        for me in metric_events:
            val = me["value"]
            val_str = f"{val:.4g}" if isinstance(val, (int, float)) else str(val)[:30]
            print(f"  {me['key']:<26} {val_str:<30} " + dim(f"@#{me['seq']}"))
        print()

    # Artifacts between the two points
    artifact_events = [e for e in events if e["event_type"] == "artifact" and lo <= e["seq"] <= hi]
    if artifact_events:
        print(bold(col(f"  Artifacts between #{lo} and #{hi}", C)) + dim(f"  ({len(artifact_events)})"))
        for ae in artifact_events:
            print(f"  {ae['key']:<26} " + dim(f"@#{ae['seq']}"))
        print()


def cmd_history(args):
    """Show notebook cell snapshot history for an experiment.

    Reads from .exptrack/notebook_history/ snapshot files when available,
    falls back to reconstructing from the database timeline.
    """
    root = cfg.project_root()
    conf = cfg.load()
    hist_root = root / conf.get("notebook_history_dir", ".exptrack/notebook_history")

    nb = args.notebook
    exp_id = args.id or ""
    if not nb:
        _list_history_notebooks(hist_root)
        return

    # Try snapshot files first
    nb_dir = hist_root / nb
    files = sorted(nb_dir.glob("*.json")) if nb_dir.exists() else []
    if exp_id:
        files = [f for f in files if _snap_exp_id(f).startswith(exp_id)]

    if files:
        _history_from_snapshots(files, nb, exp_id)
    elif exp_id:
        _history_from_db(nb, exp_id)
    else:
        print(dim("  Hint: provide an experiment ID to reconstruct from DB"),
              file=sys.stderr)
        die(f"No history found for notebook '{nb}'")


def _list_history_notebooks(hist_root):
    """`exptrack history` on its own: which notebooks there is history for,
    rather than an argparse error about a missing argument."""
    names = sorted(d.name for d in hist_root.iterdir() if d.is_dir()) \
        if hist_root.is_dir() else []
    if not names:
        print(dim("  No notebook history yet. It is recorded for notebooks "
                  "tracked with %load_ext exptrack."))
        return
    print()
    print(bold("  Notebooks with history"))
    for n in names:
        print(f"    {n}")
    print()
    print(dim("  exptrack history <notebook> [id]"))


def _history_from_snapshots(files, nb, exp_id):
    """Display history from snapshot files."""
    print()
    print(bold(f"  Notebook history: {nb}") + (f"  (exp {exp_id[:6]})" if exp_id else ""))
    print(dim("  " + "-"*70))

    for f in files:
        try:
            snap = json.loads(f.read_text())
        except Exception as e:
            print(f"[exptrack] warning: could not read snapshot {f}: {e}", file=sys.stderr)
            continue
        _print_history_entry(snap)
    print()


def _history_from_db(nb, exp_id):
    """Reconstruct history from DB timeline when snapshot files are unavailable."""
    conn = get_db()

    # Find the experiment
    from ..core.queries import find_experiment as _find
    exp = _find(conn, exp_id, "id")
    if not exp:
        die(f"Experiment not found: {exp_id}")

    full_id = exp["id"]

    # Get cell_exec events
    cell_events = conn.execute(
        "SELECT seq, event_type, cell_hash, cell_pos, key, value, source_diff, ts "
        "FROM timeline WHERE exp_id=? AND event_type IN ('cell_exec', 'observational') "
        "ORDER BY seq",
        (full_id,)
    ).fetchall()

    if not cell_events:
        print(dim("No timeline events found for this experiment.")); return

    # Get all var_set events for this experiment
    var_events = conn.execute(
        "SELECT cell_hash, cell_pos, key, value, prev_value "
        "FROM timeline WHERE exp_id=? AND event_type='var_set' ORDER BY seq",
        (full_id,)
    ).fetchall()

    # Group var events by (cell_hash, cell_pos)
    var_by_cell = {}
    for v in var_events:
        k = (v["cell_hash"], v["cell_pos"])
        var_by_cell.setdefault(k, []).append(v)

    print()
    print(bold(f"  Notebook history: {nb}") + f"  (exp {exp_id[:6]}, from DB)")
    print(dim("  " + "-"*70))

    for ev in cell_events:
        cell_key = (ev["cell_hash"], ev["cell_pos"])
        vars_for_cell = var_by_cell.get(cell_key, [])

        # Parse cell_exec value JSON
        val = {}
        if ev["value"]:
            try:
                val = json.loads(ev["value"])
            except (json.JSONDecodeError, TypeError):
                pass

        # Parse source_diff
        source_diff = None
        if ev["source_diff"]:
            try:
                source_diff = json.loads(ev["source_diff"])
            except (json.JSONDecodeError, TypeError):
                pass

        new_vars = {v["key"]: v["value"] for v in vars_for_cell if not v["prev_value"]}
        changed_vars = {v["key"]: {"from": v["prev_value"], "to": v["value"]}
                        for v in vars_for_cell if v["prev_value"]}

        snap = {
            "exec_num": ev["cell_pos"],
            "ts": ev["ts"],
            "exp_id": full_id,
            "source_diff": source_diff,
            "new_vars": new_vars,
            "changed_vars": changed_vars,
            "output": val.get("output_preview"),
        }
        _print_history_entry(snap)
    print()


def _print_history_entry(snap):
    """Print a single history entry (works for both snapshot and DB sources)."""
    changed = bool(snap.get("source_diff")) or bool(snap.get("changed_vars"))
    icon = "*" if changed else "."
    ts   = fmt_dt(snap.get("ts", ""))
    ex   = snap.get("exec_num", "?")

    print(f"\n  {icon} exec #{ex:<4} {ts}  exp={snap.get('exp_id','?')[:6]}")

    cv = snap.get("changed_vars", {})
    nv = snap.get("new_vars", {})
    if nv:
        print(col("    New vars:", G))
        for k, v in list(nv.items())[:8]:
            print(f"      {k} = {v}")
    if cv:
        print(col("    Changed vars:", Y))
        for k, d in list(cv.items())[:8]:
            if isinstance(d, dict):
                print(f"      {k}: {d.get('from')} -> {d.get('to')}")
            else:
                print(f"      {k}: {d}")

    diff = snap.get("source_diff")
    if diff:
        if isinstance(diff, list):
            print(col("    Cell diff:", C))
            for entry in diff[:20]:
                op, line = entry.get("op","="), entry.get("line","")
                if op == "+": print(col(f"      + {line}", G))
                elif op == "-": print(col(f"      - {line}", R))
                elif op == "summary": print(dim(f"      {line}"))
        elif isinstance(diff, str) and diff.startswith("[compacted"):
            print(dim(f"    Cell diff: {diff}"))

    out = snap.get("output")
    if out and str(out).strip():
        lines = str(out).strip().splitlines()[:4]
        print(dim(f"    Output: {' | '.join(lines)[:120]}"))


def _snap_exp_id(f: Path) -> str:
    try:
        return json.loads(f.read_text()).get("exp_id", "")
    except Exception as e:
        print(f"[exptrack] warning: could not read snapshot {f}: {e}", file=sys.stderr)
        return ""


def cmd_watch(args):
    """Watch a running experiment for live metric updates."""
    import time

    from ..core.queries import find_experiment, get_latest_metrics
    conn = get_db()
    exp = find_experiment(conn, args.id, "id, name, status")
    if not exp:
        die(f"Not found: {args.id}")

    interval = getattr(args, "interval", 5)
    exp_id = exp["id"]
    prev_metrics: dict = {}
    print(bold(f"  Watching: {exp['name']}") + dim(f"  (every {interval}s, Ctrl+C to stop)"),
          file=sys.stderr)
    print(file=sys.stderr)

    try:
        while True:
            # Reconnect each loop to see latest data
            conn = get_db()
            row = conn.execute(
                "SELECT status, duration_s FROM experiments WHERE id=?", (exp_id,)
            ).fetchone()
            if not row:
                print(col("Experiment was deleted.", R), file=sys.stderr); break

            status = row["status"]
            metrics = get_latest_metrics(conn, exp_id)

            # Show updates
            new_keys = set(metrics) - set(prev_metrics)
            changed_keys = {k for k in metrics if k in prev_metrics and metrics[k] != prev_metrics[k]}

            if new_keys or changed_keys:
                from datetime import datetime as _dt
                ts = _dt.now().strftime("%H:%M:%S")
                for k in sorted(new_keys | changed_keys):
                    v = metrics[k]
                    if k in changed_keys:
                        delta = v - prev_metrics[k]
                        sign = "+" if delta >= 0 else ""
                        # Polarity-aware, like every other delta surface: this
                        # hardcoded lower-is-better, so a rising accuracy
                        # watched live rendered as the warning colour.
                        better = _delta_is_better(k, delta)
                        delta_str = "  " + col(f"({sign}{delta:.4g})", G if better else Y)
                    else:
                        delta_str = dim("  (new)")
                    print(f"  {dim(ts)}  {col(k, M):<30} {v:.6g}{delta_str}")

            prev_metrics = dict(metrics)

            if status in ("done", "failed"):
                sc = STATUS_C.get(status, W)
                dur = row["duration_s"]
                dur_str = fmt_dur(dur) if dur else "--"
                print(file=sys.stderr)
                print(col(f"  Experiment {status} ({dur_str})", sc), file=sys.stderr)
                break

            time.sleep(interval)
    except KeyboardInterrupt:
        print(dim("\n  Stopped watching."), file=sys.stderr)


def cmd_export(args):
    """Export experiment data: exptrack export <id> [--format json|markdown|text|html|csv|tsv|params|params-flags|params-json] [-o FILE]"""
    out_path = getattr(args, "output", None)
    if out_path:
        import contextlib
        try:
            fh = open(out_path, "w", encoding="utf-8", newline="")
        except OSError as e:
            die(f"Cannot write {out_path}: {e}")
        with fh, contextlib.redirect_stdout(fh):
            _cmd_export(args)
        print(dim(f"Wrote {out_path}"), file=sys.stderr)
        return
    _cmd_export(args)


def _cmd_export(args):
    from ..core.export_render import READABLE_FORMATS, render_runs
    from ..core.queries import (
        PARAMS_EXPORT_FORMATS,
        format_export_csv,
        format_export_params,
        get_export_data,
    )
    conn = get_db()
    fmt = getattr(args, "format", "json")
    export_all = getattr(args, "export_all", False)
    full = getattr(args, "full", False)

    skip = _export_skip(getattr(args, "skip", None))

    if export_all or (fmt in ("csv", "tsv") and not args.id):
        _export_batch(conn, fmt, export_all, getattr(args, "id", None),
                      _artifact_limit(args), full,
                      summary_only=bool(getattr(args, "summary_only", False)),
                      skip=skip)
        return

    if not args.id:
        die("Error: experiment ID required (or use --all for batch export)")

    data = get_export_data(conn, args.id, full=full,
                           artifact_limit=_artifact_limit(args))
    if not data:
        die(f"Not found: {args.id}")

    if fmt in READABLE_FORMATS:
        print(render_runs([data], fmt, _artifact_limit(args), skip=skip), end="")
    elif fmt in ("csv", "tsv"):
        delimiter = "\t" if fmt == "tsv" else ","
        print(format_export_csv([data], delimiter=delimiter), end="")
    elif fmt in PARAMS_EXPORT_FORMATS:
        print(format_export_params(data, style=PARAMS_EXPORT_FORMATS[fmt]))
    else:
        print(json_dumps(data, indent=2, default=str))


def _export_skip(raw: str | None) -> frozenset[str]:
    """`--skip a,b` as section ids; a typo stops the export and names the valid
    ones, rather than silently printing a section the user asked to drop."""
    from ..core.export_render import EXPORT_SECTIONS, parse_skip
    if not raw:
        return frozenset()
    unknown = [p.strip() for p in raw.split(",")
               if p.strip() and p.strip().lower() not in EXPORT_SECTIONS]
    if unknown:
        die(f"Unknown section(s) for --skip: {', '.join(unknown)}. "
            f"Valid: {', '.join(EXPORT_SECTIONS)}")
    return parse_skip(raw)


def _export_batch(conn, fmt, export_all, exp_id_prefix, artifact_limit=None,
                  full=False, summary_only=False, skip=None):
    """Export one or all experiments in CSV/TSV/JSON/markdown/params batch format."""
    from ..core.export_render import READABLE_FORMATS, render_runs
    from ..core.queries import (
        ARTIFACT_LIST_LIMIT,
        PARAMS_EXPORT_FORMATS,
        format_export_csv,
        format_export_params,
        get_batch_export_data,
    )

    exp_ids = None
    if not export_all and exp_id_prefix:
        rows = conn.execute(
            "SELECT id FROM experiments WHERE id LIKE ? ORDER BY created_at DESC",
            (exp_id_prefix + "%",)
        ).fetchall()
        exp_ids = [r["id"] for r in rows]
    elif not export_all:
        die("Error: provide experiment ID or use --all")

    limit = ARTIFACT_LIST_LIMIT if artifact_limit is None else artifact_limit
    batch = get_batch_export_data(conn, exp_ids=exp_ids, export_all=export_all,
                                  full=full, artifact_limit=limit)
    if not batch:
        print(dim("No experiments found."), file=sys.stderr); return

    if fmt in ("csv", "tsv"):
        delimiter = "\t" if fmt == "tsv" else ","
        print(format_export_csv(batch, delimiter=delimiter), end="")
    elif fmt in READABLE_FORMATS:
        from ..core.export_render import build_runs_summary
        summary = build_runs_summary(conn, batch) if len(batch) > 1 else None
        print(render_runs(batch, fmt, limit, summary=summary, summary_only=summary_only,
                          skip=skip), end="")
    elif fmt in PARAMS_EXPORT_FORMATS:
        style = PARAMS_EXPORT_FORMATS[fmt]
        if style == "json":
            # Keep valid JSON: an array of {id, name, params} objects.
            out = [{"id": d["id"], "name": d["name"], "params": d.get("params", {})}
                   for d in batch]
            print(json_dumps(out, indent=2, default=str))
        else:
            for i, data in enumerate(batch):
                if i > 0:
                    print()
                print(f"# {data['id'][:8]}  {data['name']}")
                print(format_export_params(data, style=style))
    else:
        print(json_dumps(batch, indent=2, default=str))


def cmd_verify(args):
    """Verify artifact file integrity against stored content hashes.

    Reports each artifact as: ok, missing, modified, or no-hash (legacy).
    With --backfill, computes hashes for legacy artifacts whose files exist.
    With --dry-run, lists artifacts and their status without computing hashes.
    """
    conn = get_db()

    where = ""
    params_q: list = []
    if getattr(args, "id", None):
        where = "AND a.exp_id LIKE ?"
        params_q.append(args.id + "%")

    rows = conn.execute(f"""
        SELECT a.id, a.exp_id, a.label, a.path, a.content_hash, a.size_bytes,
               e.name
        FROM artifacts a
        JOIN experiments e ON a.exp_id = e.id
        WHERE a.path IS NOT NULL {where}
        ORDER BY e.created_at DESC, a.id
    """, params_q).fetchall()

    if not rows:
        print(dim("No artifacts found.")); return

    dry_run = getattr(args, "dry_run", False)
    backfill = getattr(args, "backfill", False)

    if dry_run:
        _verify_dry_run(rows)
        return

    from .. import config as _cfg
    from ..core.hashing import file_hash
    conf = _cfg.load()
    max_bytes = int(conf.get("hash_max_mb", 500)) * 1024 * 1024

    counts = {"ok": 0, "missing": 0, "modified": 0, "no-hash": 0, "backfilled": 0}

    print()
    print(bold("  Artifact Integrity Report"))
    print(dim("  " + "-" * 60))

    cur_exp = None
    for r in rows:
        if r["name"] != cur_exp:
            cur_exp = r["name"]
            print(f"\n  {bold(cur_exp)}")

        p = Path(r["path"])
        label = r["label"] or p.name

        if not p.exists():
            status_str = col("[missing]", R)
            counts["missing"] += 1
        elif not r["content_hash"]:
            if backfill:
                try:
                    h, sz = file_hash(p, max_bytes=max_bytes)
                    conn.execute(
                        "UPDATE artifacts SET content_hash=?, size_bytes=? WHERE id=?",
                        (h, sz, r["id"])
                    )
                    status_str = col("[backfilled]", C)
                    counts["backfilled"] += 1
                except Exception as e:
                    print(f"[exptrack] warning: could not hash {p}: {e}", file=sys.stderr)
                    status_str = dim("[no-hash]")
                    counts["no-hash"] += 1
            else:
                status_str = dim("[no-hash]")
                counts["no-hash"] += 1
        else:
            try:
                h, sz = file_hash(p, max_bytes=max_bytes)
                if h == r["content_hash"]:
                    status_str = col("[ok]", G)
                    counts["ok"] += 1
                else:
                    status_str = col("[modified]", Y)
                    counts["modified"] += 1
            except Exception as e:
                print(f"[exptrack] warning: could not verify {p}: {e}", file=sys.stderr)
                status_str = col("[error]", R)
                counts["missing"] += 1

        print(f"    {label:<30} {status_str}")

    if backfill:
        conn.commit()

    print()
    print(dim("  Summary: ") +
          col(f"{counts['ok']} ok", G) + "  " +
          col(f"{counts['missing']} missing", R) + "  " +
          col(f"{counts['modified']} modified", Y) + "  " +
          dim(f"{counts['no-hash']} no-hash") +
          (f"  {col(str(counts['backfilled']) + ' backfilled', C)}" if backfill else ""))
    print()


def _verify_dry_run(rows):
    """List artifacts with their status, without computing any hashes."""
    counts = {"exists": 0, "missing": 0, "has-hash": 0, "no-hash": 0}

    print()
    print(bold("  Artifact Inventory (dry run — no hashing)"))
    print(dim("  " + "-" * 60))

    cur_exp = None
    for r in rows:
        if r["name"] != cur_exp:
            cur_exp = r["name"]
            print(f"\n  {bold(cur_exp)}")

        p = Path(r["path"])
        label = r["label"] or p.name
        exists = p.exists()
        has_hash = bool(r["content_hash"])

        if exists:
            counts["exists"] += 1
        else:
            counts["missing"] += 1
        if has_hash:
            counts["has-hash"] += 1
        else:
            counts["no-hash"] += 1

        file_status = col("[exists]", G) if exists else col("[missing]", R)
        hash_status = dim("hash:yes") if has_hash else dim("hash:no")
        size_str = ""
        if r["size_bytes"]:
            sz = r["size_bytes"]
            if sz < 1024:
                size_str = f" ({sz}B)"
            elif sz < 1024**2:
                size_str = f" ({sz/1024:.1f}KB)"
            else:
                size_str = f" ({sz/1024**2:.1f}MB)"

        print(f"    {label:<30} {file_status} {hash_status}{size_str}")

    print()
    print(dim("  Summary: ") +
          col(f"{counts['exists']} exist", G) + "  " +
          col(f"{counts['missing']} missing", R) + "  " +
          dim(f"{counts['has-hash']} with hash") + "  " +
          dim(f"{counts['no-hash']} without hash"))
    print()


def cmd_source(args):
    """Show, or write out, the source code a run actually executed."""
    from ..core.naming import safe_filename
    from ..core.queries import get_run_source

    conn = get_db()
    out_dir = getattr(args, "out", None)
    all_mode = getattr(args, "all", False)

    if all_mode:
        # Ids only — list_experiments would batch-load latest metrics,
        # sparklines and params for every run, all of it discarded here.
        targets = [r[0] for r in conn.execute(
            "SELECT id FROM experiments WHERE deleted_at IS NULL "
            "ORDER BY created_at DESC")]
    else:
        if not getattr(args, "id", None):
            die("Provide an experiment ID, or --all")
        targets = [args.id]

    written = missing = 0
    for eid in targets:
        src = get_run_source(conn, eid)
        if not src["id"]:
            die(f"No experiment matching '{eid}'")
        if not src["kind"]:
            missing += 1
            if not all_mode:
                die(f"No source captured for {eid} "
                    f"(notebook-only runs before cell capture, or a label run)")
            continue

        if not out_dir:
            print(col(f"{src['id'][:8]}  {src['name']}", C), file=sys.stderr)
            for f in src["files"]:
                print(dim(f"--- {f['label']} ---"), file=sys.stderr)
                print(f["content"])
            continue

        # Both the directory and the filenames are built from user-controlled
        # stored text (a run name, a recorded script path), so every component
        # goes through the one safe-filename rule — without it a name like
        # `../../x`, or a Windows-recorded script column carrying `\`, escapes
        # the target directory.
        d = Path(out_dir) / f"{src['id'][:8]}__{safe_filename(src['name'] or src['id'])}"
        d.mkdir(parents=True, exist_ok=True)
        for i, f in enumerate(src["files"]):
            fname = safe_filename(f["label"], default="script.py")
            if src["kind"] != "script":
                fname = f"{i + 1:03d}_{fname}.py"
            (d / fname).write_text(f["content"])
        written += 1

    if out_dir:
        print(col(f"Wrote source for {written} run(s) to {out_dir}/", G),
              file=sys.stderr)
        if missing:
            # Stated, never silent: a run with no captured source is exactly the
            # one whose code cannot be recovered from anywhere else.
            print(dim(f"{missing} run(s) had no captured source"), file=sys.stderr)
