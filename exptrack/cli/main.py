"""exptrack/cli/main.py — entry point, argument parser and `_DISPATCH` table."""
from __future__ import annotations

import argparse
import sys

from ..core.queries import AmbiguousPrefixError
from .admin_cmds import (
    cmd_backup,
    cmd_compact,
    cmd_fix_perms,
    cmd_init,
    cmd_notebook_guard,
    cmd_prune,
    cmd_restore,
    cmd_run,
    cmd_stale,
    cmd_storage,
    cmd_ui,
    cmd_upgrade,
)
from .help_cmds import cmd_docs, cmd_examples
from .inspect_cmds import (
    cmd_compare,
    cmd_diff,
    cmd_export,
    cmd_history,
    cmd_ls,
    cmd_recap,
    cmd_show,
    cmd_source,
    cmd_timeline,
    cmd_top,
    cmd_verify,
    cmd_vs_reference,
    cmd_watch,
)
from .mutate_cmds import (
    cmd_clean,
    cmd_delete_study,
    cmd_delete_tag,
    cmd_edit_note,
    cmd_finish,
    cmd_name_keys,
    cmd_note,
    cmd_primary_metric,
    cmd_reference,
    cmd_restore_run,
    cmd_rm,
    cmd_stage,
    cmd_studies,
    cmd_study,
    cmd_tag,
    cmd_trash,
    cmd_unstudy,
    cmd_untag,
    cmd_variant_of,
)
from .pipeline_cmds import (
    cmd_create,
    cmd_link_dir,
    cmd_log_artifact,
    cmd_log_metric,
    cmd_log_output,
    cmd_log_result,
    cmd_run_fail,
    cmd_run_finish,
    cmd_run_start,
    cmd_unlink_artifact,
)
from .project_cmds import cmd_project
from .session_cmds import cmd_session, cmd_sessions
from .tidy_cmds import cmd_tidy
from .tunnel_cmds import cmd_tunnel


def _add_run_start_args(parser):
    """Register run-start's optional flags on *parser*.

    Single source of truth shared by the pre-argparse mini-parser (which runs
    for a plain `exptrack run-start ...`) and the real subparser (reached only
    via a global flag before the subcommand), so the two can never drift. The
    positional `params` REMAINDER is added by the subparser only — the
    pre-parse path collects trailing args via parse_known_args instead.
    """
    parser.add_argument("--name",       default="", help="Override run name")
    parser.add_argument("--script",     default="", help="Script/pipeline name for naming")
    parser.add_argument("--tags",       nargs="*", help="Tags")
    parser.add_argument("--study",      default="", help="Add to study (groups related pipeline steps)")
    parser.add_argument("--stage",      type=int, default=None, help="Stage number (e.g. 1, 2, 3)")
    parser.add_argument("--stage-name", default=None, help="Stage label (e.g. preprocess, train, eval)")
    parser.add_argument("--notes",      default="", help="Notes")
    parser.add_argument("--cmd",        default="", metavar="COMMAND",
                        help="The real command this run executes (e.g. "
                             "'python train.py --lr 0.01'); recorded so the "
                             "Reproduce box shows what actually ran, not the "
                             "run-start wrapper")
    parser.add_argument("--resume",     nargs="?", const="latest", default=None,
                        metavar="EXP_ID",
                        help="Resume a previous experiment instead of starting new")


def _format_alias(value: str) -> str:
    """`md` is what people type for markdown; argparse checks choices after
    this, so the alias never needs listing beside the real name."""
    return {"md": "markdown"}.get(value, value)


