"""Metrics read from what a script printed.

A script that prints `epoch 4 loss=0.08 val_acc=0.96` and never calls
log_metric recorded no metrics under `exptrack run`, so `top`, the charts and
every delta were empty for the commonest way a quick script reports progress.
"""
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from exptrack.capture.printed_metrics import parse_printed_metrics

REPO_ROOT = Path(__file__).resolve().parent.parent


def _parse(text, params=None):
    return parse_printed_metrics(text, params or {})


def test_key_value_lines_with_epoch_as_step():
    got = _parse("epoch 0 loss=0.5 val_acc=0.8\nepoch 1 loss=0.4 val_acc=0.85\n")
    assert got == {"loss": [(0, 0.5), (1, 0.4)], "val_acc": [(0, 0.8), (1, 0.85)]}


def test_colon_form_percent_and_scientific():
    got = _parse("Step: 10 | train/loss: 1e-3 | acc: 96.5%\n")
    assert got == {"train/loss": [(10, 0.001)], "acc": [(10, 96.5)]}


def test_without_a_step_the_occurrence_count_is_the_step():
    got = _parse("loss=3\nloss=2\nfinal test_acc: 0.91\n")
    assert got == {"loss": [(0, 3.0), (1, 2.0)], "test_acc": [(0, 0.91)]}


def test_progress_bar_rewrites_count_once():
    text = "50%|##  | loss=0.9\r75%|### | loss=0.7\r100%|####| loss=0.6\n"
    assert _parse(text) == {"loss": [(0, 0.6)]}


def test_windows_line_endings():
    assert _parse("loss=1\r\nloss=2\r\n") == {"loss": [(0, 1.0), (1, 2.0)]}


def test_echoed_settings_are_not_metrics():
    text = "Namespace(lr=0.01, epochs=5, dropout=0.1)\nlr=0.01 loss=0.5\nlr=0.005 loss=0.4\n"
    got = _parse(text, {"lr": 0.01, "epochs": 5, "dropout": 0.1})
    assert "epochs" not in got and "dropout" not in got
    # a scheduler that changes lr is a tracked value worth keeping
    assert got["lr"] == [(0, 0.01), (1, 0.01), (2, 0.005)]
    assert [v for _, v in got["loss"]] == [0.5, 0.4]


def test_noise_is_ignored():
    text = ("[exptrack] vs prev: lr 0.1->5 acc=0.3\n"
            "serving on localhost:7331 pid=1234 port=80\n"
            "time 12:30:45 nan_count=nan\n"
            "see http://host:8080/x\n")
    assert _parse(text) == {}


def test_too_many_keys_keeps_the_first_fifty():
    text = " ".join(f"k{i}={i}" for i in range(80)) + "\n"
    got = _parse(text)
    assert len(got) == 50 and "k0" in got and "k60" not in got


def _project(root: Path, script: str):
    (root / ".exptrack").mkdir()
    (root / ".exptrack" / "config.json").write_text(json.dumps({
        "db": ".exptrack/experiments.db", "outputs_dir": "outputs"}))
    (root / "train.py").write_text(script)


