"""exptrack — local-first experiment tracker for ML research"""
from __future__ import annotations

from .core import Experiment, current_run, finish_experiment

# Single source of truth: version is defined in pyproject.toml only.
# importlib.metadata reads it at runtime from the installed package.
try:
    from importlib.metadata import version as _get_version
    __version__ = _get_version("exptrack")
except Exception:
    __version__ = "0.0.0"  # fallback for uninstalled/dev usage
__all__ = ["Experiment", "current_run", "finish_experiment", "log_metric", "log_metrics",
           "output_path"]


# ── IPython extension entry points ───────────────────────────────────────────
# %load_ext exptrack looks for these in the top-level package.

from typing import Any

_warned_no_run = False


def _run_or_warn(what: str):
    # Warned once per process: a step loop logging with no run active would
    # otherwise print the same line thousands of times over the script's own.
    global _warned_no_run
    run = current_run()
    if run is None and not _warned_no_run:
        _warned_no_run = True
        import sys
        print(f"[exptrack] {what}: no run is active in this process — start the "
              "script with `exptrack run`, or create an Experiment() first. "
              "Nothing was logged.", file=sys.stderr)
    return run


def log_metric(key: str, value: float, step: int | None = None):
    """Log one metric to the run this process is recording into.

    ``import exptrack; exptrack.log_metric("val_acc", acc, step=epoch)`` —
    works under `exptrack run`, in a notebook with the extension loaded, and
    after a script's own ``Experiment()``. Without a run it warns and does
    nothing, so the script still runs untracked. Returns the run, or None.
    (It used to take ``globals().get("__exptrack__")``.)
    """
    run = _run_or_warn("log_metric")
    if run is not None:
        run.log_metric(key, value, step=step)
    return run


def log_metrics(metrics: dict, step: int | None = None):
    """Log several metrics at one step to the active run (see ``log_metric``)."""
    run = _run_or_warn("log_metrics")
    if run is not None:
        run.log_metrics(metrics, step=step)
    return run


def output_path(filename: str):
    """Where to save a file so each run keeps its own copy:
    ``torch.save(model, exptrack.output_path("model.pt"))``.

    Inside the active run's output folder (created if needed). A script that
    saved to a fixed path like ``outputs/model.pt`` overwrote the previous
    run's file every time, so every run in a sweep pointed at the last one's.
    Without a run it returns *filename* unchanged, so the script still works
    untracked.
    """
    from pathlib import Path
    run = current_run()
    if run is None:
        return Path(filename)
    p = run.output_path(filename)
    # `output_path("ckpt/model.pt")`: the subfolder too. The script created
    # `ckpt/` beside itself, which works untracked, and then failed only
    # under `exptrack run`, where the path is inside the run's folder.
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return p


def load_ipython_extension(ip: Any) -> None:
    from .notebook import load_ipython_extension as _load
    _load(ip)


def unload_ipython_extension(ip: Any) -> None:
    from .notebook import detach_notebook
    detach_notebook()