def _build_parser():
    """Construct the top-level argparse parser (all subcommands)."""
    p = argparse.ArgumentParser(
        prog="exptrack",
        description="Experiment tracker -- scripts, notebooks, and SLURM pipelines",
    )
    from importlib.metadata import version as _pkg_version
    try:
        _ver = _pkg_version("exptrack")
    except Exception:
        _ver = "unknown"
    p.add_argument("--version", "-V", action="version", version=f"exptrack {_ver}")
    p.add_argument("--no-color", action="store_true",
                    help="Disable colored output (also auto-detected for non-TTY)")
    # dest is deliberately NOT "cmd": run-start/run-finish take a --cmd option
    # (the real command a pipeline step ran). Sharing the dest let that option's
    # default ("") overwrite the subcommand name, so `exptrack run-finish ID`
    # dispatched to nothing, printed top-level help and exited 0.
    sub = p.add_subparsers(dest="_subcmd")

    # ── Project setup ─────────────────────────────────────────────────────────
    p_init = sub.add_parser("init", help="Initialize exptrack in project directory")
    p_init.add_argument("name", nargs="?", default="")
    p_init.add_argument("--here", action="store_true",
                        help="Create .exptrack/ in the current directory instead of the git root")

    # ── Python script wrapping ────────────────────────────────────────────────
    p_run = sub.add_parser("run", help="Run a Python script with tracking")
    p_run.add_argument("script")
    p_run.add_argument("script_args", nargs=argparse.REMAINDER)

    # ── Shell / SLURM pipeline commands ──────────────────────────────────────
    p_rs = sub.add_parser(
        "run-start",
        help="Start experiment from shell. Use: eval $(exptrack run-start --lr 0.01)"
    )
    _add_run_start_args(p_rs)
    p_rs.add_argument("params",   nargs=argparse.REMAINDER,
                      help="Params as --key value pairs, e.g. --lr 0.01 --epochs 50")

    p_rf = sub.add_parser("run-finish", help="Finish experiment from shell")
    p_rf.add_argument("id",        help="EXP_ID from run-start")
    p_rf.add_argument("--cmd",     default="",
                      help="The real command this run executed (recorded so "
                           "Reproduce shows what actually ran)")
    p_rf.add_argument("--metrics", help="Path to JSON file with final metrics")
    p_rf.add_argument("--step",    type=int, default=None)
    p_rf.add_argument("--params",  nargs="*", metavar="KEY=VALUE",
                      help="Extra params to log e.g. best_epoch=42")

    p_rfail = sub.add_parser("run-fail", help="Mark experiment as failed")
    p_rfail.add_argument("id")
    p_rfail.add_argument("reason", nargs="?", default="")

    p_lm = sub.add_parser("log-metric", help="Log a metric from shell mid-pipeline")
    p_lm.add_argument("id",           help="EXP_ID")
    p_lm.add_argument("key",          nargs="?", help="Metric name")
    p_lm.add_argument("value",        nargs="?", type=float, help="Metric value")
    p_lm.add_argument("--step",       type=int, default=None)
    p_lm.add_argument("--file",       help="JSON file to bulk-import metrics from")

    p_la = sub.add_parser("log-artifact", help="Register an output file")
    p_la.add_argument("id")
    p_la.add_argument("path", nargs="?", default="-")
    p_la.add_argument("--label", default="")
    p_la.add_argument("--stdin", action="store_true",
                       help="Read content from stdin and save as artifact")

    p_lo = sub.add_parser("log-output",
        help="Capture piped stdout as a log file: cmd | exptrack log-output $EXP_ID")
    p_lo.add_argument("id", help="EXP_ID")
    p_lo.add_argument("--label", default="output",
                       help="Label for the log file (default: output)")
    p_lo.add_argument("--quiet", "-q", action="store_true",
                       help="Don't echo captured output to stderr")

    p_ld = sub.add_parser("link-dir",
        help="Link a log/tensorboard/checkpoint directory to an experiment")
    p_ld.add_argument("id", help="EXP_ID")
    p_ld.add_argument("path", help="Directory path to link")
    p_ld.add_argument("--label", default="",
                       help="Label for the linked directory")

    p_lr = sub.add_parser("log-result",
        help="Manually log a result (key=value pair) to an experiment")
    p_lr.add_argument("id", help="EXP_ID")
    p_lr.add_argument("key", nargs="?", help="Result name (e.g. accuracy)")
    p_lr.add_argument("value", nargs="?", help="Result value")
    p_lr.add_argument("--file", help="JSON file with results")
    p_lr.add_argument("--source", default="manual",
                       help="Source label (default: manual)")

    p_create = sub.add_parser("create",
        help="Create a manual experiment entry (for runs done outside exptrack)")
    p_create.add_argument("--name", required=True, help="Experiment name")
    p_create.add_argument("--params", default="",
                          help="JSON string of params, e.g. '{\"lr\": 0.01}'")
    p_create.add_argument("--metrics", default="",
                          help="JSON string of metrics, e.g. '{\"accuracy\": 0.95}'")
    p_create.add_argument("--tags", nargs="*", default=[],
                          help="Tags for the experiment")
    p_create.add_argument("--notes", default="", help="Notes text")
    p_create.add_argument("--script", default="", help="Script/notebook path")
    p_create.add_argument("--command", default="", help="Reproduce command")
    p_create.add_argument("--status", default="done",
                          choices=["done", "failed", "running"],
                          help="Experiment status (default: done)")
    p_create.add_argument("--date", default="",
                          help="Created date (ISO format, default: now)")

    p_stale = sub.add_parser("stale", help="Mark killed/timed-out runs as failed")
    p_stale.add_argument("--hours", type=float, default=24,
                         help="Mark as timed-out if running longer than this (default: 24)")

    # ── Schema management ────────────────────────────────────────────────────
    p_up = sub.add_parser("upgrade", help="Run schema migrations")
    p_up.add_argument("--reinstall", action="store_true",
                      help="Also reinstall exptrack itself (its editable checkout, "
                           "or the same version from the index)")

    # ── Inspection ────────────────────────────────────────────────────────────
    p_ls = sub.add_parser("ls", help="List experiments (default: most recent 20)")
    p_ls.add_argument("-n", type=int, default=20, help="Number of experiments to show")
    p_ls.add_argument("--tag", help="Filter by tag")
    p_ls.add_argument("--since", default="",
                      help="Only runs since then: 7d, 24h, or a date (2026-08-01)")
    p_ls.add_argument("--param", action="append", default=[], metavar="KEY=VALUE",
                      help="Only runs whose param matches (repeatable); values "
                           "compare normalized, so lr=0.01 finds \"0.01\" too")
    p_ls.add_argument("--script", default="",
                      help="Only runs whose script matches (substring), e.g. "
                           "--script model_a — the CLI entry point for "
                           "comparing runs of different models")
    p_ls.add_argument("--status", choices=["done", "failed", "running"],
                       help="Filter by status")
    p_ls.add_argument("--study", help="Filter by study")
    p_ls.add_argument("--json", action="store_true", dest="json_output",
                       help="Output as JSON (for scripting)")

    p_show = sub.add_parser("show", help="Show full experiment details")
    p_show.add_argument("id")
    p_show.add_argument("--timeline", "-t", action="store_true",
                        help="Show execution timeline")
    p_show.add_argument("--json", action="store_true", dest="json_output",
                        help="Output as JSON")
    p_show.add_argument("--max-artifacts", type=int, default=None, metavar="N",
                        help="Artifacts to list before summarising the rest "
                             "(0 for all)")

    p_top = sub.add_parser("top",
        help="Rank runs by the primary metric (the CLI leaderboard)")
    p_top.add_argument("-l", "--limit", type=int, default=10,
                       help="How many runs to show (default 10)")
    p_top.add_argument("-n", type=int, default=500,
                       help="How many recent runs to rank over (default 500)")
    p_top.add_argument("--script", default="",
                       help="Only runs whose script matches (substring)")
    p_top.add_argument("--study", default="", help="Only runs in this study")
    p_top.add_argument("--best", action="store_true",
                       help="Rank by each run's best point instead of its final value")
    p_top.add_argument("--include-running", action="store_true",
                       help="Include runs still in progress")
    p_top.add_argument("--exclude-failed", action="store_true",
                       help="Exclude failed runs (they are included by default)")
    p_top.add_argument("--per-run", action="store_true",
                       help="One line per run; by default runs that differ only "
                            "in their seed are averaged into one configuration")

    p_vsref = sub.add_parser("vs-reference",
        help="Every run measured against the pinned reference")
    p_vsref.add_argument("ids", nargs="*", metavar="id",
                         help="Only these runs (id prefixes); default: the recent runs")
    p_vsref.add_argument("-n", type=int, default=50,
                         help="How many recent runs to show (default 50)")
    p_vsref.add_argument("--script", default="",
                         help="Only runs whose script matches (substring)")
    p_vsref.add_argument("--study", default="", help="Only runs in this study")

    p_diff = sub.add_parser("diff", help="Print captured git diff for an experiment")
    p_diff.add_argument("id")
    p_diff.add_argument("--patch", action="store_true",
                        help="Print the raw diff only, for `git apply`")
    p_diff.add_argument("-o", "--output", default=None, metavar="FILE",
                        help="With --patch: write the patch to FILE (safe on "
                             "Windows, where a shell redirect can re-encode it)")

    p_cmp = sub.add_parser("compare",
        help="Compare two experiments, or compare within one experiment at two timeline points")
    p_cmp.add_argument("id1", help="First experiment ID (or sole ID for within-exp compare)")
    p_cmp.add_argument("id2", nargs="?", default="",
                       help="Second experiment ID (omit for within-exp compare)")
    p_cmp.add_argument("ids", nargs="*", default=[],
                       help="Further experiment IDs — three or more switches to "
                            "the N-way table (one column per run)")
    p_cmp.add_argument("--seq1", type=int, default=None,
                       help="Timeline seq point 1 (within-experiment comparison)")
    p_cmp.add_argument("--seq2", type=int, default=None,
                       help="Timeline seq point 2 (within-experiment comparison)")
    p_cmp.add_argument("--format", choices=["table", "markdown", "html"], default="table",
                       type=_format_alias,
                       help="table (default) prints the terminal view; markdown/html "
                            "print the comparison the dashboard's Copy produces")
    p_cmp.add_argument("--best", action="store_true",
                       help="With --format: each metric's best point instead of its final value")

    p_tl = sub.add_parser("timeline", help="Show execution timeline for an experiment")
    p_tl.add_argument("id")
    p_tl.add_argument("--compact", "-c", action="store_true",
                      help="Compact output (no code previews)")
    p_tl.add_argument("--type", choices=["cell_exec", "var_set", "artifact",
                                          "metric", "observational"],
                      help="Filter by event type")

    p_hist = sub.add_parser("history", help="Show notebook cell snapshot history")
    p_hist.add_argument("notebook", nargs="?", default="",
                        help="Notebook name (omit to list the notebooks with history)")
    p_hist.add_argument("id", nargs="?", default="")

    p_tag = sub.add_parser("tag", help="Add a tag to one or more experiments")
    p_tag.add_argument("id", nargs="+",
                        help="Experiment ID(s) followed by the tag name (last argument is the tag)")
    # The last element of 'id' list is the tag name — parsed in cmd_tag

    p_untag = sub.add_parser("untag", help="Remove a tag from one or more experiments")
    p_untag.add_argument("id", nargs="+",
                          help="Experiment ID(s) followed by the tag name (last argument is the tag)")

    p_deltag = sub.add_parser("delete-tag",
        help="Remove a tag from ALL experiments globally")
    p_deltag.add_argument("tag", help="Tag name to delete everywhere")
    p_deltag.add_argument("--yes", "-y", action="store_true",
                          help="Skip confirmation prompt")

    p_note = sub.add_parser("note", help="Append a note to an experiment")
    p_note.add_argument("id", nargs="?", default=None)
    p_note.add_argument("text", nargs="?", default=None)
    p_note.add_argument("--last", action="store_true",
                        help="Note the newest run: exptrack note --last \"why\"")

    p_recap = sub.add_parser("recap",
        help="What you ran lately, per script: best result, settings tried, failures, notes")
    p_recap.add_argument("--since", default="7d",
                         help="7d (default), 24h, or a date (2026-08-01)")
    p_recap.add_argument("--format", choices=["text", "markdown", "json"], default="text",
                         type=_format_alias, help="markdown (or md) to paste into a doc")
    p_recap.add_argument("--yes", "-y", action="store_true",
                         help="Overwrite FILE without asking")
    p_recap.add_argument("-o", "--output", default=None, metavar="FILE",
                         help="Write to FILE (UTF-8) instead of stdout")

    p_variant = sub.add_parser(
        "variant-of",
        help="Declare which run this one is a variant of (its comparison baseline)")
    p_variant.add_argument("id", help="The run being marked as a variant")
    p_variant.add_argument("baseline", nargs="?", default="",
                           help="The run to compare against; omit to clear the link")

    p_pm = sub.add_parser(
        "primary-metric",
        help="Show, set or clear the metric runs are judged by")
    p_pm.add_argument("key", nargs="?", default="",
                      help="Metric key; omit to show what is set")
    p_pm.add_argument("--goal", choices=["max", "min"], default="",
                      help="Which direction is better (default: inferred from the name)")
    p_pm.add_argument("--study", default="",
                      help="Set for one study instead of the whole project")
    p_pm.add_argument("--run", default="",
                      help="Set for one run instead of the whole project")
    p_pm.add_argument("--clear", action="store_true",
                      help="Clear the primary metric at that level")

    p_nk = sub.add_parser(
        "name-keys",
        help="Show, set or clear which settings a script's run names show")
    p_nk.add_argument("script", nargs="?", default="",
                      help="Script, e.g. train.py or scripts/train.py; omit to list all")
    p_nk.add_argument("keys", nargs="*", default=[],
                      help="Settings, in the order the name should show them")
    p_nk.add_argument("--clear", action="store_true",
                      help="Go back to naming by what changed since the previous run")

    p_ref = sub.add_parser(
        "reference",
        help="Show, set or clear the run everything else is measured against")
    p_ref.add_argument("id", nargs="?", default="",
                       help="Run to pin as the reference; omit to show the current one")
    p_ref.add_argument("--study", default="",
                       help="Set for one study instead of the whole project")
    p_ref.add_argument("--clear", action="store_true",
                       help="Clear the reference at that level")

    p_edit_note = sub.add_parser("edit-note", help="Replace an experiment's notes")
    p_edit_note.add_argument("id"); p_edit_note.add_argument("text")

    p_study = sub.add_parser("study", help="Add a run to a study")
    p_study.add_argument("id"); p_study.add_argument("study")

    p_unstudy = sub.add_parser("unstudy", help="Remove a run from a study")
    p_unstudy.add_argument("id"); p_unstudy.add_argument("study")

    sub.add_parser("studies", help="List all studies")

    p_delstudy = sub.add_parser("delete-study",
        help="Remove a study from ALL runs globally")
    p_delstudy.add_argument("name", help="Study name to delete everywhere")
    p_delstudy.add_argument("--yes", "-y", action="store_true",
                             help="Skip confirmation prompt")

    p_stage = sub.add_parser("stage", help="Set stage number and optional label on a run")
    p_stage.add_argument("id")
    p_stage.add_argument("number", type=int, help="Stage number (e.g. 1, 2, 3)")
    p_stage.add_argument("--name", default=None, help="Stage label (e.g. preprocess, train, eval)")

    p_export = sub.add_parser("export", help="Export experiment data (JSON, markdown, or CSV)")
    p_export.add_argument("id", nargs="?", default=None)
    p_export.add_argument("--format", choices=["json", "markdown", "text", "html", "csv", "tsv", "params", "params-flags", "params-json", "params-md", "params-tsv"], default="json",
                          type=_format_alias,
                          help="markdown/text/html are the readable forms; html "
                               "is a page that opens in a browser or imports into "
                               "OneNote/Word with real tables")
    p_export.add_argument("-o", "--output", default=None, metavar="FILE",
                          help="Write to FILE (UTF-8) instead of stdout")
    p_export.add_argument("--summary-only", action="store_true", dest="summary_only",
                          help="With several runs in markdown/text/html: the summary of "
                               "the set without each run's report")
    p_export.add_argument("--all", action="store_true", dest="export_all",
                          help="Export all experiments (batch export)")
    p_export.add_argument("--max-artifacts", type=int, default=None, metavar="N",
                          help="Artifacts to list before summarising the rest "
                               "by type and directory (0 for all)")
    p_export.add_argument("--skip", default=None, metavar="SECTIONS",
                          help="markdown/text/html: comma-separated sections to leave "
                               "out — notes, params, variables, metrics, artifacts, "
                               "environment, packages, timeline, code")
    p_export.add_argument("--full", action="store_true",
                          help="Complete export: every metric point (metrics_series) "
                               "and every artifact, for round-tripping. Default is a "
                               "summary — one line per metric key, capped artifact list")

    p_rm = sub.add_parser("rm", help="Move runs to the Trash (--permanent deletes them)")
    p_rm.add_argument("id", nargs="+", help="Experiment ID(s) to delete")
    p_rm.add_argument("--yes", "-y", action="store_true",
                      help="Skip confirmation prompt (required to script a delete)")
    p_rm.add_argument("--permanent", action="store_true",
                      help="Delete for good, with the output files, instead of moving "
                           "to the Trash")
    p_rm.add_argument("--keep-files", action="store_true",
                      help="With --permanent (implies it): delete the run's records "
                           "but leave its output files on disk")
    p_rm.add_argument("--trash", action="store_true",
                      help=argparse.SUPPRESS)  # the default now; kept for old scripts
    p_rm.add_argument("--shared-files", choices=("keep", "delete"), default=None,
                      help="What to do with files another run also uses (or that "
                           "were written after this run ended): keep them (the "
                           "default) or delete them too. Interactive runs are "
                           "asked; scripts must say which they mean. Implies --permanent")

    p_tidy = sub.add_parser("tidy",
        help="What looks safe to clean up, and cleaning it up (the report changes nothing)")
    p_tidy.add_argument("--apply", metavar="GROUPS",
                        help="crashed,duplicates,stale,checkpoints,orphans, or all "
                             "(the three run groups): runs go to the Trash; files to "
                             "the system Trash, or .exptrack/trash/ on Windows")
    p_tidy.add_argument("--empty-trash", action="store_true",
                        help="Delete for good what has been in the Trash longer than "
                             "the grace period (30 days)")
    p_tidy.add_argument("--yes", "-y", action="store_true", help="Skip the confirmation")
    p_tidy.add_argument("--list", dest="list_all", action="store_true",
                        help="List every item, not the first few of each group")
    p_tidy.add_argument("--stale-days", type=int, default=None, metavar="N",
                        help="How old an unmarked run must be to count as stale (default 60)")
    p_tidy.add_argument("--trash-days", type=int, default=None, metavar="N",
                        help="The Trash grace period in days (default 30)")
    p_tidy.add_argument("--json", dest="json_output", action="store_true",
                        help="The report as JSON")
    p_unlink = sub.add_parser("unlink-artifact",
        help="Detach a file from a run (removes the record, never the file)")
    p_unlink.add_argument("id", help="Experiment ID")
    p_unlink.add_argument("path", nargs="+", help="Artifact path(s) to detach")

    p_trash = sub.add_parser("trash", help="List runs in the Trash (recoverable deletes)")
    del p_trash

    p_restore_run = sub.add_parser("restore-run",
        help="Restore a run from the Trash (see `exptrack trash`)")
    p_restore_run.add_argument("id", help="Experiment ID of the trashed run")

    p_clean = sub.add_parser("clean", help="Remove failed or old experiments")
    p_clean.add_argument("--yes", "-y", action="store_true",
                         help="Skip confirmation prompt (required to script a delete)")
    p_clean.add_argument("--baselines", action="store_true",
                         help="Delete code baselines (next run re-records full code)")
    p_clean.add_argument("--older-than", dest="older_than", default=None,
                         help="Delete experiments older than N days (e.g. 30d, 7d)")
    p_clean.add_argument("--all-statuses", action="store_true",
                         help="Include done experiments (default: only failed)")
    p_clean.add_argument("--orphans", action="store_true",
                         help="Purge orphaned rows (params, metrics, timeline, "
                              "cell_lineage, code_baselines, notebook_history) "
                              "not linked to any existing experiment")
    p_clean.add_argument("--vacuum", action="store_true",
                         help="Reclaim free space in the database file (VACUUM). "
                              "Deletes nothing; stop the dashboard first")
    p_clean.add_argument("--reset", action="store_true",
                         help="Delete ALL experiments and data, reset DB to empty state")
    p_clean.add_argument("--dry-run", action="store_true", dest="dry_run",
                         help="List what would be deleted without deleting")

    p_ui = sub.add_parser("ui", help="Launch the web dashboard")
    p_ui.add_argument("--port", type=int, default=7331)
    p_ui.add_argument("--host", type=str, default="127.0.0.1")
    p_ui.add_argument("--token", type=str, default=None,
                       help="Set a persistent dashboard auth token (saved to "
                            ".exptrack/dashboard_token, gitignored, mode 600). "
                            "Without this a token is generated on first start "
                            "and reused afterwards.")
    p_ui.add_argument("--clear-token", action="store_true",
                       help="Remove the saved dashboard auth token; the next "
                            "start generates a new one, logging out every browser")
    p_ui.add_argument("--no-auth", action="store_true",
                       help="Disable the auto-generated auth token (not "
                            "recommended when binding to a non-local host)")
    p_ui.add_argument("--no-browser", action="store_true", dest="no_browser",
                       help="Don't open the dashboard in a browser (skipped "
                            "automatically over SSH or with no display)")

    # The subparser is optional (dest defaults to None when omitted) so bare
    # `exptrack ui --port 8000` keeps meaning "serve here, now" — the
    # foreground behaviour this command has always had. Only an explicit
    # start/stop/status/logs word switches to background-daemon mode.
    ui_sub = p_ui.add_subparsers(dest="ui_sub")

    p_ui_start = ui_sub.add_parser("start",
                                   help="Run the dashboard in the background")
    p_ui_start.add_argument("--port", type=int, default=7331)
    p_ui_start.add_argument("--host", type=str, default="127.0.0.1")
    p_ui_start.add_argument("--no-browser", action="store_true", dest="no_browser",
                            help="Don't open the dashboard in a browser")

    p_ui_stop_sub = ui_sub.add_parser("stop", help="Stop the background dashboard")
    p_ui_stop_sub.add_argument("--port", type=int, default=None)
    p_ui_stop_sub.add_argument("--force", action="store_true",
                               help="Escalate to SIGKILL if SIGTERM is not enough")

    # `status` deliberately declares no --port/--host of its own: it reports
    # on whatever is recorded, not on a port the caller names. Leaving them
    # undeclared (rather than adding default=None copies, as `stop` does for
    # its own --port) is the deliberate choice here — this subparser has no
    # legitimate use for either flag, so accepting and silently ignoring them
    # would be worse than today's "unrecognized arguments" error. The trap
    # this guards against: args.port/args.host still come back non-None
    # here — 7331/"127.0.0.1" — because they're inherited from the *parent*
    # `ui` parser's foreground-mode defaults, not because this subparser
    # asked for them. cmd_ui_status (admin_cmds.py) must never read
    # args.port/args.host for this reason; it calls
    # daemon.running_state("127.0.0.1", 0) directly instead.
    p_ui_status = ui_sub.add_parser("status",
                                    help="Show whether the dashboard is running, and its URL")
    p_ui_status.add_argument("--json", action="store_true",
                             help="Emit machine-readable JSON (used by `exptrack tunnel`)")

    p_ui_logs = ui_sub.add_parser("logs", help="Show the background dashboard's log")
    p_ui_logs.add_argument("-n", "--lines", type=int, default=20)
    p_ui_logs.add_argument("-f", "--follow", action="store_true")

    # No top-level `name` positional here: an optional positional placed
    # before add_subparsers() competes with the subparser for the first
    # token, so `tunnel gpu01` was routed to "is 'gpu01' a valid subcommand?"
    # (SystemExit 2) instead of populating `name`. The bare `tunnel <name>`
    # form is restored by rewriting argv to insert "connect" in main(), the
    # same technique `run-start` uses for its own argv quirk.
    p_tunnel = sub.add_parser("tunnel",
                              help="Open a dashboard on a remote machine over SSH")
    tunnel_sub = p_tunnel.add_subparsers(dest="tunnel_sub")

    p_t_add = tunnel_sub.add_parser("add", help="Save a remote")
    p_t_add.add_argument("name")
    p_t_add.add_argument("--host", required=True, help="user@hostname")
    p_t_add.add_argument("--dir", required=True,
                         help="Project directory on the remote machine")
    p_t_add.add_argument("--remote-port", type=int, default=7331)
    p_t_add.add_argument("--local-port", type=int, default=None)
    p_t_add.add_argument("--exptrack-bin", default=None,
                         help="Path to exptrack on the remote "
                              "(default: <dir>/.venv/bin/exptrack)")

    tunnel_sub.add_parser("list", help="List saved remotes")

    p_t_rm = tunnel_sub.add_parser("rm", help="Remove a saved remote")
    p_t_rm.add_argument("name")

    p_t_stop = tunnel_sub.add_parser("stop", help="Close an open tunnel")
    p_t_stop.add_argument("name")

    p_t_connect = tunnel_sub.add_parser(
        "connect", help="Start + forward a saved remote (usually invoked "
                        "as bare `exptrack tunnel <name>`)")
    p_t_connect.add_argument("name")

    p_storage = sub.add_parser("storage", help="Show data storage breakdown and tips")
    p_storage.add_argument("--checkpoint", action="store_true",
                           help="Force WAL checkpoint to reclaim space")
    p_storage.add_argument("--top", type=int, default=5, metavar="N",
                           help="How many of the largest experiments to list "
                                "(default 5, 0 to hide)")
    p_storage.add_argument("--by-metric", action="store_true",
                           help="Break the metrics table down by metric key")

    p_prune = sub.add_parser(
        "prune", help="Thin stored metric points to reclaim space")
    p_prune.add_argument("id", nargs="*",
                         help="Experiment ID(s) to prune (default: all)")
    p_prune.add_argument("--keep-every", type=int, default=1, metavar="N",
                         help="Keep every Nth point of each metric series")
    p_prune.add_argument("--max-points", type=int, default=0, metavar="N",
                         help="Thin each series down to at most N points")
    p_prune.add_argument("--key", action="append", default=None, metavar="KEY",
                         help="Only prune this metric key (repeatable)")
    p_prune.add_argument("--no-protect-extremes", action="store_true",
                         help="Allow the min/max of a series to be pruned "
                              "(they are kept by default)")
    p_prune.add_argument("--vacuum", action="store_true",
                         help="VACUUM afterwards to return the freed pages to "
                              "the filesystem (stop the dashboard first)")
    p_prune.add_argument("--dry-run", action="store_true", dest="dry_run",
                         help="Show what would be removed without removing it")
    p_prune.add_argument("--yes", "-y", action="store_true",
                         help="Skip the confirmation prompt")

    p_backup = sub.add_parser("backup", help="Create a backup of the experiment database")
    p_backup.add_argument("path", nargs="?", default="",
                          help="Destination path (default: .exptrack/backups/<timestamp>.db)")
    p_backup.add_argument("--force", "-f", action="store_true",
                          help="Overwrite existing backup file")

    p_restore = sub.add_parser("restore", help="Restore the experiment database from a backup")
    p_restore.add_argument("path", help="Path to backup file")
    p_restore.add_argument("--yes", "-y", action="store_true",
                           help="Skip confirmation prompt")

    p_compact = sub.add_parser("compact",
        help="Strip git diffs and/or cell data to reclaim space (keeps all results)")
    p_compact.add_argument("ids", nargs="*", default=[],
                           help="Experiment ID(s) to compact (prefix match). "
                                "Default: all done experiments")
    p_compact.add_argument("--older-than", dest="older_than", default=None,
                           help="Only compact experiments older than N days (e.g. 7d)")
    p_compact.add_argument("--all", action="store_true",
                           help="Compact all experiments regardless of status")
    p_compact.add_argument("--dry-run", action="store_true", dest="dry_run",
                           help="Show what would be compacted without changing anything")
    p_compact.add_argument("--export", metavar="DIR",
                           help="Save diffs as markdown files to DIR before stripping "
                                "(useful for lab notebooks)")
    p_compact.add_argument("--cells", action="store_true",
                           help="NULL out cell_lineage.source (lineage graph preserved)")
    p_compact.add_argument("--timeline", action="store_true",
                           help="NULL out timeline.source_diff")
    p_compact.add_argument("--snapshots", action="store_true",
                           help="Delete notebook_history/ JSON snapshot files")
    p_compact.add_argument("--deep", action="store_true",
                           help="All of the above: git_diff + cells + timeline + snapshots")
    p_compact.add_argument("--dedup", action="store_true",
                           help="Deduplicate existing raw git diffs into shared storage")
    p_compact.add_argument("--code-changes", action="store_true", dest="code_changes",
                           help="Strip the _code_changes summary from runs whose full "
                                "source is still recoverable from a code snapshot "
                                "(runs without one are skipped)")

    p_source = sub.add_parser("source",
                              help="Show or export the source code a run actually ran")
    p_source.add_argument("id", nargs="?", help="Experiment ID (prefix match)")
    p_source.add_argument("--all", action="store_true",
                          help="Every run (requires --out)")
    p_source.add_argument("--out", metavar="DIR",
                          help="Write source to DIR/<id>__<name>/ instead of printing")

    p_watch = sub.add_parser("watch", help="Watch a running experiment for live metric updates")
    p_watch.add_argument("id", help="Experiment ID (prefix match)")
    p_watch.add_argument("--interval", type=int, default=5,
                          help="Refresh interval in seconds (default: 5)")

    p_verify = sub.add_parser("verify", help="Verify artifact file integrity")
    p_verify.add_argument("id", nargs="?", default=None,
                          help="Experiment ID (prefix match), or omit for all")
    p_verify.add_argument("--backfill", action="store_true",
                          help="Compute hashes for legacy artifacts missing them")
    p_verify.add_argument("--dry-run", action="store_true", dest="dry_run",
                          help="List artifacts and their status without hashing")

    p_finish = sub.add_parser("finish", help="Manually mark a running experiment as done")
    p_finish.add_argument("id")

    # ── Session Trees ────────────────────────────────────────────────────────
    sub.add_parser("sessions", help="List session trees for the current project")

    p_sess = sub.add_parser("session", help="Inspect or modify a session tree")
    sess_sub = p_sess.add_subparsers(dest="session_sub")

    p_ss = sess_sub.add_parser("show", help="Render a session tree as ASCII")
    p_ss.add_argument("id_or_name", help="Session id (prefix) or exact name")

    p_sn = sess_sub.add_parser("nodes", help="List nodes in a session (flat)")
    p_sn.add_argument("id_or_name")

    p_sr = sess_sub.add_parser("rm",
        help="Move a session to the Trash (recoverable; linked experiments "
             "preserved). Use --permanent to delete for good.")
    p_sr.add_argument("id_or_name")
    p_sr.add_argument("-p", "--permanent", action="store_true",
        help="Permanently delete the session and its nodes (no undo)")

    p_srestore = sess_sub.add_parser("restore",
        help="Restore a soft-deleted session from the Trash")
    p_srestore.add_argument("id_or_name")

    p_spurges = sess_sub.add_parser("purge",
        help="Permanently delete a trashed session (no undo)")
    p_spurges.add_argument("id_or_name")
    p_spurges.add_argument("-y", "--yes", action="store_true",
        help="Skip the confirmation prompt")

    p_sfin = sess_sub.add_parser("finalize",
        help="Graduate a session: materialize un-promoted nodes into "
             "experiments, group them under a study, then Trash the session")
    p_sfin.add_argument("id_or_name")
    p_sfin.add_argument("--study", default=None,
        help="Study name to group the runs under (default: the session name)")
    p_sfin.add_argument("--node", dest="nodes", action="append", default=None,
        help="Materialize only this node id (repeatable); default = all "
             "recommended un-promoted nodes")
    p_sfin.add_argument("--keep", action="store_true",
        help="Keep the session after finalizing (don't move it to the Trash)")
    p_sfin.add_argument("-y", "--yes", action="store_true",
        help="Skip the confirmation prompt")

    p_srn = sess_sub.add_parser("rm-node",
        help="Cascade-delete a single branch/checkpoint and its descendants "
             "(linked experiments preserved)")
    p_srn.add_argument("node_id", help="Node id (prefix match)")
    p_srn.add_argument("-y", "--yes", action="store_true",
                       help="Skip confirmation prompt")

    p_sresn = sess_sub.add_parser("restore-node",
        help="Restore a soft-deleted node (and its trashed subtree)")
    p_sresn.add_argument("node_id", help="Trashed node id (prefix match)")

    p_spurge = sess_sub.add_parser("purge-node",
        help="Permanently delete a trashed node and its subtree (no undo)")
    p_spurge.add_argument("node_id", help="Trashed node id (prefix match)")
    p_spurge.add_argument("-y", "--yes", action="store_true",
                          help="Skip confirmation prompt")

    p_sempty = sess_sub.add_parser("empty-trash",
        help="Permanently delete every trashed node in a session (no undo)")
    p_sempty.add_argument("id_or_name")
    p_sempty.add_argument("-y", "--yes", action="store_true",
                          help="Skip confirmation prompt")

    p_strash = sess_sub.add_parser("trash",
        help="List a session's trashed nodes")
    p_strash.add_argument("id_or_name")

    p_srename = sess_sub.add_parser("rename-node",
        help="Rename a node's label by id")
    p_srename.add_argument("node_id", help="Node id (prefix match)")
    p_srename.add_argument("label", help="New label")

    p_spromote = sess_sub.add_parser("promote-checkpoint",
        help="Promote a branch node to a checkpoint (freezes its current diff)")
    p_spromote.add_argument("node_id", help="Branch node id (prefix match)")

    p_snote = sess_sub.add_parser("note", help="Annotate a node by id")
    p_snote.add_argument("node_id")
    p_snote.add_argument("text")

    sub.add_parser("fix-perms",
        help="Make .exptrack/ private (mode 0700) — only your account can "
             "read the runs database and the dashboard token")

    # ── Notebook helpers ─────────────────────────────────────────────────────
    sub.add_parser("notebook-guard",
        help="Print a paste-able guard cell so a notebook runs with or "
             "without exptrack installed (magics degrade to no-ops)")

    # ── Self-documenting ─────────────────────────────────────────────────────
    p_ex = sub.add_parser("examples",
        help="List bundled runnable examples, print one, or copy it here")
    p_ex.add_argument("name", nargs="?",
        help="Example name (omit to list them)")
    p_ex.add_argument("--copy", action="store_true",
        help="Copy the example file into the current directory instead of printing it")
    p_ex.add_argument("--force", action="store_true",
        help="Overwrite an existing file when copying")

    p_docs = sub.add_parser("docs",
        help="Open the documentation in a browser (omit topic to list topics)")
    p_docs.add_argument("topic", nargs="?",
        help="Doc topic to open (omit to list them)")

    # ── Project registry ─────────────────────────────────────────────────────
    p_project = sub.add_parser("project",
                               help="Inspect or prune the known-project list")
    project_sub = p_project.add_subparsers(dest="project_sub")
    project_sub.add_parser("list", help="List known projects and their status")
    p_proj_forget = project_sub.add_parser("forget",
                                           help="Remove a project from the list")
    p_proj_forget.add_argument("name", help="Project name or path")

    return p


