"""
exptrack/cli/pipeline_cmds.py — Shell / SLURM pipeline commands

run-start, run-finish, run-fail, log-metric, log-artifact

All output to stderr so stdout can be captured cleanly by eval $(...).
"""
from __future__ import annotations

import json
import math
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from .. import config as cfg
from ..core import get_db
from ..core.db import accumulated_duration, register_artifact
from ..core.utils import (
    coerce_scalar,
    decode_param_value,
    is_value_token,
    normalize_flag_key,
)
from .formatting import G, col, die


def _finite_metric(cmd: str, key: str, value) -> float | None:
    """Coerce ``value`` to a finite float, or warn on stderr and return None.

    ``Experiment.log_metric`` refuses non-finite values, but the pipeline write
    paths bypass it — and json round-trips NaN/Infinity, so a results.json
    written by a diverged training run would otherwise land as a NULL metric row
    (SQLite coerces NaN) or a stored ±inf.
    """
    try:
        num = float(value)
    except (ValueError, TypeError):
        print(f"[exptrack] {cmd}: skipping non-numeric value: {key}={value}",
              file=sys.stderr)
        return None
    if not math.isfinite(num):
        print(f"[exptrack] {cmd}: skipping non-finite value: {key}={value}",
              file=sys.stderr)
        return None
    return num


def _flatten_dict(d: dict, prefix: str = "") -> dict:
    """Flatten nested dict: {"val": {"loss": 0.3}} -> {"val/loss": 0.3}"""
    out = {}
    for k, v in d.items():
        key = f"{prefix}/{k}" if prefix else k
        if isinstance(v, dict):
            out.update(_flatten_dict(v, key))
        else:
            out[key] = v
    return out


_SCRIPT_EXTENSIONS = {
    ".sh", ".bash", ".zsh", ".fish",
    ".slurm", ".sbatch", ".srun",
    ".pbs", ".sge", ".lsf",
    ".py",
}

_DATA_EXTENSIONS = {
    ".json", ".yaml", ".yml", ".toml", ".xml", ".csv", ".tsv",
    ".txt", ".log", ".cfg", ".ini", ".conf", ".env",
}


def _looks_like_script(p: Path) -> bool:
    """Return True if the path looks like a runnable script (not a data file).

    Uses allowlists for known script/data extensions, and falls back to
    shebang detection for extensionless files. Unknown extensions return False.
    """
    if not p.is_file():
        return False
    ext = p.suffix.lower()
    if ext in _DATA_EXTENSIONS:
        return False
    if ext in _SCRIPT_EXTENSIONS:
        return True
    if not ext:
        try:
            with open(p, "rb") as f:
                return f.read(2) == b"#!"
        except Exception:
            return False
    return False


def _detect_calling_script() -> str:
    """Detect the shell script that invoked 'exptrack run-start'.

    Walks up the process tree to find a parent whose command line
    includes a script file (e.g. bash myscript.sh).

    Uses /proc on Linux, ps on macOS/BSD.
    Returns resolved absolute path, or empty string on failure.
    """
    try:
        pid = os.getpid()
        for _ in range(5):
            ppid, cmdline = _get_parent_cmdline(pid)
            if ppid <= 1 or not cmdline:
                break
            # Look for a script file in the command args (skip binary + flags)
            for arg in cmdline[1:]:
                if not arg or arg.startswith("-"):
                    continue
                p = Path(arg)
                if _looks_like_script(p):
                    return str(p.resolve())
            pid = ppid
    except Exception:
        pass
    return ""


def _ppid_from_proc_stat(raw: str) -> int:
    """Parent pid out of a ``/proc/<pid>/stat`` line.

    Field 2 is the executable name in parentheses and may itself contain spaces
    and parens ("tmux: server"), so a bare ``split()`` shifted every later
    field and read garbage as the ppid — calling-script detection then silently
    gave up under tmux. Split after the *last* closing paren, as procfs(5)
    prescribes: what follows is state, ppid, ...
    """
    after_comm = raw.rsplit(")", 1)[-1].split()
    return int(after_comm[1])


