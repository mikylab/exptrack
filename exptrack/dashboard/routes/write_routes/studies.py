"""
exptrack/dashboard/routes/write_routes/studies.py

Studies and global tag operations, including the config-side rename
propagation both share.
"""
from __future__ import annotations

import json

from exptrack.core.queries import remove_label_global_counts

from ._shared import body_str


def _propagate_tag_change_to_config(old_tag: str, new_tag: str = ""):
    """Rename or remove a tag from todos and commands in config.json.

    If new_tag is empty, removes old_tag. Otherwise renames it.
    """
    from exptrack import config as cfg
    conf = cfg.load()
    changed = False
    for list_key in ("todos", "commands"):
        for item in conf.get(list_key, []):
            tags = item.get("tags", [])
            if old_tag in tags:
                tags.remove(old_tag)
                if new_tag and new_tag not in tags:
                    tags.append(new_tag)
                item["tags"] = tags
                changed = True
    if changed:
        cfg.save(conf)


def _propagate_study_change_to_config(old_study: str, new_study: str = "") -> list[str]:
    """Rename or remove a study in config.json.

    Todos and commands follow both a rename and a removal. On a rename or
    merge the study's primary metric and reference run move too, through
    their own modules; where the target already had its own, the target's is
    kept and its key is returned, so the caller can say the source's was
    dropped. A rename used to move only todos and commands, so the renamed
    study silently lost its primary metric and reference run.
    """
    from exptrack import config as cfg
    from exptrack.core.primary_metric import move_study_primary_metric
    from exptrack.core.reference import move_study_reference
    conf = cfg.load()
    changed = False
    for list_key in ("todos", "commands"):
        for item in conf.get(list_key, []):
            if item.get("study") == old_study:
                item["study"] = new_study
                changed = True
    if changed:
        cfg.save(conf)
    if not new_study:
        return []
    kept = []
    if move_study_primary_metric(old_study, new_study) == "kept_target":
        kept.append("primary_metric")
    if move_study_reference(old_study, new_study) == "kept_target":
        kept.append("reference_run")
    return kept


def api_propagate_tag_rename(body: dict) -> dict:
    """Propagate a tag rename to todos/commands in config."""
    old = body_str(body, "old_tag")
    new = body_str(body, "new_tag")
    if not old:
        return {"error": "missing old_tag"}
    _propagate_tag_change_to_config(old, new)
    return {"ok": True}


def api_propagate_study_rename(body: dict) -> dict:
    """Propagate a study rename to config: todos, commands, primary metric, reference run."""
    old = body_str(body, "old_study")
    new = body_str(body, "new_study")
    if not old:
        return {"error": "missing old_study"}
    _propagate_study_change_to_config(old, new)
    return {"ok": True}


def api_delete_tag_global(conn, body: dict) -> dict:
    tag = body_str(body, "tag")
    if not tag:
        return {"error": "empty tag"}
    counts = remove_label_global_counts(conn, "tags", tag)
    conn.commit()
    _propagate_tag_change_to_config(tag)
    return {"ok": True, "deleted_from": counts["runs"] + counts["trashed"], **counts}


def api_create_study(conn, body: dict) -> dict:
    """Create a new study, optionally adding specified experiments to it."""
    name = body_str(body, "name")
    exp_ids = body.get("experiment_ids", [])
    if not name:
        return {"error": "empty study name"}
    from exptrack.core.queries import add_to_study
    added = 0
    for eid in exp_ids:
        studies = add_to_study(conn, eid, name)
        if studies is not None:
            added += 1
    conn.commit()
    return {"ok": True, "name": name, "added": added}


def api_add_to_study(conn, body: dict) -> dict:
    """Add an experiment to a study."""
    name = body_str(body, "study")
    exp_id = body_str(body, "experiment_id")
    if not name or not exp_id:
        return {"error": "provide study and experiment_id"}
    from exptrack.core.queries import add_to_study
    studies = add_to_study(conn, exp_id, name)
    conn.commit()
    return {"ok": True, "studies": studies}


def api_remove_from_study(conn, body: dict) -> dict:
    """Remove an experiment from a study."""
    name = body_str(body, "study")
    exp_id = body_str(body, "experiment_id")
    if not name or not exp_id:
        return {"error": "provide study and experiment_id"}
    from exptrack.core.queries import remove_from_study
    studies = remove_from_study(conn, exp_id, name)
    conn.commit()
    return {"ok": True, "studies": studies}


def api_delete_study(conn, body: dict) -> dict:
    """Delete a study from all experiments."""
    name = body_str(body, "name")
    if not name:
        return {"error": "empty study name"}
    counts = remove_label_global_counts(conn, "studies", name)
    conn.commit()
    _propagate_study_change_to_config(name)
    return {"ok": True, "deleted_from": counts["runs"] + counts["trashed"], **counts}


def api_add_study(conn, exp_id: str, body: dict) -> dict:
    """Add a single study to an experiment (inline editing)."""
    from exptrack.core.queries import find_experiment, update_experiment_studies
    exp = find_experiment(conn, exp_id, "id, studies")
    if not exp:
        return {"error": "not found"}
    study = body_str(body, "study")
    if not study:
        return {"error": "empty study"}
    studies = json.loads(exp["studies"] or "[]")
    if study not in studies:
        studies.append(study)
    update_experiment_studies(conn, exp["id"], studies)
    conn.commit()
    return {"ok": True, "studies": studies}


