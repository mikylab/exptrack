"""Seeds are repeats of one configuration, not separate experiments.

`--seed 1/2/3` used to rank as three runs, so a lucky seed could top
`exptrack top` while the configuration it belonged to was average.
"""
from types import SimpleNamespace

from exptrack.core import Experiment, get_db
from exptrack.core.leaderboard import top_configs


def _run(acc, **params):
    e = Experiment(script="train.py")
    e.log_params(params)
    e.log_metric("val_acc", acc)
    e.finish()
    return e


def test_seeds_average_into_one_configuration(tmp_project):
    a = [_run(v, lr=0.1, seed=s) for s, v in enumerate((0.80, 0.82, 0.84))]
    b = [_run(v, lr=0.3, seed=s) for s, v in enumerate((0.95, 0.60, 0.61))]
    res = top_configs(get_db(), [e.id for e in a + b])
    assert res["metric"]["key"] == "val_acc"
    first, second = res["configs"]
    assert first["n"] == 3 and abs(first["mean"] - 0.82) < 1e-9
    assert first["params"] == {"lr": 0.1}
    assert set(first["ids"]) == {e.id for e in a}
    # the configuration with the single best run is not the best configuration
    assert second["best_id"] == b[0].id and second["best"] == 0.95
    assert second["std"] > 0.1
    assert res["has_repeats"] is True


def test_same_settings_on_different_code_are_not_averaged(tmp_project):
    """analysis.md: same params + different code is a different answer."""
    import json
    old = [_run(v, lr=0.1, seed=s) for s, v in enumerate((0.5, 0.52))]
    new = [_run(v, lr=0.1, seed=s) for s, v in enumerate((0.9, 0.92))]
    conn = get_db()
    for runs, h in ((old, "v1"), (new, "v2")):
        snap = json.dumps(json.dumps([{"hash": h, "kind": "script", "path": "train.py"}]))
        for e in runs:
            conn.execute("INSERT OR REPLACE INTO params (exp_id, key, value) VALUES (?,?,?)",
                         (e.id, "_code_snapshot", snap))
    conn.commit()
    res = top_configs(conn, [e.id for e in old + new])
    assert [c["n"] for c in res["configs"]] == [2, 2]
    assert set(res["configs"][0]["ids"]) == {e.id for e in new}
    assert all(c["seeded"] for c in res["configs"])


def test_reruns_without_a_seed_are_runs_not_seeds(tmp_project):
    runs = [_run(v, lr=0.1) for v in (0.5, 0.6)]
    res = top_configs(get_db(), [e.id for e in runs])
    assert res["configs"][0]["n"] == 2 and res["configs"][0]["seeded"] is False


def test_a_set_without_seeds_has_no_repeats(tmp_project):
    runs = [_run(v, lr=lr) for lr, v in ((0.1, 0.8), (0.2, 0.9))]
    res = top_configs(get_db(), [e.id for e in runs])
    assert res["has_repeats"] is False
    assert [c["n"] for c in res["configs"]] == [1, 1]


def test_cli_top_groups_seeds_unless_per_run(tmp_project, capsys):
    from exptrack.cli.inspect_cmds import cmd_top
    for s, v in enumerate((0.80, 0.82, 0.84)):
        _run(v, lr=0.1, seed=s)
    _run(0.95, lr=0.3, seed=0)
    args = dict(n=500, limit=10, script="", study="", best=False,
                include_running=False, exclude_failed=False)
    cmd_top(SimpleNamespace(per_run=False, **args))
    out = capsys.readouterr().out
    assert "3 seeds" in out and "±" in out
    cmd_top(SimpleNamespace(per_run=True, **args))
    out = capsys.readouterr().out
    assert "seeds" not in out