def _get_parent_cmdline(pid: int) -> tuple[int, list[str]]:
    """Get parent PID and its command line arguments.

    Returns (ppid, [arg0, arg1, ...]) or (0, []) on failure.
    """
    # Linux: read from /proc
    proc_stat = Path(f"/proc/{pid}/stat")
    if proc_stat.exists():
        # Field 2 is the executable name in parentheses and may itself contain
        # spaces ("tmux: server"), which shifted every later field and made the
        # ppid read garbage — so calling-script detection silently gave up
        # under tmux. Split after the closing paren, as procfs(5) prescribes.
        ppid = _ppid_from_proc_stat(proc_stat.read_text())
        cmdline = Path(f"/proc/{ppid}/cmdline").read_text().split("\0")
        return ppid, [a for a in cmdline if a]

    # macOS/BSD: use ps command
    import subprocess
    # Get parent PID
    result = subprocess.run(
        ["ps", "-o", "ppid=", "-p", str(pid)],
        capture_output=True, text=True, timeout=2,
    )
    if result.returncode != 0:
        return 0, []
    ppid = int(result.stdout.strip())
    # Get parent's full command line
    result = subprocess.run(
        ["ps", "-o", "command=", "-p", str(ppid)],
        capture_output=True, text=True, timeout=2,
    )
    if result.returncode != 0:
        return ppid, []
    return ppid, result.stdout.strip().split()


_RUN_START_RESERVED = {"name", "script", "tags", "study", "stage",
                       "stage-name", "notes", "resume", "cmd"}


def _parse_freeform_params(raw):
    """Parse free-form ``--key value`` / ``--key=value`` / ``--flag`` pairs from
    run-start's trailing args into a params dict, skipping argparse-reserved keys.
    """
    params = {}
    i = 0
    while i < len(raw):
        a = raw[i]
        if a.startswith("--"):
            key = a[2:]
            # Reserved check is on the raw flag name (matches --stage-name etc.);
            # the stored key is normalized so `run-start --batch-size` and
            # `exptrack run --batch-size` land under the same key `batch_size`.
            if "=" in key:
                k, v = key.split("=", 1)
                if k not in _RUN_START_RESERVED:
                    params[normalize_flag_key(k)] = coerce_scalar(v)
            elif i + 1 < len(raw) and is_value_token(raw[i + 1]):
                if key not in _RUN_START_RESERVED:
                    params[normalize_flag_key(key)] = coerce_scalar(raw[i + 1])
                i += 1
            else:
                if key not in _RUN_START_RESERVED:
                    params[normalize_flag_key(key)] = True
        i += 1
    return params


def _collect_env_context():
    """Gather SLURM + GPU context as `_slurm`/`_gpu` params (empty if neither)."""
    out = {}
    slurm_vars = {
        "SLURM_JOB_ID":       os.environ.get("SLURM_JOB_ID"),
        "SLURM_JOB_NAME":     os.environ.get("SLURM_JOB_NAME"),
        "SLURM_NODELIST":     os.environ.get("SLURM_NODELIST"),
        "SLURM_CPUS_ON_NODE": os.environ.get("SLURM_CPUS_ON_NODE"),
        "SLURM_MEM_PER_NODE": os.environ.get("SLURM_MEM_PER_NODE"),
        "SLURM_GPUS":         os.environ.get("SLURM_GPUS"),
    }
    slurm = {k: v for k, v in slurm_vars.items() if v}
    if slurm:
        out["_slurm"] = slurm
    try:
        from ..core.gpu import gpu_info
        ginfo_gpu = gpu_info()
        if ginfo_gpu.get("gpu_count", 0) > 0:
            out["_gpu"] = ginfo_gpu
    except Exception:
        pass
    return out


def _resolve_run_start_experiment(args, params, naming_hint, calling_script):
    """Resume an existing experiment (``--resume [ID|latest]``) or create a new one."""
    from ..core import Experiment
    resume_id = getattr(args, "resume", None)
    if resume_id == "latest":
        from ..core.utils import resolve_script_identity
        resolved_script = resolve_script_identity(calling_script)
        # Trashed runs are skipped (they're gone from every list, so resuming
        # one silently appends to something the user can't see), and the rowid
        # tie-break keeps "latest" deterministic when two runs share a
        # created_at — rowid is insertion, i.e. launch, order.
        row = get_db().execute(
            "SELECT id FROM experiments WHERE script=? AND deleted_at IS NULL "
            "ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (resolved_script,)
        ).fetchone()
        if not row:
            print("[exptrack] No previous experiment found, starting new", file=sys.stderr)
            resume_id = None
        else:
            resume_id = row["id"]
    if resume_id:
        exp = Experiment.resume(resume_id)
        if params:  # update params from this invocation
            exp.log_params(params)
        return exp
    return Experiment(
        # `name=` is what marks a run user-named. Passing the generated name
        # here made every pipeline run register as explicitly named, so the
        # "auto" badge, the bulk-rename filter and the un-renamed count all
        # skipped shell/SLURM runs. Let the constructor generate it.
        name=args.name,
        naming_hint=naming_hint,
        # The pipeline takes its params from its own `--key value` args, which
        # it has already parsed; sys.argv here is the `exptrack run-start`
        # invocation, so raw-argv capture would record --resume/--study as
        # hyperparameters.
        auto_capture=False,
        params=params,
        tags=args.tags or [],
        notes=args.notes or "",
        script=calling_script,
        _caller_depth=0,
    )


