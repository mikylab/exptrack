"""Tests for exptrack/core/naming.py — run naming and output paths."""

from datetime import datetime

NOW = datetime(2026, 12, 10, 14, 30)
UID = "a3f2b1c0d9e8"


def _set_naming(**kw):
    from exptrack import config as cfg
    conf = cfg.load()
    conf.setdefault("naming", {}).update(kw)
    cfg.save(conf)
    cfg.reload()


def _name(params=None, script="train.py", **kw):
    from exptrack.core.naming import make_run_name
    kw.setdefault("uid", UID)
    kw.setdefault("now", NOW)
    return make_run_name(script, params, **kw)


def test_default_shape(tmp_project):
    """date (m.d.y), script, settings, 4-char id — one underscore apart."""
    assert _name({"lam": 0.1}) == "12.10.26_train_lam0.1_a3f2"


def test_no_params(tmp_project):
    assert _name() == "12.10.26_train_a3f2"


def test_no_script(tmp_project):
    assert _name(script="") == "12.10.26_exp_a3f2"


def test_date_styles(tmp_project):
    expected = {"readable": "Dec10_", "numeric": "1210_", "none": "train_",
                "bogus": "12.10.26_", "mdy": "12.10.26_"}
    for style, prefix in expected.items():
        _set_naming(date_style=style)
        assert _name({"lam": 0.1}).startswith(prefix), style


def test_path_value_only_no_key(tmp_project):
    name = _name({"data_dir": "/x/proj/siteB"})
    assert "_siteB_" in name
    assert "data" not in name


def test_path_skips_generic_tail(tmp_project):
    assert "_new_one12_" in _name({"model_dir": "experiments/new_one12/models"})


def test_path_deepest_differing_component(tmp_project):
    name = _name({"model_dir": "exp/new_one12/models"},
                 prev_params={"model_dir": "exp/new_one11/models"})
    assert "_new_one12_" in name


def test_windows_path(tmp_project):
    assert "_new_one12_" in _name({"log_dir": r"C:\exp\new_one12\logs"})


def test_duplicate_tokens_collapse(tmp_project):
    name = _name({"model_dir": "/e/new_one12/models", "log_dir": "/e/new_one12/logs"})
    assert name.count("new_one12") == 1


def test_differing_keys_chosen(tmp_project):
    name = _name({"lr": 0.1, "bs": 32, "lam": 0.5},
                 prev_params={"lr": 0.1, "bs": 32, "lam": 0.1})
    assert name == "12.10.26_train_lam0.5_a3f2"


def test_no_previous_falls_back_to_first_n(tmp_project):
    params = {f"p{i}": i for i in range(10)}
    assert _name(params) == "12.10.26_train_p00_p11_p22_p33_a3f2"


def test_nothing_differs_falls_back_to_first_n(tmp_project):
    params = {"a": 1, "b": 2}
    assert _name(params, prev_params=dict(params)) == "12.10.26_train_a1_b2_a3f2"


def test_configured_keys_win_and_order(tmp_project):
    _set_naming(keys_by_script={"train.py": ["lam", "bs"]})
    name = _name({"lr": 0.5, "bs": 32, "lam": 0.1}, prev_params={"lr": 0.1, "bs": 32, "lam": 0.1})
    assert name == "12.10.26_train_lam0.1_bs32_a3f2"


def test_configured_missing_key_skipped(tmp_project):
    _set_naming(keys_by_script={"train.py": ["nope", "lam"]})
    assert _name({"lam": 0.1, "bs": 32}) == "12.10.26_train_lam0.1_a3f2"


def test_relative_path_key_beats_bare_name(tmp_project):
    from exptrack import config as cfg
    _set_naming(keys_by_script={"scripts/train.py": ["bs"], "train.py": ["lam"]})
    script = str(cfg.project_root() / "scripts" / "train.py")
    assert _name({"lam": 0.1, "bs": 32}, script=script) == "12.10.26_train_bs32_a3f2"


def test_length_budget_drops_whole_tokens(tmp_project):
    params = {"model_dir": "/e/aaaaaaaaaa", "data_dir": "/e/bbbbbbbbbb",
              "ckpt_dir": "/e/cccccccccc", "lam": 0.1, "bs": 32}
    _set_naming(keys_by_script={"train.py": list(params)})
    name = _name(params)
    assert len(name) <= 40
    assert name.startswith("12.10.26_train_aaaaaaaaaa_") and name.endswith("_a3f2")
    for tok in name[len("12.10.26_train_"):-len("_a3f2")].split("_"):
        assert tok in {"aaaaaaaaaa", "bbbbbbbbbb", "cccccccccc", "lam0.1", "bs32"}


