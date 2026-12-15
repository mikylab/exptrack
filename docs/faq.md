# FAQ

### Does exptrack capture print output or stdout?

**In notebooks, yes.** Each cell's `print()` output is captured (alongside the trailing-expression value) and shown in the dashboard Timeline's **Out** panel and on Session Trees nodes, mirroring what you saw in the notebook. It's capped at 4000 chars per cell so a chatty loop can't bloat the database.

**For scripts run via `exptrack run`, no** — stdout/stderr aren't captured as a full transcript; only explicitly logged metrics are stored. To capture a script's terminal output, redirect to a file and register it:

```bash
exptrack run train.py 2>&1 | tee train.log
exptrack log-artifact <id> train.log --label "training log"
```

### What script format does it need?

Any Python script works. If it uses **argparse**, all arguments are captured automatically. If not, exptrack falls back to parsing `sys.argv` flags (`--lr 0.01` → param `lr=0.01`). Click, Fire, Typer, and manual parsing all work.

### Can I edit runs after they finish?

Yes — **name, tags, notes, artifacts, and metrics** are all editable (CLI or double-click in the dashboard). **Params and git state** are intentionally immutable for reproducibility.

### How do multi-step pipelines work?

Each `run-start` creates a separate experiment. Use `--study` to group steps and `--stage` to number them:

```bash
eval $(exptrack run-start --script train --study my-run --stage 1 --stage-name train --lr 0.01)
TRAIN_ID=$EXP_ID; python train.py; exptrack run-finish $TRAIN_ID

eval $(exptrack run-start --script test --study my-run --stage 2 --stage-name test)
TEST_ID=$EXP_ID; python test.py; exptrack run-finish $TEST_ID
```

### Studies vs. tags?

**Studies** = "which batch is this part of?" (pipeline steps, ablation sweeps).
**Tags** = "what kind of run?" (`baseline`, `production`, `needs-review`).
An experiment can have both.

### How are run names generated?

Pattern: `{date}_{script}_{params}_{id}` — e.g. `12.10.26_train_lam0.1_new_one12_a3f2`. The settings are the ones that changed since the script's previous run; a path shows one folder (`experiments/new_one12/models` is `new_one12`); the name stays within 40 characters, and the run page lists every setting it was built from.

Override with `--name` on `exptrack run` or `run-start`. Choose a script's settings with `exptrack name-keys train.py lambda data_dir` (or Settings → Run names in the dashboard); date format, length and pattern are under `naming` in [config](configuration.md). A run that kept its generated name is flagged, so the dashboard's **Needs naming** filter can find it later.

### Does it capture plots automatically?

If you use matplotlib, yes. `plt.savefig()` and `Figure.savefig()` are patched so saved figures are copied to the experiment's output directory and registered as artifacts. This also works with libraries that call matplotlib under the hood (seaborn, etc.).

### Does it need internet?

exptrack is fully local, with no external requests at all. The database is SQLite and the dashboard uses the standard library HTTP server; Chart.js is vendored into the package and served from your own machine, and no webfont is loaded. It works air-gapped.

### What's the performance overhead?

Minimal. Argparse patching adds microseconds to `parse_args()`. Git state capture runs once at startup and takes a few milliseconds. Large git diffs are capped at 256 KB by default (`max_git_diff_kb` in config).

Metrics get the most attention because they are the only thing exptrack writes inside your training loop: each is one SQLite insert, and the commits behind them are batched at most once per `metric_commit_interval_ms` (default 250 ms) — a commit is an fsync, and committing every call made a 100k-iteration run spend 151s inside exptrack instead of 8s. A `kill -9` can lose at most that window; every ordinary exit flushes.

### How big is an empty project?

About **148 KB** for the database and **nothing** for the WAL.

The database file is created on first use, not by `exptrack init` — `.exptrack/` starts out holding only `config.json` (~1 KB). Once anything opens it, the schema (10 tables plus their indexes, 34 objects) takes 37 pages of 4 KB = 151,552 bytes. That is the floor; it doesn't shrink.

The `-wal` and `-shm` files exist only while a connection is open and are removed when the last one closes, so a project at rest shows just `experiments.db`. While something *is* connected, a few hundred KB of WAL is normal — schema creation alone writes ~346 KB into it before the first checkpoint — and it is reclaimed by a checkpoint, which exptrack runs on exit and on `exptrack clean`.

A WAL that stays large is worth a look: `exptrack storage` flags one over 10 MB, or one more than twice the size of the database. `exptrack storage --checkpoint` truncates it. (Do that when no run is writing — a truncating checkpoint waits on active writers.)

### I deleted runs but the database file is the same size

The rows are gone — deleting a run removes its metrics, params, artifacts and
timeline events immediately, and you can verify that with `exptrack storage`
(the row counts and the per-table bytes both drop). (A plain `exptrack rm`
moves runs to the Trash and frees nothing yet; `--permanent` is the delete.) What doesn't change is the
size of the *file*: SQLite puts the freed pages on the database's internal free
list and reuses them as it grows, rather than handing them back to the operating
system. Nothing shrinks a SQLite file except a VACUUM.

So a delete reports what it freed, and `exptrack storage` shows it as part of
the file:

```
$ exptrack rm 9850f7 --permanent
Deleted 1 experiment(s) (including output files).
  ~4.0 MB freed inside the database file — reusable immediately.
  Run "exptrack clean --vacuum" to return it to the filesystem.

$ exptrack storage
  Database file:     12.1 MB
    of which free:     4.0 MB  (33% reusable — deleted rows, ...)

$ exptrack clean --vacuum
Reclaimed 4.2 MB (12.1 MB → 8.0 MB).
```

