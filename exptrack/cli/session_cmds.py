"""
exptrack/cli/session_cmds.py — Session Trees CLI subcommands.

    exptrack sessions                  list sessions
    exptrack session show <id|name>    render tree as ASCII
    exptrack session nodes <id|name>   list nodes flat
    exptrack session rm <id>           delete session (preserves linked exps)
    exptrack session rm-node <node>    soft-delete a node + subtree (to Trash)
    exptrack session restore-node <n>  restore a trashed node + subtree
    exptrack session purge-node <n>    permanently delete a trashed node (no undo)
    exptrack session empty-trash <id>  permanently delete all trashed nodes
    exptrack session trash <id>        list a session's trashed nodes
    exptrack session rename-node <n> "label"  rename a node's label
    exptrack session note <node_id> "..."  annotate a node
"""
from __future__ import annotations

import sys
from datetime import datetime

from ..core.db import get_db
from ..core.utils import like_prefix
from ..sessions.manager import build_tree
from ..sessions.tree import find_session, list_sessions, render_ascii
from .formatting import G, Y, bold, col, confirm, die, dim


def _resolve_node(prefix: str, cols: str = "id", live_only: bool = False):
    """The one node lookup by id prefix; dies on no match or an ambiguous one.

    Every node command used `WHERE id LIKE ? LIMIT 1`, so an ambiguous prefix
    acted on whichever node SQLite returned first — `purge-node a` could
    permanently delete a node the user never named — and `%` matched them all.
    """
    conn = get_db()
    where = "id LIKE ? ESCAPE '\\'" + (" AND deleted_at IS NULL" if live_only else "")
    rows = conn.execute(
        f"SELECT {cols} FROM session_nodes WHERE {where} LIMIT 2",
        (like_prefix(prefix) + "%",),
    ).fetchall()
    if not rows or not prefix:
        die(f"node not found: {prefix}")
    if len(rows) > 1:
        die(f"ambiguous node id prefix '{prefix}' — provide a longer prefix")
    return rows[0]


def cmd_sessions(args):
    """List all sessions."""
    rows = list_sessions()
    if not rows:
        print(dim("(no sessions)"))
        return
    for r in rows:
        ts = ""
        if r.get("created_at"):
            try:
                ts = datetime.fromtimestamp(r["created_at"]).strftime("%m/%d %H:%M")
            except Exception:
                pass
        status = r.get("status") or "active"
        status_col = G if status == "ended" else Y
        line = (f"{r['id'][:8]}  {bold(r['name']):40}  "
                f"{col(status, status_col)}  {dim(ts)}  "
                f"checkpoints={r.get('checkpoints', 0)}  "
                f"promoted={r.get('promoted', 0)}")
        print(line)


def cmd_session_show(args):
    """Render a session tree."""
    s = find_session(args.id_or_name)
    if not s:
        die(f"session not found: {args.id_or_name}")
    tree = build_tree(s["id"])
    print(render_ascii(tree))


def cmd_session_nodes(args):
    """List all nodes in a session (flat, for scripting)."""
    s = find_session(args.id_or_name)
    if not s:
        die(f"session not found: {args.id_or_name}")
    conn = get_db()
    rows = conn.execute(
        "SELECT id, parent_id, node_type, label, seq, created_at, deleted_at "
        "FROM session_nodes WHERE session_id=? ORDER BY seq",
        (s["id"],),
    ).fetchall()
    for r in rows:
        ts = ""
        if r["created_at"]:
            try:
                ts = datetime.fromtimestamp(r["created_at"]).strftime("%m/%d %H:%M")
            except Exception:
                pass
        # A trashed node reachable from a listing has to say it is trashed —
        # this printed it indistinguishably from a live one, so a node someone
        # had deleted still read as part of the tree.
        mark = col("  [trashed]", Y) if r["deleted_at"] else ""
        print(f"{r['id'][:8]}  seq={r['seq']:>3}  {r['node_type']:10}  "
              f"{r['label']:40}  {dim(ts)}{mark}")


def cmd_session_rm(args):
    """Move a session to the Trash (recoverable), or purge it with --permanent.
    Linked experiments are preserved (their session_node_id is cleared on a
    permanent delete; a session study keeps them grouped)."""
    s = find_session(args.id_or_name)
    if not s:
        die(f"session not found: {args.id_or_name}")
    from ..sessions.lifecycle import delete_session
    permanent = getattr(args, "permanent", False)
    delete_session(s["id"], permanent=permanent)
    if permanent:
        print(col(f"permanently deleted session {s['id'][:8]} ({s['name']})", G))
    else:
        print(col(f"moved session {s['id'][:8]} ({s['name']}) to Trash", G))
        print(dim(f"restore with: exptrack session restore {s['id'][:8]}"))


