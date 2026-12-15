"""Tests for exptrack CLI commands — smoke tests calling command functions directly."""
from __future__ import annotations

import io
import json
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace


def _capture_output(func, *args):
    """Run *func* while capturing both stdout and stderr.

    Returns ``(stdout_str, stderr_str)``.
    """
    old_out, old_err = sys.stdout, sys.stderr
    sys.stdout = out_buf = io.StringIO()
    sys.stderr = err_buf = io.StringIO()
    try:
        func(*args)
    finally:
        sys.stdout = old_out
        sys.stderr = old_err
    return out_buf.getvalue(), err_buf.getvalue()


# ---------------------------------------------------------------------------
# cmd_init
# ---------------------------------------------------------------------------

def test_cmd_init_creates_exptrack_dir(tmp_path, monkeypatch):
    """cmd_init creates the .exptrack directory and config.json."""
    from exptrack import config as cfg

    # Start with a bare directory (no .exptrack yet)
    monkeypatch.chdir(tmp_path)
    cfg._root_cache = None
    cfg._cache = None
    monkeypatch.setattr(cfg, "_root_cache", None)
    monkeypatch.setattr(cfg, "_cache", None)
    # Patch project_root to return tmp_path (since there's no .git or .exptrack yet)
    monkeypatch.setattr(cfg, "project_root", lambda: tmp_path)

    from exptrack.cli.admin_cmds import cmd_init

    args = SimpleNamespace(name="myproject", here=False)
    _capture_output(cmd_init, args)

    assert (tmp_path / ".exptrack").is_dir(), ".exptrack/ should be created"
    assert (tmp_path / ".exptrack" / "config.json").is_file(), "config.json should exist"

    # Config should contain the project name
    data = json.loads((tmp_path / ".exptrack" / "config.json").read_text())
    assert data.get("project") == "myproject"


def test_cmd_init_patches_gitignore(tmp_path, monkeypatch):
    """cmd_init appends exptrack rules to .gitignore."""
    from exptrack import config as cfg

    monkeypatch.chdir(tmp_path)
    cfg._root_cache = None
    cfg._cache = None
    monkeypatch.setattr(cfg, "_root_cache", None)
    monkeypatch.setattr(cfg, "_cache", None)
    monkeypatch.setattr(cfg, "project_root", lambda: tmp_path)

    from exptrack.cli.admin_cmds import cmd_init

    args = SimpleNamespace(name="", here=False)
    _capture_output(cmd_init, args)

    gitignore = tmp_path / ".gitignore"
    assert gitignore.exists(), ".gitignore should be created or updated"
    text = gitignore.read_text()
    assert ".exptrack/experiments.db" in text


# ---------------------------------------------------------------------------
# cmd_stale
# ---------------------------------------------------------------------------

def test_cmd_stale_marks_old_running_experiments(tmp_project):
    """cmd_stale marks experiments running longer than --hours as failed."""
    from exptrack.cli.admin_cmds import cmd_stale
    from exptrack.core import Experiment, get_db

    # Create an experiment and manually backdate its created_at
    exp = Experiment(script="train.py")
    eid = exp.id

    conn = get_db()
    old_time = (datetime.now(timezone.utc) - timedelta(hours=50)).isoformat()
    conn.execute(
        "UPDATE experiments SET created_at=? WHERE id=?", (old_time, eid)
    )
    conn.commit()

    # Verify it's still running
    row = conn.execute(
        "SELECT status FROM experiments WHERE id=?", (eid,)
    ).fetchone()
    assert row["status"] == "running"

    # Run cmd_stale with --hours=24
    args = SimpleNamespace(hours=24)
    _capture_output(cmd_stale, args)

    # Should now be marked as failed
    row = conn.execute(
        "SELECT status FROM experiments WHERE id=?", (eid,)
    ).fetchone()
    assert row["status"] == "failed", (
        f"Expected 'failed' after stale detection, got '{row['status']}'"
    )


