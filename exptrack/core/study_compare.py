"""Compare whole studies step by step: train with train, test with test.

A study is a set of runs (``experiments.studies``); comparing two of them asks
"what did changing the study's setting do to each step of the workflow?". The
user's shape is one study per learning rate, each holding ``experiment.py
--train``, ``experiment.py --test`` and ``calibrate.py``, some over several
seeds. So the runs are matched into **steps**:

1. The script (by file name, ignoring the folder) is always in the step key.
2. A **study-level** setting — constant inside each study, different between
   them (``lr``) — is what is being compared, never a step key.
3. **Seed-like** params are replicates: averaged over, never split on.
4. The remaining params that vary inside at least one study and whose value
   sets overlap across studies (``train`` ∈ {True, False} in both) form the
   step key. A boolean flag a run never recorded counts as False when the same
   script's other runs record it as a bool.
5. Settings that still vary inside a study's share of a step are **named**
   under the step (``pooled``), never averaged silently.

The caller can override the rule (``match``: chosen params, or shared tags) and
pair unmatched steps (``pairs``); the result says what it matched on, and the
server never substitutes a different rule from the one asked for.

Which runs count follows ``_BASELINE_WHERE``'s reasoning, stated rather than
silent: trashed runs are not members, ``running`` and ``_arg_error`` runs are
excluded and counted under ``excluded``, and failed runs are counted in
``n_failed`` but contribute no values. A study is its whole membership — the
list's filters do not apply (see ``analysis.md``).
"""
from __future__ import annotations

import json
import math
import re
import statistics
from typing import Any

from . import param_study as ps
from . import primary_metric as pm

_SEED_RE = re.compile(r"^(seed|random_seed|rng|.+_seed)$", re.IGNORECASE)
NO_SCRIPT = "(no script)"


def is_seed_key(key: str) -> bool:
    """``seed``, ``random_seed``, ``*_seed`` or ``rng`` (case-insensitive)."""
    return bool(_SEED_RE.match(str(key or "").lstrip("-")))


def _basename(script: str | None) -> str:
    """The script's file name, whichever separator the path was recorded with."""
    name = re.split(r"[\\/]", (script or "").strip())[-1]
    return name or NO_SCRIPT


# ── Members ──────────────────────────────────────────────────────────────────


def _members(conn, names: list[str]) -> dict:
    """Every ticked study's countable runs, plus what was excluded and why.

    Scanned in Python rather than ``LIKE '%"name"%'``: ``json.dumps`` escapes
    non-ASCII and quotes, so ``café`` would never match (as in
    ``queries._remove_label_global``).
    """
    from .queries import ARG_ERROR_KEY, _json_list

    rows = conn.execute(
        "SELECT id, status, script, tags, studies, EXISTS (SELECT 1 FROM params p "
        "WHERE p.exp_id = experiments.id AND p.key = ?) AS arg_error "
        "FROM experiments WHERE deleted_at IS NULL ORDER BY created_at, id",
        (ARG_ERROR_KEY,),
    ).fetchall()
    members = {n: [] for n in names}
    runs: dict[str, dict] = {}
    excluded = {"running": 0, "arg_error": 0}
    seen: set = set()
    for r in rows:
        studies = _json_list(r["studies"], "study_compare")
        mine = [n for n in names if n in studies]
        seen.update(mine)
        if not mine:
            continue
        if r["arg_error"]:
            excluded["arg_error"] += 1
            continue
        if r["status"] == "running":
            excluded["running"] += 1
            continue
        runs[r["id"]] = {"failed": r["status"] == "failed", "studies": studies,
                         "ticked": mine, "script": _basename(r["script"]),
                         "tags": _json_list(r["tags"], "study_compare")}
        for n in mine:
            members[n].append(r["id"])
    return {"members": members, "runs": runs, "excluded": excluded,
            "unknown": [n for n in names if n not in seen]}