def cmd_session_restore(args):
    """Restore a soft-deleted session from the Trash."""
    s = find_session(args.id_or_name, include_trashed=True)
    if not s:
        die(f"session not found: {args.id_or_name}")
    from ..sessions.lifecycle import restore_session
    if restore_session(s["id"]):
        print(col(f"restored session {s['id'][:8]} ({s['name']})", G))
    else:
        print(col(f"session {s['id'][:8]} is not in the Trash", Y), file=sys.stderr)


def cmd_session_purge(args):
    """Permanently delete a trashed session (no undo)."""
    s = find_session(args.id_or_name, include_trashed=True)
    if not s:
        die(f"session not found: {args.id_or_name}")
    if not s.get("deleted_at"):
        die(f"session {s['id'][:8]} is not in the Trash — "
            f"move it there first with `exptrack session rm`")
    if not confirm(f"Permanently delete session '{s['name']}' and all its "
                   f"nodes? This cannot be undone [y/N] ",
                   getattr(args, "yes", False)):
        print(dim("aborted"))
        return
    from ..sessions.lifecycle import purge_session
    purge_session(s["id"])
    print(col(f"permanently deleted session {s['id'][:8]} ({s['name']})", G))


def cmd_session_finalize(args):
    """Graduate a session into self-contained, grouped experiments, then Trash
    it. Materializes the recommended un-promoted nodes (or just --node ones)."""
    s = find_session(args.id_or_name)
    if not s:
        die(f"session not found: {args.id_or_name}")
    from ..sessions.lifecycle import finalize_session, finalize_session_preview
    prev = finalize_session_preview(s["id"])
    if not prev.get("ok"):
        die(prev.get("error", "could not preview session"))

    nodes = getattr(args, "nodes", None)
    soft_delete = not getattr(args, "keep", False)
    study = getattr(args, "study", None) or prev.get("study")

    # Show what will happen.
    to_make = (nodes if nodes is not None
               else [n["id"] for n in prev["nodes"] if n["recommended"]])
    print(bold(f"Finalize session '{s['name']}':"))
    for n in prev["nodes"]:
        chosen = n["id"] in to_make and n["linked_exp"] is None
        if n["linked_exp"]:
            mark, note = col("●", G), f"→ exp {n['linked_exp'][:8]} (already promoted)"
        elif chosen:
            mark, note = col("＋", G), "will materialize → experiment"
        else:
            mark, note = dim("·"), dim("skip")
        label = n["label"] or "(unlabeled)"
        print(f"  {mark} {n['node_type']:10} {label:24} {note}")
    print(dim(f"study: {study}   "
              f"{'will move session to Trash' if soft_delete else 'session kept'}"))
    if not confirm("Proceed? [y/N] ", getattr(args, "yes", False)):
        print(dim("aborted"))
        return

    res = finalize_session(s["id"], node_ids=nodes, study=study,
                           soft_delete=soft_delete)
    if not res.get("ok"):
        die(res.get("error", "finalize failed"))
    print(col(f"materialized {len(res['materialized'])} node(s), "
              f"grouped {res['grouped']} run(s) under study '{res['study']}'", G))
    for e in res.get("errors", []):
        print(col(f"  ! {e['node_id'][:8]}: {e['error']}", Y), file=sys.stderr)
    if res.get("deleted"):
        print(dim(f"session moved to Trash — restore with: "
                  f"exptrack session restore {s['id'][:8]}"))


def cmd_session_rm_node(args):
    """Cascade-delete a single node and its descendants by id prefix.
    Refuses to delete the session root."""
    row = _resolve_node(args.node_id, "id, label, node_type")
    from ..sessions.lifecycle import delete_node, preview_node_delete
    preview = preview_node_delete(row["id"])
    if not preview:
        die(f"node not found: {args.node_id}")
    if preview.get("is_root"):
        die("cannot delete session root — use `exptrack session rm` instead")
    label = preview.get("label") or "(unlabeled)"
    summary = (f"{preview['node_type']} \"{label}\" "
               f"({preview['nodes']} node{'s' if preview['nodes'] != 1 else ''}, "
               f"{preview['experiments']} linked exp"
               f"{'s' if preview['experiments'] != 1 else ''} preserved)")
    if not getattr(args, "yes", False):
        print(f"About to delete {summary}.")
    if not confirm("Continue? [y/N] ", getattr(args, "yes", False)):
        print(col("aborted", Y))
        return
    r = delete_node(row["id"])
    if not r.get("ok"):
        die(f"error: {r.get('error', 'unknown')}")
    print(col(f"deleted {summary}", G))


def cmd_session_restore_node(args):
    """Restore a soft-deleted node (and its trashed subtree) by id prefix."""
    row = _resolve_node(args.node_id, "id, label, node_type, deleted_at")
    if row["deleted_at"] is None:
        die(f"node {row['id'][:8]} is not in the trash")
    from ..sessions.lifecycle import restore_node
    r = restore_node(row["id"])
    if not r.get("ok"):
        die(f"error: {r.get('error', 'unknown')}")
    label = row["label"] or "(unlabeled)"
    print(col(f"restored {row['node_type']} \"{label}\" ({r['nodes']} node"
              f"{'s' if r['nodes'] != 1 else ''})", G))


