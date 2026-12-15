"""
exptrack/capture/printed_metrics.py — metrics a script printed instead of logged.

A quick script reports progress with ``print(f"epoch {e} loss={loss:.4f}")``
and never calls ``log_metric``. Under ``exptrack run`` its output was teed to
``stdout.log`` and nothing else, so ``top``, the charts, Compare and every
vs-previous delta were empty for the commonest way people write a training
loop. ``exptrack run`` reads the log back when the script ends (see
``__main__._capture_printed_metrics``); this module is the pure parser.

Read after the run, not live in the tee: a script that both logs and prints a
key would otherwise get every point twice, and parsing on the hot write path is
somewhere a capture failure could cost the run.
"""
from __future__ import annotations

import math
import re

# `key=value` / `key: value`. The key starts with a letter and may hold the
# separators metric names use (`val/acc`, `train.loss`, `val-acc`); it must not
# follow a word character or a path/URL character, so `http://host:8080` and
# `a.b:1` inside a path are not read. The number must end the token: `12.3s`
# and `0.5x` are not metrics.
_PAIR_RE = re.compile(
    r"(?<![\w./:-])([A-Za-z][\w./-]*?)\s*[=:]\s*"
    r"([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)(%?)(?![\w.])")

# The words that number the line rather than measure anything.
_STEP_RE = re.compile(r"\b(epoch|step|iter|iteration|batch)\b\s*[:=]?\s*(\d+)",
                      re.IGNORECASE)
_STEP_KEYS = {"epoch", "step", "iter", "iteration", "batch"}

# Numbers printed beside a key that are never a result.
_NOT_METRICS = {"port", "pid", "host", "localhost", "version", "line", "rank",
                "local_rank", "world_size", "gpu", "device", "cuda", "worker",
                "workers", "num_workers"}

# Names of settings, not results. Only dropped when the value never changes:
# `lr=` printed each epoch by a scheduler is a curve worth keeping.
_SETTING_RE = re.compile(
    r"^(n_|num_)|(_dim|_size|_rate|_steps|_layers|_heads|_epochs)$|"
    r"^(epochs|max_epochs|lr|learning_rate|batch|batch_size|seed|dropout|weight_decay|"
    r"momentum|patience|warmup|hidden|layers|gamma|eps|epsilon)$", re.IGNORECASE)

MAX_KEYS = 50


def _finite(text: str) -> float | None:
    try:
        v = float(text)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def _same_value(a, b) -> bool:
    try:
        return math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-12)
    except (TypeError, ValueError):
        return str(a) == str(b)


def parse_printed_metrics(text: str, params: dict | None = None,
                          max_keys: int = MAX_KEYS) -> dict[str, list[tuple[int, float]]]:
    """``{key: [(step, value), ...]}`` from a script's printed output.

    The step is the line's ``epoch``/``step``/``iter``/``batch`` number when it
    has one, else how many times the key has been seen — and for a key whose
    line numbers repeat, always the count. A ``\\r``-rewritten
    progress line (tqdm) counts once, by its last state. A key that is one of
    *params* and only ever prints that param's value is the script echoing its
    settings, not a metric. At most *max_keys* keys, the first seen: past that
    it is a log, not a set of metrics.
    """
    params = params or {}
    series: dict[str, list[tuple[int, float]]] = {}
    seen: dict[str, int] = {}
    first_line: dict[str, int] = {}
    # A log written in text mode on Windows ends lines with \r\n; only a bare
    # \r is a progress bar rewriting its line.
    for n, raw in enumerate(text.replace("\r\n", "\n").split("\n")):
        line = raw.rsplit("\r", 1)[-1]
        if not line or "[exptrack]" in line or ("=" not in line and ":" not in line):
            continue
        m = _STEP_RE.search(line)
        line_step = int(m.group(2)) if m else None
        for key, num, _pct in _PAIR_RE.findall(line):
            low = key.lower()
            if low in _STEP_KEYS or low in _NOT_METRICS:
                continue
            value = _finite(num)
            if value is None:
                continue
            if key not in series:
                if len(series) >= max_keys:
                    continue
                series[key] = []
                first_line[key] = n
            step = line_step if line_step is not None else seen.get(key, 0)
            seen[key] = seen.get(key, 0) + 1
            series[key].append((step, value))
    for key in [k for k in series if k in params]:
        if all(_same_value(v, params[key]) for _, v in series[key]):
            del series[key]
    # A config banner (`yaml.dump(cfg)`, a `key: value` settings printout)
    # comes before the loop: a key printed once, before the first line of any
    # key that repeats, is a setting. Results printed once *after* stay.
    looping = [first_line[k] for k, pts in series.items() if len(pts) > 1]
    if looping:
        start = min(looping)
        for key in [k for k, pts in series.items() if len(pts) == 1 and first_line[k] < start]:
            del series[key]
    for key in [k for k in series if _SETTING_RE.search(k)]:
        vals = [v for _, v in series[key]]
        if all(_same_value(v, vals[0]) for v in vals):
            del series[key]
    # A step number seen twice for one key means the line's number is coarser
    # than the key (`epoch 1 batch 37 loss=…`: every batch of epoch 1 is
    # "step 1"), so many points would stack on one x. Count them instead.
    for key, pts in series.items():
        steps = [st for st, _ in pts]
        if len(set(steps)) < len(steps):
            series[key] = [(i, v) for i, (_, v) in enumerate(pts)]
    return series