The dashboard shows the same two things: a **of which free** row in
Settings → Database, and a note after a permanent delete saying how much it
freed. If you're about to log a lot more runs, there's no need to vacuum at all
— that space gets reused. Vacuum when you want the disk back, and do it with
the dashboard closed, since VACUUM needs exclusive access to the database.

The WAL is cleaned up on its own: the CLI truncates it when the command exits,
and the dashboard truncates it after a permanent delete (with a short, bounded
wait, so it can never sit blocking on a live training run).

### Does deleting from the dashboard remove the metrics too?

Yes — a **permanent** delete removes the run's metrics, params, artifacts and
timeline events, plus its content-addressed script snapshot and git diff if no
other run still references them. The dashboard's default **Move to Trash** is
not a delete: it hides the run and keeps every row so Restore stays lossless
(see the Trash question below for what that costs).

### What about orphaned rows from older versions?

An orphan is a row pointing at an experiment that no longer exists. exptrack
doesn't create them — a delete removes the children first, and the schema's
foreign keys would refuse it otherwise — but a database written by an older
version, edited by hand, or left behind by a process killed mid-delete can
contain them. They show up nowhere in the UI while still occupying the file.

They are found and reported now, not silently carried:

```
$ exptrack storage
  Database Health
  --------------------------------------------------
  ...
    40,003 orphaned row(s) (~4.0 MB): 40,000 metrics, 2 artifacts, 1 git_diffs
    Rows whose experiment no longer exists — swept automatically when a CLI
    command exits, or now with "exptrack clean --orphans".
```

Any CLI command sweeps them on exit, so in practice they disappear the first
time you run `exptrack ls`. The dashboard deliberately does *not* sweep on its
own (the check is an anti-join across metrics/params/timeline — far too
expensive to run per request), so if you only ever use the UI, Settings →
Database shows an **Orphaned rows** section with a **Clean…** button. Removing
them frees space inside the file, which `exptrack clean --vacuum` returns to
disk.

### How much space is my Trash using?

`exptrack storage` has a **Trash** section, and the dashboard shows the same figures in Settings → Database and at the top of the Trash view. Soft delete is the default everywhere, so nothing is reclaimed until you say so — the report splits that into what a permanent delete gives back and what it doesn't:

- **Database bytes** held by trashed runs and trashed session nodes. Freed by permanently deleting; the pages return to the *filesystem* only after `exptrack clean --vacuum`.
- **Output files still on disk** — soft delete never touches files. Only removed if you tick "also move files to system Trash" in the permanent-delete confirm, and only for directories no surviving run also claims.
- **`.exptrack/trash/`** — the fallback directory for files exptrack could not hand to the OS Trash (on Windows, where everything goes). `exptrack tidy --empty-trash` deletes what has been there over 30 days (`tidy.trash_days`); nothing else removes these.

### How do I clean up old runs without losing one I need?

`exptrack tidy` lists what looks safe to remove, grouped, with a size and a reason for each: runs that crashed or were stopped within a minute, identical reruns, old runs nobody marked that aren't among their script's best, older saves in a checkpoint series, and folders in `outputs/` no run owns. It changes nothing. Runs you tagged, noted, renamed, put in a study or session, pinned or starred, and each script's best runs, are never suggested. `exptrack tidy --apply crashed,stale` (or `all`, the run groups) moves runs to the Trash, where `exptrack restore-run` brings them back; checkpoints and orphan folders are applied only by name. The dashboard has the same report under Settings → **Tidy**. Only `exptrack tidy --empty-trash` deletes for good, and only what has been in the Trash over 30 days.

### Can I track across multiple machines?

exptrack is single-machine by design. To aggregate results: use `exptrack export <id> --format json` (add `--full` if the receiving side needs every metric point — see [Export formats](cli-reference.md#export-formats)), enable the [GitHub Sync plugin](plugins.md), or query the SQLite database directly.

### Why does my JSON export not contain every metric point?

Because a run logging every iteration would otherwise emit tens of thousands of JSON objects and bury the params and final numbers. The default export gives one entry per metric key (`count`/`first`/`last`/`min`/`max` with steps) and caps the artifact list, with an `artifacts_summary` naming what was left out by type and directory. Pass `--full` for the complete payload, or `--max-artifacts N` to change just the artifact cap. See [Export formats](cli-reference.md#export-formats).

### How do I compare experiments?

**CLI:** `exptrack compare <id1> <id2>`
**Dashboard:** Click **Compare**, choose any number of runs in the picker (it searches names, ids, parameters, status, script and date), and compare. Two runs also get the pair-only panels: all parameters with differences marked, a Delta column, the code diff, the variable table and the image overlay.

### What happens on rerun?

A new experiment is created each time. Old artifacts at conflicting paths are archived automatically (when `protect_on_rerun` is enabled).

### Can I view CSVs and data files in the dashboard?

Yes. CSV, TSV, JSON, and JSONL artifacts appear under a run's **Files › Data** as interactive sortable tables.

### How do I view images?

Image artifacts (PNG, JPG, GIF, SVG, WebP) appear in the **Images** tab as a gallery grid. Click to enlarge. Comparing exactly two runs adds an **Overlay two images** panel with side-by-side, overlay and swipe modes.
