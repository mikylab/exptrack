"""L3: content-addressed code snapshots + real-command capture."""
from __future__ import annotations

import json
from types import SimpleNamespace

from exptrack.core.db import get_code_snapshot, get_db


def test_script_source_snapshotted(tmp_project):
    """capture_script_snapshot stores the full script source, content-addressed."""
    from exptrack.core import Experiment
    from exptrack.core.script_snapshot import capture_script_snapshot

    script = tmp_project / "train.py"
    script.write_text("lr = 0.01\nprint('train')\n")
    exp = Experiment(script=str(script))
    capture_script_snapshot(exp, str(script))
    exp.finish()

    snap = exp._params.get("_code_snapshot")
    assert snap, "run should reference a code snapshot"
    # log_param stores the native list (encoded once for the DB, not pre-encoded).
    entries = json.loads(snap) if isinstance(snap, str) else snap
    assert entries[0]["kind"] == "script"
    conn = get_db()
    stored = get_code_snapshot(conn, entries[0]["hash"])
    assert stored is not None
    assert "lr = 0.01" in stored["content"]


def test_snapshot_dedups_across_runs(tmp_project):
    """Two runs of the same unchanged script store one snapshot row."""
    from exptrack.core import Experiment
    from exptrack.core.script_snapshot import capture_script_snapshot

    script = tmp_project / "train.py"
    script.write_text("x = 1\n")
    for _ in range(3):
        exp = Experiment(script=str(script))
        capture_script_snapshot(exp, str(script))
        exp.finish()
    conn = get_db()
    n = conn.execute(
        "SELECT COUNT(*) FROM code_snapshots WHERE kind='script'"
    ).fetchone()[0]
    assert n == 1  # deduped


def test_ipynb_never_snapshotted(tmp_project):
    """A .ipynb path is never stored as a code snapshot (design constraint)."""
    from exptrack.core import Experiment
    from exptrack.core.script_snapshot import capture_script_snapshot

    nb = tmp_project / "explore.ipynb"
    nb.write_text('{"cells": []}\n')
    exp = Experiment(script=str(nb))
    capture_script_snapshot(exp, str(nb))
    exp.finish()
    conn = get_db()
    # The run's environment record shares the table; it is not source.
    n = conn.execute("SELECT COUNT(*) FROM code_snapshots "
                     "WHERE kind != 'environment'").fetchone()[0]
    assert n == 0


def test_run_start_records_real_command(tmp_project):
    """--cmd on run-start records the real command, not the wrapper argv."""
    import contextlib
    import io

    from exptrack.cli.pipeline_cmds import cmd_run_start
    buf = io.StringIO()
    args = SimpleNamespace(name="", script="train.py", tags=None, study="",
                           stage=None, stage_name=None, notes="", params=["--lr", "0.01"],
                           cmd="python train.py --lr 0.01", resume=None)
    with contextlib.redirect_stdout(buf):
        cmd_run_start(args)
    out = buf.getvalue()
    exp_id = next(l for l in out.splitlines() if l.startswith("export EXP_ID=")).split('"')[1]

    conn = get_db()
    cmd = conn.execute("SELECT command FROM experiments WHERE id=?", (exp_id,)).fetchone()["command"]
    assert cmd == "python train.py --lr 0.01"


def test_run_finish_cmd_overrides(tmp_project):
    """--cmd on run-finish overrides the command (last writer wins)."""
    import contextlib
    import io

    from exptrack.cli.pipeline_cmds import cmd_run_finish, cmd_run_start
    buf = io.StringIO()
    args = SimpleNamespace(name="", script="train.py", tags=None, study="",
                           stage=None, stage_name=None, notes="", params=[],
                           cmd="", resume=None)
    with contextlib.redirect_stdout(buf):
        cmd_run_start(args)
    exp_id = next(
        l for l in buf.getvalue().splitlines() if l.startswith("export EXP_ID=")
    ).split('"')[1]

    cmd_run_finish(SimpleNamespace(id=exp_id, metrics=None, step=None,
                                   params=None, cmd="python eval.py"))
    conn = get_db()
    cmd = conn.execute("SELECT command FROM experiments WHERE id=?", (exp_id,)).fetchone()["command"]
    assert cmd == "python eval.py"


def test_script_git_calls_are_non_interactive(tmp_project, monkeypatch):
    """script_snapshot's `git ls-files`/`git diff HEAD` must run through git.py's
    non-interactive hardening (GIT_TERMINAL_PROMPT=0, GIT_OPTIONAL_LOCKS=0,
    stdin=DEVNULL) rather than a bare subprocess — the stated invariant is 'git
    capture must be non-interactive and never block', and these two call sites
    used to reach around it."""
    import subprocess

    from exptrack.core import script_snapshot as ss

    calls = []
    real_run = subprocess.run

    def spy(cmd, *a, **kw):
        if cmd and cmd[0] == "git":
            calls.append(kw)
        return real_run(cmd, *a, **kw)

    monkeypatch.setattr(subprocess, "run", spy)  # reached via core.git._run_git

    tmp_path = tmp_project  # already a git project via the fixture
    script = tmp_path / "train.py"
    script.write_text("print('hi')\n")
    ss._tracked_status(tmp_path, "train.py")
    ss._script_facts(str(script))

    assert calls, "no git subprocess was invoked"
    for kw in calls:
        env = kw.get("env") or {}
        assert env.get("GIT_TERMINAL_PROMPT") == "0", "missing non-interactive env"
        assert env.get("GIT_OPTIONAL_LOCKS") == "0", "missing lock-skip env"
        assert kw.get("stdin") is subprocess.DEVNULL, "stdin not detached"