def test_cmd_stale_ignores_recent_experiments(tmp_project):
    """cmd_stale does not touch experiments that are still within the threshold."""
    from exptrack.cli.admin_cmds import cmd_stale
    from exptrack.core import Experiment, get_db

    exp = Experiment(script="train.py")
    eid = exp.id

    # Run cmd_stale with --hours=24 (experiment was just created)
    args = SimpleNamespace(hours=24)
    _capture_output(cmd_stale, args)

    conn = get_db()
    row = conn.execute(
        "SELECT status FROM experiments WHERE id=?", (eid,)
    ).fetchone()
    assert row["status"] == "running", "Recent experiment should not be marked stale"

    # Clean up
    exp.finish()


# ---------------------------------------------------------------------------
# Regression tests for bugs found in the stability hunt
# ---------------------------------------------------------------------------

def test_clean_excludes_trashed_runs(tmp_project):
    """`clean` must not permanently delete already-trashed runs (data loss).

    Regression: the failed-run and --older-than selects omitted
    `deleted_at IS NULL`, so a soft-deleted run was fed to a permanent delete."""
    from exptrack.cli.mutate_cmds import cmd_clean
    from exptrack.core import Experiment, get_db

    live = Experiment(script="train.py"); live.fail("boom")
    trashed = Experiment(script="train.py"); trashed.fail("boom")
    conn = get_db()
    conn.execute("UPDATE experiments SET deleted_at=? WHERE id=?",
                 ("2026-01-01T00:00:00", trashed.id))
    conn.commit()

    out, _ = _capture_output(cmd_clean, SimpleNamespace(dry_run=True))
    assert live.id[:6] in out            # a real failed run is offered for cleaning
    assert trashed.id[:6] not in out     # the already-trashed one is left alone


def test_fmt_g_handles_none():
    """A NULL metric value must render as '--', not crash the format spec."""
    from exptrack.cli.inspect_cmds import _fmt_g
    assert _fmt_g(None).strip() == "--"
    assert _fmt_g(0.5).strip() == "0.5"


def test_show_survives_null_metric_value(tmp_project):
    """`show` must not TypeError on a metric whose value is NULL (legacy DB)."""
    from exptrack.cli.inspect_cmds import cmd_show
    from exptrack.core import Experiment, get_db

    exp = Experiment(script="train.py"); exp.finish()
    conn = get_db()
    conn.execute("INSERT INTO metrics (exp_id, key, value, step) VALUES (?,?,?,?)",
                 (exp.id, "loss", None, 0))
    conn.commit()

    out, _ = _capture_output(cmd_show, SimpleNamespace(id=exp.id))  # must not raise
    assert "loss" in out


def test_tag_exits_nonzero_on_unknown_id(tmp_project):
    """tag/untag must fail (like note/study) when an id doesn't resolve, so a
    script tagging a list can detect a typo."""
    import pytest

    from exptrack.cli.mutate_cmds import cmd_tag
    from exptrack.core import Experiment

    Experiment(script="train.py").finish()  # one real run exists
    with pytest.raises(SystemExit) as e:
        _capture_output(cmd_tag, SimpleNamespace(id=["zzzznope", "mytag"]))
    assert e.value.code != 0


def test_fix_perms_is_reachable_from_the_cli():
    """The warning tells the user to run `exptrack fix-perms`, so it has to
    exist as a command — a warning naming a command that does not parse is
    worse than the raw chmod it replaced.

    The behaviour itself is asserted in tests/test_dashboard_perms.py, which
    skips on Windows because POSIX modes are inert there; this runs
    everywhere.
    """
    from exptrack.cli.main import _DISPATCH, _build_parser

    assert "fix-perms" in _DISPATCH
    args = _build_parser().parse_args(["fix-perms"])
    assert args._subcmd == "fix-perms"


# ---------------------------------------------------------------------------
# name-keys
# ---------------------------------------------------------------------------

def _name_keys(script="", keys=None, clear=False):
    from exptrack.cli.mutate_cmds import cmd_name_keys
    return _capture_output(cmd_name_keys,
                           SimpleNamespace(script=script, keys=keys or [], clear=clear))


