"""For someone who keeps no notes: a recap of the week, a nudge to write one
line when it matters, and `show` saying what changed since the previous run."""
import io
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from exptrack.core import Experiment, get_db

REPO_ROOT = Path(__file__).resolve().parent.parent


def _capture(func, *args):
    old_out, old_err = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = io.StringIO(), io.StringIO()
    try:
        func(*args)
        return sys.stdout.getvalue(), sys.stderr.getvalue()
    finally:
        sys.stdout, sys.stderr = old_out, old_err


def _run(acc=None, fail=None, script="train.py", **params):
    e = Experiment(script=script)
    if params:
        e.log_params(params)
    if acc is not None:
        e.log_metric("val_acc", acc)
    if fail:
        e.fail(fail, traceback=f"Traceback...\nRuntimeError: {fail}\n")
    else:
        e.finish()
    return e


def test_recap_summarises_each_script(tmp_project):
    from exptrack.core.recap import build_recap, render_recap
    _run(0.8, lr=0.1, seed=0)
    best = _run(0.9, lr=0.3, seed=1)
    _run(fail="loss went nan", lr=5.0, seed=0)
    noted = _run(0.7, script="eval.py", split="test")
    conn = get_db()
    conn.execute("UPDATE experiments SET notes=? WHERE id=?", ("odd dip\nmore", noted.id))
    conn.commit()
    since = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    rec = build_recap(conn, since)
    assert rec["runs"] == 4
    text = render_recap(rec)
    assert "train.py: 3 runs (2 done, 1 failed)" in text
    assert "Best val_acc: 0.9" in text and best.id[:6] in text
    assert "Tried: lr 0.1, 0.3, 5" in text or "Tried: lr" in text
    assert "error" not in text.split("Tried:")[1].split("\n")[0]
    assert "Seeds: 2" in text
    assert "RuntimeError: loss went nan" in text
    assert "Note on " + noted.id[:6] + ": odd dip" in text
    md = render_recap(rec, markdown=True)
    assert md.startswith("# Recap") and "## train.py" in md


def test_recap_command_and_window(tmp_project):
    from exptrack.cli.inspect_cmds import cmd_recap
    from exptrack.cli.main import _build_parser
    old = _run(0.5)
    conn = get_db()
    conn.execute("UPDATE experiments SET created_at=? WHERE id=?",
                 ((datetime.now(timezone.utc) - timedelta(days=30)).isoformat(), old.id))
    conn.commit()
    _run(0.6)
    out, _ = _capture(cmd_recap, _build_parser().parse_args(["recap", "--since", "7d"]))
    assert "1 runs" in out
    out, _ = _capture(cmd_recap, _build_parser().parse_args(["recap", "--since", "60d",
                                                             "--format", "md"]))
    assert out.startswith("# Recap") and "2 runs" in out


def test_note_last_goes_to_the_newest_run(tmp_project):
    from exptrack.cli.main import _build_parser
    from exptrack.cli.mutate_cmds import cmd_note
    _run(0.1)
    newest = _run(0.2)
    _capture(cmd_note, _build_parser().parse_args(["note", "--last", "lr too high?"]))
    row = get_db().execute("SELECT notes FROM experiments WHERE id=?", (newest.id,)).fetchone()
    assert "lr too high?" in row["notes"]


def test_show_says_what_changed_since_the_previous_run(tmp_project):
    from exptrack.cli.inspect_cmds import cmd_show
    _run(0.5, lr=0.1)
    e = _run(0.7, lr=0.3)
    out, _ = _capture(cmd_show, SimpleNamespace(id=e.id))
    assert "Changed since previous" in out
    assert "lr 0.1→0.3" in out or "lr 0.1->0.3" in out