# ── Params ───────────────────────────────────────────────────────────────────


def _fill_bools(ids: list[str], params: dict[str, dict]) -> None:
    """A flag a run never recorded is False when the script's other runs record
    it as a bool — ``--train`` absent means "not training", not "unknown"."""
    kinds: dict[str, set] = {}
    for e in ids:
        for k, v in params[e].items():
            kinds.setdefault(k, set()).add(ps._norm(v)[0])
    flags = [k for k, tags in kinds.items() if tags == {"bool"}]
    for e in ids:
        for k in flags:
            params[e].setdefault(k, False)


def _value_sets(by_study: dict[str, list[str]], params: dict[str, dict],
                key: str) -> list[set]:
    """Normalized values of *key* per study (``MISSING`` included)."""
    return [{ps._norm(params[e].get(key, ps.MISSING)) for e in ids}
            for ids in by_study.values() if ids]


def _all_keys(by_study: dict[str, list[str]], params: dict[str, dict]) -> list[str]:
    return sorted({k for ids in by_study.values() for e in ids for k in params[e]})


def _study_level_keys(by_study: dict[str, list[str]], params: dict[str, dict]) -> set:
    """Keys constant inside each study but different between them (``lr``)."""
    out = set()
    for k in _all_keys(by_study, params):
        sets = _value_sets(by_study, params, k)
        if len(sets) >= 2 and all(len(s) == 1 for s in sets) and len(set.union(*sets)) > 1:
            out.add(k)
    return out


def _varying_keys(by_study: dict[str, list[str]], params: dict[str, dict]) -> list[str]:
    """Non-seed, non-study-level keys that vary inside at least one study."""
    level = _study_level_keys(by_study, params)
    return [k for k in _all_keys(by_study, params)
            if k not in level and not is_seed_key(k)
            and any(len(s) > 1 for s in _value_sets(by_study, params, k))]


def _present_sets(by_study: dict[str, list[str]], params: dict[str, dict],
                  key: str) -> list[set]:
    """Normalized values of *key* per study, ``MISSING`` left out; a study
    whose runs never carry *key* contributes no set."""
    sets = ({ps._norm(params[e][key]) for e in ids if key in params[e]}
            for ids in by_study.values())
    return [s for s in sets if s]


def _step_keys(by_study: dict[str, list[str]], params: dict[str, dict]) -> list[str]:
    """Keys that split a script's runs into steps.

    *by_study* holds runs that did not fail. A non-seed, non-study-level key is
    a step key when its present values (``MISSING`` left out) vary inside at
    least one study and either the studies that carry it share at least one
    value (the intersection over those studies is non-empty) or only one study
    carries it. Two or more studies carrying it with disjoint values is what is
    being compared, not a step: it is pooled, and named.

    ``MISSING`` is not a shared value: a ``--ckpt runs/<lr>/m.pt`` only the test
    runs carry used to "overlap" on its absence and split every step by it. A
    key carried by one study still splits it: pooling it would average a train
    run with a test run, while an extra row hides nothing.
    """
    level = _study_level_keys(by_study, params)
    out = []
    for k in _all_keys(by_study, params):
        if k in level or is_seed_key(k):
            continue
        sets = _present_sets(by_study, params, k)
        if any(len(s) > 1 for s in sets) and set.intersection(*sets):
            out.append(k)
    return out


def _canon(value: Any) -> Any:
    """The value as its normalized identity, so ``0.01`` and ``"0.01"`` agree."""
    norm = ps._norm(value)
    if norm is ps.MISSING or norm[0] not in ("bool", "num", "str"):
        return value
    if norm[0] == "num" and norm[1].is_integer():
        return int(norm[1])
    return norm[1]


def _step_key(script: str, keys: list[str], params: dict) -> str:
    """``"<script>|k=<json>"`` per step param, sorted; a missing param is omitted."""
    parts = [script]
    for k in sorted(keys):
        if k in params:
            parts.append(f"{k}={json.dumps(_canon(params[k]), ensure_ascii=False, default=str)}")
    return "|".join(parts)