def _run(root, *args):
    env = {**os.environ}
    env["PYTHONPATH"] = str(REPO_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run([sys.executable, "-m", "exptrack", "train.py", *args],
                          cwd=str(root), capture_output=True, text=True, env=env)


def _metrics(root):
    conn = sqlite3.connect(str(root / ".exptrack" / "experiments.db"))
    try:
        return conn.execute(
            "SELECT key, step, value FROM metrics ORDER BY key, step").fetchall()
    finally:
        conn.close()


def test_wrapped_run_records_printed_metrics(tmp_path):
    _project(tmp_path, "for e in range(3):\n    print(f'epoch {e} loss={1/(e+1):.3f}')\n")
    r = _run(tmp_path)
    assert r.returncode == 0, r.stderr
    assert "metrics from output: loss" in r.stderr
    assert _metrics(tmp_path) == [("loss", 0, 1.0), ("loss", 1, 0.5), ("loss", 2, 0.333)]


def test_a_crashed_run_keeps_its_partial_curve(tmp_path):
    _project(tmp_path, "print('loss=0.9')\nprint('loss=0.8')\nraise SystemExit(1)\n")
    _run(tmp_path)
    assert [v for _, _, v in _metrics(tmp_path)] == [0.9, 0.8]


def test_a_key_the_script_logged_itself_is_not_doubled(tmp_path):
    _project(tmp_path,
             "import exptrack\n"
             "for e in range(2):\n"
             "    exptrack.log_metric('loss', 10 + e, step=e)\n"
             "    print(f'loss={10 + e} acc=0.5')\n")
    _run(tmp_path)
    rows = _metrics(tmp_path)
    assert [r for r in rows if r[0] == "loss"] == [("loss", 0, 10.0), ("loss", 1, 11.0)]
    assert ("acc", 0, 0.5) in rows


def test_turned_off_by_config(tmp_path):
    _project(tmp_path, "print('loss=0.9')\n")
    cfgp = tmp_path / ".exptrack" / "config.json"
    c = json.loads(cfgp.read_text()); c["auto_capture"] = {"stdout_metrics": False}
    cfgp.write_text(json.dumps(c))
    _run(tmp_path)
    assert _metrics(tmp_path) == []


def test_a_coarse_step_shared_by_many_lines_is_counted_instead():
    text = "".join(f"epoch 1 batch {b} loss={b}\n" for b in range(3))
    assert _parse(text)["loss"] == [(0, 0.0), (1, 1.0), (2, 2.0)]


def test_a_sweep_wrapper_does_not_collect_its_childrens_prints(tmp_path):
    _project(tmp_path,
             "import exptrack\n"
             "for lr in (0.1, 0.2):\n"
             "    with exptrack.Experiment(name=f'lr{lr}', params={'lr': lr}) as e:\n"
             "        e.log_metric('loss', lr)\n"
             "        print(f'loss={lr}')\n")
    _run(tmp_path)
    conn = sqlite3.connect(str(tmp_path / ".exptrack" / "experiments.db"))
    try:
        per_run = dict(conn.execute(
            "SELECT e.name, COUNT(m.id) FROM experiments e "
            "LEFT JOIN metrics m ON m.exp_id = e.id GROUP BY e.id"))
    finally:
        conn.close()
    # Each child keeps its one point; nothing parsed onto the wrapper.
    assert per_run.get("lr0.1") == 1 and per_run.get("lr0.2") == 1
    assert sum(per_run.values()) == 2


def test_a_resumed_run_takes_the_new_sessions_prints(tmp_path):
    _project(tmp_path, "import sys\n"
                       "start = 2 if '--resume' in sys.argv else 0\n"
                       "for e in range(start, start + 2):\n"
                       "    print(f'epoch {e} loss={10 - e}')\n")
    _run(tmp_path)
    _run(tmp_path, "--resume")
    steps = [st for k, st, _ in _metrics(tmp_path) if k == "loss"]
    assert steps == [0, 1, 2, 3]


def test_a_huge_log_is_thinned_by_count():
    from exptrack.__main__ import _thin
    pts = [(i, float(i)) for i in range(5000)]
    kept = _thin(pts, 1000)
    assert len(kept) <= 1001 and kept[0] == pts[0] and kept[-1] == pts[-1]


def test_a_config_banner_is_not_metrics():
    text = ("hidden_dim: 256\nepochs: 100\ndropout: 0.1\n"
            + "".join(f"loss={1 / (i + 1)}\n" for i in range(3))
            + "test_acc: 0.93\n")
    assert set(_parse(text)) == {"loss", "test_acc"}


def test_a_constant_setting_is_dropped_but_a_schedule_is_kept():
    flat = "".join(f"lr=0.1 loss={i}\n" for i in range(3))
    assert set(_parse(flat)) == {"loss"}
    sched = "".join(f"lr={0.1 / (i + 1)} loss={i}\n" for i in range(3))
    assert set(_parse(sched)) == {"lr", "loss"}


def test_a_resumed_run_without_epochs_continues_its_steps(tmp_path):
    _project(tmp_path, "for i in range(2):\n    print(f'loss={i}')\n")
    _run(tmp_path)
    _run(tmp_path, "--resume")
    steps = [st for k, st, _ in _metrics(tmp_path) if k == "loss"]
    assert steps == [0, 1, 2, 3]