def _apply_study_stage(conn, exp, args):
    """Inherit/assign study + stage from args or EXP_STUDY/EXP_STAGE env.

    Returns ``(study, stage)`` for env emission. Auto-increments the stage off
    a prior run-start's EXP_STAGE so multi-step pipelines number themselves.
    """
    study = getattr(args, "study", "") or os.environ.get("EXP_STUDY", "")
    stage = getattr(args, "stage", None)
    stage_name = getattr(args, "stage_name", None)
    if stage is None and os.environ.get("EXP_STAGE"):
        try:
            stage = int(os.environ["EXP_STAGE"]) + 1
        except (ValueError, TypeError):
            pass
    if study:
        from ..core.queries import add_to_study
        add_to_study(conn, exp.id, study)
    if stage is not None:
        from ..core.queries import update_experiment_stage
        update_experiment_stage(conn, exp.id, stage, stage_name)
    return study, stage


def _emit_run_env(out_dir, exp, study, stage):
    """Print `export` statements (for eval $()) and write `.exptrack_run.env`."""
    env_vars = [
        ("EXP_ID", exp.id),
        ("EXP_NAME", exp.name),
        ("EXP_OUT", str(out_dir)),
    ]
    if study:
        env_vars.append(("EXP_STUDY", study))
    if stage is not None:
        env_vars.append(("EXP_STAGE", str(stage)))
    for k, v in env_vars:
        print(f'export {k}="{v}"')
    env_lines = [f"{k}={v}" for k, v in env_vars]
    env_lines.append(f"EXP_CREATED={exp.created_at}")
    (out_dir / ".exptrack_run.env").write_text("\n".join(env_lines) + "\n")


def cmd_run_start(args):
    """
    Start an experiment from a shell script. Prints shell-sourceable env vars
    to stdout so the caller can do:

        eval $(exptrack run-start --lr 0.01 --epochs 50)
    """
    params = _parse_freeform_params(args.params)
    params.update(_collect_env_context())

    # --script is a naming hint (e.g. "train.py" → name starts with "train__").
    # The actual script field is the calling shell script, falling back to the
    # run-start command itself.
    naming_hint = args.script or os.environ.get("SLURM_JOB_NAME", "pipeline")
    # The `script` field is a run's *identity* — vs-previous, "What changed",
    # `--resume latest` and duplicate detection all group by it. Embedding this
    # invocation's param values in it ("exptrack run-start --lr 0.5") gave every
    # interactive pipeline run a unique script, so none of those ever fired.
    # Prefer the real calling shell script; fall back to the stable `--script`
    # hint, then to a bare, param-free wrapper name. The full invocation is
    # still recorded — in `command`, which is where it belongs.
    calling_script = (_detect_calling_script() or args.script
                      or os.environ.get("SLURM_JOB_NAME", "")
                      or "exptrack run-start")

    exp = _resolve_run_start_experiment(args, params, naming_hint, calling_script)

    conf = cfg.load()
    out_dir = cfg.project_root() / conf.get("outputs_dir", "outputs") / exp.name
    out_dir.mkdir(parents=True, exist_ok=True)

    conn = get_db()
    conn.execute("UPDATE experiments SET output_dir=? WHERE id=?",
                 (str(out_dir), exp.id))
    exp.log_artifact(str(out_dir), label="output_dir")

    # Record the real command + snapshot the calling shell script so the run is
    # reconstructable (the wrapper argv 'exptrack run-start …' is not what ran).
    _capture_pipeline_command(conn, exp, getattr(args, "cmd", ""), calling_script)

    study, stage = _apply_study_stage(conn, exp, args)
    conn.commit()

    _emit_run_env(out_dir, exp, study, stage)


