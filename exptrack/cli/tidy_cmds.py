"""
exptrack/cli/tidy_cmds.py — `exptrack tidy`: what to clean up, and doing it safely.

The report changes nothing. `--apply` moves runs to the Trash and files to the
OS Trash (or `.exptrack/trash/`); only `--empty-trash` deletes for good, and
only what has been in the Trash past the grace period. See `core/tidy.py`.
"""
from __future__ import annotations

import sys
from pathlib import Path

from ..core import get_db
from ..core import tidy as td
from ..core.utils import json_dumps
from .formatting import C, G, R, W, Y, bold, col, confirm, die, dim

_SHOW = 5


def _where_files_go() -> str:
    return td.where_files_go()


def _short_path(path: str) -> str:
    """Relative to the project when it is inside it: the full path pushed the
    size and the reason off the screen."""
    from .. import config as cfg
    try:
        return str(Path(path).relative_to(cfg.project_root()))
    except (ValueError, OSError):
        return path


def _item_line(it: dict) -> str:
    size = td.format_bytes(it["bytes"]) if it.get("bytes") else ""
    if "path" in it:
        head = f"{_short_path(it['path'])[:56]:<56}"
        if it.get("id"):
            head = f"{col(it['id'][:6], C)}  " + head
    else:
        head = f"{col(it['id'][:6], C)}  {(it.get('name') or '')[:48]:<48}"
    return f"    {head}  {dim(size.rjust(9))}  {dim(it['reason'])}"


def _print_report(rep: dict, show_all: bool) -> None:
    s = rep["settings"]
    print()
    print(bold(col("  Tidy: what looks safe to clean up", W)) + dim("   (nothing has changed)"))
    print()
    any_items = False
    for g in rep["groups"]:
        if not g["count"]:
            continue
        any_items = True
        unit = {"checkpoints": "files", "orphans": "items", "trash": "items"}.get(g["key"], "runs")
        size = td.format_bytes(g["bytes"]) if g["bytes"] else ""
        print(f"  {bold(g['title']):<52} {g['count']:>5} {unit:<6} {col(size, Y)}")
        items = g["items"] if show_all else g["items"][:_SHOW]
        for it in items:
            print(_item_line(it))
        if len(g["items"]) > len(items):
            print(dim(f"    … and {len(g['items']) - len(items)} more (--list shows all)"))
        print()
    p = rep["protected"]
    print(dim(f"  Never suggested: {p['count']} of {p['runs']} runs — running, tagged, noted, "
              f"in a study, pinned, named by you, staged, in a session tree, a variant's "
              f"base, or among the {s['keep_best']} best of their script."))
    print(dim("  Stars (☆) set in the dashboard are not visible here: tag a run to keep "
              "it out of every list."))
    if not any_items:
        print()
        print(col("  Nothing to tidy.", G))
        print()
        return
    print()
    print(bold("  Next"))
    by = {g["key"]: g for g in rep["groups"]}
    runs = [k for k in td.RUN_GROUPS if by[k]["count"]]
    if runs:
        n = sum(by[k]["count"] for k in runs)
        print(f"    exptrack tidy --apply {','.join(runs):<28} "
              + dim(f"moves {n} runs to the Trash (exptrack restore-run undoes it)"))
    for k in ("checkpoints", "orphans"):
        if by[k]["count"]:
            print(f"    exptrack tidy --apply {k:<28} "
                  + dim(f"moves {by[k]['count']} to {_where_files_go().split(' (')[0]}"
                        f" ({td.format_bytes(by[k]['bytes'])})"))
    if by["trash"]["count"]:
        print(f"    exptrack tidy --empty-trash{'':<23} "
              + col(f"deletes for good what has been in the Trash over "
                    f"{s['trash_days']} days", R))
    print()


def _parse_groups(raw: str) -> list[str]:
    keys = [k.strip() for k in (raw or "").split(",") if k.strip()]
    # `all` is the run groups only: each of those is undone by restore-run.
    # Files are named on purpose — an orphan folder may be one kept by
    # `rm --keep-files`, and a removed checkpoint has no restore command.
    if keys == ["all"]:
        return list(td.RUN_GROUPS)
    bad = [k for k in keys if k not in td.GROUP_ORDER or k == "trash"]
    if bad:
        die(f"Unknown tidy group(s): {', '.join(bad)}. Choose from "
            f"{', '.join(k for k in td.GROUP_ORDER if k != 'trash')}, or all "
            "(the run groups). The Trash is emptied with --empty-trash.")
    return keys


