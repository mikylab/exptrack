"""A failed run opens like any other run.

A failed run's detail carries its traceback in ``error``; a missing run is
``{"error": "not found"}`` with no ``id``. The dashboard used to test
``exp.error`` for "not found", so every failed run opened as an error screen
(Retry / Back to list) and a watched run that crashed was never repainted.
"""
from __future__ import annotations

import re

from _isolation import project_tempdir


def test_failed_run_detail_has_id_and_error():
    with project_tempdir():
        from exptrack import config as cfg
        cfg.init("test")
        from exptrack.core import Experiment, get_db
        from exptrack.dashboard.routes.read_routes import api_experiment

        exp = Experiment(script="train.py", params={"lr": 0.1})
        exp.fail("boom", traceback="Traceback (most recent call last):\nValueError: boom")
        result = api_experiment(get_db(), exp.id)
        assert result.get("id") == exp.id
        assert result.get("error"), "a failed run carries its traceback"

        missing = api_experiment(get_db(), "nonexistent")
        assert "error" in missing and "id" not in missing


def test_dashboard_does_not_treat_traceback_as_missing():
    from exptrack.dashboard.static import get_all_js
    js = get_all_js()
    # The experiment-detail checks must key on the id, never on `.error`.
    bad = re.findall(r'!exp \|\| exp\.error|exp[12]\?\.error', js)
    assert not bad, f"failed runs would open as an error screen: {bad}"