def _capture_pipeline_command(conn, exp, cmd, calling_script):
    """Record the real command (``--cmd``) on the run and snapshot the calling
    shell script's content (content-addressed) so a pipeline run records what
    actually executed, not the ``exptrack run-start`` wrapper invocation."""
    if cmd:
        conn.execute("UPDATE experiments SET command=? WHERE id=?", (cmd, exp.id))
    # Snapshot the invoking shell script's content, if we found a real file.
    try:
        p = Path(calling_script)
        if p.is_file() and p.suffix in (".sh", ".bash", ".zsh", ".slurm", ""):
            src = p.read_text(errors="replace")
            conf = cfg.load()
            if len(src.encode("utf-8", "replace")) <= int(conf.get("snapshot_max_kb", 512)) * 1024:
                from ..core.db import store_code_snapshot
                h = store_code_snapshot(conn, src, kind="shellscript", path=str(p))
                if h:
                    # `_params` holds *decoded* values, so json.loads on the
                    # existing list raised — the script snapshot the wrapper had
                    # already taken was dropped, and what remained was written
                    # back double-encoded. The result: `compare_run_code` said
                    # "no code change" after a real edit and `exptrack source`
                    # said nothing was captured.
                    existing = exp._params.get("_code_snapshot")
                    if isinstance(existing, str):        # legacy stored rows
                        existing = decode_param_value(existing)
                    lst = list(existing) if isinstance(existing, list) else []
                    entry = {"hash": h, "kind": "shellscript", "path": str(p)}
                    # Dedupe so a --resume doesn't append the same shell script
                    # once per resume.
                    if entry not in lst:
                        lst.append(entry)
                    exp.log_param("_code_snapshot", lst)
    except Exception as e:
        from ..core.utils import debug_log
        debug_log(f"could not snapshot calling script: {e}")


def _elapsed_duration(conn, exp_id: str, ts: str) -> float:
    """Wall time to record on a pipeline run finishing at *ts*.

    Thin alias for the shared rule in `core.db`; kept as a name because this
    module and its tests refer to it.
    """
    return accumulated_duration(conn, exp_id, ts)


def _gather_finish_metrics(args, exp_id, step, ts):
    """Parse the --metrics JSON file into metric rows. Returns (rows, count).

    Read-only: never touches the DB, so it can run before the atomic write.
    """
    if not args.metrics:
        return [], 0
    mpath = Path(args.metrics)
    if not mpath.exists():
        print(f"[exptrack] Warning: metrics file not found: {mpath}", file=sys.stderr)
        return [], 0
    try:
        raw = json.loads(mpath.read_text())
        flat = _flatten_dict(raw)
        numeric = {}
        for k, v in flat.items():
            # Strings (a script that formatted its numbers) and bools are not
            # metrics — say so per key rather than dropping them silently.
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                print(f"[exptrack] run-finish: skipping non-numeric value: {k}={v}",
                      file=sys.stderr)
                continue
            num = _finite_metric("run-finish", k, v)
            if num is not None:
                numeric[k] = num
    except Exception as e:
        print(f"[exptrack] Warning: could not parse metrics file: {e}", file=sys.stderr)
        return [], 0
    rows = [(exp_id, k, v, step, ts) for k, v in numeric.items()]
    return rows, len(numeric)


def _gather_finish_params(args, exp_id):
    """Parse --params KEY=VALUE pairs into param rows (read-only)."""
    if not args.params:
        return []
    params = {}
    for pair in args.params:
        if "=" in pair:
            k, v = pair.split("=", 1)
            params[normalize_flag_key(k)] = coerce_scalar(v)
    return [(exp_id, k, json.dumps(v)) for k, v in params.items()]


def _gather_finish_artifacts(conn, exp_id, ts):
    """Scan the experiment's output_dir for new files. Returns the files.

    Only reads the DB (dedup check); the inserts happen in the atomic write.
    """
    out_row = conn.execute(
        "SELECT output_dir FROM experiments WHERE id=?", (exp_id,)
    ).fetchone()
    out_dir = out_row["output_dir"] if out_row else None
    if not out_dir or not Path(out_dir).is_dir():
        return []
    hidden = {'.exptrack_run.env', '.DS_Store'}
    candidates = [p for p in Path(out_dir).rglob('*')
                  if p.is_file() and not p.name.startswith('.') and p.name not in hidden]
    # Fetch already-registered paths once, then dedup in memory (vs. one
    # SELECT per file).
    known = {r["path"] for r in conn.execute(
        "SELECT path FROM artifacts WHERE exp_id=?", (exp_id,)).fetchall()}
    files = []
    for p in candidates:
        try:
            resolved = str(p.resolve())
            if resolved not in known:
                known.add(resolved)
                files.append(p)
        except Exception as e:
            print(f"[exptrack] warning: could not register artifact: {e}", file=sys.stderr)
    return files


def _note_if_trashed(conn, exp_id: str, cmd: str) -> None:
    """Print a stderr notice when writing to a run that is in Trash.

    Explicit-ID pipeline commands keep working on a trashed run (a long job may
    outlive a hasty delete, and its numbers are still worth keeping), but the
    run is hidden from every list — so say so rather than letting the write
    disappear silently. Best-effort: never blocks the command.
    """
    try:
        row = conn.execute(
            "SELECT deleted_at FROM experiments WHERE id=?", (exp_id,)
        ).fetchone()
        if row and row["deleted_at"]:
            print(f"[exptrack] {cmd}: note: run {exp_id[:6]} is in Trash — "
                  "writing to a run hidden from the experiment list",
                  file=sys.stderr)
    except Exception:
        pass


