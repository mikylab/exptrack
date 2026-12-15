"""
exptrack/core/naming.py — Run naming and output path helpers
"""
from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path, PurePosixPath

from .. import config as cfg

# Trailing fingerprint of an auto-generated name: a `__<8 hex>` suffix, optionally
# preceded by the legacy `_MMDD` numeric date. Used to tell whether a run still
# carries its generated name (vs. one the user deliberately renamed).
_AUTO_NAME_RE = re.compile(r"__(?:\d{4}_)?[0-9a-f]{8}$")
# The current shape ends in a single `_` and a 4-to-12 hex id prefix
# (`12.10.26_train_lam0.1_a3f2`). It is a weaker fingerprint than the old one,
# which is why callers that have the `name_is_auto` column use that instead.
_NEW_AUTO_NAME_RE = re.compile(r"_[0-9a-f]{4,12}$")

_ID_MIN = 4
_DEFAULT_GENERIC_DIRS = ("models", "model", "logs", "log", "checkpoints", "ckpt",
                         "data", "output", "outputs", "results", "runs")

# Characters that must never reach a run name: the name doubles as an on-disk
# output-folder component, so a slash (or whitespace, or other path-hostile
# char) would split it into nested dirs and break the rename. Collapse runs of
# them away rather than substituting, to keep names compact.
_PATH_UNSAFE_RE = re.compile(r"[^A-Za-z0-9._+=-]+")


def _path_safe(s: str) -> str:
    """Strip characters that aren't safe in a single filesystem path component."""
    return _PATH_UNSAFE_RE.sub("", s)


# Substituting rather than stripping (so distinct names stay distinct) and
# length-capped, for values that become a *filename* on export rather than a
# run name. `_path_safe`'s strip-and-keep-compact rule is right for names;
# this one is right for paths built from user-controlled text.
_FILENAME_UNSAFE_RE = re.compile(r"[^A-Za-z0-9._-]")


def safe_filename(s: str, max_len: int = 80, default: str = "unnamed") -> str:
    """Reduce a user-controlled string to one safe filename component.

    The single rule for export paths — `exptrack source --out` builds both a
    directory and a filename from stored, user-controlled text (a run name, a
    recorded script path), and three inline copies of the character class is
    three places to miss when it changes. An empty result falls back to
    `default` rather than producing a path component of `""`.
    """
    return _FILENAME_UNSAFE_RE.sub("_", str(s or ""))[:max_len] or default


def _short_key(key: str, key_len: int) -> str:
    """A param key as it appears in a run name.

    A multi-word key longer than ``key_len`` becomes its initials —
    ``batch_size`` -> ``bs``, ``weight_decay`` -> ``wd`` — because cutting it to
    the first ``key_len`` characters produced ``batch_si128_weight_d0``, which
    reads as neither. A single word is still cut to ``key_len``.
    """
    k = key.split(".")[-1]
    if len(k) <= key_len:
        return k
    words = [w for w in re.split(r"[_\-]+", k) if w]
    if len(words) > 1:
        return "".join(w[0] for w in words)
    return k[:key_len]


# Settings the dashboard's Run names preview tries without saving them. A
# ContextVar, not a module global: the dashboard serves requests on threads,
# and one request's preview must never name another thread's run.
_OVERRIDE: ContextVar[dict | None] = ContextVar("naming_override", default=None)


def _ncfg() -> dict:
    """The effective ``naming`` settings: config.json, then any preview override."""
    raw = cfg.load().get("naming", {})
    # A hand-edited config can hold anything; an unusable value is the default.
    base = dict(raw) if isinstance(raw, dict) else {}
    over = _OVERRIDE.get()
    if over:
        base.update(over)
    return base


@contextmanager
def naming_override(override: dict):
    """Build names as if ``naming`` also held *override* — nothing is saved."""
    token = _OVERRIDE.set(dict(override or {}))
    try:
        yield
    finally:
        _OVERRIDE.reset(token)