def test_budget_never_drops_fixed_parts(tmp_project):
    name = _name({"lam": 0.1}, script="x" * 60 + ".py")
    assert name == "12.10.26_" + "x" * 60 + "_a3f2"


def test_pattern_reorder_and_missing_id(tmp_project):
    _set_naming(pattern="{script}_{date}")
    assert _name() == "train_12.10.26_a3f2"


def test_id_grows_on_collision(tmp_project):
    taken = {"12.10.26_train_a3f2"}
    assert _name(is_taken=taken.__contains__) == "12.10.26_train_a3f2b"
    assert _name(is_taken=lambda n: True) == "12.10.26_train_" + UID


def test_internal_params_excluded(tmp_project):
    assert "var" not in _name({"_var/x": "a=1", "lam": 0.1})


def test_looks_auto_named_both_shapes(tmp_project):
    from exptrack.core.naming import looks_auto_named
    assert looks_auto_named("train__lr0.01__a3f25b1c")
    assert looks_auto_named("train__lr0.01__0312_a3f25b1c")
    assert looks_auto_named("12.10.26_train_lam0.1_a3f2")
    assert looks_auto_named(_name({"lam": 0.1}))
    assert not looks_auto_named("my-best-run")
    assert not looks_auto_named("my_run")
    assert not looks_auto_named("")


def test_multi_word_keys_shorten_to_initials(tmp_project):
    """`batch_size` is `bs`, not `batch_si`."""
    from exptrack.core.naming import name_tokens
    params = {"lr": 0.001, "batch_size": 128, "weight_decay": 0.0001, "dropout": 0.3}
    assert name_tokens(params, list(params), None) == ["lr0.001", "bs128", "wd0.0001", "dropout0.3"]


def test_make_run_name_float_params(tmp_project):
    """Float params are formatted with 3 significant figures."""
    from exptrack.core.naming import make_run_name

    name = make_run_name("train.py", {"lr": 0.001})
    assert "lr0.001" in name


def test_make_run_name_bool_params(tmp_project):
    """Bool params are converted to 0/1."""
    from exptrack.core.naming import make_run_name

    name = make_run_name("train.py", {"augment": True})
    assert "augment1" in name


def test_make_run_name_truncates_keys(tmp_project):
    """A long single-word key is truncated to key_max_len; a long multi-word
    key becomes its initials."""
    from exptrack.core.naming import make_run_name

    assert "regulari0.01" in make_run_name("train.py", {"regularization": 0.01})
    assert "lrw0.01" in make_run_name("train.py", {"learning_rate_warmup": 0.01})


def test_output_path_creates_dirs(tmp_project):
    """output_path() creates directories as needed."""
    from exptrack.core.naming import output_path

    p = output_path("model.pt", "my_experiment")
    assert p.parent.exists()
    assert p.name == "model.pt"
    assert "my_experiment" in str(p)


def test_name_chips_include_dropped(tmp_project):
    """Every chosen setting gets a label, including those the length budget
    dropped from the name; a path's short form is its meaningful folder."""
    from exptrack.core.naming import name_chips

    params = {"model_dir": "/e/aaaaaaaaaa/models", "data_dir": "/e/bbbbbbbbbb",
              "ckpt_dir": "/e/cccccccccc", "lam": 0.1, "bs": 32}
    _set_naming(keys_by_script={"train.py": list(params)})
    chips = name_chips("train.py", params, None)
    assert [c["key"] for c in chips] == list(params)
    assert chips[0] == {"key": "model_dir", "value": "/e/aaaaaaaaaa/models",
                        "short": "aaaaaaaaaa"}
    assert chips[3] == {"key": "lam", "value": "0.1", "short": "0.1"}


def test_name_chips_empty_without_configured_or_differing(tmp_project):
    from exptrack.core.naming import name_chips
    assert name_chips("train.py", {"lr": 0.1}, None) == []
    assert name_chips("train.py", {"lr": 0.1}, {"lr": 0.1}) == []