def cmd_run_finish(args):
    """Mark an experiment as done from a shell script.

    Gathers metrics, params and new artifacts via reads first, then commits
    them together with the status update in a single transaction so a run is
    never left half-finished (e.g. metrics logged but status still 'running').
    """
    from ..core.queries import find_experiment
    conn = get_db()
    exp_row = find_experiment(conn, args.id, "id, name")
    if not exp_row:
        print(f"[exptrack] run-finish: experiment '{args.id}' not found", file=sys.stderr)
        sys.exit(1)

    exp_id = exp_row["id"]
    ts = datetime.now(timezone.utc).isoformat()
    _note_if_trashed(conn, exp_id, "run-finish")

    metric_rows, metric_count = _gather_finish_metrics(args, exp_id, args.step, ts)
    param_rows = _gather_finish_params(args, exp_id)
    artifact_files = _gather_finish_artifacts(conn, exp_id, ts)

    duration = _elapsed_duration(conn, exp_id, ts)

    real_cmd = getattr(args, "cmd", "")

    # Single atomic write: metrics + params + artifacts + status land together.
    with conn:
        if metric_rows:
            # source='pipeline' is what capture.md promises and what the
            # dashboard already styles a badge for; these writers omitted the
            # column entirely, so every shell-pipeline metric claimed to be an
            # auto-capture.
            conn.executemany(
                "INSERT INTO metrics (exp_id, key, value, step, ts, source) "
                "VALUES (?,?,?,?,?,'pipeline')",
                metric_rows)
        if param_rows:
            # Upsert, not OR REPLACE: OR REPLACE deletes the row and
            # re-inserts it, resetting a dashboard-edited param's `source` from
            # 'manual' back to the 'auto' column default.
            conn.executemany(
                "INSERT INTO params (exp_id, key, value) VALUES (?,?,?) "
                "ON CONFLICT(exp_id, key) DO UPDATE SET value=excluded.value",
                param_rows)
        # Through `register_artifact`, so a pipeline run's outputs get the
        # resolved path and content hash every other writer records — a bare
        # INSERT left rows `exptrack verify` could not check and the rename
        # and delete paths could not match.
        for p in artifact_files:
            register_artifact(conn, exp_id, p, label=p.name)
        # --cmd on run-finish records the real command (last writer wins over
        # any --cmd given at run-start).
        if real_cmd:
            conn.execute("UPDATE experiments SET command=? WHERE id=?",
                         (real_cmd, exp_id))
        conn.execute(
            "UPDATE experiments SET status='done', updated_at=?, duration_s=? WHERE id=?",
            (ts, duration, exp_id))

    if metric_count:
        print(f"[exptrack] Logged {metric_count} metrics from {Path(args.metrics).name}",
              file=sys.stderr)
    if artifact_files:
        if len(artifact_files) <= 5:
            for p in artifact_files:
                print(f"[exptrack] artifact: {p}", file=sys.stderr)
        else:
            print(f"[exptrack] {len(artifact_files)} artifacts registered", file=sys.stderr)

    m, s = divmod(duration, 60)
    print(f"[exptrack] done: {exp_row['name']}  ({int(m)}m {s:.0f}s)", file=sys.stderr)

    fire_end_plugins(conn, exp_id, "done", duration)


def fire_end_plugins(conn, exp_id: str, status: str, duration_s,
                     error: str | None = None) -> None:
    """Fire `on_finish` (status done) or `on_fail` for a run ended from the CLI.

    The one path for `run-finish`, `run-fail` and `finish`, which have no live
    `Experiment` to hand plugins. `run-fail` used to fire nothing, so a
    plugin like github_sync never heard about a shell-script failure. A plugin
    failure must not change the command's outcome — the run is already ended.
    """
    try:
        from ..plugins import make_exp_proxy
        from ..plugins import registry as plugin_reg
        plugin_reg.load_from_config(cfg.load())
        proxy = make_exp_proxy(conn, exp_id, status=status, duration_s=duration_s)
        if status == "failed":
            plugin_reg.on_fail(proxy, error or "")
        else:
            plugin_reg.on_finish(proxy)
    except Exception as e:
        print(f"[exptrack] warning: plugin hooks failed: {e}", file=sys.stderr)