def _step_label(script: str, keys: list[str], params: dict) -> str:
    """Script, then the true flags by name and other settings as ``k v``."""
    parts = [script]
    for k in sorted(keys):
        if k not in params:
            continue
        v = _canon(params[k])
        if v is True:
            parts.append(k)
        elif v is not False:
            parts.append(f"{k} {ps._display(v)}")
    return " · ".join(parts)


# ── Steps ────────────────────────────────────────────────────────────────────


def _new_step(key: str, label: str, script: str, fixed, names: list[str]) -> dict:
    return {"key": key, "label": label, "script": script, "fixed": set(fixed),
            "merged": [], "runs": {n: [] for n in names}}


def _place(steps: dict, step: dict, study: str, exp_id: str) -> None:
    steps.setdefault(step["key"], step)["runs"][study].append(exp_id)


def _script_steps(script: str, by_study: dict, params: dict, ctx: dict) -> dict:
    """The steps of one script under the requested match rule.

    The rule is learnt from runs that did not fail: a failed ``lr 0.01`` run in
    the ``lr 0.1`` study would otherwise make ``lr`` vary inside a study and
    split the comparison on the very setting being compared. Failed runs are
    still placed in their step, so the counts stay honest.
    """
    names, mode = ctx["names"], ctx["mode"]
    scored = {n: [e for e in ids if not ctx["runs"][e]["failed"]] for n, ids in by_study.items()}
    scored = {n: ids for n, ids in scored.items() if ids}
    keys = (ctx["params"] if mode == "params"
            else [] if mode == "tags" else _step_keys(scored, params))
    if mode == "auto":
        ctx["matched"].update(keys)
    ctx["candidates"].update(_varying_keys(scored, params))
    steps: dict = {}
    for study, ids in by_study.items():
        for e in ids:
            tags = ([t for t in ctx["runs"][e]["tags"] if t in ctx["shared_tags"]]
                    if mode == "tags" else [])
            for t in tags:
                key = f"{script}|tag={json.dumps(t, ensure_ascii=False)}"
                _place(steps, _new_step(key, f"{script} · {t}", script, [], names),
                       study, e)
            if not tags:
                p = params[e]
                _place(steps, _new_step(_step_key(script, keys, p),
                                        _step_label(script, keys, p),
                                        script, keys, names), study, e)
    return steps


def _shared_tags(members: dict, runs: dict) -> set:
    """Tags carried by at least one run in every study."""
    sets = [{t for e in ids for t in runs[e]["tags"]} for ids in members.values()]
    return set.intersection(*sets) if sets else set()


def _build_steps(members: dict, runs: dict, params: dict, ctx: dict) -> list[dict]:
    """Steps for every script, ordered by script (first seen) then step key."""
    order: list[str] = []
    for ids in members.values():
        for e in ids:
            if runs[e]["script"] not in order:
                order.append(runs[e]["script"])
    steps: dict = {}
    for script in order:
        by_study = {n: [e for e in ids if runs[e]["script"] == script]
                    for n, ids in members.items()}
        by_study = {n: ids for n, ids in by_study.items() if ids}
        script_ids = sorted({e for ids in by_study.values() for e in ids})
        _fill_bools(script_ids, params)
        steps.update(_script_steps(script, by_study, params, ctx))
    return sorted(steps.values(), key=lambda s: (order.index(s["script"]), s["key"]))


