"""
exptrack/dashboard/routes/write_routes/settings.py

Config-backed dashboard settings: timezone, metric display, capture,
and result types.
"""
from __future__ import annotations

import re

from ._shared import body_int, body_str


def api_set_timezone(body: dict) -> dict:
    from exptrack.config import load, save
    tz = body_str(body, "timezone")
    valid = {
        "", "UTC", "America/New_York", "America/Chicago", "America/Denver",
        "America/Los_Angeles", "Europe/London", "Europe/Berlin", "Europe/Paris",
        "Asia/Tokyo", "Asia/Shanghai", "Asia/Kolkata", "Australia/Sydney",
    }
    if tz not in valid:
        return {"error": "invalid timezone"}
    conf = load()
    conf["timezone"] = tz
    save(conf)
    return {"ok": True, "timezone": tz}


def api_set_metric_settings(body: dict) -> dict:
    from exptrack.config import load, reload, save
    conf = load()
    keep_every = body.get("metric_keep_every")
    max_points = body.get("metric_max_points")
    if keep_every is not None:
        try:
            val = max(1, int(keep_every))
            conf["metric_keep_every"] = val
        except (ValueError, TypeError, OverflowError):
            return {"error": "metric_keep_every must be a positive integer"}
    if max_points is not None:
        try:
            val = max(10, min(50000, int(max_points)))
            conf["metric_max_points"] = val
        except (ValueError, TypeError, OverflowError):
            return {"error": "metric_max_points must be an integer (10-50000)"}
    save(conf)
    reload()
    return {"ok": True, "metric_keep_every": conf.get("metric_keep_every", 1),
            "metric_max_points": conf.get("metric_max_points", 500)}


def api_set_capture_settings(body: dict) -> dict:
    from exptrack.config import load, reload, save
    conf = load()
    notebook_capture = body.get("notebook_capture")
    max_mb = body.get("var_fingerprint_max_mb")
    if notebook_capture is not None:
        auto = dict(conf.get("auto_capture", {}) or {})
        auto["notebook"] = bool(notebook_capture)
        conf["auto_capture"] = auto
    if max_mb is not None:
        try:
            val = max(1, min(10000, int(max_mb)))
            conf["var_fingerprint_max_mb"] = val
        except (ValueError, TypeError):
            return {"error": "var_fingerprint_max_mb must be an integer (1-10000)"}
    save(conf)
    reload()
    auto = conf.get("auto_capture", {}) or {}
    return {"ok": True,
            "notebook_capture": bool(auto.get("notebook", True)),
            "var_fingerprint_max_mb": int(conf.get("var_fingerprint_max_mb", 100))}


def api_manage_result_types(body: dict) -> dict:
    """Add/remove result types or namespace prefixes from project config."""
    from exptrack.config import load, reload, save
    conf = load()
    default_types = ["accuracy", "loss", "auroc", "f1", "precision", "recall",
                     "mse", "mae", "r2", "perplexity", "bleu"]
    default_prefixes = ["train", "val", "test"]
    types = list(conf.get("result_types", default_types))
    prefixes = list(conf.get("metric_prefixes", default_prefixes))

    target = body.get("target", "type")  # "type" or "prefix"
    action = body.get("action", "")

    if target == "prefix":
        if action == "add":
            name = body_str(body, "name").lower().rstrip("/")
            if not name:
                return {"error": "empty name"}
            if name not in prefixes:
                prefixes.append(name)
        elif action == "remove":
            index = body_int(body, "index")
            if 0 <= index < len(prefixes):
                prefixes.pop(index)
        else:
            return {"error": "invalid action"}
        conf["metric_prefixes"] = prefixes
    else:
        if action == "add":
            name = body_str(body, "name").lower()
            if not name:
                return {"error": "empty name"}
            if name not in types:
                types.append(name)
        elif action == "remove":
            index = body_int(body, "index")
            if 0 <= index < len(types):
                types.pop(index)
        else:
            return {"error": "invalid action"}
        conf["result_types"] = types

    save(conf)
    reload()
    return {"ok": True, "types": types, "prefixes": prefixes}


