"""Tests for exptrack/core/study_compare.py — comparing whole studies step by step.

The user's shape: a study per learning rate, each holding `experiment.py
--train`, `experiment.py --test` (boolean flags) and `calibrate.py`, sometimes
over several seeds. The comparison must line train up with train and test with
test, never split on the setting being compared (`lr`), and pool seeds.
"""
from __future__ import annotations

import math

import pytest

A, B = "lr 0.1", "lr 0.01"


def _run(script, params, metrics=None, studies=(), status="done", tags=None):
    """Create a run in *studies*, log *metrics* (final values), return its id."""
    from exptrack.core import Experiment, get_db, queries

    exp = Experiment(script=script, params=params, tags=list(tags or []))
    for k, v in (metrics or {}).items():
        exp.log_metric(k, v)
    if status == "arg_error":
        exp.log_param(queries.ARG_ERROR_KEY, True)
    exp.finish("failed" if status in ("failed", "arg_error") else "done")
    conn = get_db()  # finish() closes the thread's connection
    for s in studies:
        queries.add_to_study(conn, exp.id, s)
    if status == "running":
        conn.execute("UPDATE experiments SET status='running' WHERE id=?", (exp.id,))
    conn.commit()
    return exp.id


def _compare(*args, **kwargs):
    from exptrack.core import get_db
    from exptrack.core.study_compare import compare_studies

    return compare_studies(get_db(), *args, **kwargs)


def _user_shape(train_metrics=None):
    """Both studies: experiment.py --train / --test and calibrate.py."""
    ids = {}
    for lr, study, script in ((0.1, A, "experiment.py"), (0.01, B, "proj/experiment.py")):
        ids[(study, "train")] = _run(script, {"lr": lr, "train": True, "test": False},
                                     dict({"acc": 0.8}, **(train_metrics or {}))
                                     if study == A else {"acc": 0.9}, [study])
        # study B's test run never recorded `train`: a missing bool flag is False
        test_params = {"lr": lr, "test": True}
        if study == A:
            test_params["train"] = False
        ids[(study, "test")] = _run(script, test_params, {"acc": 0.7}, [study])
        ids[(study, "cal")] = _run("calibrate.py", {"lr": lr}, {"ece_loss": 0.05}, [study])
    return ids


def _step(res, label):
    return next(s for s in res["steps"] if s["label"] == label)


def _metric(step, key):
    return next(m for m in step["metrics"] if m["key"] == key)


def test_is_seed_key():
    from exptrack.core.study_compare import is_seed_key

    for k in ("seed", "SEED", "random_seed", "data_seed", "rng"):
        assert is_seed_key(k), k
    for k in ("lr", "seeds_dir", "rngx", "train"):
        assert not is_seed_key(k), k


def test_flags_become_steps_lr_is_compared(tmp_project):
    ids = _user_shape(train_metrics={"grad_norm": 1.0})
    res = _compare([A, B])

    assert "error" not in res
    assert {s["label"] for s in res["steps"]} == {
        "experiment.py · train", "experiment.py · test", "calibrate.py"}
    assert res["matched_by"] == ["script", "test", "train"]
    assert "lr" not in res["matched_by"]
    assert res["baseline"] == A
    assert [s["name"] for s in res["studies"]] == [A, B]
    # experiment.py first (seen first), its steps together, ordered by key
    assert [s["key"] for s in res["steps"]] == [
        "experiment.py|test=false|train=true",
        "experiment.py|test=true|train=false",
        "calibrate.py",
    ]
    train = _step(res, "experiment.py · train")
    assert train["runs"] == {A: [ids[(A, "train")]], B: [ids[(B, "train")]]}
    assert train["pooled"] == {}
    acc = _metric(train, "acc")
    assert acc["values"][A] == {"mean": 0.8, "sd": None, "n": 1}
    assert acc["values"][B]["mean"] == pytest.approx(0.9)
    assert acc["direction"] == 1 and acc["logged_setting"] is False
    # logged by one study only: behind "more", after the common ones
    assert train["metrics"][0]["more"] is False
    assert _metric(train, "grad_norm")["more"] is True
    assert train["metrics"][-1]["key"] == "grad_norm"
    cal = _step(res, "calibrate.py")
    assert _metric(cal, "ece_loss")["direction"] == -1