def format_date(dt: datetime, style: str) -> str:
    """The date part of a run name. ``mdy`` (the default, and what any unknown
    value means) is ``12.10.26``; ``readable`` ``Dec10``; ``numeric`` ``1210``;
    ``none`` no date at all."""
    if style == "none":
        return ""
    if style == "readable":
        return dt.strftime("%b%d")
    if style == "numeric":
        return dt.strftime("%m%d")
    return dt.strftime("%m.%d.%y")


def script_key(script: str) -> str:
    """How a script is named in ``naming.keys_by_script``: its path relative to
    the project root (POSIX separators) when it lives inside the project,
    otherwise the value as given — a ``run-start`` label such as ``train``.
    Never an absolute path: config.json is shared between machines."""
    s = str(script or "").strip()
    if not s:
        return ""
    p = Path(s)
    if not p.is_absolute():
        return PurePosixPath(*Path(s).parts).as_posix().removeprefix("./")
    try:
        rel = p.resolve().relative_to(cfg.project_root().resolve())
        return rel.as_posix()
    except (ValueError, OSError):
        return s


def configured_name_keys(script: str) -> list[str] | None:
    """The settings the user chose for *script*'s run names, or None.

    An exact project-relative path wins over a bare file name, so two
    ``train.py`` files in different folders can have different rules."""
    by_script = _keys_by_script()
    if not by_script or not script:
        return None
    key = script_key(script)
    for candidate in (key, PurePosixPath(key).name, Path(str(script)).name):
        keys = by_script.get(candidate)
        if keys:
            return keys
    return None


def _keys_by_script() -> dict[str, list[str]]:
    """``naming.keys_by_script`` with every unusable entry dropped: the
    mapping must be a dict, each value a list of strings."""
    raw = _ncfg().get("keys_by_script")
    if not isinstance(raw, dict):
        return {}
    return {str(k): [str(x) for x in v] for k, v in raw.items()
            if isinstance(v, list) and v and all(isinstance(x, str) for x in v)}


def _generic_dirs() -> list[str]:
    raw = _ncfg().get("generic_dirs")
    if not isinstance(raw, list):
        return list(_DEFAULT_GENERIC_DIRS)
    return [d for d in raw if isinstance(d, str)]


def looks_legacy_auto_named(name: str) -> bool:
    """The old generated-name fingerprint (``…__<8 hex>``) and nothing else.

    For the ``name_is_auto`` backfill, which can only meet names made before
    the current shape existed: the looser current fingerprint would flag a
    chosen name such as ``exp_cafe`` as generated, permanently."""
    return bool(name) and _AUTO_NAME_RE.search(name) is not None


def set_name_keys(script: str, keys: list[str] | None) -> dict:
    """Set (or, with no keys, clear) the settings *script*'s run names show.

    The one setter behind both ``exptrack name-keys`` and the dashboard. The
    script is stored as ``script_key`` gives it; an absolute path outside the
    project is refused, because config.json travels between machines and such
    a key could never match there. Returns the new ``keys_by_script``.
    """
    key = script_key(script)
    if not key:
        raise ValueError("name a script, e.g. train.py or scripts/train.py")
    if Path(key).is_absolute() or re.match(r"^[A-Za-z]:[\\/]", key):
        raise ValueError(f"{script} is outside this project; name it relative to "
                         f"the project root")
    conf = cfg.load()
    naming = dict(conf.get("naming", {}) or {})
    by_script = dict(naming.get("keys_by_script") or {})
    clean = [str(k).strip() for k in (keys or []) if str(k).strip()]
    if clean:
        by_script[key] = clean
    else:
        by_script.pop(key, None)
    naming["keys_by_script"] = by_script
    conf["naming"] = naming
    cfg.save(conf)
    cfg.reload()
    return by_script


def _is_path(v) -> bool:
    return isinstance(v, str) and ("/" in v or "\\" in v)


def _components(v: str) -> list[str]:
    return [c for c in re.split(r"[\\/]+", v) if c and c != "."]