# Subcommand → handler. Module-level so main() stays a thin dispatch.
_DISPATCH = {
    "init":         cmd_init,
    "run":          cmd_run,
    "run-start":    cmd_run_start,
    "run-finish":   cmd_run_finish,
    "run-fail":     cmd_run_fail,
    "log-metric":   cmd_log_metric,
    "log-artifact": cmd_log_artifact,
    "unlink-artifact": cmd_unlink_artifact,
    "log-output":   cmd_log_output,
    "link-dir":     cmd_link_dir,
    "log-result":   cmd_log_result,
    "create":       cmd_create,
    "stale":        cmd_stale,
    "upgrade":      cmd_upgrade,
    "storage":      cmd_storage,
    "prune":        cmd_prune,
    "backup":       cmd_backup,
    "restore":      cmd_restore,
    "compact":      cmd_compact,
    "source":       cmd_source,
    "finish":       cmd_finish,
    "ls":           cmd_ls,
    "show":         cmd_show,
    "diff":         cmd_diff,
    "compare":      cmd_compare,
    "top":          cmd_top,
    "vs-reference": cmd_vs_reference,
    "timeline":     cmd_timeline,
    "history":      cmd_history,
    "tag":          cmd_tag,
    "untag":        cmd_untag,
    "delete-tag":   cmd_delete_tag,
    "note":         cmd_note,
    "variant-of":   cmd_variant_of,
    "primary-metric": cmd_primary_metric,
    "name-keys":    cmd_name_keys,
    "reference":    cmd_reference,
    "edit-note":    cmd_edit_note,
    "study":        cmd_study,
    "unstudy":      cmd_unstudy,
    "studies":      cmd_studies,
    "delete-study": cmd_delete_study,
    "stage":        cmd_stage,
    "export":       cmd_export,
    "watch":        cmd_watch,
    "verify":       cmd_verify,
    "rm":           cmd_rm,
    "tidy":         cmd_tidy,
    "recap":        cmd_recap,
    "trash":        cmd_trash,
    "restore-run":  cmd_restore_run,
    "clean":        cmd_clean,
    "ui":           cmd_ui,
    "tunnel":       cmd_tunnel,
    "sessions":     cmd_sessions,
    "session":      cmd_session,
    "notebook-guard": cmd_notebook_guard,
    "fix-perms":    cmd_fix_perms,
    "examples":     cmd_examples,
    "docs":         cmd_docs,
    "project":      cmd_project,
}