def test_seeds_pool_with_mean_sd(tmp_project):
    for seed, v in ((1, 0.06), (2, 0.062), (3, 0.058)):
        _run("calibrate.py", {"lr": 0.1, "seed": seed}, {"ece_loss": v}, [A])
    _run("calibrate.py", {"lr": 0.01, "seed": 1}, {"ece_loss": 0.048}, [B])
    res = _compare([A, B])

    assert [s["label"] for s in res["steps"]] == ["calibrate.py"]
    step = res["steps"][0]
    assert step["pooled"] == {}  # seeds are replicates, not a pooled setting
    vals = _metric(step, "ece_loss")["values"]
    assert vals[A]["mean"] == pytest.approx(0.06)
    assert vals[A]["sd"] == pytest.approx(0.002)
    assert vals[A]["n"] == 3
    assert vals[B] == {"mean": pytest.approx(0.048), "sd": None, "n": 1}


def test_step_missing_in_one_study_gets_none(tmp_project):
    _run("experiment.py", {"lr": 0.1, "train": True, "test": False}, {"acc": 0.8}, [A])
    _run("experiment.py", {"lr": 0.1, "train": False, "test": True}, {"acc": 0.7}, [A])
    _run("experiment.py", {"lr": 0.01, "train": True, "test": False}, {"acc": 0.9}, [B])
    res = _compare([A, B])

    test = _step(res, "experiment.py · test")
    assert test["runs"][B] == []
    assert _metric(test, "acc")["values"][B] is None
    assert _metric(test, "acc")["values"][A]["n"] == 1


def test_pooled_setting_is_named(tmp_project):
    """epochs varies inside A, and B's value is disjoint from A's: no step to
    line up on, so it is pooled — and named, never averaged silently."""
    _run("calibrate.py", {"lr": 0.1, "epochs": 10}, {"ece_loss": 0.1}, [A])
    _run("calibrate.py", {"lr": 0.1, "epochs": 20}, {"ece_loss": 0.2}, [A])
    _run("calibrate.py", {"lr": 0.01, "epochs": 30}, {"ece_loss": 0.3}, [B])
    res = _compare([A, B])

    assert [s["label"] for s in res["steps"]] == ["calibrate.py"]
    assert res["steps"][0]["pooled"] == {"epochs": [10, 20, 30]}
    assert res["matched_by"] == ["script"]


def test_failed_trashed_and_all_failed_study(tmp_project):
    from exptrack.core import get_db
    from exptrack.core.db import trash_experiment

    _run("calibrate.py", {"lr": 0.1}, {"ece_loss": 0.1}, [A])
    trashed = _run("calibrate.py", {"lr": 0.1}, {"ece_loss": 0.9}, [A])
    conn = get_db()
    trash_experiment(conn, trashed)
    conn.commit()
    _run("calibrate.py", {"lr": 0.01}, {"ece_loss": 0.2}, [B], status="failed")
    _run("calibrate.py", {"lr": 0.01}, {"ece_loss": 0.3}, [B], status="running")
    _run("calibrate.py", {"lr": "x"}, {}, [B], status="arg_error")
    res = _compare([A, B])

    assert res["studies"] == [{"name": A, "n_runs": 1, "n_failed": 0},
                              {"name": B, "n_runs": 1, "n_failed": 1}]
    assert res["excluded"] == {"running": 1, "arg_error": 1}
    for step in res["steps"]:
        for m in step["metrics"]:
            assert m["values"][B] is None
    vals = _metric(res["steps"][0], "ece_loss")["values"]
    assert vals[A] == {"mean": pytest.approx(0.1), "sd": None, "n": 1}


def test_non_finite_metric_dropped(tmp_project):
    from exptrack.core import get_db
    from exptrack.core.utils import now_iso

    _run("calibrate.py", {"lr": 0.1}, {"ece_loss": 0.1}, [A])
    bad = _run("calibrate.py", {"lr": 0.1}, {}, [A])
    _run("calibrate.py", {"lr": 0.01}, {"ece_loss": 0.2}, [B])
    conn = get_db()
    conn.execute("INSERT INTO metrics (exp_id, key, value, step, ts) VALUES (?,?,?,?,?)",
                 (bad, "ece_loss", math.inf, 0, now_iso()))
    conn.commit()
    res = _compare([A, B])

    vals = _metric(res["steps"][0], "ece_loss")["values"]
    assert vals[A] == {"mean": pytest.approx(0.1), "sd": None, "n": 1}


