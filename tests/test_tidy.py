"""`exptrack tidy`: what is safe to clean up, and cleaning it up safely.

The promises under test: (a) one place says what to remove and why, (b)
nothing a person marked is ever suggested, and nothing leaves the Trash before
its grace period, (c) the answer is there even if nobody looked for months.
"""
import json
import os
import time
from datetime import datetime, timedelta, timezone

import pytest

from exptrack import config as cfg
from exptrack.core import Experiment, get_db, tidy


@pytest.fixture(autouse=True)
def _local_trash_only(monkeypatch):
    # Deterministic on every platform: removed files land in .exptrack/trash/.
    monkeypatch.setattr("exptrack.core.db._send_to_os_trash", lambda p: False)


def _ago(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


def _run(script="train.py", status="done", days=0, duration=600, metric=None,
         **params):
    e = Experiment(script=script)
    if params:
        e.log_params(params)
    if metric is not None:
        e.log_metric("acc", metric)
    if status == "failed":
        e.fail("boom")
    else:
        e.finish()
    conn = get_db()
    conn.execute("UPDATE experiments SET created_at=?, duration_s=? WHERE id=?",
                 (_ago(days), duration, e.id))
    conn.commit()
    return e


def _group(rep, key):
    return next(g for g in rep["groups"] if g["key"] == key)


def _ids(rep, key):
    return {it.get("id") for it in _group(rep, key)["items"]}


def test_quick_crashes_are_suggested_once_a_day_old(tmp_project):
    old = _run(status="failed", days=3, duration=2)
    fresh = _run(status="failed", days=0, duration=2)
    long_fail = _run(status="failed", days=3, duration=3600)
    rep = tidy.tidy_report(get_db())
    assert _ids(rep, "crashed") == {old.id}
    assert fresh.id not in _ids(rep, "stale") | _ids(rep, "crashed")
    assert long_fail.id not in _ids(rep, "crashed")


def test_marked_runs_are_never_suggested(tmp_project):
    tagged = _run(status="failed", days=90, duration=1)
    noted = _run(days=90)
    conn = get_db()
    conn.execute("UPDATE experiments SET tags=? WHERE id=?", (json.dumps(["keep"]), tagged.id))
    conn.execute("UPDATE experiments SET notes=? WHERE id=?", ("the one", noted.id))
    conn.commit()
    plain = [_run(days=90) for _ in range(4)]
    rep = tidy.tidy_report(get_db())
    suggested = set().union(*(_ids(rep, k) for k in tidy.RUN_GROUPS))
    assert tagged.id not in suggested and noted.id not in suggested
    # newest 3 of a script with no metric are kept; the oldest plain one goes
    assert suggested == {plain[0].id}


def test_a_scripts_best_runs_are_kept(tmp_project):
    runs = [_run(days=90, metric=v, lr=v) for v in (0.1, 0.9, 0.5, 0.7, 0.2)]
    rep = tidy.tidy_report(get_db())
    stale = _ids(rep, "stale")
    assert stale == {runs[0].id, runs[4].id}   # the two worst


def test_identical_reruns_keep_one(tmp_project):
    snap = json.dumps([{"hash": "abc", "kind": "script", "path": "train.py"}])
    a, b, c = (_run(days=d, lr=0.1) for d in (30, 20, 16))
    other = _run(days=30, lr=0.2)   # different settings
    conn = get_db()
    data = {"train": {"path": "data/train", "size": 10, "hash": "d1"}}
    for e in (a, b, c):
        conn.execute("INSERT OR REPLACE INTO params (exp_id, key, value) VALUES (?,?,?)",
                     (e.id, "_code_snapshot", json.dumps(snap)))
        conn.execute("INSERT OR REPLACE INTO params (exp_id, key, value) VALUES (?,?,?)",
                     (e.id, "_dataset_manifest", json.dumps(data)))
    conn.commit()
    rep = tidy.tidy_report(conn, overrides={"keep_best": 0})
    assert _ids(rep, "duplicates") == {a.id, b.id}
    assert other.id not in _ids(rep, "duplicates")


def test_old_checkpoints_go_but_the_newest_and_best_stay(tmp_project):
    e = _run(days=1)
    out = cfg.project_root() / "outputs" / e.name
    out.mkdir(parents=True, exist_ok=True)
    for i, name in enumerate(["ep1.pt", "ep2.pt", "best.pt", "ep3.pt"]):
        p = out / name
        p.write_bytes(b"x" * 1000)
        os.utime(p, (time.time() - 100 + i, time.time() - 100 + i))
    conn = get_db()
    conn.execute("UPDATE experiments SET output_dir=? WHERE id=?", (str(out), e.id))
    conn.commit()
    rep = tidy.tidy_report(conn, overrides={"keep_best": 0})
    paths = {os.path.basename(it["path"]) for it in _group(rep, "checkpoints")["items"]}
    assert paths == {"ep1.pt", "ep2.pt"}
    res = tidy.apply_group(conn, rep, "checkpoints")
    assert res["files"] == 2
    assert sorted(p.name for p in out.iterdir()) == ["best.pt", "ep3.pt"]


def test_orphan_folders_a_week_old(tmp_project):
    outputs = cfg.project_root() / "outputs"
    old, new = outputs / "leftover", outputs / "just_made"
    for d in (old, new):
        d.mkdir(parents=True)
    t = time.time() - 10 * 86400
    os.utime(old, (t, t))
    rep = tidy.tidy_report(get_db())
    assert {os.path.basename(it["path"]) for it in _group(rep, "orphans")["items"]} == {"leftover"}


def test_applying_a_run_group_moves_runs_to_the_trash_only(tmp_project):
    e = _run(status="failed", days=3, duration=2)
    out = cfg.project_root() / "outputs" / e.name
    out.mkdir(parents=True, exist_ok=True)
    (out / "stdout.log").write_text("hi")
    conn = get_db()
    rep = tidy.tidy_report(conn)
    assert tidy.apply_group(conn, rep, "crashed")["runs"] == 1
    row = conn.execute("SELECT deleted_at FROM experiments WHERE id=?", (e.id,)).fetchone()
    assert row["deleted_at"]
    assert (out / "stdout.log").exists()   # files untouched until the Trash is emptied


def test_apply_refuses_the_trash_group(tmp_project):
    rep = tidy.tidy_report(get_db())
    with pytest.raises(ValueError):
        tidy.apply_group(get_db(), rep, "trash")


def test_empty_trash_respects_the_grace_period(tmp_project):
    old = _run(days=60)
    recent = _run(days=60)
    conn = get_db()
    for e, days in ((old, 40), (recent, 5)):
        out = cfg.project_root() / "outputs" / e.name
        out.mkdir(parents=True, exist_ok=True)
        (out / "model.pt").write_bytes(b"x" * 10)
        conn.execute("UPDATE experiments SET deleted_at=?, output_dir=? WHERE id=?",
                     (_ago(days), str(out), e.id))
    conn.commit()
    trash = cfg.project_root() / ".exptrack" / "trash"
    trash.mkdir(parents=True, exist_ok=True)
    stale_item = trash / ((datetime.now() - timedelta(days=45)).strftime("%Y%m%d_%H%M%S") + "__old")
    fresh_item = trash / (datetime.now().strftime("%Y%m%d_%H%M%S") + "__new")
    stale_item.mkdir()
    fresh_item.mkdir()

    rep = tidy.tidy_report(conn)
    assert _ids(rep, "trash") >= {old.id}
    assert recent.id not in _ids(rep, "trash")
    tidy.empty_trash(conn, rep)

    assert conn.execute("SELECT 1 FROM experiments WHERE id=?", (old.id,)).fetchone() is None
    assert conn.execute("SELECT 1 FROM experiments WHERE id=?", (recent.id,)).fetchone()
    # The purged run's folder was in the Trash 40 days, so it is gone now, not
    # held for another 30; the fresh item stays.
    names = {p.name.split("__", 1)[1] for p in trash.iterdir()}
    assert names == {"new"}
    assert (cfg.project_root() / "outputs" / recent.name / "model.pt").exists()


def test_local_trash_never_deletes_outside_itself(tmp_project, tmp_path):
    outside = tmp_path / "precious"
    outside.mkdir()
    assert tidy._remove_local_trash_item(outside) is False
    assert outside.exists()


def test_nudge_speaks_at_most_once_a_week(tmp_project, monkeypatch):
    monkeypatch.setattr(tidy, "NUDGE_MIN_RUNS", 2)
    for _ in range(3):
        _run(status="failed", days=3, duration=1)
    conn = get_db()
    line = tidy.nudge_line(conn)
    assert "3 runs look safe to tidy" in line and "exptrack tidy" in line
    assert tidy.nudge_line(conn) == ""
    later = datetime.now(timezone.utc) + timedelta(days=8)
    assert tidy.nudge_line(conn, now=later) != ""


def test_nudge_can_be_turned_off(tmp_project, monkeypatch):
    monkeypatch.setattr(tidy, "NUDGE_MIN_RUNS", 1)
    _run(status="failed", days=3, duration=1)
    assert tidy.nudge_line(get_db(), conf={"tidy": {"nudge": False}}) == ""


def test_unusable_settings_degrade_to_defaults():
    s = tidy.settings({"tidy": {"stale_days": "soon", "nudge": "yes", "trash_days": -3}})
    assert s["stale_days"] == 60 and s["nudge"] is True and s["trash_days"] == 30


def test_dashboard_apply_acts_only_on_what_was_shown_and_still_qualifies(tmp_project):
    from exptrack.dashboard.routes import write_routes
    shown = _run(status="failed", days=3, duration=1)
    tagged_since = _run(status="failed", days=3, duration=1)
    unseen = _run(status="failed", days=3, duration=1)
    conn = get_db()
    conn.execute("UPDATE experiments SET tags=? WHERE id=?",
                 (json.dumps(["keep"]), tagged_since.id))
    conn.commit()
    res = write_routes.api_tidy_apply(conn, {"group": "crashed",
                                             "items": [shown.id, tagged_since.id]})
    assert res["ok"] and res["runs"] == 1
    trashed = {r["id"] for r in conn.execute(
        "SELECT id FROM experiments WHERE deleted_at IS NOT NULL")}
    assert trashed == {shown.id}
    assert unseen.id not in trashed


def test_dashboard_apply_rejects_bad_requests(tmp_project):
    from exptrack.dashboard.routes import write_routes
    conn = get_db()
    assert "error" in write_routes.api_tidy_apply(conn, {"group": "trash", "items": []})
    assert "error" in write_routes.api_tidy_apply(conn, {"group": "crashed"})
    assert "error" in write_routes.api_tidy_apply(conn, {"group": "crashed", "items": "x"})
    assert write_routes.api_tidy(conn)["ok"]


def test_parts_of_one_checkpoint_are_never_split(tmp_project):
    """`model.pt` + `optimizer.pt` are one checkpoint, not two saves."""
    e = _run(days=1)
    out = cfg.project_root() / "outputs" / e.name
    out.mkdir(parents=True, exist_ok=True)
    for i, name in enumerate(["optimizer.pt", "model.pt", "step_100.ckpt", "step_200.ckpt"]):
        p = out / name
        p.write_bytes(b"x")
        os.utime(p, (time.time() - 100 + i, time.time() - 100 + i))
    conn = get_db()
    conn.execute("UPDATE experiments SET output_dir=? WHERE id=?", (str(out), e.id))
    conn.commit()
    rep = tidy.tidy_report(conn, overrides={"keep_best": 0})
    names = {os.path.basename(it["path"]) for it in _group(rep, "checkpoints")["items"]}
    assert names == {"step_100.ckpt"}


def test_a_failure_of_unknown_length_is_not_a_quick_crash(tmp_project):
    e = _run(status="failed", days=3, duration=None)
    rep = tidy.tidy_report(get_db())
    assert e.id not in _ids(rep, "crashed")


def _ckpt_run(names, days=1, dirs=()):
    e = _run(days=days)
    out = cfg.project_root() / "outputs" / e.name
    out.mkdir(parents=True, exist_ok=True)
    for i, name in enumerate(names):
        p = out / name
        p.write_bytes(b"x")
        os.utime(p, (time.time() - 100 + i, time.time() - 100 + i))
    for d, inner in dirs:
        (out / d).mkdir()
        (out / d / inner).write_bytes(b"x")
    conn = get_db()
    conn.execute("UPDATE experiments SET output_dir=? WHERE id=?", (str(out), e.id))
    conn.commit()
    return e, out


def _ckpt_names(rep):
    return {os.path.basename(it["path"]) for it in _group(rep, "checkpoints")["items"]}


def test_siblings_and_data_are_not_a_series_of_saves(tmp_project):
    """k-fold models, ensemble members, data shards and per-epoch output
    folders are numbered but each one is needed."""
    _ckpt_run(["fold_1.pt", "fold_2.pt", "member_0.pt", "member_1.pt",
               "shard_001.h5", "shard_002.h5", "rep_1.pt", "rep_2.pt"],
              dirs=[("epoch_1", "preds.png"), ("epoch_2", "preds.png")])
    assert _ckpt_names(tidy.tidy_report(get_db(), overrides={"keep_best": 0})) == set()


def test_step_folders_holding_weights_are_checkpoints(tmp_project):
    _ckpt_run([], dirs=[("checkpoint-100", "model.safetensors"),
                        ("checkpoint-200", "model.safetensors")])
    os.utime(cfg.project_root() / "outputs", None)
    names = _ckpt_names(tidy.tidy_report(get_db(), overrides={"keep_best": 0}))
    assert len(names) == 1 and names <= {"checkpoint-100", "checkpoint-200"}


def test_a_marked_runs_checkpoints_are_left_alone(tmp_project):
    e, _ = _ckpt_run(["epoch_1.pt", "epoch_2.pt", "epoch_3.pt"])
    conn = get_db()
    conn.execute("UPDATE experiments SET tags=? WHERE id=?", (json.dumps(["paper"]), e.id))
    conn.commit()
    assert _ckpt_names(tidy.tidy_report(conn, overrides={"keep_best": 0})) == set()


def test_a_checkpoint_folder_another_run_reads_from_is_kept(tmp_project):
    e, out = _ckpt_run([], dirs=[("checkpoint-100", "model.pt"),
                                 ("checkpoint-200", "model.pt")])
    old = out / "checkpoint-100"
    os.utime(old, (time.time() - 1000, time.time() - 1000))
    other = _run(days=1)
    conn = get_db()
    conn.execute("INSERT INTO artifacts (exp_id, path) VALUES (?, ?)",
                 (other.id, str(old / "model.pt")))
    conn.commit()
    assert "checkpoint-100" not in _ckpt_names(tidy.tidy_report(conn, overrides={"keep_best": 0}))


def test_runs_without_settings_are_not_called_identical(tmp_project):
    """A script driven by a config file captures no settings: every run of
    it looked identical."""
    snap = json.dumps([{"hash": "abc", "kind": "script", "path": "train.py"}])
    data = json.dumps({"train": {"path": "d", "size": 1, "hash": "h"}})
    runs = [_run(days=30) for _ in range(3)]
    conn = get_db()
    for e in runs:
        # Earlier tests can leave argv capture on, giving these runs settings
        # from pytest's own command line; this test is about runs with none.
        conn.execute("DELETE FROM params WHERE exp_id=? AND key NOT LIKE '\\_%' ESCAPE '\\'",
                     (e.id,))
        conn.execute("INSERT OR REPLACE INTO params (exp_id, key, value) VALUES (?,?,?)",
                     (e.id, "_code_snapshot", json.dumps(snap)))
        conn.execute("INSERT OR REPLACE INTO params (exp_id, key, value) VALUES (?,?,?)",
                     (e.id, "_dataset_manifest", data))
    conn.commit()
    assert _ids(tidy.tidy_report(conn, overrides={"keep_best": 0}), "duplicates") == set()


def test_unknown_data_is_not_the_same_data(tmp_project):
    snap = json.dumps([{"hash": "abc", "kind": "script", "path": "train.py"}])
    runs = [_run(days=30, lr=0.1) for _ in range(3)]
    conn = get_db()
    for e in runs:
        conn.execute("INSERT OR REPLACE INTO params (exp_id, key, value) VALUES (?,?,?)",
                     (e.id, "_code_snapshot", json.dumps(snap)))
    conn.commit()
    assert _ids(tidy.tidy_report(conn, overrides={"keep_best": 0}), "duplicates") == set()


def test_named_staged_and_session_runs_are_marked(tmp_project):
    named, staged, in_session = (_run(days=90) for _ in range(3))
    plain = [_run(days=90) for _ in range(4)]
    conn = get_db()
    conn.execute("UPDATE experiments SET name_is_auto=0 WHERE id=?", (named.id,))
    conn.execute("UPDATE experiments SET name_is_auto=1 WHERE id!=?", (named.id,))
    conn.execute("UPDATE experiments SET stage_name='pretrain' WHERE id=?", (staged.id,))
    conn.execute("UPDATE experiments SET session_node_id='n1' WHERE id=?", (in_session.id,))
    conn.commit()
    rep = tidy.tidy_report(conn)
    suggested = set().union(*(_ids(rep, k) for k in tidy.RUN_GROUPS))
    assert not {named.id, staged.id, in_session.id} & suggested
    assert plain[0].id in suggested


def test_a_long_run_stopped_by_hand_can_be_the_best(tmp_project):
    e = Experiment(script="train.py")
    e.log_metric("acc", 0.99)
    e.fail("KeyboardInterrupt", interrupted=True)
    conn = get_db()
    conn.execute("UPDATE experiments SET created_at=?, duration_s=? WHERE id=?",
                 (_ago(90), 3 * 86400, e.id))
    conn.commit()
    for v in (0.1, 0.2, 0.3):
        _run(days=90, metric=v)
    rep = tidy.tidy_report(get_db(), overrides={"keep_best": 1})
    suggested = set().union(*(_ids(rep, k) for k in tidy.RUN_GROUPS))
    assert e.id not in suggested


def test_negative_days_are_refused(tmp_project):
    with pytest.raises(ValueError):
        tidy.tidy_report(get_db(), overrides={"trash_days": -5})


def test_apply_all_means_the_run_groups(tmp_project):
    from exptrack.cli.tidy_cmds import _parse_groups
    assert _parse_groups("all") == list(tidy.RUN_GROUPS)


def test_redating_touches_only_this_runs_files(tmp_project):
    from exptrack.core.db import local_trash_dir
    d = local_trash_dir()
    d.mkdir(parents=True, exist_ok=True)
    today = datetime.now().strftime("%Y%m%d_%H%M%S")
    mine, theirs = d / f"{today}__run_a", d / f"{today}__other.txt"
    mine.mkdir()
    theirs.write_text("x")
    tidy._stamp_new_trash_items(set(), datetime(2020, 6, 1, 12, tzinfo=timezone.utc), {"run_a"})
    names = sorted(c.name for c in d.iterdir())
    assert any(n.startswith("2020") and n.endswith("__run_a") for n in names)
    assert theirs.name in names


def test_a_quiet_nudge_still_waits_a_day(tmp_project):
    _run(days=1)
    assert tidy.nudge_line(get_db()) == ""
    stamp = cfg.project_root() / ".exptrack" / "tidy_nudge"
    assert stamp.exists()


def test_a_best_runs_checkpoints_are_left_alone(tmp_project):
    """With early stopping the best weights are often an older save."""
    _ckpt_run(["epoch_12.pt", "epoch_20.pt"])
    assert _ckpt_names(tidy.tidy_report(get_db())) == set()


def test_empty_trash_deletes_only_what_was_confirmed(tmp_project):
    shown, unseen = _run(days=90), _run(days=90)
    conn = get_db()
    conn.execute("UPDATE experiments SET deleted_at=? WHERE id IN (?, ?)",
                 (_ago(60), shown.id, unseen.id))
    conn.commit()
    res = tidy.empty_trash(conn, tidy.tidy_report(conn), only={shown.id})
    assert res["runs"] == 1
    left = {r[0] for r in conn.execute("SELECT id FROM experiments")}
    assert shown.id not in left and unseen.id in left


def test_dashboard_empty_trash_needs_the_shown_items(tmp_project):
    from exptrack.dashboard.routes.write_routes import api_tidy_empty_trash
    assert "error" in api_tidy_empty_trash(get_db(), {})

