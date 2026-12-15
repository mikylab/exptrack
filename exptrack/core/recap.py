"""
exptrack/core/recap.py — what happened in a stretch of time, for someone who
kept no notes.

"What did I do this week?" had no answer short of reading `ls` and opening
runs one by one. `build_recap` answers it per script: how many runs finished
and failed, which settings were tried, the best result by the script's primary
metric, why each failure failed, how many ran on uncommitted code, and the
notes that were written. `render_recap` makes it text or markdown, ready to
paste into a meeting doc.
"""
from __future__ import annotations

from .utils import debug_log

_MAX_FAILURES = 5
_MAX_VALUES = 6


def _last_error_line(params: dict) -> str:
    tb = params.get("_error_traceback") or ""
    for line in reversed(str(tb).strip().splitlines()):
        if line.strip():
            return line.strip()
    return str(params.get("error") or "").strip()


def _script_label(script: str) -> str:
    from pathlib import Path
    return Path(script).name if script else "(no script)"


def build_recap(conn, since_iso: str, limit: int = 5000) -> dict:
    """Runs started at or after *since_iso* (trash excluded), grouped by script."""
    from .db import is_diff_sentinel
    from .leaderboard import top_runs
    from .param_study import analyze_params, load_params
    from .study_compare import is_seed_key
    from .utils import is_user_param_key

    rows = conn.execute(
        "SELECT id, name, script, status, created_at, notes, git_diff "
        "FROM experiments WHERE deleted_at IS NULL AND created_at >= ? "
        "ORDER BY created_at DESC LIMIT ?", (since_iso, limit)).fetchall()
    # Newest first so a cap drops the *oldest* runs, then back in time order.
    rows = list(reversed(rows))
    by_script: dict[str, list] = {}
    for r in rows:
        by_script.setdefault(r["script"] or "", []).append(dict(r))
    params = load_params(conn, [r["id"] for r in rows], include_internal=True) if rows else {}

    scripts = []
    for script, runs in by_script.items():
        ids = [r["id"] for r in runs]
        done = [r for r in runs if r["status"] == "done"]
        failed = [r for r in runs if r["status"] == "failed"]
        interrupted = [r for r in failed if (params.get(r["id"]) or {}).get("_interrupted")]
        crashed = [r for r in failed if r not in interrupted]

        varied = []
        try:
            # `is_user_param_key`, not a `_` prefix: a failed run's `error`
            # is internal too, and showed up as "Tried: error loss went nan".
            user = {i: {k: v for k, v in (params.get(i) or {}).items()
                        if is_user_param_key(k)} for i in ids}
            for p in analyze_params(conn, ids, params_by_exp=user)["varying"]:
                vals = [str(v["value"]) for v in p["values"] if not v["missing"]]
                varied.append({"key": p["key"], "values": vals[:_MAX_VALUES],
                               "more": max(0, len(vals) - _MAX_VALUES),
                               "seed": is_seed_key(p["key"])})
        except Exception as e:
            debug_log(f"recap: settings for {script} failed: {e}")

        best = None
        try:
            top = top_runs(conn, ids, limit=1, include_failed=False)
            if top.get("runs"):
                b = top["runs"][0]
                best = {"id": b["id"], "name": b["name"], "value": b["value"],
                        "metric": top["metric"]["key"], "goal": top["metric"]["goal"]}
        except Exception as e:
            debug_log(f"recap: best of {script} failed: {e}")

        scripts.append({
            "script": script,
            "label": _script_label(script),
            "runs": len(runs),
            "done": len(done),
            "failed": len(crashed),
            "interrupted": len(interrupted),
            "running": sum(1 for r in runs if r["status"] == "running"),
            "varied": varied,
            "best": best,
            "failures": [{"id": r["id"], "name": r["name"],
                          "error": _last_error_line(params.get(r["id"]) or {})}
                         for r in crashed[-_MAX_FAILURES:]],
            # A status marker (`[capture-failed]`, `[compacted …]`, no
            # commits yet) is not a diff: counting it called every run in a
            # fresh repo "on uncommitted code".
            "uncommitted": sum(1 for r in runs if (r["git_diff"] or "").strip()
                               and not is_diff_sentinel(r["git_diff"])),
            "notes": [{"id": r["id"], "name": r["name"],
                       "note": (r["notes"] or "").strip().splitlines()[0]}
                      for r in runs if (r["notes"] or "").strip()],
            "first": runs[0]["created_at"],
            "last": runs[-1]["created_at"],
        })
    scripts.sort(key=lambda s: s["last"], reverse=True)
    return {"since": since_iso, "runs": len(rows), "scripts": scripts}


def _fmt(v) -> str:
    if isinstance(v, float):
        return f"{v:.4g}"
    return str(v)


def render_recap(recap: dict, markdown: bool = False, period: str = "") -> str:
    """The recap as plain text, or markdown with a heading per script.
    *period* words the window ("the last 7d"); default "since <date>"."""
    out: list[str] = []
    h1 = f"Recap of {period or 'runs since ' + recap['since'][:10]}: {recap['runs']} runs"
    out.append(f"# {h1}" if markdown else h1)
    if not recap["scripts"]:
        out.append("")
        out.append("No runs in this period.")
        return "\n".join(out) + "\n"
    bullet = "- " if markdown else "  "
    for s in recap["scripts"]:
        out.append("")
        counts = [f"{s['done']} done"]
        if s["failed"]:
            counts.append(f"{s['failed']} failed")
        if s["interrupted"]:
            counts.append(f"{s['interrupted']} stopped")
        if s["running"]:
            counts.append(f"{s['running']} running")
        head = f"{s['label']}: {s['runs']} runs ({', '.join(counts)})"
        out.append(f"## {head}" if markdown else head)
        if s["best"]:
            b = s["best"]
            code = (lambda t: f"`{t}`") if markdown else (lambda t: t)
            out.append(f"{bullet}Best {b['metric']}: {_fmt(b['value'])} — "
                       f"{code(b['name'])} ({b['id'][:6]})")
        tried = [v for v in s["varied"] if not v["seed"]]
        seeds = [v for v in s["varied"] if v["seed"]]
        if tried:
            parts = [f"{v['key']} {', '.join(v['values'])}"
                     + (f" +{v['more']}" if v["more"] else "") for v in tried]
            out.append(f"{bullet}Tried: " + "; ".join(parts))
        if seeds:
            n = max(len(v["values"]) + v["more"] for v in seeds)
            out.append(f"{bullet}Seeds: {n}")
        for f in s["failures"]:
            out.append(f"{bullet}Failed {f['id'][:6]}: {f['error'] or 'no error recorded'}")
        if s["uncommitted"]:
            out.append(f"{bullet}{s['uncommitted']} run(s) on uncommitted code "
                       "(exptrack diff <id> shows it)")
        for n in s["notes"]:
            out.append(f"{bullet}Note on {n['id'][:6]}: {n['note']}")
    return "\n".join(out) + "\n"