def test_override_params_and_tags(tmp_project):
    for lr, study in ((0.1, A), (0.01, B)):
        _run("experiment.py", {"lr": lr, "train": True, "test": False}, {"acc": 0.8},
             [study], tags=["train"])
        _run("experiment.py", {"lr": lr, "train": False, "test": True}, {"acc": 0.7},
             [study], tags=["test"])
        _run("calibrate.py", {"lr": lr}, {"ece_loss": 0.05}, [study])
    both = _run("experiment.py", {"lr": 0.1, "train": True, "test": True}, {"acc": 0.5},
                [A], tags=["train", "test"])

    res = _compare([A, B], match={"params": []})
    assert {s["label"] for s in res["steps"]} == {"experiment.py", "calibrate.py"}
    assert res["matched_by"] == ["script"]

    res = _compare([A, B], match={"tags": True})
    assert res["matched_by"] == ["script", "tags"]
    assert {s["label"] for s in res["steps"]} == {
        "experiment.py · train", "experiment.py · test", "calibrate.py"}
    assert both in _step(res, "experiment.py · train")["runs"][A]
    assert both in _step(res, "experiment.py · test")["runs"][A]
    assert _step(res, "calibrate.py")["runs"][B]


def test_bad_match_rule_is_an_error(tmp_project):
    _run("calibrate.py", {"lr": 0.1}, {}, [A])
    _run("calibrate.py", {"lr": 0.01}, {}, [B])
    assert "error" in _compare([A, B], match={"fuzzy": True})


@pytest.mark.parametrize("match", [{}, {"params": "lr"}, {"params": None}, {"tags": False},
                                   {"tags": True, "params": ["lr"]}, [], "", 0])
def test_a_match_rule_that_says_nothing_is_an_error_not_auto(tmp_project, match):
    """`{}` (or a params that is not a list) used to fall through to auto:
    the reader asked for a rule and got a different one without a word."""
    _run("calibrate.py", {"lr": 0.1}, {}, [A])
    _run("calibrate.py", {"lr": 0.01}, {}, [B])
    assert "error" in _compare([A, B], match=match)


def test_no_match_rule_is_auto(tmp_project):
    _run("calibrate.py", {"lr": 0.1}, {}, [A])
    _run("calibrate.py", {"lr": 0.01}, {}, [B])
    assert "error" not in _compare([A, B], match=None)


def test_pairs_merge_steps(tmp_project):
    _run("calibrate.py", {"lr": 0.1}, {"ece_loss": 0.1}, [A])
    _run("calibrate_v2.py", {"lr": 0.01}, {"ece_loss": 0.2}, [B])

    res = _compare([A, B])
    assert [s["key"] for s in res["steps"]] == ["calibrate.py", "calibrate_v2.py"]

    res = _compare([A, B], pairs=[["calibrate.py", "calibrate_v2.py"]])
    assert [s["key"] for s in res["steps"]] == ["calibrate.py"]
    step = res["steps"][0]
    assert step["merged"] == ["calibrate_v2.py"]
    assert step["pooled"] == {}  # lr differs between studies, not inside one
    vals = _metric(step, "ece_loss")["values"]
    assert vals[A]["mean"] == pytest.approx(0.1)
    assert vals[B]["mean"] == pytest.approx(0.2)


def test_shared_run_and_logged_setting(tmp_project):
    _run("calibrate.py", {"lr": 0.1}, {"lr": 0.1, "loss": 0.5}, [A])
    _run("calibrate.py", {"lr": 0.01}, {"lr": 0.01, "loss": 0.4}, [B])
    shared = _run("eval.py", {}, {"acc": 0.7}, [A, B])
    res = _compare([A, B])

    assert res["shared_runs"] == [{"id": shared, "studies": [A, B]}]
    lr = _metric(_step(res, "calibrate.py"), "lr")
    assert lr["direction"] == 0 and lr["logged_setting"] is True
    loss = _metric(_step(res, "calibrate.py"), "loss")
    assert loss["direction"] == -1 and loss["logged_setting"] is False
    ev = _step(res, "eval.py")
    assert ev["runs"] == {A: [shared], B: [shared]}