def api_set_primary_metric(conn, body: dict) -> dict:
    """Set or clear the metric runs are judged by, at the level the reader chose.

    Body: ``{"key", "goal": "" | "max" | "min", "level": "project" | "study" |
    "run", "study", "run"}``; an empty *key* clears that level. The level is
    named rather than inferred, as `exptrack primary-metric` does it: writing
    the wrong one leaves a setting that appears to do nothing because a more
    specific level shadows it. This used to be reachable from the terminal
    only, while every ranking in the dashboard ran on the guess.
    """
    from exptrack.core import primary_metric as pm
    goal = body_str(body, "goal")
    if goal not in ("", pm.GOAL_MAX, pm.GOAL_MIN):
        return {"error": "goal must be max or min"}
    return pm.set_primary_metric(conn, body_str(body, "level") or "project",
                                 body_str(body, "key"), goal,
                                 study=body_str(body, "study"), run=body_str(body, "run"))


_DATE_STYLES = {"mdy", "readable", "numeric", "none"}
_SAFE_DIR = re.compile(r"^[A-Za-z0-9._+=-]+$")


def _clean_naming(body: dict) -> dict | str:
    """The ``naming`` fields a request may change, validated; or an error."""
    out: dict = {}
    if "max_len" in body:
        try:
            n = int(body["max_len"])
        except (TypeError, ValueError):
            return "max_len must be a whole number"
        if not 16 <= n <= 200:
            return "max_len must be between 16 and 200"
        out["max_len"] = n
    if "date_style" in body:
        if body["date_style"] not in _DATE_STYLES:
            return "date_style must be one of: " + ", ".join(sorted(_DATE_STYLES))
        out["date_style"] = body["date_style"]
    if "pattern" in body:
        pat = body["pattern"]
        if not isinstance(pat, str) or "{script}" not in pat:
            return "the pattern must contain {script}"
        out["pattern"] = pat
    if "generic_dirs" in body:
        dirs = body["generic_dirs"]
        if not isinstance(dirs, list) or not all(
                isinstance(d, str) and _SAFE_DIR.match(d) for d in dirs):
            return "generic folders must be plain folder names (no slashes)"
        out["generic_dirs"] = dirs
    return out


def api_set_naming_settings(body: dict) -> dict:
    """Project-wide run-name settings: pattern, date style, length, generic dirs."""
    from exptrack.config import load, reload, save
    clean = _clean_naming(body)
    if isinstance(clean, str):
        return {"error": clean}
    conf = load()
    naming = dict(conf.get("naming", {}) or {})
    naming.update(clean)
    conf["naming"] = naming
    save(conf)
    reload()
    return {"ok": True, "naming": {k: naming.get(k) for k in
                                   ("pattern", "date_style", "max_len", "generic_dirs")}}


def api_set_script_name_keys(conn, body: dict) -> dict:
    """The settings one script's run names show — the CLI's own setter."""
    from exptrack.core.naming import set_name_keys
    from exptrack.core.queries import naming_scripts
    keys = body.get("keys") or []
    if not isinstance(keys, list):
        return {"error": "keys must be a list"}
    try:
        set_name_keys(body_str(body, "script"), [str(k) for k in keys])
    except ValueError as e:
        return {"error": str(e)}
    return {"ok": True, "scripts": naming_scripts(conn)}


def api_naming_preview(conn, body: dict) -> dict:
    """The name a script's latest run would get under unsaved settings."""
    from exptrack.core.naming import naming_override, script_key
    from exptrack.core.queries import naming_scripts
    over = body.get("naming") or {}
    clean = _clean_naming(over) if isinstance(over, dict) else "naming must be an object"
    if isinstance(clean, str):
        return {"error": clean}
    script = body_str(body, "script")
    if "keys" in body and isinstance(body["keys"], list):
        clean["keys_by_script"] = {script_key(script): [str(k) for k in body["keys"]]}
    with naming_override(clean):
        for entry in naming_scripts(conn, only=script_key(script)):
            return {"example": entry["example"]}
    return {"error": f"no runs of {script}"}
