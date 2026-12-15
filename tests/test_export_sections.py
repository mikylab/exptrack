"""Choosing which sections a readable run export includes.

The package list made every export very tall and was rarely wanted, so the
reader can skip sections: the dashboard remembers a choice (packages off by
default), the CLI takes ``--skip``. Only the readable forms honour it — JSON,
CSV and params exports are read by scripts and never change.
"""
from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest
from test_export_readable import FULL

from exptrack.core.export_render import (
    EXPORT_SECTIONS,
    format_export_text,
    omit_sections,
    parse_skip,
    render_runs,
)
from exptrack.core.queries import format_export_markdown

ENV = {"implementation": "CPython", "python": "3.11.14", "platform": "Linux",
       "packages": {"numpy": "1.26.4", "torch": "2.3.0"}}
DATA = {**FULL, "environment": ENV}

# The heading each section is recognised by, in markdown and in text.
HEADINGS = {
    "notes": ("## Notes", "Notes"),
    "params": ("## Parameters", "Parameters"),
    "variables": ("## Variables", "Variables"),
    "metrics": ("## Metrics", "Metrics"),
    "artifacts": ("## Artifacts", "Artifacts ("),
    "environment": ("## Environment", "Environment"),
    "packages": ("numpy", "numpy"),
    "timeline": ("## Timeline", "Timeline"),
    "code": ("lr = args.lr", "lr = args.lr"),
}


def test_every_section_has_a_heading_to_check():
    assert set(HEADINGS) == set(EXPORT_SECTIONS)


@pytest.mark.parametrize("section", EXPORT_SECTIONS)
def test_skipping_a_section_drops_it_and_keeps_the_header(section):
    md_head, text_head = HEADINGS[section]
    assert md_head in format_export_markdown(DATA)
    assert text_head in format_export_text(DATA)
    trimmed = omit_sections(DATA, {section})
    md, text = format_export_markdown(trimmed), format_export_text(trimmed)
    assert md_head not in md
    assert text_head not in text
    for kept in ("abc123def456", "--lr 0.02", "1a2b3c4"):
        assert kept in md and kept in text, kept


def test_omit_sections_does_not_touch_its_input():
    before = copy.deepcopy(DATA)
    omit_sections(DATA, set(EXPORT_SECTIONS))
    assert before == DATA


def test_skipping_packages_keeps_environment_without_claiming_none_imported():
    md = format_export_markdown(omit_sections(DATA, {"packages"}))
    assert "## Environment" in md and "CPython 3.11.14" in md
    assert "numpy" not in md
    assert "No third-party package" not in md


def test_no_packages_imported_is_still_said_when_not_skipped():
    md = format_export_markdown({**DATA, "environment": {**ENV, "packages": {}}})
    assert "No third-party package" in md


def test_parse_skip_keeps_known_ids_only():
    assert parse_skip(",FOO, Packages") == frozenset({"packages"})
    assert parse_skip(["notes", "bogus"]) == frozenset({"notes"})
    assert parse_skip(None) == frozenset()
    assert parse_skip("") == frozenset()


def test_render_runs_html_honours_skip():
    html = render_runs([DATA], "html", skip={"packages"})
    assert "numpy" not in html and "CPython" in html
    assert "numpy" in render_runs([DATA], "html")


# ── routes ──────────────────────────────────────────────────────────────────

def _run():
    from exptrack.core import Experiment
    exp = Experiment(script="train.py", params={"lr": 0.01}, notes="hello notes")
    exp.log_metric("loss", 0.5, step=0)
    exp.finish()
    return exp


def test_api_export_skips_in_the_text_but_not_in_the_data(tmp_project):
    from exptrack.core import get_db
    from exptrack.dashboard.routes.read_routes import api_export
    exp = _run()
    full = api_export(get_db(), exp.id, {"format": "markdown"})
    out = api_export(get_db(), exp.id, {"format": "markdown", "skip": "notes,metrics"})
    assert "## Notes" in full["markdown"] and "## Notes" not in out["markdown"]
    assert "## Metrics" not in out["markdown"]
    assert out["data"]["notes"] == "hello notes"
    for fmt in ("text", "html"):
        content = api_export(get_db(), exp.id, {"format": fmt, "skip": "notes"})["content"]
        assert "hello notes" not in content, fmt


def test_api_bulk_export_honours_skip(tmp_project):
    from exptrack.core import get_db
    from exptrack.dashboard.routes.write_routes.bulk import api_bulk_export
    exp = _run()
    out = api_bulk_export(get_db(), {"ids": [exp.id], "format": "text", "skip": ["notes"]})
    assert "hello notes" not in out["content"]
    md = api_bulk_export(get_db(), {"ids": [exp.id], "format": "markdown", "skip": ["notes"]})
    assert "hello notes" not in md["content"] and "hello notes" not in md["html"]


# ── CLI ─────────────────────────────────────────────────────────────────────

def _cli(exp_id, fmt="markdown", skip=None):
    from exptrack.cli.inspect_cmds import cmd_export
    cmd_export(SimpleNamespace(id=exp_id, format=fmt, export_all=False,
                               full=False, max_artifacts=None, skip=skip))


def test_cli_skip_drops_sections_and_default_keeps_everything(tmp_project, capsys):
    exp = _run()
    _cli(exp.id)
    everything = capsys.readouterr().out
    assert "## Notes" in everything and "## Metrics" in everything
    _cli(exp.id, skip="notes,metrics")
    trimmed = capsys.readouterr().out
    assert "## Notes" not in trimmed and "## Metrics" not in trimmed
    assert exp.id in trimmed


def test_cli_skip_typo_names_the_valid_sections(tmp_project, capsys):
    exp = _run()
    with pytest.raises(SystemExit):
        _cli(exp.id, skip="pakages")
    err = capsys.readouterr()
    assert "packages" in err.err + err.out


def test_cli_skip_parses():
    from exptrack.cli.main import _build_parser
    args = _build_parser().parse_args(["export", "abc", "--format", "text",
                                       "--skip", "packages,timeline"])
    assert args.skip == "packages,timeline"