def shorten_path(value: str, prev_value: str | None, generic: Iterable[str]) -> str:
    """One folder name that stands for a path setting.

    The deepest component that differs from the previous run's value — so
    ``exp/new_one12/models`` after ``exp/new_one11/models`` is ``new_one12`` —
    or, with nothing to compare, the last component that is not a generic
    folder name (``models``, ``logs``…), because that is the one a person
    named."""
    parts = _components(value)
    if not parts:
        return ""
    if _is_path(prev_value):
        prev = _components(prev_value)
        for i in range(1, len(parts) + 1):
            mine = parts[-i]
            theirs = prev[-i] if i <= len(prev) else None
            if mine != theirs:
                return _path_safe(mine)
    skip = {g.lower() for g in generic}
    for comp in reversed(parts):
        if comp.lower() not in skip:
            return _path_safe(comp)
    return _path_safe(parts[-1])


def _user_items(params: dict | None) -> dict:
    return {k: v for k, v in (params or {}).items() if not str(k).startswith("_")}


def _differing_keys(real: dict, prev_params: dict | None,
                    varying: Iterable[str] | None) -> list[str]:
    """Settings that differ from the previous run, plus those that varied
    across the script's recent runs (*varying*, the sweep's axes), in this
    run's own setting order so a sweep's names line up. Without the second
    half, `for lr: for bs:` named every inner run by `bs` alone."""
    if prev_params is None:
        return []
    prev = _user_items(prev_params)
    differ = {k for k, v in real.items() if k not in prev or prev[k] != v}
    if not differ:
        return []
    differ |= set(varying or ()) & set(real)
    return [k for k in real if k in differ]


def name_param_keys(script: str, params: dict, prev_params: dict | None,
                    varying: Iterable[str] | None = None) -> list[str]:
    """Which settings go in the name, in name order, before the length budget:
    the user's list for this script; else those that differ from the previous
    run of the script (with the recent runs' *varying* settings); else the
    first ``max_param_keys``."""
    real = _user_items(params)
    chosen = [k for k in (configured_name_keys(script) or []) if k in real]
    if chosen:
        return chosen
    # None of the chosen settings exist on this run (a typo, a renamed flag):
    # fall back as if none were chosen rather than naming it by nothing.
    differ = _differing_keys(real, prev_params, varying)
    if differ:
        return differ
    max_keys = _ncfg().get("max_param_keys", 4)
    if not isinstance(max_keys, int) or isinstance(max_keys, bool) or max_keys < 0:
        max_keys = 4
    return list(real)[:max_keys]


_MAX_CHIPS = 8


def name_chips(script: str, params: dict, prev_params: dict | None,
               varying: Iterable[str] | None = None) -> list[dict]:
    """The settings behind a run's name, for the labels under its title.

    The same choice the name made — the user's list for the script, else what
    differs from the previous run — but before the length budget, so a
    setting the name had no room for is still shown. A run whose name fell
    back to "the first few settings" has nothing to explain: ``[]``.
    Computed with the name (``Experiment._auto_name``) and stored, so it is
    always against the same previous run the name was.
    """
    real = _user_items(params)
    keys = [k for k in (configured_name_keys(script) or []) if k in real]
    if not keys:
        keys = _differing_keys(real, prev_params, varying)
    generic = _generic_dirs()
    prev_all = prev_params or {}
    chips: list[dict] = []
    by_folder: dict[str, tuple[dict, list[str]]] = {}
    for k in keys:
        v = real[k]
        if not _is_path(v):
            # A flag as the params table spells it (`true`), not Python's `True`.
            sv = ("true" if v else "false") if isinstance(v, bool) else str(v)
            chips.append({"key": k, "value": sv, "short": sv})
            continue
        short = shorten_path(v, prev_all.get(k), generic)
        if short in by_folder:
            # A model dir, a log dir and a checkpoint dir under one run folder
            # are one fact; the name shows it once and so does the label.
            by_folder[short][1].append(k)
            continue
        chip = {"key": k, "value": str(v), "short": short}
        by_folder[short] = (chip, [k])
        chips.append(chip)
    for chip, ks in by_folder.values():
        if len(ks) > 1:
            chip["key"] = f"{ks[0]} +{len(ks) - 1}"
            chip["value"] = "\n".join(f"{k} = {real[k]}" for k in ks)
    return chips[:_MAX_CHIPS]


