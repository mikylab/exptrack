"""A wrapped run's output folder carries the run's final name.

Capture renames a run as its settings arrive (argv first, then argparse with
its defaults). On Windows the folder cannot be renamed while the run's own
stdout/stderr logs are open in it, so the run used to finish named
`..._seed1_modelresnet_982b` with its files in `..._seed1_982b` — a name that
pointed at a folder that did not exist. The rename is retried once the logs
are closed.
"""
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

SCRIPT = (
    "import argparse\n"
    "p = argparse.ArgumentParser()\n"
    "p.add_argument('--model', default='resnet')\n"
    "p.add_argument('--seed', type=int, default=0)\n"
    "p.parse_args()\n"
    "print('hello')\n"
)


def _run(root, *args):
    env = {**os.environ}
    env["PYTHONPATH"] = str(REPO_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run([sys.executable, "-m", "exptrack", "train.py", *args],
                          cwd=str(root), capture_output=True, text=True, env=env)


def test_output_folder_matches_final_name(tmp_path):
    (tmp_path / ".exptrack").mkdir()
    (tmp_path / ".exptrack" / "config.json").write_text(json.dumps({
        "db": ".exptrack/experiments.db", "outputs_dir": "outputs"}))
    (tmp_path / "train.py").write_text(SCRIPT)
    assert _run(tmp_path, "--model", "vit").returncode == 0
    r = _run(tmp_path, "--seed", "1")
    assert r.returncode == 0, r.stderr

    conn = sqlite3.connect(str(tmp_path / ".exptrack" / "experiments.db"))
    try:
        rows = conn.execute("SELECT id, name, output_dir FROM experiments").fetchall()
        arts = conn.execute(
            "SELECT exp_id, path FROM artifacts WHERE path LIKE '%stdout.log'").fetchall()
    finally:
        conn.close()
    for _id, name, out in rows:
        assert Path(out).name == name, (name, out)
        assert (tmp_path / "outputs" / name / "stdout.log").exists()
    for _id, path in arts:
        name = next(n for i, n, _ in rows if i == _id)
        assert name in Path(path).parts, (name, path)