def cmd_session_purge_node(args):
    """Permanently delete a trashed node and its subtree by id prefix."""
    row = _resolve_node(args.node_id, "id, label, node_type, deleted_at")
    if row["deleted_at"] is None:
        die(f"node {row['id'][:8]} is not in the trash — "
            f"use `session rm-node` to trash it first")
    label = row["label"] or "(unlabeled)"
    if not getattr(args, "yes", False):
        print(f"Permanently delete {row['node_type']} \"{label}\" and its trashed "
              f"subtree? This cannot be undone.")
    if not confirm("Continue? [y/N] ", getattr(args, "yes", False)):
        print(col("aborted", Y))
        return
    from ..sessions.lifecycle import purge_node
    r = purge_node(row["id"])
    if not r.get("ok"):
        die(f"error: {r.get('error', 'unknown')}")
    print(col(f"permanently deleted {r['nodes']} node"
              f"{'s' if r['nodes'] != 1 else ''}", G))


def cmd_session_empty_trash(args):
    """Permanently delete every trashed node in a session."""
    s = find_session(args.id_or_name)
    if not s:
        die(f"session not found: {args.id_or_name}")
    from ..sessions.lifecycle import empty_trash, list_trashed_nodes
    n = len(list_trashed_nodes(s["id"]))
    if not n:
        print(dim("(trash is already empty)"))
        return
    if not getattr(args, "yes", False):
        print(f"Permanently delete all {n} trashed node{'s' if n != 1 else ''} "
              f"in session {s['id'][:8]}? This cannot be undone.")
    if not confirm("Continue? [y/N] ", getattr(args, "yes", False)):
        print(col("aborted", Y))
        return
    r = empty_trash(s["id"])
    print(col(f"emptied trash — removed {r['nodes']} node"
              f"{'s' if r['nodes'] != 1 else ''}", G))


def cmd_session_trash(args):
    """List a session's trashed nodes (the per-session Trash view)."""
    s = find_session(args.id_or_name)
    if not s:
        die(f"session not found: {args.id_or_name}")
    from ..sessions.lifecycle import list_trashed_nodes
    rows = list_trashed_nodes(s["id"])
    if not rows:
        print(dim("(trash is empty)"))
        return
    for r in rows:
        ts = ""
        if r.get("deleted_at"):
            try:
                ts = datetime.fromtimestamp(r["deleted_at"]).strftime("%m/%d %H:%M")
            except Exception:
                pass
        print(f"{r['id'][:8]}  {r['node_type']:10}  {r['label']:40}  "
              f"{dim('deleted ' + ts)}")


def cmd_session_rename_node(args):
    """Rename a node's label by id prefix."""
    row = _resolve_node(args.node_id, "id, label", live_only=True)
    from ..sessions.lifecycle import rename_node
    r = rename_node(row["id"], args.label)
    if not r.get("ok"):
        die(f"error: {r.get('error', 'unknown')}")
    print(col(f"renamed {row['id'][:8]}: \"{row['label'] or ''}\" → "
              f"\"{r['label']}\"", G))


def cmd_session_promote_checkpoint(args):
    """Promote a branch node to a checkpoint by id prefix."""
    row = _resolve_node(args.node_id, "id, label, node_type", live_only=True)
    from ..sessions.lifecycle import promote_to_checkpoint
    r = promote_to_checkpoint(row["id"])
    if not r.get("ok"):
        die(f"error: {r.get('error', 'unknown')}")
    print(col(f"promoted {row['id'][:8]} \"{row['label'] or ''}\" "
              f"({row['node_type']} → checkpoint)", G))


def cmd_session_note(args):
    """Annotate a node by id (prefix match)."""
    row = _resolve_node(args.node_id, "id")
    from ..sessions.lifecycle import set_node_note
    if not set_node_note(row["id"], args.text).get("ok"):
        die(f"node not found: {args.node_id}")
    print(col(f"noted {row['id'][:8]}", G))


_SESSION_DISPATCH = {
    "show": cmd_session_show,
    "nodes": cmd_session_nodes,
    "rm": cmd_session_rm,
    "restore": cmd_session_restore,
    "purge": cmd_session_purge,
    "finalize": cmd_session_finalize,
    "rm-node": cmd_session_rm_node,
    "restore-node": cmd_session_restore_node,
    "purge-node": cmd_session_purge_node,
    "empty-trash": cmd_session_empty_trash,
    "trash": cmd_session_trash,
    "rename-node": cmd_session_rename_node,
    "promote-checkpoint": cmd_session_promote_checkpoint,
    "note": cmd_session_note,
}


def cmd_session(args):
    """Dispatch for `exptrack session <subcommand>`."""
    fn = _SESSION_DISPATCH.get(getattr(args, "session_sub", None))
    if fn is None:
        die("usage: exptrack session {" + "|".join(_SESSION_DISPATCH)
            + "} <id> [...]", code=2)
    fn(args)