def api_delete_exp_study(conn, exp_id: str, body: dict) -> dict:
    """Remove a single study from an experiment (inline editing)."""
    from exptrack.core.queries import find_experiment, update_experiment_studies
    exp = find_experiment(conn, exp_id, "id, studies")
    if not exp:
        return {"error": "not found"}
    study = body_str(body, "study")
    if not study:
        return {"error": "empty study"}
    studies = json.loads(exp["studies"] or "[]")
    studies = [s for s in studies if s != study]
    update_experiment_studies(conn, exp["id"], studies)
    conn.commit()
    return {"ok": True, "studies": studies}


def api_all_studies(conn) -> dict:
    """Get all studies with usage counts."""
    from exptrack.core.queries import get_all_studies
    return {"studies": get_all_studies(conn)}


def api_bulk_add_tag(conn, body: dict) -> dict:
    """Add one tag to several runs. Runs that already carry it are counted
    apart, so "tagged 3 (2 already had it)" never reads as a failure."""
    from exptrack.core.queries import find_experiment, update_experiment_tags
    tag = body_str(body, "tag")
    ids = body.get("ids", [])
    if not tag:
        return {"error": "empty tag"}
    if not isinstance(ids, list) or not ids:
        return {"error": "no ids provided"}
    added = already = 0
    for eid in ids:
        exp = find_experiment(conn, str(eid), "id, tags")
        if not exp:
            continue
        tags = json.loads(exp["tags"] or "[]")
        if tag in tags:
            already += 1
            continue
        update_experiment_tags(conn, exp["id"], [*tags, tag])
        added += 1
    conn.commit()
    return {"ok": True, "tag": tag, "added": added, "already": already}


def api_bulk_add_to_study(conn, body: dict) -> dict:
    """Add multiple experiments to a study."""
    name = body_str(body, "study")
    ids = body.get("ids", [])
    if not name:
        return {"error": "empty study name"}
    if not ids:
        return {"error": "no ids provided"}
    from exptrack.core.queries import add_to_study
    added = 0
    for eid in ids:
        studies = add_to_study(conn, eid, name)
        if studies is not None:
            added += 1
    conn.commit()
    return {"ok": True, "study": name, "added": added}


def _label_kind(body: dict):
    """``(column, None)`` for a valid body ``kind``, else ``(None, error)``."""
    kind = body_str(body, "kind")
    if kind not in ("tag", "study"):
        return None, {"error": "kind must be tag or study"}
    return ("tags" if kind == "tag" else "studies"), None


def api_bulk_remove_label(conn, body: dict) -> dict:
    """Remove one tag or study from several runs; runs without it are counted
    apart (``absent``)."""
    from exptrack.core.queries import remove_label_bulk
    column, err = _label_kind(body)
    if err:
        return err
    name = body_str(body, "name")
    ids = body.get("ids", [])
    if not name:
        return {"error": "empty name"}
    if not isinstance(ids, list) or not ids:
        return {"error": "no ids provided"}
    removed, absent = remove_label_bulk(conn, column, name, ids)
    conn.commit()
    return {"ok": True, "kind": body_str(body, "kind"), "name": name,
            "removed": removed, "absent": absent}


def api_merge_label(conn, body: dict) -> dict:
    """Merge (or rename) a tag/study into another name across every run."""
    from exptrack.core.queries import merge_label_global
    column, err = _label_kind(body)
    if err:
        return err
    source = body_str(body, "source")
    target = body_str(body, "target")
    if not source or not target:
        return {"error": "empty name"}
    if source == target:
        return {"error": "source and target are the same"}
    res = merge_label_global(conn, column, source, target)
    conn.commit()
    if column == "tags":
        _propagate_tag_change_to_config(source, target)
    else:
        # The study-keyed settings where the target's own won over the source's.
        res["config_kept_target"] = _propagate_study_change_to_config(source, target)
    return {"ok": True, "kind": body_str(body, "kind"), "source": source,
            "target": target, **res}


def api_study_compare(conn, body: dict) -> dict:
    """Studies side by side, step by step; ``include_export`` adds Copy/Export
    text (markdown, html, csv). A set-valued read, so a POST."""
    from exptrack.core.study_compare import compare_studies, render_study_compare
    if not isinstance(body, dict):
        return {"error": "body must be an object"}
    studies, baseline = body.get("studies"), body.get("baseline", "")
    match, pairs = body.get("match"), body.get("pairs")
    if (not isinstance(studies, list) or not all(isinstance(s, str) for s in studies)):
        return {"error": "studies must be a list of names"}
    if baseline is None:
        baseline = ""
    if not isinstance(baseline, str):
        return {"error": "baseline must be a study name"}
    if match == "auto":
        match = None
    elif match == "tags":
        match = {"tags": True}
    elif match is not None and not isinstance(match, dict):
        return {"error": "match must be auto, tags or an object"}
    res = compare_studies(conn, studies, baseline=baseline, match=match, pairs=pairs)
    if body.get("include_export") is True and "error" not in res:
        res["export"] = render_study_compare(res)
    return res