def cmd_run_fail(args):
    """Mark an experiment as failed: exptrack run-fail $EXP_ID "reason" """
    from ..core.queries import find_experiment
    conn = get_db()
    exp_row = find_experiment(conn, args.id, "id, name, created_at")
    if not exp_row:
        print(f"[exptrack] run-fail: not found: {args.id}", file=sys.stderr); sys.exit(1)

    _note_if_trashed(conn, exp_row["id"], "run-fail")
    now = datetime.now(timezone.utc).isoformat()
    duration = _elapsed_duration(conn, exp_row["id"], now)
    reason = args.reason or "shell script exited non-zero"
    with conn:
        conn.execute(
            "INSERT INTO params (exp_id, key, value) VALUES (?,?,?) "
            "ON CONFLICT(exp_id, key) DO UPDATE SET value=excluded.value",
            (exp_row["id"], "error", json.dumps(reason))
        )
        conn.execute("""
            UPDATE experiments SET status='failed', updated_at=?, duration_s=? WHERE id=?
        """, (now, duration, exp_row["id"]))
    print(f"[exptrack] FAILED: {exp_row['name']}  -- {reason}", file=sys.stderr)
    fire_end_plugins(conn, exp_row["id"], "failed", duration, error=reason)


def cmd_log_metric(args):
    """Log a metric from shell: exptrack log-metric $EXP_ID loss 0.234 --step 10"""
    from ..core.queries import find_experiment
    conn = get_db()
    exp_row = find_experiment(conn, args.id, "id")
    if not exp_row:
        print(f"[exptrack] log-metric: not found: {args.id}", file=sys.stderr); sys.exit(1)

    exp_id = exp_row["id"]
    ts = datetime.now(timezone.utc).isoformat()

    if args.file:
        fpath = Path(args.file)
        if not fpath.exists():
            print(f"[exptrack] log-metric: file not found: {fpath}", file=sys.stderr); sys.exit(1)
        raw = json.loads(fpath.read_text())
        flat = _flatten_dict(raw)
        rows = []
        for k, v in flat.items():
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                continue
            num = _finite_metric("log-metric", k, v)
            if num is not None:
                rows.append((exp_id, k, num, args.step, ts))
    else:
        if args.key is None or args.value is None:
            print("[exptrack] log-metric: provide KEY VALUE or --file FILE", file=sys.stderr)
            sys.exit(1)
        num = _finite_metric("log-metric", args.key, args.value)
        if num is None:
            sys.exit(1)
        rows = [(exp_id, args.key, num, args.step, ts)]

    _note_if_trashed(conn, exp_id, "log-metric")

    with conn:
        conn.executemany(
            "INSERT INTO metrics (exp_id, key, value, step, ts, source) "
            "VALUES (?,?,?,?,?,'pipeline')", rows
        )
    for _, k, v, step, _ in rows:
        step_str = f" step={step}" if step is not None else ""
        print(f"[exptrack] metric: {k}={v}{step_str}", file=sys.stderr)


def cmd_log_artifact(args):
    """Register an output file: exptrack log-artifact $EXP_ID path/to/file.pt --label model"""
    from ..core.queries import find_experiment
    conn = get_db()
    exp_row = find_experiment(conn, args.id, "id")
    if not exp_row:
        print(f"[exptrack] log-artifact: not found: {args.id}", file=sys.stderr); sys.exit(1)

    # Support piped content via --stdin or path='-'
    if getattr(args, 'stdin', False) or args.path == '-':
        content = sys.stdin.buffer.read()
        from .. import config as _cfg
        out_dir = _cfg.project_root() / '.exptrack' / 'outputs'
        out_dir.mkdir(parents=True, exist_ok=True)
        label = args.label or 'stdin_capture'
        out_path = out_dir / f"{exp_row['id'][:8]}_{label}"
        out_path.write_bytes(content)
        args.path = str(out_path)

    label = args.label or Path(args.path).name
    # Through the shared writer: resolved path, content hash, and dedupe on
    # (run, path). A bare INSERT here left relative paths with NULL hashes, so
    # three invocations made three rows and `exptrack verify` had nothing to
    # check them against.
    with conn:
        inserted = register_artifact(conn, exp_row["id"], args.path, label=label)
    if inserted:
        print(f"[exptrack] Artifact: {label} -> {args.path}", file=sys.stderr)
    else:
        print(f"[exptrack] Artifact already registered: {args.path}", file=sys.stderr)


