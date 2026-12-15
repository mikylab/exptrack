"""Parameters and Variables three-across in readable exports.

One row per parameter made a run with 60 settings a 60-row table, most of
the export's height, in a narrow strip down the left of the page. With
enough of them they are laid out three pairs per row, filled down each
column; a long key or value (a path) gets its own row in a table below so it
does not squeeze the grid. Every pair is still exported.
"""
from __future__ import annotations

from exptrack.core.export_render import format_export_text, render_runs
from exptrack.core.queries import PAIR_GRID_MIN, format_export_markdown, pair_grid

LONG = "/data/shared/datasets/imagenet/train_split_v2"


def _params(n):
    return {f"p{i}": i for i in range(n)}


def _run(params=None, variables=None):
    d = {"id": "r1", "name": "run", "status": "done", "created_at": "2026-01-01"}
    if params is not None:
        d["params"] = params
    if variables is not None:
        d["variables"] = variables
    return d


def _section(md, title):
    body = md.split(f"## {title}\n", 1)[1]
    return body.split("\n## ", 1)[0]


def test_pair_grid_fills_down_each_column():
    rows, long_ = pair_grid([(f"p{i}", str(i)) for i in range(12)])
    assert long_ == []
    assert len(rows) == 4
    assert rows[0] == ["p0", "0", "p4", "4", "p8", "8"]
    assert rows[3] == ["p3", "3", "p7", "7", "p11", "11"]


def test_pair_grid_pads_a_short_last_column():
    rows, _ = pair_grid([(f"p{i}", str(i)) for i in range(8)])
    assert len(rows) == 3
    assert rows[2] == ["p2", "2", "p5", "5", "", ""]


def test_few_pairs_stay_one_per_row():
    pairs = [(f"p{i}", str(i)) for i in range(PAIR_GRID_MIN - 1)]
    assert pair_grid(pairs) == ([], pairs)


def test_long_values_get_their_own_rows():
    pairs = [(f"p{i}", str(i)) for i in range(9)] + [("data_dir", LONG)]
    rows, long_ = pair_grid(pairs)
    assert long_ == [("data_dir", LONG)]
    assert all(LONG not in r for r in rows)


def test_markdown_parameters_three_across_and_nothing_dropped():
    params = {**_params(12), "data_dir": LONG}
    sec = _section(format_export_markdown(_run(params)), "Parameters")
    assert "| Parameter | Value | Parameter | Value | Parameter | Value |" in sec
    assert "| p0 | 0 | p4 | 4 | p8 | 8 |" in sec
    assert f"| data_dir | `{LONG}` |" in sec or f"| data_dir | {LONG} |" in sec
    for i in range(12):
        assert f"| p{i} | {i} |" in sec
    # 2 header lines + 4 grid rows, blank, 2 header lines + 1 long row.
    assert len([ln for ln in sec.splitlines() if ln.startswith("|")]) == 9


def test_markdown_variables_three_across():
    sec = _section(format_export_markdown(_run(variables=_params(9))), "Variables")
    assert "| Name | Value | Name | Value | Name | Value |" in sec
    assert len([ln for ln in sec.splitlines() if ln.startswith("|")]) == 5


def test_markdown_few_parameters_unchanged():
    sec = _section(format_export_markdown(_run({"lr": 0.1, "bs": 32})), "Parameters")
    assert "| Parameter | Value |\n| --- | --- |\n| lr | 0.1 |\n| bs | 32 |" in sec


def test_text_parameters_three_across():
    text = format_export_text(_run({**_params(12), "data_dir": LONG}))
    sec = text.split("Parameters", 1)[1].split("\n\n", 1)[0]
    lines = [ln for ln in sec.splitlines() if ln.strip()]
    assert any("p0" in ln and "p4" in ln and "p8" in ln for ln in lines)
    assert LONG in sec
    for i in range(12):
        assert f"p{i}" in sec
    assert len(lines) <= 9


def test_html_grid_takes_the_full_width():
    """Two-up, a six-column table would be squeezed into half the page."""
    wide = render_runs([_run(_params(12))], "html")
    assert '<div class="run-cols"><div class="sec"><h2>Parameters' not in wide
    narrow = render_runs([_run({"lr": 0.1})], "html")
    assert '<div class="run-cols"><div class="sec"><h2>Parameters' in narrow