def test_errors(tmp_project):
    _run("calibrate.py", {"lr": 0.1}, {}, [A])
    _run("calibrate.py", {"lr": 0.01}, {}, [B])

    assert _compare([A]) == {"error": "pick at least two studies"}
    assert _compare([A, A]) == {"error": "pick at least two studies"}
    assert _compare([A, "nope"]) == {"error": "unknown study: nope"}
    assert "error" in _compare([A, B], baseline="nope")
    assert _compare([A, B], baseline=B)["baseline"] == B


def test_non_ascii_study_names(tmp_project):
    _run("calibrate.py", {"lr": 0.1}, {"acc": 0.1}, ["café"])
    _run("calibrate.py", {"lr": 0.01}, {"acc": 0.2}, ['a"b'])
    res = _compare(["café", 'a"b'])
    assert [s["n_runs"] for s in res["studies"]] == [1, 1]


def test_param_only_some_runs_carry_is_not_a_step_key(tmp_project):
    """`--ckpt runs/<lr>/m.pt` only on the test runs, different per study: its
    absence on the train runs is not a shared value, so it never splits steps."""
    for lr, study in ((0.1, A), (0.01, B)):
        _run("experiment.py", {"lr": lr, "train": True, "test": False}, {"acc": 0.8}, [study])
        _run("experiment.py", {"lr": lr, "train": False, "test": True,
                               "ckpt": f"runs/{lr}/m.pt"}, {"acc": 0.7}, [study])
    res = _compare([A, B])

    assert res["matched_by"] == ["script", "test", "train"]
    test = _step(res, "experiment.py · test")
    assert test["runs"][A] and test["runs"][B]
    assert _metric(test, "acc")["values"][B]["n"] == 1
    # constant inside each study's share of the step: compared, not pooled
    assert test["pooled"] == {}
    assert len(res["steps"]) == 2


def test_malformed_pairs_are_ignored_not_raised(tmp_project):
    _run("calibrate.py", {"lr": 0.1}, {"ece_loss": 0.1}, [A])
    _run("calibrate_v2.py", {"lr": 0.01}, {"ece_loss": 0.2}, [B])

    res = _compare([A, B], pairs=5)
    assert len(res["steps"]) == 2 and res["pairs_ignored"] == []
    bad = [[["x"], "y"], ["calibrate.py"], "calibrate.py", ["calibrate.py", 3]]
    res = _compare([A, B], pairs=bad)
    assert len(res["steps"]) == 2
    assert res["pairs_ignored"] == bad


def test_failed_runs_do_not_shape_the_match(tmp_project):
    """A failed lr 0.01 run inside the lr 0.1 study must not make `lr` a step key."""
    _run("calibrate.py", {"lr": 0.1}, {"ece_loss": 0.1}, [A])
    failed = _run("calibrate.py", {"lr": 0.01}, {}, [A], status="failed")
    _run("calibrate.py", {"lr": 0.01}, {"ece_loss": 0.2}, [B])
    res = _compare([A, B])

    assert res["matched_by"] == ["script"]
    assert [s["key"] for s in res["steps"]] == ["calibrate.py"]
    step = res["steps"][0]
    assert failed in step["runs"][A]
    assert step["pooled"] == {}
    assert res["studies"][0] == {"name": A, "n_runs": 2, "n_failed": 1}
    assert _metric(step, "ece_loss")["values"][A]["n"] == 1


def test_script_in_one_study_splits_its_varying_keys(tmp_project):
    """Pooling a key only one study carries would average train with test."""
    _run("calibrate.py", {"lr": 0.1}, {"ece_loss": 0.1}, [A])
    _run("calibrate.py", {"lr": 0.01}, {"ece_loss": 0.2}, [B])
    tr = _run("extra.py", {"split": "train"}, {"acc": 0.1}, [B])
    te = _run("extra.py", {"split": "test"}, {"acc": 0.2}, [B])
    res = _compare([A, B])

    assert res["matched_by"] == ["script", "split"]
    for label, rid, v in (("extra.py · split train", tr, 0.1),
                          ("extra.py · split test", te, 0.2)):
        step = _step(res, label)
        assert step["pooled"] == {}
        assert step["runs"] == {A: [], B: [rid]}
        vals = _metric(step, "acc")["values"]
        assert vals[A] is None and vals[B]["mean"] == pytest.approx(v)