def _apply(conn, rep: dict, keys: list[str], yes: bool) -> None:
    by = {g["key"]: g for g in rep["groups"]}
    todo = [k for k in keys if by[k]["count"]]
    if not todo:
        print(dim("Nothing in those groups to tidy."), file=sys.stderr)
        return
    for k in todo:
        g = by[k]
        where = ("the Trash (exptrack restore-run <id> undoes it)" if k in td.RUN_GROUPS
                 else _where_files_go())
        print(f"  {g['title']}: {g['count']} → {where}", file=sys.stderr)
        if k not in td.RUN_GROUPS:
            # Every file, not the first five: nothing restores these by id.
            for it in g["items"]:
                print(f"      {_short_path(it['path'])}", file=sys.stderr)
    if not confirm("Go ahead? [y/N] ", yes):
        return
    for k in todo:
        res = td.apply_group(conn, rep, k)
        noun = {"checkpoints": "files", "orphans": "items"}.get(k, "runs")
        what = f"{res['runs'] if k in td.RUN_GROUPS else res['files']} {noun}"
        msg = f"{td.TITLES[k]}: moved {what}"
        if res["bytes"]:
            msg += f" ({td.format_bytes(res['bytes'])})"
        print(col(msg, G), file=sys.stderr)
        if res["failed"]:
            print(col(f"  {res['failed']} could not be moved and were left in place", R),
                  file=sys.stderr)


def _empty(conn, rep: dict, yes: bool) -> None:
    g = next(g for g in rep["groups"] if g["key"] == "trash")
    if not g["count"]:
        print(dim(f"Nothing has been in the Trash over {rep['settings']['trash_days']} days."),
              file=sys.stderr)
        return
    runs = sum(1 for it in g["items"] if "id" in it)
    files = g["count"] - runs
    print(f"  Permanently delete {runs} run(s) and {files} item(s) of .exptrack/trash/ "
          f"that have been in the Trash over {rep['settings']['trash_days']} days"
          f" ({td.format_bytes(g['bytes'])})?", file=sys.stderr)
    # Where the system Trash can't take them (Windows, or a failed move), they
    # land in .exptrack/trash/ dated when the run was trashed, so this same
    # command removes them: the grace period has already passed.
    fate = ("go to your system Trash where it can take them, and are deleted otherwise"
            if sys.platform.startswith(("darwin", "linux")) else "are deleted too")
    print(dim(f"  Their output files {fate}. This cannot be undone."), file=sys.stderr)
    if not confirm("Delete for good? [y/N] ", yes):
        return
    res = td.empty_trash(conn, rep)
    print(col(f"Deleted {res['runs']} run(s); removed {res['files']} item(s) from .exptrack/trash/"
              + (f", {td.format_bytes(res['bytes'])} freed" if res["bytes"] else ""), G),
          file=sys.stderr)
    if res["failed"]:
        print(col(f"  {res['failed']} item(s) could not be removed and were left in place", R),
              file=sys.stderr)


def cmd_tidy(args):
    conn = get_db()
    overrides = {"stale_days": getattr(args, "stale_days", None),
                 "trash_days": getattr(args, "trash_days", None)}
    try:
        rep = td.tidy_report(conn, overrides=overrides)
    except ValueError as e:
        msg = str(e)
        for key in overrides:
            msg = msg.replace(key, "--" + key.replace("_", "-"))
        die(msg)
    if getattr(args, "json_output", False):
        print(json_dumps(rep, indent=2, default=str))
        return
    if getattr(args, "empty_trash", False):
        _empty(conn, rep, getattr(args, "yes", False))
        return
    if getattr(args, "apply", None):
        _apply(conn, rep, _parse_groups(args.apply), getattr(args, "yes", False))
        return
    _print_report(rep, getattr(args, "list_all", False))


def print_nudge(conn=None) -> None:
    """The weekly "tidying is due" line, on stderr; silent otherwise."""
    try:
        line = td.nudge_line(conn or get_db())
    except Exception:
        line = ""
    if line:
        print(dim(line), file=sys.stderr)