def _merge_pairs(steps: list[dict], pairs) -> tuple[list[dict], list]:
    """Merge each ``[keep, merge]`` pair; pairs naming no step are returned."""
    by_key = {s["key"]: s for s in steps}
    ignored = []
    for pair in pairs if isinstance(pairs, list) else []:
        ok = (isinstance(pair, (list, tuple)) and len(pair) == 2
              and all(isinstance(k, str) for k in pair))
        keep, merge = (by_key.get(pair[0]), by_key.get(pair[1])) if ok else (None, None)
        if not keep or not merge or keep is merge:
            ignored.append(pair)
            continue
        for study, ids in merge["runs"].items():
            keep["runs"][study].extend(e for e in ids if e not in keep["runs"][study])
        keep["fixed"] |= merge["fixed"]
        keep["merged"] += [merge["key"], *merge["merged"]]
        del by_key[merge["key"]]
    return [s for s in steps if s["key"] in by_key], ignored


def _pooled(step: dict, runs: dict, params: dict) -> dict:
    """Settings that vary inside a study's share of the step — named, never
    averaged silently. Step keys and seeds are not pooled settings, and failed
    runs are left out: they give no values, so nothing was averaged over them."""
    out = {}
    scored = {n: [e for e in ids if not runs[e]["failed"]] for n, ids in step["runs"].items()}
    by_study = {n: ids for n, ids in scored.items() if ids}
    for k in _all_keys(by_study, params):
        if k in step["fixed"] or is_seed_key(k):
            continue
        if any(len(s) > 1 for s in _value_sets(by_study, params, k)):
            vals = {}
            for ids in by_study.values():
                for e in ids:
                    if k in params[e]:
                        vals.setdefault(ps._norm(params[e][k]), params[e][k])
            out[k] = sorted(vals.values(), key=ps._sort_key)
    return out


# ── Metrics ──────────────────────────────────────────────────────────────────


def _aggregate(values: list) -> dict | None:
    """``{mean, sd, n}`` over finite values; sample sd only when n ≥ 2."""
    vals = [float(v) for v in values
            if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)]
    if not vals:
        return None
    sd = statistics.stdev(vals) if len(vals) >= 2 else None
    return {"mean": statistics.fmean(vals), "sd": sd, "n": len(vals)}


def _step_primary(conn, ids: list[str], runs: dict, keys_by_run: dict) -> tuple[str, str]:
    """The step's primary metric, resolved as the matrix resolves it."""
    batch = pm.primary_metric_batch(conn, [
        {"id": e, "studies": runs[e]["studies"],
         "metrics": {k: None for k in keys_by_run.get(e, ())}} for e in ids])
    return ps.consensus_metric(batch)


def _ordered_metrics(primary: str, logged: dict[str, set]) -> list[tuple[str, bool]]:
    """``[(key, more)]``: primary first, then common keys, then the rest."""
    present = [s for s in logged.values() if s]
    common = set.intersection(*present) if present else set()
    every = set().union(*present) if present else set()
    out = [(primary, False)] if primary else []
    out += [(k, False) for k in sorted(common) if k != primary]
    out += [(k, True) for k in sorted(every - common) if k != primary]
    return out


def _metric_rows(conn, step: dict, runs: dict, params: dict) -> list[dict]:
    """One row per metric: direction, logged-setting flag, values per study."""
    scored = {n: [e for e in ids if not runs[e]["failed"]] for n, ids in step["runs"].items()}
    ids = sorted({e for v in scored.values() for e in v})
    keys_by_run = ps._metric_keys(conn, ids) if ids else {}
    primary, primary_goal = _step_primary(conn, ids, runs, keys_by_run) if ids else ("", "")
    logged = {n: {k for e in v for k in keys_by_run.get(e, ())} for n, v in scored.items()}
    settings = {k for v in step["runs"].values() for e in v for k in params[e]}
    rows = []
    for key, more in _ordered_metrics(primary, logged):
        goal = primary_goal if key == primary else pm.resolve_goal(key)
        values = pm.metric_values(conn, ids, key, goal=goal, basis="final")
        is_setting = key.lstrip("-") in settings
        rows.append({
            "key": key,
            "direction": 0 if is_setting else (-1 if goal == pm.GOAL_MIN else 1),
            "logged_setting": is_setting,
            "more": more,
            "values": {n: _aggregate([values[e] for e in v if e in values])
                       for n, v in scored.items()},
        })
    return rows


