"""
exptrack/core/tidy.py — what is safe to clean up, and cleaning it up safely.

The cleanup tools (`clean`, `prune`, `rm`, `trash`, `storage`, `compact`) each
answer "how do I remove X"; none answered "what should I remove". Someone who
runs a lot and never cleans up came back after months to a full disk, a list
too cluttered to find anything and an `outputs/` folder too big to use, with
no way to tell the junk from the result they need.

`tidy_report` answers it as groups, each with a reason a person can check:

* ``crashed``     — failed or stopped within a minute (more than a day ago)
* ``duplicates``  — identical reruns (same settings, code, data) of a kept run
* ``stale``       — old, unlabelled, and not among their script's best
* ``checkpoints`` — in kept runs, every checkpoint but the newest per folder
* ``orphans``     — folders under ``outputs/`` that no run claims
* ``trash``       — what has sat in the Trash past the grace period

**Nothing a person marked is ever suggested** (`_protected`): running runs,
anything tagged, noted or in a study, a pinned reference, another run's
`variant_of` target, and the best runs of each script.

**Two stages, never one.** Tidying a run *moves it to the Trash* (hidden from
every list at once, restorable, files untouched); files go through
`_trash_or_local`. Only `empty_trash` removes anything for good, and only what
has been in the Trash longer than the grace period. That includes
``.exptrack/trash/``, where every removed file lands on a platform without a
stdlib OS Trash (Windows): it used to grow forever, so deleting runs there
never freed a byte. It is the one directory exptrack deletes from outright,
and only items older than the grace period, by the date in their name.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import stat
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .. import config as cfg
from .utils import debug_log

DEFAULTS = {"stale_days": 60, "trash_days": 30, "duplicate_days": 14,
            "crash_seconds": 60, "keep_best": 3, "nudge": True}

CHECKPOINT_EXTS = {".pt", ".pth", ".ckpt", ".safetensors", ".h5", ".hdf5",
                   ".onnx", ".bin", ".keras", ".tflite"}
# Also everyday *data* formats: one of these is a checkpoint only when its
# name says so (`shard_001.h5` is data; `ckpt_001.h5` is weights).
_AMBIGUOUS_EXTS = {".h5", ".hdf5", ".bin"}
_SAYS_CKPT_RE = re.compile(r"ckpt|checkpoint|weights", re.IGNORECASE)
# A save in a series names its step. `fold_3.pt` or `member_2.pt` are
# numbered too, but they are siblings, each one needed, not successive saves.
_STEP_NAME_RE = re.compile(r"(?<![a-z])(checkpoint|ckpt|epoch|ep|step|iter|iteration)[-_]?\d+",
                           re.IGNORECASE)
_NOT_A_STEP_RE = re.compile(r"fold|seed|member|shard|rank|split|part|ensemble|worker",
                            re.IGNORECASE)
# A directory that is one checkpoint (Hugging Face's `checkpoint-500/`).
_CKPT_DIR_RE = re.compile(r"(checkpoint|ckpt|epoch|step|iter)[-_]?\d+", re.IGNORECASE)
# Names people give the checkpoint they mean to keep.
_KEEP_NAME_RE = re.compile(r"best|final|last|latest", re.IGNORECASE)
_ORPHAN_MIN_AGE = timedelta(days=7)
_CRASH_MIN_AGE = timedelta(days=1)
_SCAN_MAX_FILES = 20000

GROUP_ORDER = ("crashed", "duplicates", "stale", "checkpoints", "orphans", "trash")
RUN_GROUPS = ("crashed", "duplicates", "stale")
TITLES = {
    "crashed": "Crashed or stopped within a minute",
    "duplicates": "Identical reruns",
    "stale": "Old runs nobody marked",
    "checkpoints": "Older checkpoints (newest kept; none from marked or best runs)",
    "orphans": "Folders no run owns",
    "trash": "In the Trash past the grace period",
}


def settings(conf: dict | None = None) -> dict:
    """The `tidy` config block, each unusable value degrading to its default."""
    conf = cfg.load() if conf is None else conf
    raw = conf.get("tidy") if isinstance(conf.get("tidy"), dict) else {}
    out = dict(DEFAULTS)
    for k, default in DEFAULTS.items():
        v = raw.get(k, default)
        if isinstance(default, bool):
            out[k] = v if isinstance(v, bool) else default
        elif isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
            out[k] = v
    return out


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _json_list(value) -> list:
    try:
        v = json.loads(value) if isinstance(value, str) else value
    except ValueError:
        return []
    return v if isinstance(v, list) else []


def _runs(conn) -> list[dict]:
    rows = conn.execute(
        "SELECT id, name, script, command, status, created_at, duration_s, notes, "
        "tags, studies, output_dir, deleted_at, name_is_auto, stage, stage_name, "
        "session_node_id FROM experiments").fetchall()
    runs = [dict(r) for r in rows]
    ids = [r["id"] for r in runs]
    flags: dict[str, dict] = {}
    if ids:
        for r in conn.execute(
                "SELECT exp_id, key, value FROM params WHERE key IN "
                "('_interrupted', '_variant_of', '_arg_error')"):
            try:
                v = json.loads(r["value"])
            except (TypeError, ValueError):
                v = r["value"]
            flags.setdefault(r["exp_id"], {})[r["key"]] = v
    for r in runs:
        r["_flags"] = flags.get(r["id"], {})
    return runs


def _best_per_script(conn, runs: list[dict], keep: int) -> dict[str, str]:
    """{run id: reason} for the best *keep* runs of each script by its primary
    metric — or, for a script with no metric to judge by, its newest *keep*
    finished runs, since nothing says which one mattered."""
    from .leaderboard import top_runs
    by_script: dict[str, list[dict]] = {}
    for r in runs:
        if r["deleted_at"]:
            continue
        # A long run stopped with Ctrl-C is often one stopped on purpose once
        # it had converged; it competes for "best" like a finished one.
        stopped_late = (r["status"] == "failed" and r["_flags"].get("_interrupted")
                        and (r["duration_s"] or 0) >= DEFAULTS["crash_seconds"])
        if r["status"] == "done" or stopped_late:
            by_script.setdefault(r["script"] or "", []).append(r)
    keepers: dict[str, str] = {}
    for script, rs in by_script.items():
        ranked: list[str] = []
        try:
            top = top_runs(conn, [r["id"] for r in rs], limit=keep,
                           include_failed=True)
            ranked = [t["id"] for t in top.get("runs", [])][:keep]
        except Exception as e:
            debug_log(f"tidy: ranking {script} failed: {e}")
        if ranked:
            for i in ranked:
                keepers[i] = "among its script's best"
        else:
            for r in sorted(rs, key=lambda r: r["created_at"] or "", reverse=True)[:keep]:
                keepers[r["id"]] = "among its script's newest (no metric to judge by)"
    return keepers


def _protected(conn, runs: list[dict], keep: int) -> dict[str, str]:
    """{run id: why it is never suggested}."""
    from .reference import configured_ids
    out: dict[str, str] = {}
    try:
        pinned = configured_ids()
    except Exception:
        pinned = {}
    targets = {str(r["_flags"].get("_variant_of")) for r in runs
               if r["_flags"].get("_variant_of")}
    for r in runs:
        if r["deleted_at"]:
            continue
        if r["status"] == "running":
            out[r["id"]] = "running"
        elif _json_list(r["tags"]):
            out[r["id"]] = "tagged"
        elif (r["notes"] or "").strip():
            out[r["id"]] = "has a note"
        elif _json_list(r["studies"]):
            out[r["id"]] = "in a study"
        elif r["id"] in pinned:
            out[r["id"]] = "the pinned reference"
        elif r["id"] in targets:
            out[r["id"]] = "another run is a variant of it"
        elif r.get("name_is_auto") == 0:
            out[r["id"]] = "you named it"
        elif r.get("stage") is not None or (r.get("stage_name") or "").strip():
            out[r["id"]] = "has a stage"
        elif r.get("session_node_id"):
            out[r["id"]] = "part of a session tree"
    for i, why in _best_per_script(conn, runs, keep).items():
        out.setdefault(i, why)
    return out


def _owned_dirs(conn, run: dict) -> list[Path]:
    from .db import output_dirs_owned_by
    try:
        return [d for d in output_dirs_owned_by(conn, run["id"], run["name"],
                                                run["output_dir"]) if d.exists()]
    except Exception as e:
        debug_log(f"tidy: owned dirs of {run['id']} failed: {e}")
        return []


def _run_bytes(conn, run: dict) -> int:
    from .db import dir_file_stats
    return sum(dir_file_stats(d, max_files=_SCAN_MAX_FILES)[1]
               for d in _owned_dirs(conn, run))


def _run_item(conn, run: dict, reason: str, sized: bool) -> dict:
    return {"id": run["id"], "name": run["name"], "script": run["script"],
            "status": run["status"], "created_at": run["created_at"],
            "bytes": _run_bytes(conn, run) if sized else 0, "reason": reason}


def _age(run: dict, now: datetime) -> timedelta:
    created = _parse_ts(run["created_at"])
    return now - created if created else timedelta(0)


def _crashed(runs, protected, s, now) -> dict[str, str]:
    out = {}
    for r in runs:
        if r["deleted_at"] or r["id"] in protected or r["status"] != "failed":
            continue
        if _age(r, now) < _CRASH_MIN_AGE:
            continue
        dur = r["duration_s"]
        if r["_flags"].get("_arg_error"):
            out[r["id"]] = "never started: the command line was rejected"
            continue
        # No duration: killed, or marked failed by `stale` hours later. How
        # long it ran is unknown, so it is not "within a minute".
        if dur is None or dur >= s["crash_seconds"]:
            continue
        if r["_flags"].get("_interrupted"):
            out[r["id"]] = "stopped with Ctrl-C within a minute"
        else:
            out[r["id"]] = "crashed within a minute"
    return out


def _duplicates(conn, runs, protected, taken, s, now) -> dict[str, str]:
    """Identical reruns. Strict, because "identical" is a claim nothing
    checked for what exptrack does not capture: a run must have settings at
    all (a script reading `config.yaml` has none, so every run of it looked
    the same), the same command line, captured code, and the same recorded
    data — "neither recorded a dataset" is not the same data."""
    from .param_study import classify_duplicates, load_params
    from .utils import is_user_param_key
    done = {r["id"]: r for r in runs if r["status"] == "done" and not r["deleted_at"]}
    if len(done) < 2:
        return {}
    try:
        params = load_params(conn, list(done))
    except Exception as e:
        debug_log(f"tidy: loading params failed: {e}")
        return {}
    done = {i: r for i, r in done.items()
            if any(is_user_param_key(k) for k in (params.get(i) or {}))}
    if len(done) < 2:
        return {}
    out = {}
    try:
        groups = classify_duplicates(conn, list(done))
    except Exception as e:
        debug_log(f"tidy: duplicate grouping failed: {e}")
        return {}
    for g in groups:
        # A subgroup shares settings, script, code and data exactly — an
        # identical rerun — as long as the code was captured at all: "neither
        # recorded its source" is missing evidence, not sameness (the rule
        # `param_study._duplicate_kind` applies to whole groups).
        for sub in g.get("subgroups", []):
            if sub.get("code") == repr(None) or sub.get("dataset") == repr(None):
                continue
            by_cmd: dict[str, list[str]] = {}
            for i in sub["exp_ids"]:
                if i in done:
                    by_cmd.setdefault(done[i].get("command") or "", []).append(i)
            for ids in by_cmd.values():
                _mark_reruns(ids, done, protected, taken, s, now, out)
    return out


def _mark_reruns(ids, done, protected, taken, s, now, out) -> None:
    if len(ids) < 2:
        return
    # The run kept is a protected one (the best, or one the user
    # marked), else the newest.
    keep = next((i for i in ids if i in protected),
                max(ids, key=lambda i: done[i]["created_at"] or ""))
    for i in ids:
        if i == keep or i in protected or i in taken:
            continue
        if _age(done[i], now) < timedelta(days=s["duplicate_days"]):
            continue
        out[i] = f"identical rerun of {done[keep]['name']}"


def _stale(runs, protected, taken, s, now) -> dict[str, str]:
    out = {}
    limit = timedelta(days=s["stale_days"])
    for r in runs:
        if (r["deleted_at"] or r["id"] in protected or r["id"] in taken
                or r["status"] not in ("done", "failed")):
            continue
        age = _age(r, now)
        if age >= limit:
            out[r["id"]] = f"{age.days} days old, no tag, note or study, not a best run"
    return out


def _checkpoint_units(folder: Path) -> list[Path]:
    """The checkpoints directly in *folder*: files with a checkpoint extension
    and `checkpoint-500/`-style directories."""
    units = []
    try:
        for child in folder.iterdir():
            if child.is_symlink():
                continue
            if not _STEP_NAME_RE.search(child.name) or _NOT_A_STEP_RE.search(child.name):
                continue
            if (child.is_file() and _is_weights_file(child)) or (child.is_dir() and _holds_weights(child)):
                units.append(child)
    except OSError:
        pass
    return units


def _is_weights_file(p: Path) -> bool:
    ext = p.suffix.lower()
    if ext not in CHECKPOINT_EXTS:
        return False
    return ext not in _AMBIGUOUS_EXTS or bool(_SAYS_CKPT_RE.search(p.name))


def _holds_weights(d: Path) -> bool:
    """A step-named folder is a checkpoint only if it holds weights: an
    `epoch_5/` of predictions or plots is output, not a save to thin."""
    try:
        for seen, f in enumerate(d.rglob("*")):
            if seen >= 2000:
                return False
            if f.is_file() and f.suffix.lower() in CHECKPOINT_EXTS:
                return True
    except OSError:
        pass
    return False


_DIGITS_RE = re.compile(r"\d+")


def _checkpoint_series(units: list[Path]) -> list[list[Path]]:
    """Units grouped by their name with the numbers taken out, keeping only
    groups of two or more: `epoch_1.pt`/`epoch_2.pt` are successive saves of
    one thing, but `model.pt` and `optimizer.pt` side by side are two parts of
    the same checkpoint, and offering the older of those for deletion would
    break the one checkpoint the run has. A name with no number is never a
    step in a series."""
    by_template: dict[str, list[Path]] = {}
    for u in units:
        if not _DIGITS_RE.search(u.name):
            continue
        by_template.setdefault(_DIGITS_RE.sub("#", u.name.lower()), []).append(u)
    return [g for g in by_template.values() if len(g) > 1]


def _mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def _size(p: Path) -> int:
    from .db import dir_file_stats
    if p.is_dir():
        return dir_file_stats(p, max_files=_SCAN_MAX_FILES)[1]
    try:
        return p.stat().st_size
    except OSError:
        return 0


def _checkpoints(conn, runs, skip: set) -> list[dict]:
    """Every checkpoint but the newest in each folder of a kept run's output,
    leaving alone any named best/final/last/latest and any file another run
    also records."""
    from .db import _norm_path, artifact_claims_by_others, path_within
    items = []
    for r in runs:
        if r["deleted_at"] or r["status"] == "running" or r["id"] in skip:
            continue
        dirs = _owned_dirs(conn, r)
        if not dirs:
            continue
        claims = None
        for top in dirs:
            folders = [top]
            for seen, sub in enumerate(top.rglob("*")):
                if seen >= _SCAN_MAX_FILES:
                    break
                if sub.is_dir() and not sub.is_symlink() and not _CKPT_DIR_RE.search(sub.name):
                    folders.append(sub)
            for folder in folders:
                for series in _checkpoint_series(_checkpoint_units(folder)):
                    series.sort(key=_mtime, reverse=True)
                    for u in series[1:]:
                        if _KEEP_NAME_RE.search(u.name):
                            continue
                        if claims is None:
                            claims = artifact_claims_by_others(conn, r["id"])
                        up = _norm_path(u)
                        # Either way round: another run's file inside this
                        # `checkpoint-500/`, or this file inside a folder
                        # another run records, is not this run's to remove.
                        if any(path_within(c, up) or path_within(up, c) for c in claims):
                            continue
                        items.append({"id": r["id"], "name": r["name"], "path": str(u),
                                      "bytes": _size(u),
                                      "reason": f"older than {series[0].name}"})
    return items


def _orphans(conn, now) -> list[dict]:
    from .db import find_orphan_output_paths
    items = []
    try:
        paths = find_orphan_output_paths(conn)
    except Exception as e:
        debug_log(f"tidy: orphan scan failed: {e}")
        return []
    for p in paths:
        if datetime.fromtimestamp(_mtime(p), timezone.utc) > now - _ORPHAN_MIN_AGE:
            continue
        items.append({"path": str(p), "bytes": _size(p),
                      "reason": "no run, live or in the Trash, claims it"})
    return items


_STAMP_RE = re.compile(r"^(\d{8}_\d{6})__")


def _local_trash_items(cutoff: datetime) -> list[dict]:
    from .db import local_trash_dir
    d = local_trash_dir()
    items = []
    if not d.is_dir():
        return items
    for child in sorted(d.iterdir()):
        m = _STAMP_RE.match(child.name)
        if not m:
            continue
        try:
            # `_trash_or_local` stamps local time; read as UTC the grace
            # period came up seven hours short in Colorado.
            when = datetime.strptime(m.group(1), "%Y%m%d_%H%M%S").astimezone(timezone.utc)
        except ValueError:
            continue
        if when <= cutoff:
            items.append({"path": str(child), "bytes": _size(child),
                          "reason": f"removed {when.date().isoformat()}"})
    return items


def _trash(conn, runs, s, now, sized) -> dict:
    cutoff = now - timedelta(days=s["trash_days"])
    items = []
    for r in runs:
        when = _parse_ts(r["deleted_at"])
        if when and when <= cutoff:
            items.append(_run_item(conn, r, f"in the Trash since {when.date().isoformat()}",
                                   sized))
    files = _local_trash_items(cutoff) if sized else []
    return {"runs": items, "files": files}


def tidy_report(conn, conf: dict | None = None, now: datetime | None = None,
                sized: bool = True, overrides: dict | None = None) -> dict:
    """What is safe to clean up, as groups. Changes nothing.

    *sized* False skips every disk walk (sizes, checkpoints, orphans, the local
    trash): the cheap form the weekly reminder uses.
    """
    s = settings(conf)
    for k, v in (overrides or {}).items():
        if v is None:
            continue
        if not isinstance(v, (int, float)) or isinstance(v, bool) or v < 0:
            raise ValueError(f"{k} must be a number of days, 0 or more")
        s[k] = v
    now = now or datetime.now(timezone.utc)
    runs = _runs(conn)
    by_id = {r["id"]: r for r in runs}
    protected = _protected(conn, runs, int(s["keep_best"]))

    crashed = _crashed(runs, protected, s, now)
    dups = _duplicates(conn, runs, protected, set(crashed), s, now)
    stale = _stale(runs, protected, set(crashed) | set(dups), s, now)
    run_groups = {"crashed": crashed, "duplicates": dups, "stale": stale}
    groups: dict[str, dict] = {}
    for key, picked in run_groups.items():
        items = [_run_item(conn, by_id[i], why, sized) for i, why in picked.items()]
        items.sort(key=lambda it: it["created_at"] or "")
        groups[key] = {"items": items}
    # A protected run keeps every checkpoint — one ranked among the best too:
    # with early stopping its best weights are often an older save
    # (`epoch_12.pt` behind `epoch_20.pt`), and "newest" would offer them.
    skip = set(crashed) | set(dups) | set(stale) | set(protected)
    groups["checkpoints"] = {"items": _checkpoints(conn, runs, skip) if sized else []}
    groups["orphans"] = {"items": _orphans(conn, now) if sized else []}
    trash = _trash(conn, runs, s, now, sized)
    groups["trash"] = {"items": trash["runs"] + trash["files"]}
    for key, g in groups.items():
        g["key"] = key
        g["title"] = TITLES[key]
        g["count"] = len(g["items"])
        g["bytes"] = sum(it.get("bytes", 0) for it in g["items"])
    live = [r for r in runs if not r["deleted_at"]]
    return {
        "settings": s,
        "groups": [groups[k] for k in GROUP_ORDER],
        "protected": {"count": len([i for i in protected if i in by_id]),
                      "runs": len(live)},
        "sized": sized,
    }


# ── Applying ────────────────────────────────────────────────────────────────


def apply_group(conn, report: dict, key: str, only: set | None = None) -> dict:
    """Do what *report* proposes for group *key*; *only* narrows it to those
    run ids or paths (what a person ticked). Never the Trash group — that is
    `empty_trash`, a separate, explicit act.

    Runs move to the Trash (restorable); files go through `_trash_or_local`.
    """
    from .db import _norm_path, _trash_or_local, path_within, trash_experiment
    group = next((g for g in report["groups"] if g["key"] == key), None)
    if group is None or key == "trash":
        raise ValueError(f"not a tidy group: {key}")
    items = [it for it in group["items"]
             if only is None or it.get("id") in only or it.get("path") in only]
    done = {"runs": 0, "files": 0, "bytes": 0, "failed": 0}
    if key in RUN_GROUPS:
        for it in items:
            if trash_experiment(conn, it["id"]):
                done["runs"] += 1
                done["bytes"] += it.get("bytes", 0)
        conn.commit()
        return done
    for it in items:
        p = Path(it["path"])
        res = _trash_or_local(p, label="checkpoint" if key == "checkpoints" else "folder")
        if res in ("os_trash", "local_trash"):
            done["files"] += 1
            done["bytes"] += it.get("bytes", 0)
            if key == "checkpoints":
                # The run's record of a file that is gone would show as missing.
                norm = _norm_path(p)
                for a in conn.execute("SELECT id, path FROM artifacts WHERE exp_id=?",
                                      (it["id"],)).fetchall():
                    if a["path"] and path_within(a["path"], norm):
                        conn.execute("DELETE FROM artifacts WHERE id=?", (a["id"],))
        elif res == "failed":
            done["failed"] += 1
    conn.commit()
    return done


def _run_file_names(conn, run: dict) -> set[str]:
    """The base names a purge of *run* can put into `.exptrack/trash/`."""
    names = {d.name for d in _owned_dirs(conn, run)}
    try:
        names |= {Path(r[0]).name for r in conn.execute(
            "SELECT path FROM artifacts WHERE exp_id=? AND path IS NOT NULL", (run["id"],))}
    except Exception as e:
        debug_log(f"tidy: artifact names of {run['id']} failed: {e}")
    names.discard("")
    return names


def _stamp_new_trash_items(before: set, when: datetime, names: set[str]) -> None:
    """Re-date what a purge just moved into `.exptrack/trash/` with the date
    the run went to the Trash, so its grace period counts from when the person
    trashed it — not from now, which would make a Windows user wait twice.

    Only items named after this run's own files: anything else that appeared
    meanwhile (another delete in another terminal) keeps today's date, or it
    would be back-dated past the grace period and purged in this same call."""
    from .db import local_trash_dir
    d = local_trash_dir()
    if not d.is_dir():
        return
    stamp = when.astimezone().strftime("%Y%m%d_%H%M%S")   # local, like `_trash_or_local`
    for child in d.iterdir():
        if child.name in before:
            continue
        m = _STAMP_RE.match(child.name)
        rest = child.name[m.end():] if m else child.name
        # `name.1` is the same file landing beside an earlier one.
        if rest not in names and re.sub(r"\.\d+$", "", rest) not in names:
            continue
        target = d / f"{stamp}__{rest}"
        i = 1
        while target.exists():
            target = d / f"{stamp}__{rest}.{i}"
            i += 1
        try:
            child.rename(target)
        except OSError as e:
            debug_log(f"tidy: could not re-date {child}: {e}")


def _make_writable_and_retry(func, target, _exc) -> None:
    os.chmod(target, stat.S_IWRITE)
    func(target)


def _remove_local_trash_item(path: Path) -> bool:
    """Delete one item of `.exptrack/trash/` for good. The only outright
    delete in exptrack, so it checks the item really is a direct child of that
    directory and never follows a link out of it."""
    from .db import local_trash_dir
    root = local_trash_dir().resolve()
    try:
        if path.parent.resolve() != root:
            return False
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir():
            # Read-only files (git objects on Windows) stopped rmtree halfway,
            # leaving the item half deleted; make them writable and go on.
            kw = "onexc" if sys.version_info >= (3, 12) else "onerror"
            shutil.rmtree(path, **{kw: _make_writable_and_retry})
        return True
    except OSError as e:
        debug_log(f"tidy: could not remove {path}: {e}")
        return False


def empty_trash(conn, report: dict, only: set | None = None) -> dict:
    """Permanently delete the runs and files in *report*'s Trash group: runs
    in the Trash longer than the grace period (their files to the OS Trash, or
    `.exptrack/trash/`) and `.exptrack/trash/` items older than it.

    *only*, when given, limits it to those run ids and paths — what the person
    was shown and confirmed. Anything that crossed the grace period, or
    landed in `.exptrack/trash/`, after that is left for next time."""
    from .db import _sweep_blobs, delete_experiment, local_trash_dir
    group = next(g for g in report["groups"] if g["key"] == "trash")
    s = report["settings"]
    out = {"runs": 0, "files": 0, "bytes": 0, "failed": 0}
    trash_dir = local_trash_dir()
    for it in group["items"]:
        if "id" not in it or (only is not None and it["id"] not in only):
            continue
        row = conn.execute("SELECT deleted_at FROM experiments WHERE id=?",
                           (it["id"],)).fetchone()
        when = _parse_ts(row["deleted_at"]) if row else None
        if when is None:   # restored since the report was made
            continue
        before = {c.name for c in trash_dir.iterdir()} if trash_dir.is_dir() else set()
        run = conn.execute("SELECT id, name, output_dir FROM experiments WHERE id=?",
                           (it["id"],)).fetchone()
        names = _run_file_names(conn, dict(run)) if run else set()
        stats = delete_experiment(conn, it["id"], delete_files=True,
                                  reclaim_blobs=False, delete_shared_files=False)
        out["runs"] += 1
        out["failed"] += (stats or {}).get("failed", 0)
        _stamp_new_trash_items(before, when, names)
    _sweep_blobs(conn)
    conn.commit()
    cutoff = datetime.now(timezone.utc) - timedelta(days=s["trash_days"])
    for it in _local_trash_items(cutoff):
        if only is not None and it["path"] not in only:
            continue
        if _remove_local_trash_item(Path(it["path"])):
            out["files"] += 1
            out["bytes"] += it["bytes"]
        else:
            out["failed"] += 1
    return out


# ── The weekly reminder ─────────────────────────────────────────────────────

NUDGE_MIN_RUNS = 25
_NUDGE_EVERY = timedelta(days=7)


def _nudge_stamp() -> Path:
    return cfg.project_root() / ".exptrack" / "tidy_nudge"


def nudge_line(conn, conf: dict | None = None, now: datetime | None = None) -> str:
    """One line saying tidying is due, at most once a week, or ''.

    Cheap form of the report (no disk walk), so it can ride on `exptrack run`
    and `ls`. Records when it last spoke in `.exptrack/tidy_nudge`, not in the
    committable config. Never raises.
    """
    try:
        s = settings(conf)
        if not s["nudge"]:
            return ""
        now = now or datetime.now(timezone.utc)
        stamp = _nudge_stamp()
        try:
            last = _parse_ts(stamp.read_text(encoding="utf-8").strip())
        except OSError:
            last = None
        if last and now - last < _NUDGE_EVERY:
            return ""
        rep = tidy_report(conn, conf, now=now, sized=False)
        runs = sum(g["count"] for g in rep["groups"] if g["key"] in RUN_GROUPS)
        trash = next(g for g in rep["groups"] if g["key"] == "trash")["count"]
        quiet = runs < NUDGE_MIN_RUNS and not trash
        # Stamped either way: a quiet answer used to stamp nothing, so every
        # `exptrack run` and `ls` recomputed the report. A quiet one is
        # back-dated so the next look is a day away, not a week.
        when = now - (_NUDGE_EVERY - timedelta(days=1)) if quiet else now
        try:
            stamp.write_text(when.isoformat(), encoding="utf-8")
        except OSError:
            pass
        if quiet:
            return ""
        parts = []
        if runs:
            parts.append(f"{runs} runs look safe to tidy")
        if trash:
            parts.append(f"{trash} have been in the Trash over {s['trash_days']} days")
        return "[exptrack] " + "; ".join(parts) + ". See `exptrack tidy` (it changes nothing)."
    except Exception as e:
        debug_log(f"tidy nudge failed: {e}")
        return ""


def where_files_go(trash_days: int | float | None = None) -> str:
    """Where `--apply` sends files on this machine, in words: there is no
    stdlib Recycle Bin, so on Windows they land in `.exptrack/trash/`, which
    emptying the Trash deletes for good after the grace period."""
    import sys
    if sys.platform.startswith(("darwin", "linux")):
        return "your system Trash"
    days = DEFAULTS["trash_days"] if trash_days is None else trash_days
    return (f".exptrack/trash/ (no Recycle Bin from here; emptying the Trash deletes "
            f"them for good after {days:g} days)")


def format_bytes(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"