def test_all_failed_in_one_study_still_splits_the_other(tmp_project):
    """Every A experiment.py run failed: B's train and test stay two steps."""
    for train in (True, False):
        _run("experiment.py", {"lr": 0.1, "train": train, "test": not train},
             {}, [A], status="failed")
        _run("experiment.py", {"lr": 0.01, "train": train, "test": not train},
             {"acc": 0.9 if train else 0.7}, [B])
    res = _compare([A, B])

    assert res["matched_by"] == ["script", "test", "train"]
    assert {s["label"] for s in res["steps"]} == {
        "experiment.py · train", "experiment.py · test"}
    for label, v in (("experiment.py · train", 0.9), ("experiment.py · test", 0.7)):
        step = _step(res, label)
        assert step["pooled"] == {}
        assert len(step["runs"][A]) == 1 and len(step["runs"][B]) == 1
        vals = _metric(step, "acc")["values"]
        assert vals[A] is None and vals[B]["mean"] == pytest.approx(v)


def test_all_running_study(tmp_project):
    _run("calibrate.py", {"lr": 0.1}, {"ece_loss": 0.1}, [A])
    _run("calibrate.py", {"lr": 0.01}, {"ece_loss": 0.2}, [B], status="running")
    res = _compare([A, B])

    assert res["studies"][1] == {"name": B, "n_runs": 0, "n_failed": 0}
    assert res["excluded"]["running"] == 1
    for step in res["steps"]:
        for m in step["metrics"]:
            assert m["values"][B] is None


def test_all_trashed_study_is_unknown(tmp_project):
    from exptrack.core import get_db
    from exptrack.core.db import trash_experiment

    _run("calibrate.py", {"lr": 0.1}, {"ece_loss": 0.1}, [A])
    gone = _run("calibrate.py", {"lr": 0.01}, {"ece_loss": 0.2}, [B])
    conn = get_db()
    trash_experiment(conn, gone)
    conn.commit()
    assert _compare([A, B]) == {"error": f"unknown study: {B}"}


def _body(**extra):
    return dict({"studies": [A, B]}, **extra)


def test_route_returns_steps_and_export(tmp_project):
    from exptrack.core import get_db
    from exptrack.dashboard.routes import write_routes as wr

    _user_shape()
    _run("calibrate.py", {"lr": 0.1, "seed": 2}, {"ece_loss": 0.07}, [A])
    res = wr.api_study_compare(get_db(), _body())
    assert "export" not in res and len(res["steps"]) == 3

    res = wr.api_study_compare(get_db(), _body(include_export=True))
    exp = res["export"]
    assert "| Step | Metric | lr 0.1 | lr 0.01 |" in exp["markdown"]
    assert "±" in exp["markdown"]  # calibrate.py has two seeds in lr 0.1
    assert "(+0.1)" in exp["markdown"]  # acc 0.8 -> 0.9, baseline lr 0.1
    assert "<table" in exp["html"]
    import csv
    import io
    rows = list(csv.reader(io.StringIO(exp["csv"])))
    assert rows[0] == ["Step", "Metric", "lr 0.1 mean", "lr 0.1 sd", "lr 0.1 n",
                       "lr 0.01 mean", "lr 0.01 sd", "lr 0.01 n"]
    assert len(rows) - 1 == sum(len(s["metrics"]) for s in res["steps"])
    cal = next(r for r in rows if r[1] == "ece_loss")
    assert float(cal[2]) == pytest.approx(0.06) and cal[3] != "" and cal[4] == "2"