_TUNNEL_SUBCOMMANDS = ("add", "list", "rm", "stop", "connect")


def _rewrite_bare_tunnel_connect():
    """`exptrack tunnel <name>` -> `exptrack tunnel connect <name>`.

    `tunnel` has no top-level positional (see the parser comment above) because
    one there collides with add_subparsers(); this restores the documented
    bare form by inserting the subcommand token before argparse ever sees it,
    the same trick `run-start` uses below for its own argv quirk.
    """
    if "tunnel" not in sys.argv[1:]:
        return
    at = sys.argv.index("tunnel")
    globals_before = sys.argv[1:at]
    if not all(a.startswith("-") for a in globals_before):
        return  # "tunnel" was a value passed to some other command
    rest = sys.argv[at + 1:]
    if rest and rest[0] not in _TUNNEL_SUBCOMMANDS and rest[0] not in ("-h", "--help"):
        sys.argv = [*sys.argv[:at + 1], "connect", *rest]


def main():
    # Before anything can print: on a non-UTF-8 console (the Windows default)
    # an unmappable glyph would otherwise raise UnicodeEncodeError mid-command
    # — `session show` died on the tree's first `├──`. See harden_stdio.
    from .formatting import harden_stdio
    harden_stdio(redirected_utf8=True)
    _rewrite_bare_tunnel_connect()

    # run-start accepts arbitrary --key value user params — handle before argparse
    # consumes them as unknown flags. The subcommand does not have to be argv[1]:
    # the documented global flags come first (`exptrack --no-color run-start
    # --lr 0.5`), and routing only on argv[1] sent that form through the main
    # parser, where the REMAINDER positional never fires without a preceding
    # positional and it died on "unrecognized arguments: --lr".
    if "run-start" in sys.argv[1:]:
        at = sys.argv.index("run-start")
        globals_before = sys.argv[1:at]
        # Only when everything before it is a flag — otherwise "run-start" is a
        # value someone passed to another command, not the subcommand.
        # --no-color needs no handling here: formatting reads sys.argv directly.
        if all(a.startswith("-") for a in globals_before):
            p_rs = argparse.ArgumentParser(prog="exptrack run-start")
            _add_run_start_args(p_rs)
            known, unknown = p_rs.parse_known_args(sys.argv[at + 1:])
            known.params = unknown
            try:
                cmd_run_start(known)
            finally:
                from ..core.db import close_db
                close_db()
            return

    p = _build_parser()
    args = p.parse_args()
    if not args._subcmd:
        p.print_help(); return
    try:
        _DISPATCH[args._subcmd](args)
    except AmbiguousPrefixError as e:
        # A short id prefix matched several runs — refuse rather than act on an
        # arbitrary one (only rm used to guard this). List the candidates.
        from .formatting import die
        lines = [str(e) + ":"]
        for eid, name in e.matches[:10]:
            lines.append(f"  {eid[:8]}  {name}")
        lines.append("Provide a longer ID prefix to identify the run uniquely.")
        die("\n".join(lines))
    finally:
        # Checkpoint WAL and close the DB so the WAL file does not bloat
        from ..core.db import close_db
        close_db()


if __name__ == "__main__":
    main()