def test_name_chips_capped_at_eight(tmp_project):
    from exptrack.core.naming import name_chips
    params = {f"p{i}": i for i in range(12)}
    assert len(name_chips("train.py", params, {})) == 8


def test_detail_has_name_chips(tmp_project):
    from exptrack.core import Experiment, get_db
    from exptrack.core.queries import get_experiment_detail

    a = Experiment(script="train.py", params={"lr": 0.1, "lam": 0.1})
    a.finish()
    b = Experiment(script="train.py", params={"lr": 0.1, "lam": 0.5})
    b.finish()
    chips = get_experiment_detail(get_db(), b.id)["name_chips"]
    assert [c["key"] for c in chips] == ["lam"]
    named = Experiment(script="train.py", name="mine", params={"lr": 0.2})
    named.finish()
    assert get_experiment_detail(get_db(), named.id)["name_chips"] == []


def test_name_chips_collapse_shared_folder(tmp_project):
    """Three dirs under one run folder are one label, not three identical ones;
    the hover text keeps every full path."""
    from exptrack.core.naming import name_chips

    params = {"lam": 0.5, "model_dir": "e/new_one12/models",
              "log_dir": "e/new_one12/logs", "ckpt_dir": "e/new_one12/checkpoints"}
    chips = name_chips("train.py", params, {"lam": 0.1, "model_dir": "e/new_one11/models",
                                            "log_dir": "e/new_one11/logs",
                                            "ckpt_dir": "e/new_one11/checkpoints"})
    assert [c["short"] for c in chips] == ["0.5", "new_one12"]
    folder = chips[1]
    assert folder["key"] == "model_dir +2"
    assert folder["value"] == ("model_dir = e/new_one12/models\nlog_dir = e/new_one12/logs\n"
                               "ckpt_dir = e/new_one12/checkpoints")


def test_detail_chips_follow_the_scripts_order(tmp_project):
    """Labels read in the order the name does (the script's), not A-Z."""
    from exptrack.core import Experiment, get_db
    from exptrack.core.queries import get_experiment_detail

    Experiment(script="train.py", params={"zeta": 1, "alpha": 1}).finish()
    b = Experiment(script="train.py", params={"zeta": 2, "alpha": 2})
    b.finish()
    chips = get_experiment_detail(get_db(), b.id)["name_chips"]
    assert [c["key"] for c in chips] == ["zeta", "alpha"]


# ── review fixes ─────────────────────────────────────────────────────────────

def test_labels_are_what_the_name_used_even_after_a_later_sibling(tmp_project):
    """Labels are recorded when the run is named, so a run finishing later
    can't change what they say."""
    from exptrack.core import Experiment, get_db
    from exptrack.core.queries import get_experiment_detail

    Experiment(script="train.py", params={"lam": 0.1, "bs": 32}).finish()
    # A sweep: the sibling starts first but is still running when C is named,
    # so C's name is built against the first run; the sibling ends afterwards.
    sibling = Experiment(script="train.py", params={"lam": 0.5, "bs": 64})
    c = Experiment(script="train.py", params={"lam": 0.5, "bs": 32})
    sibling.finish()
    c.finish()
    chips = get_experiment_detail(get_db(), c.id)["name_chips"]
    assert [x["key"] for x in chips] == ["lam"]


def test_old_shape_runs_get_no_labels(tmp_project):
    from exptrack.core import Experiment, get_db
    from exptrack.core.queries import get_experiment_detail

    Experiment(script="train.py", params={"lam": 0.1}).finish()
    b = Experiment(script="train.py", params={"lam": 0.5})
    b.finish()
    conn = get_db()
    conn.execute("DELETE FROM params WHERE exp_id=? AND key='_name_chips'", (b.id,))
    conn.commit()
    assert get_experiment_detail(conn, b.id)["name_chips"] == []


def test_all_configured_keys_missing_falls_back_to_what_changed(tmp_project):
    _set_naming(keys_by_script={"train.py": ["typo"]})
    name = _name({"lr": 0.1, "lam": 0.5}, prev_params={"lr": 0.1, "lam": 0.1})
    assert name == "12.10.26_train_lam0.5_a3f2"