def test_name_keys_set_show_clear(tmp_project):
    from exptrack import config as cfg

    _name_keys("train.py", ["lambda", "data_dir"])
    stored = json.loads(cfg.config_path().read_text(encoding="utf-8"))
    assert stored["naming"]["keys_by_script"] == {"train.py": ["lambda", "data_dir"]}
    out, _ = _name_keys("train.py")
    assert "lambda" in out and "data_dir" in out
    out, _ = _name_keys()
    assert "train.py" in out
    _name_keys("train.py", clear=True)
    cfg.reload()
    assert cfg.load()["naming"]["keys_by_script"] == {}


def test_name_keys_rejects_outside_absolute(tmp_project):
    import pytest
    with pytest.raises(SystemExit) as e:
        _name_keys("C:/elsewhere/x.py" if sys.platform == "win32" else "/elsewhere/x.py", ["lr"])
    assert e.value.code != 0


def test_name_keys_relative_normalised(tmp_project):
    from exptrack import config as cfg
    _name_keys("./scripts/train.py", ["lr"])
    cfg.reload()
    assert cfg.load()["naming"]["keys_by_script"] == {"scripts/train.py": ["lr"]}


def test_show_prints_why_a_run_failed(tmp_project):
    """A failed run's page says what broke: the end of the traceback, not
    only `status=failed` with the error left in stderr.log."""
    from exptrack.cli.inspect_cmds import cmd_show
    from exptrack.core import Experiment

    exp = Experiment(script="train.py")
    tb = ("Traceback (most recent call last):\n"
          '  File "train.py", line 10, in <module>\n'
          "    raise RuntimeError('loss went nan lol')\n"
          "RuntimeError: loss went nan lol\n")
    exp.fail("loss went nan lol", traceback=tb)
    out, _ = _capture_output(cmd_show, SimpleNamespace(id=exp.id))
    assert "Error" in out
    assert "RuntimeError: loss went nan lol" in out
    assert 'line 10' in out


def test_show_says_interrupted_not_crashed(tmp_project):
    from exptrack.cli.inspect_cmds import cmd_show
    from exptrack.core import Experiment

    exp = Experiment(script="train.py")
    exp.fail("KeyboardInterrupt", interrupted=True)
    out, _ = _capture_output(cmd_show, SimpleNamespace(id=exp.id))
    assert "Interrupted" in out


def test_show_done_run_has_no_error_section(tmp_project):
    from exptrack.cli.inspect_cmds import cmd_show
    from exptrack.core import Experiment

    exp = Experiment(script="train.py"); exp.finish()
    out, _ = _capture_output(cmd_show, SimpleNamespace(id=exp.id))
    assert "-- Error" not in out


def test_md_is_accepted_for_markdown():
    from exptrack.cli.main import _build_parser
    p = _build_parser()
    assert p.parse_args(["export", "abc", "--format", "md"]).format == "markdown"
    assert p.parse_args(["compare", "a", "b", "--format", "md"]).format == "markdown"


def test_history_without_a_notebook_lists_what_it_has(tmp_project):
    from exptrack import config as cfg
    from exptrack.cli.inspect_cmds import cmd_history
    from exptrack.cli.main import _build_parser

    args = _build_parser().parse_args(["history"])
    (cfg.project_root() / ".exptrack" / "notebook_history" / "explore").mkdir(parents=True)
    out, _ = _capture_output(cmd_history, args)
    assert "explore" in out


def test_vs_reference_takes_run_ids(tmp_project):
    from exptrack.cli.inspect_cmds import cmd_vs_reference
    from exptrack.cli.main import _build_parser
    from exptrack.core import Experiment, get_db
    from exptrack.core.reference import set_reference

    runs = []
    for v in (0.5, 0.6, 0.7):
        e = Experiment(script="train.py"); e.log_metric("acc", v); e.finish()
        runs.append(e)
    conn = get_db()
    set_reference(conn, runs[0].id); conn.commit()
    args = _build_parser().parse_args(["vs-reference", runs[2].id[:8]])
    out, _ = _capture_output(cmd_vs_reference, args)
    assert runs[2].name[:32] in out
    assert runs[1].name[:32] not in out