def _value_token(key: str, v, key_len: int) -> str:
    if isinstance(v, bool):
        val = str(int(v))
    elif isinstance(v, float):
        val = f"{v:.3g}"
    else:
        val = str(v)[:12]
    return _path_safe(f"{_short_key(key, key_len)}{val}")


def name_tokens(params: dict, keys: list[str], prev_params: dict | None) -> list[str]:
    """The name's settings part as tokens: ``lam0.1`` for a value, the
    meaningful folder alone for a path; a token already present is not
    repeated (a model dir and a log dir under the same run folder)."""
    ncfg = _ncfg()
    key_len = ncfg.get("key_max_len", 8)
    if not isinstance(key_len, int) or isinstance(key_len, bool) or key_len < 1:
        key_len = 8
    generic = _generic_dirs()
    prev = prev_params or {}
    out: list[str] = []
    for k in keys:
        if k not in params:
            continue
        v = params[k]
        tok = (shorten_path(v, prev.get(k), generic) if _is_path(v)
               else _value_token(k, v, key_len))
        if tok and tok not in out:
            out.append(tok)
    return out


def _render(pattern: str, date: str, script: str, tokens: list[str], uid: str) -> str:
    parts = {"date": date, "script": script, "params": "_".join(tokens), "id": uid}
    pieces = [parts.get(m.group(1), "") for m in re.finditer(r"\{(\w+)\}", pattern)]
    return "_".join(p for p in pieces if p)


def _new_run_name(script, params, uid, prev_params, is_taken, now,
                  varying=None) -> str:
    ncfg = _ncfg()
    pattern = ncfg.get("pattern") or "{date}_{script}_{params}_{id}"
    if not isinstance(pattern, str) or "{script}" not in pattern:
        pattern = "{date}_{script}_{params}_{id}"
    if "{id}" not in pattern:
        pattern += "_{id}"
    try:
        max_len = int(ncfg.get("max_len", 40))
    except (TypeError, ValueError):
        max_len = 40
    date = format_date(now or datetime.now(), str(ncfg.get("date_style", "mdy")))
    base = _path_safe(Path(script).stem) if script else "exp"
    params = params or {}
    keys = name_param_keys(script, params, prev_params, varying)
    tokens = name_tokens(params, keys, prev_params)
    # The settings that changed since the previous run are what tells this run
    # apart; the sweep's other axes (from *varying*) are context. Over budget,
    # context goes first: trimming from the end alone dropped `bs128` from a bs
    # sweep whose `bs` happened to be defined last, naming every run the same.
    keep = set()
    if varying and prev_params is not None:
        real, prev = _user_items(params), _user_items(prev_params)
        changed = [k for k in keys if k in real and (k not in prev or prev[k] != real[k])]
        keep = set(name_tokens(params, changed, prev_params))

    full_id = uid or uuid.uuid4().hex[:12]
    short = full_id[:_ID_MIN]
    name = _render(pattern, date, base, tokens, short)
    while tokens and len(name) > max_len:
        context = [i for i, t in enumerate(tokens) if t not in keep]
        drop = context[-1] if context else len(tokens) - 1
        tokens = tokens[:drop] + tokens[drop + 1:]
        name = _render(pattern, date, base, tokens, short)
    n = _ID_MIN
    while is_taken and is_taken(name) and n < len(full_id):
        n += 1
        name = _render(pattern, date, base, tokens, full_id[:n])
    return name


def make_run_name(script: str = "", params: dict | None = None, uid: str = "",
                  prev_params: dict | None = None,
                  is_taken: Callable[[str], bool] | None = None,
                  now: datetime | None = None,
                  varying: Iterable[str] | None = None) -> str:
    """A run's generated name: ``12.10.26_train_lam0.1_new_one12_a3f2``.

    Date, script, the settings that tell this run apart (see
    ``name_param_keys``), and a short prefix of the run id — kept to
    ``naming.max_len`` characters by dropping whole settings from the end, so
    the name can be read whole in a title. The run page lists every chosen
    setting, so a setting dropped here is not lost.

    *uid* is the run id (its first 4 characters are used, more while
    *is_taken* says the name is in use — the name is also the output folder).
    *prev_params* are the previous run of the same script's params, which
    decide both which settings differ and which folder of a path matters.
    *varying* are the settings that differed among the script's recent runs.

    Any failure falls back to the previous naming scheme: naming must never
    break a user's run.
    """
    try:
        return _new_run_name(script, params, uid, prev_params, is_taken, now, varying)
    except Exception as e:
        from .utils import debug_log
        debug_log(f"run naming failed, using legacy name: {e}")
        return _legacy_run_name(script, params, uid)