def test_run_start_hint_names_and_is_listed(tmp_project):
    """`run-start --script train.py` from a shell script: train.py's name
    settings apply, and Settings lists the run under train.py."""
    from exptrack import config as cfg
    from exptrack.core import Experiment, get_db
    from exptrack.core.queries import naming_scripts

    _set_naming(keys_by_script={"train.py": ["bs"]})
    shell = str(cfg.project_root() / "jobs" / "sweep.sh")
    exp = Experiment(script=shell, naming_hint="train.py", params={"lam": 0.1, "bs": 32})
    exp.finish()
    assert "_train_bs32_" in exp.name
    (entry,) = naming_scripts(get_db())
    assert entry["script"] == "train.py"
    assert entry["keys"] == ["bs"]
    assert "_train_bs32_" in entry["example"]


def test_naming_scripts_only_one(tmp_project):
    from exptrack.core import Experiment, get_db
    from exptrack.core.queries import naming_scripts
    Experiment(script="train.py", params={"a": 1}).finish()
    Experiment(script="eval.py", params={"b": 1}).finish()
    assert [e["script"] for e in naming_scripts(get_db())] == ["eval.py", "train.py"]
    assert [e["script"] for e in naming_scripts(get_db(), only="eval.py")] == ["eval.py"]


def test_bad_naming_config_types_degrade_to_defaults(tmp_project):
    from exptrack import config as cfg
    from exptrack.core import Experiment, get_db
    from exptrack.core.naming import configured_name_keys
    from exptrack.core.queries import naming_scripts
    Experiment(script="train.py", params={"a": 1}).finish()
    for bad in ({"keys_by_script": ["train.py"]}, {"keys_by_script": {"train.py": "lr"}},
                {"generic_dirs": [1, None, "models"]}):
        _set_naming(**bad)
        assert configured_name_keys("train.py") is None
        assert naming_scripts(get_db())[0]["keys"] == []
        assert _name({"model_dir": "e/x/models"}) == "12.10.26_train_x_a3f2"
    conf = cfg.load()
    conf["naming"] = "oops"
    cfg.save(conf)
    cfg.reload()
    assert _name({"lam": 0.1}).startswith("12.10.26_train_lam0.1")


def test_backfill_fingerprint_is_the_old_shape_only(tmp_project):
    from exptrack.core.naming import looks_legacy_auto_named
    assert looks_legacy_auto_named("train__lr0.01__a3f25b1c")
    assert not looks_legacy_auto_named("baseline_2024")
    assert not looks_legacy_auto_named("exp_cafe")


def test_varying_keys_join_the_differing_ones(tmp_project):
    """A setting the recent runs varied stays in the name even when this run
    only changed another one."""
    prev = {"lr": 0.01, "bs": 64}
    assert _name({"lr": 0.01, "bs": 128}, prev_params=prev) == "12.10.26_train_bs128_a3f2"
    assert (_name({"lr": 0.01, "bs": 128}, prev_params=prev, varying=["lr", "bs"])
            == "12.10.26_train_lr0.01_bs128_a3f2")


def test_nested_sweep_names_are_distinct(tmp_project):
    """`for lr: for bs:` named every bs=128 run `train_bs128`."""
    from exptrack.core import Experiment
    names = []
    for lr in (0.1, 0.01, 0.001):
        for bs in (64, 128):
            e = Experiment(script="train.py", params={"lr": lr, "bs": bs})
            e.finish()
            names.append(e.name)
    stems = [n.rsplit("_", 1)[0] for n in names[2:]]
    assert len(set(stems)) == len(stems), names


def test_over_budget_the_changed_setting_survives():
    """The sweep's other axes are dropped before the setting that changed:
    trimming from the end dropped `bs`, defined last, from a bs sweep."""
    from exptrack.core.naming import make_run_name
    params = {"data_dir": "siteA", "model": "resnet50", "lr": 0.001, "bs": 128}
    prev = {"data_dir": "siteA", "model": "resnet50", "lr": 0.001, "bs": 64}
    name = make_run_name("train.py", params, uid="a3f2aaaaaaaa", prev_params=prev,
                         varying=["data_dir", "model", "lr"])
    assert "bs128" in name, name


def test_name_chips_spell_a_flag_as_the_params_table_does(tmp_project):
    """`crash true`, as the params table shows it, not Python's `True`."""
    from exptrack.core.naming import name_chips
    chips = name_chips("train.py", {"crash": True, "lr": 0.1}, {"crash": False, "lr": 0.1})
    assert chips == [{"key": "crash", "value": "true", "short": "true"}]