def _wrapped(root, script):
    (root / "train.py").write_text(script)
    env = {**os.environ}
    env["PYTHONPATH"] = str(REPO_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run([sys.executable, "-m", "exptrack", "train.py"],
                          cwd=str(root), capture_output=True, text=True, env=env)


def test_a_crash_or_a_new_best_suggests_a_note(tmp_path):
    (tmp_path / ".exptrack").mkdir()
    (tmp_path / ".exptrack" / "config.json").write_text(json.dumps({
        "db": ".exptrack/experiments.db", "outputs_dir": "outputs"}))
    first = _wrapped(tmp_path, "print('val_acc=0.5')\n")
    assert "exptrack note" not in first.stderr        # nothing to beat yet
    better = _wrapped(tmp_path, "print('val_acc=0.9')\n")
    assert "new best val_acc" in better.stderr
    # The run's own id, not --last: another run may have ended meanwhile.
    assert re.search(r'exptrack note [0-9a-f]{6} "', better.stderr)
    worse = _wrapped(tmp_path, "print('val_acc=0.6')\n")
    assert "exptrack note" not in worse.stderr
    crash = _wrapped(tmp_path, "raise ValueError('bad shape')\n")
    assert re.search(r'exptrack note [0-9a-f]{6} "', crash.stderr)


def test_note_last_skips_a_run_still_going_and_names_the_run(tmp_project):
    from exptrack.cli.main import _build_parser
    from exptrack.cli.mutate_cmds import cmd_note
    ended = _run(0.1)
    Experiment(script="sweep.py")          # still running, newer
    _, err = _capture(cmd_note, _build_parser().parse_args(["note", "--last", "why"]))
    row = get_db().execute("SELECT notes FROM experiments WHERE id=?", (ended.id,)).fetchone()
    assert "why" in row["notes"]
    assert ended.id[:6] in err


def test_note_refuses_an_id_and_last_together(tmp_project):
    import pytest

    from exptrack.cli.main import _build_parser
    from exptrack.cli.mutate_cmds import cmd_note
    e = _run(0.1)
    with pytest.raises(SystemExit):
        _capture(cmd_note, _build_parser().parse_args(["note", e.id, "--last", "x"]))


def test_recap_keeps_the_newest_runs_when_capped(tmp_project):
    from exptrack.core.recap import build_recap
    old = _run(0.1)
    new = _run(0.2)
    conn = get_db()
    conn.execute("UPDATE experiments SET created_at=? WHERE id=?",
                 ((datetime.now(timezone.utc) - timedelta(days=2)).isoformat(), old.id))
    conn.commit()
    since = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    rec = build_recap(conn, since, limit=1)
    assert rec["runs"] == 1
    assert new.id[:6] in json.dumps(rec, default=str)


def test_recap_does_not_count_diff_markers_as_uncommitted(tmp_project):
    from exptrack.core.recap import build_recap
    e = _run(0.5)
    conn = get_db()
    conn.execute("UPDATE experiments SET git_diff=? WHERE id=?", ("[capture-failed]", e.id))
    conn.commit()
    since = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    rec = build_recap(conn, since)
    assert all(sc["uncommitted"] == 0 for sc in rec["scripts"])


def test_note_last_is_the_run_that_ended_last(tmp_project):
    from exptrack.cli.main import _build_parser
    from exptrack.cli.mutate_cmds import cmd_note
    long_run, short_run = _run(0.1), _run(0.2)
    conn = get_db()
    now = datetime.now(timezone.utc)
    # long: started 3 h ago, ran 3 h (ended now); short: started 2 h ago, ran 10 min
    conn.execute("UPDATE experiments SET created_at=?, duration_s=? WHERE id=?",
                 ((now - timedelta(hours=3)).isoformat(), 3 * 3600, long_run.id))
    conn.execute("UPDATE experiments SET created_at=?, duration_s=? WHERE id=?",
                 ((now - timedelta(hours=2)).isoformat(), 600, short_run.id))
    conn.commit()
    _capture(cmd_note, _build_parser().parse_args(["note", "--last", "converged"]))
    row = get_db().execute("SELECT notes FROM experiments WHERE id=?",
                           (long_run.id,)).fetchone()
    assert "converged" in (row["notes"] or "")