# ── Entry point ──────────────────────────────────────────────────────────────


def _match_mode(match) -> tuple[str, list[str]] | None:
    """``("auto"|"params"|"tags", params)``, or None for a rule we don't know.

    Only ``None`` is auto. ``{}``, ``[]`` or ``""`` were falsy and so became
    auto too: a rule was asked for and a different one answered, silently.
    """
    if match is None:
        return "auto", []
    if isinstance(match, dict) and match.get("tags") is True and "params" not in match:
        return "tags", []
    if isinstance(match, dict) and isinstance(match.get("params"), list) and "tags" not in match:
        return "params", sorted({str(p) for p in match["params"]})
    return None


def _shared_runs(runs: dict) -> list[dict]:
    return [{"id": e, "studies": r["ticked"]} for e, r in runs.items()
            if len(r["ticked"]) > 1]


def _matched_by(ctx: dict) -> list[str]:
    if ctx["mode"] == "tags":
        return ["script", "tags"]
    return ["script", *(ctx["params"] if ctx["mode"] == "params" else sorted(ctx["matched"]))]


def _validate(studies, baseline: str, match) -> dict:
    """Clean names and the match rule, or ``{"error": ...}``."""
    if not isinstance(studies, (list, tuple)):
        return {"error": "pick at least two studies"}
    names = list(dict.fromkeys(s for s in studies if isinstance(s, str) and s))
    if len(names) < 2:
        return {"error": "pick at least two studies"}
    mode = _match_mode(match)
    if mode is None:
        return {"error": "unknown match rule: use {params: [...]} or {tags: true}"}
    if baseline and baseline not in names:
        return {"error": f"baseline is not one of the studies: {baseline}"}
    return {"names": names, "mode": mode[0], "params": mode[1],
            "baseline": baseline or names[0]}


def compare_studies(conn, studies: list[str], baseline: str = "",
                    match: dict | None = None,
                    pairs: list[list[str]] | None = None) -> dict:
    """Studies side by side, one row group per step. See the module docstring."""
    ctx = _validate(studies, baseline, match)
    if "error" in ctx:
        return ctx
    names = ctx["names"]
    found = _members(conn, names)
    if found["unknown"]:
        return {"error": f"unknown study: {found['unknown'][0]}"}
    members, runs = found["members"], found["runs"]
    params = ps.load_params(conn, list(runs))
    ctx.update(runs=runs, matched=set(), candidates=set(),
               shared_tags=_shared_tags(members, runs) if ctx["mode"] == "tags" else set())
    steps, ignored = _merge_pairs(_build_steps(members, runs, params, ctx), pairs)
    out_steps = [{"key": s["key"], "label": s["label"], "merged": s["merged"],
                  "pooled": _pooled(s, runs, params), "runs": s["runs"],
                  # Which of those failed, so a missing value can say why
                  # without the dashboard having every run loaded.
                  "failed": {n: [e for e in ids if runs[e]["failed"]]
                             for n, ids in s["runs"].items()},
                  "metrics": _metric_rows(conn, s, runs, params)} for s in steps]
    return {
        "matched_by": _matched_by(ctx),
        "candidates": sorted(ctx["candidates"]),
        "baseline": ctx["baseline"],
        "studies": [{"name": n, "n_runs": len(members[n]),
                     "n_failed": sum(runs[e]["failed"] for e in members[n])} for n in names],
        "excluded": found["excluded"],
        "shared_runs": _shared_runs(runs),
        "pairs_ignored": ignored,
        "steps": out_steps,
    }


# ── Copy / Export ────────────────────────────────────────────────────────────

_EM_DASH = "—"
_MINUS = "−"


