"""A script that saves to a fixed path overwrites the previous run's file.

`open("outputs/model.txt", "w")` is how a quick script saves its result. Every
run rewrote the one file, and because `.txt` was not an output type nothing
recorded it, so nothing warned either.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _run(root, script):
    (root / "train.py").write_text(script)
    env = {**os.environ}
    env["PYTHONPATH"] = str(REPO_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run([sys.executable, "-m", "exptrack", "train.py"],
                          cwd=str(root), capture_output=True, text=True, env=env)


def _project(root):
    (root / ".exptrack").mkdir()
    (root / ".exptrack" / "config.json").write_text(json.dumps({
        "db": ".exptrack/experiments.db", "outputs_dir": "outputs"}))


def test_overwriting_another_runs_txt_says_so_and_how_to_fix(tmp_path):
    import shutil

    import pytest
    if not shutil.which("git"):
        pytest.skip("git not installed")
    _project(tmp_path)
    # Outside the run's folder a text file counts only when git says it is
    # new (untracked, not ignored); without git none does.
    subprocess.run(["git", "init", "-q"], cwd=str(tmp_path), check=True, capture_output=True)
    write = ("import os, uuid\nos.makedirs('results', exist_ok=True)\n"
             "open('results/model.txt', 'w').write(uuid.uuid4().hex)\n")
    assert _run(tmp_path, write).returncode == 0
    r = _run(tmp_path, write)
    assert "model.txt overwrote" in r.stderr
    assert "exptrack.output_path('model.txt')" in r.stderr


def test_output_path_gives_each_run_its_own_file(tmp_path):
    _project(tmp_path)
    script = ("import exptrack, uuid\n"
              "p = exptrack.output_path('model.txt')\n"
              "p.write_text(uuid.uuid4().hex)\nprint(p)\n")
    _run(tmp_path, script)
    b = _run(tmp_path, script)
    assert "overwrote" not in b.stderr
    files = list((tmp_path / "outputs").glob("*/model.txt"))
    assert len(files) == 2


def test_output_path_without_a_run_is_the_plain_name():
    import exptrack
    assert str(exptrack.output_path("model.pt")) == "model.pt"


def test_a_tracked_config_edited_during_a_run_is_not_its_output(tmp_path):
    """Recording it made it deletable with the run: a later permanent delete,
    or tidy emptying the Trash, took the config out of the repo."""
    import shutil
    import sqlite3

    import pytest
    if not shutil.which("git"):
        pytest.skip("git not installed")
    _project(tmp_path)
    (tmp_path / "config.yaml").write_text("lr: 0.1\n")
    for cmd in (["init", "-q"], ["add", "config.yaml"],
                ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "c"]):
        subprocess.run(["git", *cmd], cwd=str(tmp_path), check=True, capture_output=True)
    script = ("import os\nopen('config.yaml', 'a').write('# touched\\n')\n"
              "os.makedirs('results', exist_ok=True)\n"
              "open('results/model.txt', 'w').write('w')\n")
    assert _run(tmp_path, script).returncode == 0
    db = sqlite3.connect(str(tmp_path / ".exptrack" / "experiments.db"))
    try:
        paths = [os.path.basename(r[0]) for r in db.execute("SELECT path FROM artifacts")]
    finally:
        db.close()
    assert "model.txt" in paths
    assert "config.yaml" not in paths


def _artifact_names(root):
    import sqlite3
    db = sqlite3.connect(str(root / ".exptrack" / "experiments.db"))
    try:
        return [os.path.basename(r[0]) for r in db.execute("SELECT path FROM artifacts")]
    finally:
        db.close()


def test_an_ignored_local_config_is_not_an_output(tmp_path):
    import shutil

    import pytest
    if not shutil.which("git"):
        pytest.skip("git not installed")
    _project(tmp_path)
    (tmp_path / ".gitignore").write_text("config.local.yaml\n")
    (tmp_path / "config.local.yaml").write_text("lr: 0.1\n")
    subprocess.run(["git", "init", "-q"], cwd=str(tmp_path), check=True, capture_output=True)
    _run(tmp_path, "open('config.local.yaml', 'a').write('# x\\n')\n")
    assert "config.local.yaml" not in _artifact_names(tmp_path)


def test_without_git_text_outside_the_run_folder_is_not_recorded(tmp_path):
    _project(tmp_path)
    env_git = os.environ.get("GIT_DIR")
    os.environ["GIT_DIR"] = str(tmp_path / "no-such-git-dir")
    try:
        (tmp_path / "config.yaml").write_text("lr: 0.1\n")
        _run(tmp_path, "import exptrack\n"
                       "open('config.yaml', 'a').write('# x\\n')\n"
                       "exptrack.output_path('notes/model.txt').write_text('w')\n")
    finally:
        if env_git is None:
            os.environ.pop("GIT_DIR", None)
        else:
            os.environ["GIT_DIR"] = env_git
    names = _artifact_names(tmp_path)
    assert "config.yaml" not in names
    # and output_path made the subfolder it was asked for
    assert list((tmp_path / "outputs").glob("*/notes/model.txt"))