def cmd_unlink_artifact(args):
    """Detach files from a run: exptrack unlink-artifact $EXP_ID files/plot.png

    The manual override for a claim that is wrong. A run's artifact row says
    "this run produced this file", and two things make that stop being true: a
    later run overwrote the file, or the row was never this run's to hold. The
    row is what a delete consults, so a wrong one either protects a file nobody
    needs or drags a live file into somebody else's delete.

    This removes the *record* only — the file on disk is never touched, which is
    the opposite of `exptrack rm`. `exptrack log-artifact` is the other
    direction: attach a file to the run that actually produced it.
    """
    from ..core.db import _norm_path
    from ..core.queries import find_experiment
    conn = get_db()
    exp_row = find_experiment(conn, args.id, "id, name")
    if not exp_row:
        print(f"[exptrack] unlink-artifact: not found: {args.id}", file=sys.stderr)
        sys.exit(1)

    removed = 0
    with conn:
        for raw in args.path:
            norm = _norm_path(raw)
            rows = conn.execute(
                "SELECT rowid AS rid, path FROM artifacts WHERE exp_id=?",
                (exp_row["id"],),
            ).fetchall()
            hit = [r for r in rows if _norm_path(r["path"] or "") == norm]
            if not hit:
                print(f"[exptrack] not attached to {exp_row['id'][:6]}: {raw}",
                      file=sys.stderr)
                continue
            for r in hit:
                conn.execute("DELETE FROM artifacts WHERE rowid=?", (r["rid"],))
                removed += 1
            print(f"[exptrack] detached: {raw}", file=sys.stderr)
    if removed:
        print(col(f"Detached {removed} artifact record(s) from "
                  f"{exp_row['name']} ({exp_row['id'][:6]}). "
                  f"The file(s) on disk were not touched.", G), file=sys.stderr)


def cmd_log_output(args):
    """Capture piped stdout as a log: some_command | exptrack log-output $EXP_ID --label training"""
    from ..core.queries import find_experiment
    conn = get_db()
    exp_row = find_experiment(conn, args.id, "id, name, output_dir")
    if not exp_row:
        print(f"[exptrack] log-output: not found: {args.id}", file=sys.stderr); sys.exit(1)

    # Determine output path
    out_dir = exp_row["output_dir"]
    if not out_dir:
        from .. import config as _cfg
        out_dir = str(_cfg.project_root() / '.exptrack' / 'outputs')
    Path(out_dir).mkdir(parents=True, exist_ok=True)

    label = args.label or "output"
    log_path = Path(out_dir) / f"{label}.log"

    # Read from stdin and write to log file, echoing to stderr
    try:
        with open(log_path, "w") as f:
            for line in sys.stdin:
                f.write(line)
                if not args.quiet:
                    sys.stderr.write(line)
    except KeyboardInterrupt:
        pass

    # Register as artifact
    with conn:
        register_artifact(conn, exp_row["id"], log_path, label=f"[log] {label}")
    print(f"[exptrack] Output captured: {log_path}", file=sys.stderr)


def cmd_log_result(args):
    """Manually log a result (key=value) to an experiment.

    Unlike log-metric which is for time-series data, log-result is for
    final outcomes like accuracy, F1 score, etc. Results are stored as
    metrics with source=manual to distinguish them.

    Usage:
        exptrack log-result $EXP_ID accuracy 0.95
        exptrack log-result $EXP_ID --file results.json
        echo '{"accuracy": 0.95}' | exptrack log-result $EXP_ID --file -
    """
    from ..core.queries import find_experiment
    conn = get_db()
    exp_row = find_experiment(conn, args.id, "id")
    if not exp_row:
        print(f"[exptrack] log-result: not found: {args.id}", file=sys.stderr); sys.exit(1)

    exp_id = exp_row["id"]
    ts = datetime.now(timezone.utc).isoformat()
    source = getattr(args, 'source', 'manual')

    results = {}  # key -> float
    if args.file:
        # Read from file or stdin
        if args.file == '-':
            _MAX_STDIN_BYTES = 10 * 1024 * 1024  # 10 MB cap
            stdin_data = sys.stdin.read(_MAX_STDIN_BYTES + 1)
            if len(stdin_data) > _MAX_STDIN_BYTES:
                print(f"[exptrack] log-result: stdin exceeds {_MAX_STDIN_BYTES // (1024*1024)} MB limit",
                      file=sys.stderr)
                sys.exit(1)
            raw = json.loads(stdin_data)
        else:
            fpath = Path(args.file)
            if not fpath.exists():
                print(f"[exptrack] log-result: file not found: {fpath}", file=sys.stderr)
                sys.exit(1)
            raw = json.loads(fpath.read_text())
        flat = _flatten_dict(raw)
        for k, v in flat.items():
            if isinstance(v, bool):
                continue
            num = _finite_metric("log-result", k, v)
            if num is not None:
                results[k] = num
    else:
        if args.key is None or args.value is None:
            print("[exptrack] log-result: provide KEY VALUE or --file FILE", file=sys.stderr)
            sys.exit(1)
        num = _finite_metric("log-result", args.key, args.value)
        if num is None:
            sys.exit(1)
        results[args.key] = num

    if not results:
        return

    with conn:
        for k, v in results.items():
            # Remove any legacy _result:* param entry
            conn.execute(
                "DELETE FROM params WHERE exp_id=? AND key=?",
                (exp_id, f"_result:{k}")
            )
            # Store in metrics table with source tag
            conn.execute(
                "INSERT INTO metrics (exp_id, key, value, step, ts, source) "
                "VALUES (?,?,?,NULL,?,?)",
                (exp_id, k, v, ts, source)
            )
    conn.commit()
    for k, v in results.items():
        print(f"[exptrack] result: {k}={v} (source: {source})", file=sys.stderr)