def _legacy_run_name(script: str = "", params: dict | None = None, uid: str = "") -> str:
    """
    Produces (default):             train__lr0.01_bs32__a3f25b1c
    Or (date_style="readable"):     May22_train__lr0.01_bs32__a3f25b1c
    Or (date_style="numeric"):      train__lr0.01_bs32__0312_a3f25b1c

    Script stem + top N params + short uid. Always unique, always says what
    was run.

    The ``naming.date_style`` config key controls a date in the name. The
    default, ``"none"``, leaves it out: every run records when it started, and
    a sweep run on one day was a column of identical ``Oct01_`` prefixes ahead
    of the part that differed. ``"readable"`` (``May22``) front-loads a
    month/day; ``"numeric"`` keeps the terse legacy ``MMDD`` in the middle.

    *uid* is the run's id prefix when the caller has one, so the suffix a user
    reads in the name is the id `exptrack show` takes — and stays the same
    across the renames capture makes as params arrive. A random suffix meant
    `..._a45f2001` named a run whose id was `418a3b`, and every rename printed
    a new one.
    """
    ncfg       = cfg.load().get("naming", {})
    max_keys   = ncfg.get("max_param_keys", 4)
    key_len    = ncfg.get("key_max_len", 8)
    date_style = ncfg.get("date_style", "none")
    uid = (uid or "")[:8]

    base  = _path_safe(Path(script).stem) if script else "exp"
    parts = []
    if params:
        # Skip exptrack-internal bookkeeping params (prefixed with "_": _var/…,
        # _code_change/…, _cells_ran, _confusion_matrices). They aren't
        # hyperparameters — their values are assignment exprs / diff fragments /
        # JSON whose slashes and spaces would otherwise pollute the name and
        # break the on-disk output-dir rename. Filter *before* taking the top N.
        real = [(k, v) for k, v in params.items() if not k.startswith("_")]
        for k, v in real[:max_keys]:
            short_k = _short_key(k, key_len)
            if isinstance(v, bool):
                val = str(int(v))
            elif isinstance(v, float):
                val = f"{v:.3g}"
            else:
                val = str(v)[:12]
            parts.append(_path_safe(f"{short_k}{val}"))

    uid = uid or uuid.uuid4().hex[:8]
    now = datetime.now()

    if date_style == "numeric":
        # Legacy layout: base__params__MMDD_uid
        name = base
        if parts:
            name += "__" + "_".join(parts)
        name += f"__{now.strftime('%m%d')}_{uid}"
        return name

    # Readable layout: MonDD_base__params__uid  (e.g. May22_train__lr0.01__a3f2…)
    # An unknown value degrades to the default, no date.
    name = f"{now.strftime('%b%d')}_{base}" if date_style == "readable" else base
    if parts:
        name += "__" + "_".join(parts)
    name += f"__{uid}"
    return name


def looks_auto_named(name: str) -> bool:
    """True if *name* matches the generated-name fingerprint (a `__<8 hex>`
    suffix). Used to flag runs the user never renamed."""
    return bool(name) and (_AUTO_NAME_RE.search(name) is not None
                           or _NEW_AUTO_NAME_RE.search(name) is not None)


def output_path(filename: str, exp_name: str = "") -> Path:
    """Return outputs/<exp_name>/<filename>, creating dirs as needed."""
    conf = cfg.load()
    base = cfg.project_root() / conf.get("outputs_dir", "outputs")
    if exp_name:
        base = base / exp_name
    base.mkdir(parents=True, exist_ok=True)
    return base / filename