def test_render_cells_pooled_note_and_missing(tmp_project):
    from exptrack.core.study_compare import render_study_compare

    res = {"matched_by": ["script"], "baseline": A, "studies": [{"name": A}, {"name": B}],
           "steps": [{"key": "k", "label": "s.py", "merged": [], "runs": {},
                      "pooled": {"epochs": [10, 20]},
                      "metrics": [
                          {"key": "acc", "direction": 1, "logged_setting": False, "more": False,
                           "values": {A: {"mean": 0.874, "sd": 0.008, "n": 3},
                                      B: {"mean": 0.801, "sd": None, "n": 1}}},
                          {"key": "loss", "direction": -1, "logged_setting": False, "more": True,
                           "values": {A: {"mean": 0.5, "sd": None, "n": 1}, B: None}}]}]}
    md = render_study_compare(res)["markdown"]
    assert "0.874 ± 0.008" in md
    assert "0.801 (−0.073)" in md
    assert "| s.py | acc |" in md and "|  | loss | 0.5 | — |" in md
    assert "_pooled over epochs: 10, 20_" in md


def test_route_validates_body_shape(tmp_project):
    from exptrack.core import get_db
    from exptrack.dashboard.routes import write_routes as wr

    for body in ({}, {"studies": "x"}, {"studies": [1, 2]}, {"studies": [A, B], "baseline": 3},
                 {"studies": [A, B], "match": 5}, []):
        assert "error" in wr.api_study_compare(get_db(), body), body
    _user_shape()
    assert "error" not in wr.api_study_compare(get_db(), _body(match="tags", pairs="junk"))
    assert "error" not in wr.api_study_compare(get_db(), _body(match="auto", baseline=B))


def _hand(label="s.py", key="acc", names=(A, B), values=None, direction=1):
    return {"matched_by": ["script"], "baseline": names[0],
            "studies": [{"name": n} for n in names],
            "steps": [{"key": "k", "label": label, "merged": [], "runs": {}, "pooled": {},
                       "metrics": [{"key": key, "direction": direction, "logged_setting": False,
                                    "more": False, "values": values}]}]}


def test_render_newlines_do_not_break_the_table():
    from exptrack.core.study_compare import render_study_compare

    v = {"a\nb": {"mean": 1.0, "sd": None, "n": 1}, B: {"mean": 2.0, "sd": None, "n": 1}}
    res = _hand(label="x\ny", key="m\r\nk", names=("a\nb", B), values=v)
    res["steps"][0]["pooled"] = {"ep\nochs": ["1\n2"]}
    out = render_study_compare(res)
    assert "<table" in out["html"] and "x y" in out["markdown"]
    assert "\\|" not in out["markdown"].split("\n\n")[-1]


def test_render_non_finite_zero_delta_and_csv_gaps():
    import csv
    import io

    from exptrack.core.study_compare import render_study_compare

    nan = float("nan")
    v = {A: {"mean": 0.5, "sd": nan, "n": 2}, B: {"mean": nan, "sd": None, "n": 1}}
    out = render_study_compare(_hand(values=v))
    assert "nan" not in out["markdown"].lower() and "nan" not in out["csv"].lower()
    assert "| 0.5 | — |" in out["markdown"]
    rows = list(csv.reader(io.StringIO(out["csv"])))
    assert rows[1][2:] == ["0.5", "", "2", "", "", ""]
    same = {A: {"mean": 0.5, "sd": None, "n": 1}, B: {"mean": 0.5, "sd": None, "n": 1}}
    assert "(±0)" in render_study_compare(_hand(values=same))["markdown"]
    # a study missing from values entirely: no KeyError
    assert "—" in render_study_compare(_hand(values={A: same[A]}))["markdown"]


def test_each_step_names_its_failed_runs(tmp_project):
    """The view says "all failed" from the server's answer, not from whichever
    runs the dashboard happens to have loaded."""
    ok_a = _run("calibrate.py", {"lr": 0.1}, {"ece_loss": 0.1}, [A])
    bad_b1 = _run("calibrate.py", {"lr": 0.01}, {"ece_loss": 0.2}, [B], status="failed")
    bad_b2 = _run("calibrate.py", {"lr": 0.01}, {}, [B], status="failed")
    res = _compare([A, B])
    step = res["steps"][0]
    assert sorted(step["runs"][B]) == sorted([bad_b1, bad_b2])
    assert step["failed"] == {A: [], B: step["runs"][B]}
    assert step["runs"][A] == [ok_a]