def cmd_link_dir(args):
    """Link a log/tensorboard/output directory to an experiment.

    Usage:
        exptrack link-dir $EXP_ID ./logs/run_42 --label tensorboard
        exptrack link-dir $EXP_ID ./checkpoints --label checkpoints
    """
    from ..core.queries import find_experiment
    conn = get_db()
    exp_row = find_experiment(conn, args.id, "id")
    if not exp_row:
        print(f"[exptrack] link-dir: not found: {args.id}", file=sys.stderr); sys.exit(1)

    dir_path = Path(args.path).resolve()
    if not dir_path.exists():
        print(f"[exptrack] link-dir: path not found: {dir_path}", file=sys.stderr)
        sys.exit(1)

    label = args.label or dir_path.name

    # Register the directory itself as an artifact
    with conn:
        register_artifact(conn, exp_row["id"], dir_path, label=f"[dir] {label}")

    # Scan files in directory and register them too
    if dir_path.is_dir():
        file_count = 0
        for p in dir_path.rglob('*'):
            if not p.is_file():
                continue
            if register_artifact(conn, exp_row["id"], p, label=p.name):
                file_count += 1
        if file_count:
            conn.commit()
            print(f"[exptrack] Linked directory: {dir_path} ({file_count} files)", file=sys.stderr)
        else:
            conn.commit()
            print(f"[exptrack] Linked directory: {dir_path} (empty)", file=sys.stderr)
    else:
        conn.commit()
        print(f"[exptrack] Linked file: {dir_path}", file=sys.stderr)


def _validated_created_at(date_str, now: str) -> str:
    """Validate ``--date`` as ISO-8601, or die with a clear message.

    ``created_at`` is later read back with ``datetime.fromisoformat`` (run-finish,
    run-fail, ``db.finish_experiment``), so an arbitrary string crashes those
    commands *before* the run is marked done — leaving it stuck 'running'.
    """
    if not date_str or not date_str.strip():
        return now
    value = date_str.strip()
    try:
        datetime.fromisoformat(value)
    except (ValueError, TypeError):
        die(f"create: --date must be an ISO-8601 timestamp "
            f"(e.g. 2026-07-31 or 2026-07-31T14:30:00), got: {value}")
    return value


def cmd_create(args):
    """Create a manual experiment entry for runs done outside exptrack."""
    import uuid

    conn = get_db()
    exp_id = uuid.uuid4().hex[:12]
    now = datetime.now(timezone.utc).isoformat()
    created_at = _validated_created_at(args.date, now)
    name = args.name.strip()

    conf = cfg.load()
    project = conf.get("project", "")

    tags = args.tags or []
    tags_json = json.dumps(tags) if tags else "[]"
    notes = args.notes.strip() if args.notes else None
    script = args.script.strip() if args.script else None
    command = args.command.strip() if args.command else None

    conn.execute(
        """INSERT INTO experiments
           (id, project, name, status, created_at, updated_at,
            script, command, hostname, python_ver, notes, tags, studies)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (exp_id, project, name, args.status, created_at, now,
         script, command, None, None, notes, tags_json, "[]")
    )

    # Parse and insert params
    if args.params:
        try:
            params = json.loads(args.params)
            if isinstance(params, dict):
                for k, v in params.items():
                    conn.execute(
                        "INSERT INTO params (exp_id, key, value) VALUES (?,?,?)",
                        (exp_id, k, json.dumps(v))
                    )
        except json.JSONDecodeError:
            print("[exptrack] Warning: could not parse --params as JSON", file=sys.stderr)

    # Parse and insert metrics
    if args.metrics:
        try:
            metrics = json.loads(args.metrics)
            if isinstance(metrics, dict):
                for k, v in metrics.items():
                    num_val = _finite_metric("create", k, v)
                    if num_val is None:
                        continue
                    conn.execute(
                        "INSERT INTO metrics (exp_id, key, value, step, ts, source) VALUES (?,?,?,0,?,?)",
                        (exp_id, k, num_val, now, "manual")
                    )
        except json.JSONDecodeError:
            print("[exptrack] Warning: could not parse --metrics as JSON", file=sys.stderr)

    conn.commit()
    print(f"[exptrack] Created experiment: {name} ({exp_id})", file=sys.stderr)