def _num(v: float) -> str:
    """A metric value as the rest of the product spells it (``queries._fmt_val``)."""
    from .queries import _fmt_val
    return _fmt_val(float(v))


def _cell(agg: dict | None, base: dict | None, direction: int, is_base: bool) -> str:
    """``mean ± sd`` / a single value / ``—``; a signed delta against the
    baseline for a metric whose direction is known (not a logged setting)."""
    if not agg or not _finite(agg.get("mean")):
        return _EM_DASH
    text = _num(agg["mean"])
    if _finite(agg.get("sd")):
        text += f" ± {_num(agg['sd'])}"
    if direction and not is_base and base and _finite(base.get("mean")):
        delta = agg["mean"] - base["mean"]
        sign = _MINUS if delta < 0 else ("+" if delta > 0 else "±")
        text += f" ({sign}{_num(abs(delta))})"
    return text


def _finite(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _flat(text) -> str:
    """One line: a newline would end a table row or a prose line."""
    return re.sub(r"\s+", " ", str(text)).strip()


def _md_escape(text) -> str:
    """Table-cell text: one line, pipes escaped."""
    return _flat(text).replace("|", "\\|")


def _pooled_note(pooled: dict) -> str:
    parts = [f"{_flat(k)}: {', '.join(_flat(ps._display(v)) for v in vals)}" for k, vals in pooled.items()]
    return f"_pooled over {'; '.join(parts)}_" if parts else ""


def _markdown(result: dict, names: list[str]) -> str:
    matched = ", ".join(result.get("matched_by") or []) or "script"
    lines = [f"**Studies:** {', '.join(_flat(n) for n in names)} · **baseline:** {_flat(result.get('baseline', ''))}"
             f" · **matched on:** {matched}", ""]
    lines.append("| Step | Metric | " + " | ".join(_md_escape(n) for n in names) + " |")
    lines.append("|" + "---|" * (len(names) + 2))
    base = result.get("baseline")
    notes: list[str] = []
    for step in result.get("steps", []):
        for i, m in enumerate(step["metrics"]):
            vals = m["values"]
            cells = [_cell(vals.get(n), vals.get(base), m["direction"], n == base)
                     for n in names]
            lines.append(f"| {_md_escape(step['label']) if i == 0 else ''} | "
                         f"{_md_escape(m['key'])} | " + " | ".join(cells) + " |")
        note = _pooled_note(step.get("pooled") or {})
        if note:
            notes.append(f"{_flat(step['label'])}: {note}")
    if notes:  # after the table: a prose line inside it would end the table
        lines += ["", *[f"{n}  " for n in notes]]
    return "\n".join(lines)


def _csv(result: dict, names: list[str]) -> str:
    import csv
    import io

    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    head = ["Step", "Metric"]
    for n in names:
        head += [f"{n} mean", f"{n} sd", f"{n} n"]
    w.writerow(head)
    for step in result.get("steps", []):
        for m in step["metrics"]:
            row = [step["label"], m["key"]]
            for n in names:
                a = m["values"].get(n)
                if not a or not _finite(a.get("mean")):
                    row += ["", "", ""]
                    continue
                sd = a.get("sd")
                row += [a["mean"], sd if _finite(sd) else "", a.get("n", "")]
            w.writerow(row)
    return buf.getvalue()


def render_study_compare(result: dict) -> dict:
    """``{"markdown", "html", "csv"}`` for a ``compare_studies`` result.

    One row per step x metric, ``more`` metrics included (readable must not
    drop data). Pooled settings are noted under the table in Markdown/HTML; CSV
    carries plain numbers and no notes so it stays parseable.
    """
    from .export_render import markdown_to_html

    if not isinstance(result, dict) or "error" in result:
        return {"markdown": "", "html": "", "csv": ""}
    names = [s["name"] for s in result.get("studies", [])]
    md = _markdown(result, names)
    return {"markdown": md, "html": markdown_to_html(md), "csv": _csv(result, names)}
