

// The four run-status cards answer "what happened"; the other seven are
// reference numbers nobody reads on every visit, and at full height all eleven
// pushed the experiment table itself below the fold. Keep the secondary row
// collapsed by default, remembering whichever the user prefers.
let _moreStatsOpen = _storageGet('exptrack-stats-more') === 'true';

function toggleMoreStats() {
  _moreStatsOpen = !_moreStatsOpen;
  _storageSet('exptrack-stats-more', _moreStatsOpen ? 'true' : 'false');
  const row = document.getElementById('stats-additional');
  const btn = document.getElementById('stats-more-btn');
  if (row) row.style.display = _moreStatsOpen ? '' : 'none';
  if (btn) btn.innerHTML = (_moreStatsOpen ? '&#9662;' : '&#9656;') + ' More stats';
}

async function loadStats() {
  const s = await api('/api/stats');
  // api() reports the failure via the error banner and returns null; don't
  // paint stale/undefined numbers over the top of it.
  if (!s) return;
  // Drives the "showing N of M" truncation notice.
  expTotal = s.total || 0;
  // Which runs are pinned as a reference, so the list can mark them. Resolved
  // here rather than per row — see api_stats. The payload is
  // {exp_id: "project" | "<study name>"}.
  //
  // This request races /api/experiments at boot, so a table already rendered
  // from an empty map has to be repainted — otherwise the badge shows only when
  // stats happens to win, which reads as an intermittent bug in the feature
  // rather than in the ordering.
  const refsBefore = [..._referenceIds.keys()].sort().join(',');
  // A run can be pinned at more than one level at once (the project reference
  // *and* a study's), so the payload carries a list per run and the badge names
  // every level rather than whichever one was written last.
  const _levelLabel = lvl => (lvl === 'project' ? 'this project'
                                                : 'study “' + lvl + '”');
  _referenceIds = new Map(Object.entries(s.references || {}).map(
    ([id, levels]) => [id, (Array.isArray(levels) ? levels : [levels])
      .map(_levelLabel).join(' and ')]));
  if ([..._referenceIds.keys()].sort().join(',') !== refsBefore
      && (allExperiments || []).length) {
    _renderExpViews();
  }
  renderTruncNotice();
  const statsEl = document.getElementById('stats');
  if (statsEl) {
    const timeAgo = s.most_recent ? fmtTimeAgo(s.most_recent) : '--';
    statsEl.innerHTML = `
      <div class="stats-row runs">
        <div class="stat"><div class="num">${s.total}</div><div class="label">Total Runs</div><div class="stat-hint">All experiments tracked in this project</div></div>
        <div class="stat"><div class="num status-done">${s.done}</div><div class="label">Done</div><div class="stat-hint">Completed successfully</div></div>
        <div class="stat"><div class="num status-failed">${s.failed}</div><div class="label">Failed</div><div class="stat-hint">Ended with an error</div></div>
        <div class="stat"><div class="num status-running">${s.running}</div><div class="label">Running</div><div class="stat-hint">Currently in progress</div></div>
      </div>
      <button class="stats-more-btn" id="stats-more-btn" onclick="toggleMoreStats()"
              title="Show or hide the secondary stats">${_moreStatsOpen ? '&#9662;' : '&#9656;'} More stats</button>
      <div class="stats-row additional" id="stats-additional"${_moreStatsOpen ? '' : ' style="display:none"'}>
        <div class="stat"><div class="num">${s.success_rate}%</div><div class="label">Success Rate</div><div class="stat-hint">done / total</div></div>
        <div class="stat"><div class="num">${fmtDur(s.avg_duration_s)}</div><div class="label">Avg Duration</div><div class="stat-hint">Mean run time (completed only)</div></div>
        <div class="stat"><div class="num">${timeAgo}</div><div class="label">Latest Run</div><div class="stat-hint">Time since most recent experiment</div></div>
        <div class="stat"><div class="num">${fmtDur(s.longest_run_s)}</div><div class="label">Longest Run</div><div class="stat-hint">Maximum run duration</div></div>
        <div class="stat"><div class="num">${s.unique_tags}</div><div class="label">Tags</div><div class="stat-hint">Unique tags across all experiments</div></div>
        <div class="stat"><div class="num">${s.total_artifacts}</div><div class="label">Artifacts</div><div class="stat-hint">Total artifacts saved</div></div>
        <div class="stat"><div class="num">${s.unique_branches}</div><div class="label">Branches</div><div class="stat-hint">Unique git branches used</div></div>
      </div>
    `;
    // Show diff storage alert when total exceeds 512KB
    if (s.diff_total_bytes > 512 * 1024) {
      const kb = (s.diff_total_bytes / 1024).toFixed(0);
      const maxKb = s.max_diff_kb || 256;
      statsEl.innerHTML += '<div style="margin:8px 0;padding:8px 12px;background:rgba(232,167,53,0.12);border:1px solid rgba(232,167,53,0.3);border-radius:6px;font-size:13px;color:var(--yellow,#e8a735)">'
        + '<strong>Git diff storage:</strong> ' + kb + ' KB across ' + s.diff_count + ' experiment(s). '
        + 'Max per-run limit: ' + maxKb + ' KB (config: max_git_diff_kb). '
        + '<button style="margin-left:8px;font-size:12px;cursor:pointer;padding:2px 8px;border-radius:3px;border:1px solid rgba(232,167,53,0.4);background:transparent;color:inherit" '
        + 'onclick="bulkCompactAll()">Compact All Done</button>'
        + '</div>';
    }
  }
  // Several checkouts and a remote box can each be running a different
  // exptrack; state which one this dashboard is so that's never a guess.
  const versionEl = document.getElementById('sidebar-version');
  if (versionEl) versionEl.textContent = s.version ? ('exptrack ' + s.version) : '';
  renderStatusChips();
}

async function bulkCompactAll() {
  const doneIds = allExperiments.filter(e => e.status === 'done').map(e => e.id);
  if (!doneIds.length) { toast('No done experiments to compact.'); return; }
  const preview = await postApi('/api/bulk-compact', {ids: doneIds, mode: 'deep', dry_run: true});
  if (preview.error) { toast('Error: ' + preview.error); return; }
  if (!preview.will_remove || !preview.will_remove.length) {
    toast('Nothing to compact \u2014 all done experiments are already compacted.');
    return;
  }
  const msg = 'Compact all ' + doneIds.length + ' done experiments?\n\nWill remove:\n'
    + preview.will_remove.map(function(s) { return '  \u2022 ' + s; }).join('\n')
    + '\n\nTotal: ~' + preview.total_fmt
    + '\n\nTip: Run "exptrack compact --export DIR" from the CLI to save diffs first.'
    + '\n\nThis cannot be undone.';
  if (!confirm(msg)) return;
  const d = await postApi('/api/bulk-compact', {ids: doneIds, mode: 'deep'});
  if (d.error) { toast('Compact error: ' + d.error); return; }
  if (d.ok && d.freed > 0) {
    owlSay('Compacted ' + d.compacted + ' experiment(s), freed ~' + fmtBytes(d.freed), 'owl-bounce');
  } else {
    toast('Nothing to compact \u2014 already fully compacted.');
  }
  await loadStats();
  await loadExperiments();
  if (currentDetailId) await refreshDetail(currentDetailId);
}

function _expListUrl(offset) {
  let url = '/api/experiments?limit=' + EXP_PAGE_SIZE + '&offset=' + offset;
  if (currentFilter) url += '&status=' + encodeURIComponent(currentFilter);
  return url;
}

// Shared re-render after a page load (main table + sidebar + auto-named count,
// plus the highlight palette when highlight mode is on).
function _renderExpViews() {
  if (highlightMode) { buildHighlightColors(); renderHighlightLegend(); }
  renderExperiments();
  renderExpList();
  updateAutoNamedCount();
  updateFailedCount();
  updateMetricSortOptions();
  renderTruncNotice();
}

// Filtering, search and metric-sort run over the rows fetched so far. When some
// runs haven't been fetched, say so plainly — an unqualified "best run" answer
// drawn from a partial set is the one failure mode of this table that looks
// exactly like a correct answer.
function renderTruncNotice() {
  const el = document.getElementById('trunc-notice');
  if (!el) return;
  if (!expHasMore) { el.style.display = 'none'; el.innerHTML = ''; return; }
  const of = expTotal > expPageLoaded ? ' of ' + expTotal.toLocaleString() : '';
  el.innerHTML = '<span><strong>Showing the ' + expPageLoaded.toLocaleString()
    + ' most recent runs' + of + '.</strong> '
    + 'Search, filters and metric sort only cover these — load the rest to '
    + 'search or rank the whole project.</span>'
    + '<button class="action-btn" onclick="loadAllExperiments()">Load all runs</button>';
  el.style.display = 'flex';
}

// Page through the remainder in sequence (each request needs the previous
// offset, so these can't be fired concurrently).
async function loadAllExperiments() {
  const btn = document.querySelector('#trunc-notice button');
  if (btn) { btn.disabled = true; btn.textContent = 'Loading…'; }
  let guard = 0;
  while (expHasMore && guard++ < 100) await loadMoreExperiments();
}

async function loadExperiments() {
  // Reload the first page (used on boot and after mutations). Previously this
  // silently capped at the server default of 50 rows with no way to see older
  // runs; now it fetches a full page and exposes "Load more" for the rest.
  const page = await api(_expListUrl(0));
  // A failed/garbled response must not wipe the list we already have — the
  // error banner is already up, so leave the last good data on screen.
  if (!Array.isArray(page)) return;
  allExperiments = page;
  // The Compare pickers cache their own copy; a mutation that reloads the list
  // must invalidate it or Compare keeps offering a stale set.
  _cmpCacheClear();
  expPageLoaded = page.length;
  expHasMore = page.length >= EXP_PAGE_SIZE;
  _renderExpViews();
  renderHiddenPanel();
}

async function loadMoreExperiments() {
  if (!expHasMore) return;
  const page = await api(_expListUrl(expPageLoaded));
  if (!Array.isArray(page)) return;
  // Append, de-duping by id in case a concurrent insert shifted the window.
  const seen = new Set(allExperiments.map(e => e.id));
  for (const e of page) { if (!seen.has(e.id)) allExperiments.push(e); }
  expPageLoaded += page.length;
  expHasMore = page.length >= EXP_PAGE_SIZE;
  _renderExpViews();
}

function onRowClick(id) {
  if (clickTimer) clearTimeout(clickTimer);
  clickTimer = setTimeout(() => { clickTimer = null; showDetail(id); }, 250);
}

function cancelRowClick() {
  if (clickTimer) { clearTimeout(clickTimer); clickTimer = null; }
}

function miniSpark(values) {
  if (!values || values.length < 2) return '';
  const w = 40, h = 14;
  const min = Math.min(...values), max = Math.max(...values);
  const range = max - min || 1;
  const points = values.map((v, i) =>
    (i * w / (values.length - 1)).toFixed(1) + ',' + (h - (v - min) / range * h).toFixed(1)
  ).join(' ');
  return '<svg width="'+w+'" height="'+h+'" style="vertical-align:middle;margin-left:4px"><polyline points="'+points+'" fill="none" stroke="var(--blue)" stroke-width="1.2"/></svg>';
}

function renderExpRow(e) {
  const isSelected = selectedIds.has(e.id);
  const isPinned = pinnedIds.has(e.id);
  const hlStudy = getHighlightStudy(e);
  const rowCls = (isSelected ? 'selected-row' : '') + (isPinned ? ' pinned-row' : '') + (hlStudy ? ' highlighted-row' : '');
  const rowStyle = hlStudy ? ' style="background:' + hlStudy.bg + '"' : '';
  const hlBorder = hlStudy ? ' style="border-left:3px solid ' + hlStudy.border + '"' : '';
  // Editable cells open their editor on DOUBLE-click; a single click falls
  // through to the row handler and opens the run. Wiring the editor to a single
  // click (as this used to) meant a click anywhere in the name/Stage/Notes
  // cells silently swallowed "open this run" and popped up an editor the user
  // never asked for — with several of ~10 columns editable, most of the row
  // was a trap. The hover pencil stays a one-click affordance for anyone
  // who does want to edit, so nothing gets slower to reach.
  const editArgs = "'" + escJs(e.id) + "',";
  // `titled` is false where the cell already carries its own title (name, notes).
  const editOn = (fn, titled = true) => ' ondblclick="event.stopPropagation();cancelRowClick();'
    + fn + '(' + editArgs + 'this)"' + (titled ? ' title="Double-click to edit"' : '');
  const editIcon = fn => '<span class="edit-icon" title="Edit"'
    + ' onclick="event.stopPropagation();cancelRowClick();'
    + fn + '(' + editArgs + "this.closest('.editable-cell'))\">&#9998;</span>";

  // Pre-compute cell content for all possible columns
  const cells = {
    pin: '<td' + hlBorder + ' onclick="event.stopPropagation()"><button class="pin-btn' + (isPinned?' pinned':'') + '" onclick="togglePin(\'' + e.id + '\')" title="' + (isPinned?'Unpin':'Pin') + '">' + (isPinned?'\u2605':'\u2606') + '</button></td>',
    cb: '<td onclick="event.stopPropagation()"><label style="display:flex;align-items:center;justify-content:center;cursor:pointer;padding:4px"><input type="checkbox" ' + (isSelected?'checked':'') + ' onclick="toggleSelection(\'' + e.id + '\')" title="Select" style="cursor:pointer"></label></td>',
    id: '<td class="truncate-cell">' + e.id.slice(0,6) + '</td>',
    // Wrapped, never cut: an auto name's distinguishing part is in its middle
    // or tail, and any truncation made the rows of a sweep read identically.
    name: '<td class="name-cell">' + (e.name_is_auto ? '<span class="auto-name-badge" title="Auto-generated name — double-click to rename">auto</span>' : '') + _refBadgeHtml(e.id) + '<span class="editable-cell" data-rename-slot="' + e.id + '" title="' + esc(e.name) + '"' + editOn('startInlineRename', false) + '>' + tableNameHtml(e, nameCellMaxChars(e.name_is_auto)) + editIcon('startInlineRename') + '</span></td>',
    status: '<td class="truncate-cell status-' + e.status + '">' + e.status + '</td>',
    // Studies then tags, at most two lines, with `+ label` on every row. The
    // cell is not an editor: a label filters, the buttons open the box.
    labels: '<td class="labels-cell">' + labelsCellHtml(e) + '</td>',
    stage: '<td class="wrap-cell stage-cell editable-cell"' + editOn('startInlineStage') + '>' + (e.stage != null ? '<span style="font-weight:600">' + esc(String(e.stage)) + '</span>' + (e.stage_name ? ' <span style="color:var(--muted)">\u00b7</span> <span style="color:var(--muted)">' + esc(e.stage_name) + '</span>' : '') : '<span style="color:var(--muted)">--</span>') + editIcon('startInlineStage') + '</td>',
    notes: '<td class="truncate-cell notes-cell-expanded editable-cell" title="' + esc(e.notes||'') + '"' + editOn('startInlineNote', false) + '>' + (e.notes ? esc(notesSummary(e.notes).slice(0,60)) : '<span style="color:var(--muted)">--</span>') + editIcon('startInlineNote') + '</td>',
    primary: _primaryCellHtml(e),
    metrics: (function() {
      const parts = [];
      // A metric named like a setting (a scheduler's logged `lr`) goes last and
      // says it was logged: shown as `lr=0.000` it read as the learning rate
      // the run was started with, which is the setting, not this.
      const shadows = new Set(Object.keys(e.params || {}).map(k => k.replace(/^-+/, '')));
      const keys = Object.keys(e.metrics || {})
        .sort((a, b) => shadows.has(a) - shadows.has(b)).slice(0, 3);
      for (const k of keys) {
        const m = e.metrics[k];
        const v = typeof m === 'object' ? m.value : m;
        const src = typeof m === 'object' ? m.source : 'auto';
        const color = src === 'manual' ? 'var(--tl-metric)' : src === 'pipeline' ? 'var(--green)' : 'var(--blue)';
        const logged = shadows.has(k) ? ' <span class="metric-logged">logged</span>' : '';
        const title = esc(k) + ' (' + src + ')' + (shadows.has(k) ? ' — a logged metric, not the setting of the same name' : '');
        parts.push('<span style="color:' + color + '" title="' + title + '">' + esc(abbrevMetric(k).split('/').pop()) + logged + '</span>=' + (typeof v === 'number' ? esc(fmtCellNum(v)) : esc(String(v))) + miniSpark((e.sparklines||{})[k]));
      }
      return '<td class="truncate-cell" style="font-size:13px">' + (parts.join(', ') || '<span style="color:var(--muted)">--</span>') + '</td>';
    })(),
    changes: (function() {
      const codeParams = Object.keys(e.params || {}).filter(k => k.startsWith('_code_change/') || k === '_code_changes');
      if (!codeParams.length) return '<td class="truncate-cell">--</td>';
      let added = 0, removed = 0;
      for (const k of codeParams) { const v = String(e.params[k] || ''); for (const p of v.split('; ')) { if (p.trim().startsWith('+')) added++; else if (p.trim().startsWith('-')) removed++; } }
      let s = '<span class="code-stat">' + codeParams.length + ' file' + (codeParams.length>1?'s':'');
      if (added || removed) s += ' <span class="lines-added">+' + added + '</span> <span class="lines-removed">-' + removed + '</span>';
      return '<td class="truncate-cell">' + s + '</span></td>';
    })(),
    started: '<td class="truncate-cell">' + fmtDt(e.created_at) + '</td>',
  };

  let tds = '';
  for (const colId of renderedCols()) {
    if (cells[colId] !== undefined) { tds += cells[colId]; continue; }
    // Param column (`param:<key>`): render the value straight from the run's
    // captured params, so a sweep's varying hyperparameters are visible in the
    // list instead of only inside each run's detail view.
    if (isParamCol(colId)) tds += _paramCellHtml(e, paramColKey(colId));
  }
  // data-id so anything that has a row in hand can recover the run without
  // regex-parsing the rendered onclick attribute (see _restoreEditedCell).
  return '<tr class="' + rowCls + '"' + rowStyle + ' data-id="' + escJsAttr(e.id) +
    '" onclick="onRowClick(\'' + e.id + '\')">' + tds + '</tr>';
}

// "This run is the reference" — and which level pinned it. A bare "ref" badge
// would reintroduce exactly the ambiguity the reference feature exists to
// remove, so the origin is always in the title.
function _refBadgeHtml(id) {
  const where = _referenceIds.get(id);
  if (!where) return '';
  return '<span class="ref-badge" title="Every run is measured against this one'
    + ' — set for ' + esc(where) + '">ref</span>';
}

// The primary-metric cell. Four states, and blurring any two of them is the
// failure this column exists to avoid:
//
//   a value          — the number this run is judged by
//   missing          — the metric IS configured, this run never logged it. NOT
//                      a fallback to whatever else it recorded: a column whose
//                      rows each mean a different metric reads as comparable
//                      when it isn't.
//   no metric at all — the run logged nothing, so nothing was resolved
//   a guess          — a heuristic key, marked, because it is exptrack's pick
//                      and not the user's
function _primaryCellHtml(e) {
  const p = e.primary_metric || {};
  if (!p.key) {
    return '<td class="truncate-cell primary-cell"'
      + ' title="This run logged no metrics, so there is nothing to judge it by">'
      + '<span style="color:var(--muted)">--</span></td>';
  }
  if (p.missing) {
    return '<td class="truncate-cell primary-cell" title="' + esc(p.key)
      + ' is this project\'s metric, but this run never logged it">'
      + '<span class="primary-missing">not logged</span></td>';
  }
  const guess = p.source === 'heuristic';
  const title = p.key + ' = ' + fmtMetricVal(p.final)
    + (guess ? ' — guessed from this run\'s own metrics; click the metric in the run\'s header to choose one'
             : ' — set for this ' + p.source);
  return '<td class="truncate-cell primary-cell" title="' + esc(title) + '">'
    + '<span class="primary-val">' + esc(fmtMetricVal(p.final)) + '</span>'
    + '<span class="primary-key' + (guess ? ' primary-guess' : '') + '">'
    + esc(abbrevMetric(p.key).split('/').pop()) + '</span></td>';
}

// A param value as a table cell. Objects/arrays are JSON-stringified; the full
// value is always in the title so a truncated cell stays inspectable.
function _paramCellHtml(e, key) {
  const v = (e.params || {})[key];
  if (v === undefined || v === null) {
    return '<td class="truncate-cell param-cell"><span style="color:var(--muted)">--</span></td>';
  }
  const text = (typeof v === 'object') ? JSON.stringify(v) : String(v);
  return '<td class="truncate-cell param-cell" title="' + esc(key) + ' = ' + esc(text) + '">'
    + esc(text.length > 24 ? text.slice(0, 24) + '…' : text) + '</td>';
}

// ── "Which number decides?" ───────────────────────────────────────────────
// While no primary metric is configured, every ranking (Result column, sort,
// the Matrix's best run) runs on a guess, marked only by a small grey tag the
// reader may never notice. The list asks once, naming the likely evaluation
// metric as a one-click answer at the level it states (the whole project) and
// offering the full picker for anything else. Dismissed per project.
function _pmBannerDismissKey() { return 'exptrack-pm-banner-dismissed:' + (_activeProjectId || ''); }

function renderPrimaryMetricBanner(exps) {
  const el = document.getElementById('pm-banner');
  if (!el) return;
  const guessed = (exps || []).filter(e => (e.primary_metric || {}).source === 'heuristic');
  const keys = [...new Set((exps || []).flatMap(e => Object.keys(e.metrics || {})))];
  if (!guessed.length || !keys.length || _storageGet(_pmBannerDismissKey()) === '1') {
    el.style.display = 'none';
    el.innerHTML = '';
    return;
  }
  const guess = consensusMetricKey(guessed);
  // Never offer a logged setting (a scheduler's `lr`) as what decides a run.
  const suggest = suggestPrimaryMetricKey(keys.filter(k => !metricShadowsSetting(k, exps))) || guess;
  const goal = metricGoodDirection(suggest) < 0 ? 'min' : 'max';
  el.innerHTML = '<span class="pm-banner-text">Runs are ranked by <b>' + esc(guess)
    + '</b>, a guess. Which number tells you a run is better?</span>'
    + '<button class="action-btn pm-banner-use" onclick="usePrimaryMetricForProject(\''
    + escJsAttr(suggest) + '\',\'' + goal + '\')" title="Set the primary metric for every run in this project">Use '
    + esc(suggest) + ' (' + (goal === 'min' ? 'lower' : 'higher') + ' is better)</button>'
    + '<button class="action-btn" onclick="openPrimaryMetricPickerFromBanner(this)">Choose another…</button>'
    + '<button class="pm-banner-close" onclick="dismissPrimaryMetricBanner()" title="Hide this for this project" aria-label="Dismiss">&times;</button>';
  el.style.display = '';
}

async function usePrimaryMetricForProject(key, goal) {
  await _savePrimaryMetric({key, goal, level: 'project', study: '', run: ''});
}

function openPrimaryMetricPickerFromBanner(anchor) {
  const exps = getFilteredExperiments();
  const keys = [...new Set(exps.flatMap(e => Object.keys(e.metrics || {})))];
  const guessed = exps.filter(e => (e.primary_metric || {}).source === 'heuristic');
  openPrimaryMetricPicker(anchor, {keys, current: {key: consensusMetricKey(guessed), source: 'heuristic'}});
}

function dismissPrimaryMetricBanner() {
  _storageSet(_pmBannerDismissKey(), '1');
  renderPrimaryMetricBanner([]);
}

function _emptyStateHtml() {
  const total = (allExperiments || []).length;
  if (!total) {
    return '<div class="empty-state">' +
      '<div class="empty-state-icon">🦉</div>' +
      '<div class="empty-state-title">No experiments yet</div>' +
      '<div class="empty-state-msg">Run a script with <code>exptrack run train.py</code>, ' +
      'or start one from a notebook, to see it here.</div></div>';
  }
  const hasFilters = !!(currentFilter || searchQuery || hasLabelFilter() ||
    autoNamedOnly || (dateRange && dateRange !== 'all' && dateRange !== ''));
  // Failed runs are hidden by their own control, not by any of the filter
  // controls — so when every loaded run failed, "no match" plus a Clear-filters
  // button that changes nothing is a dead end. Name the control hiding them.
  const failedHidden = (allExperiments || []).filter(e => e.status === 'failed').length;
  if (!showFailed && currentFilter !== 'failed' && failedHidden === total) {
    return '<div class="empty-state">' +
      '<div class="empty-state-icon">✕</div>' +
      '<div class="empty-state-title">Every run here failed</div>' +
      '<div class="empty-state-msg">' + total + ' failed run' + (total > 1 ? 's are' : ' is') +
      ' hidden by the <strong>Hide failed</strong> control.' +
      ' <button class="action-btn" onclick="setShowFailed(true)">Show failed runs</button>' +
      (hasFilters ? ' <button class="action-btn" onclick="clearAllFilters()">Clear filters</button>' : '') +
      '</div></div>';
  }
  return '<div class="empty-state">' +
    '<div class="empty-state-icon">🔍</div>' +
    '<div class="empty-state-title">No experiments match your filters</div>' +
    '<div class="empty-state-msg">' + total + ' run' + (total > 1 ? 's' : '') +
    ' hidden by the current filters' +
    (failedHidden ? ' (including ' + failedHidden + ' failed run' + (failedHidden > 1 ? 's' : '') +
      ' hidden by the <strong>Hide failed</strong> control)' : '') + '.' +
    (failedHidden ? ' <button class="action-btn" onclick="setShowFailed(true)">Show failed</button>' : '') +
    (hasFilters ? ' <button class="action-btn" onclick="clearAllFilters()">Clear filters</button>' : '') +
    '</div></div>';
}

function clearAllFilters() {
  currentFilter = ''; searchQuery = ''; tagFilters.clear(); studyFilters.clear(); persistLabelFilters();
  autoNamedOnly = false; dateRange = '';
  localStorage.setItem('exptrack-auto-named-only', 'false');
  localStorage.setItem('exptrack-date-range', '');
  const si = document.getElementById('search-input'); if (si) si.value = '';
  syncFilterControls();
  renderStatusChips();
  loadExperiments();
}

function renderExperiments() {
  // Scope the preserve to the table body: loadExperiments() renders the table and
  // the sidebar back to back (_renderExpViews), and an unscoped preserve in the
  // second render would detach the input the first had just re-mounted.
  const restoreRename = _preserveActiveRename('exp-body');
  const exps = getFilteredExperiments();
  const tbody = document.getElementById('exp-body');
  if (!tbody) { restoreRename(); return; }
  syncAutoParamColumns();
  // The panel and the study header describe the list, so they are drawn with
  // it: search, hide, page load and the live poll come through here, not
  // through rerender(), and a header drawn only there went stale.
  renderLabelPanel();
  renderStudyHeader();
  // Re-run the header so empty-column collapsing tracks the rows now in view
  // (a filter change can empty or re-populate Stage/Notes/Changes; Labels always shows).
  renderTableHeader(exps);
  updateSortHeaders();
  renderTableActionsBar();
  renderPrimaryMetricBanner(exps);

  if (!exps.length) {
    tbody.innerHTML = '<tr class="exp-empty-row"><td colspan="' + renderedCols().length + '">' +
      _emptyStateHtml() + '</td></tr>';
    restoreRename();
    return;
  }

  const moreRow = expHasMore
    ? '<tr class="exp-loadmore-row"><td colspan="' + renderedCols().length + '">' +
      '<button class="btn-secondary" onclick="loadMoreExperiments()">Load more experiments</button>' +
      '</td></tr>'
    : '';

  if (!groupBy) {
    tbody.innerHTML = exps.map(renderExpRow).join('') + moreRow;
    restoreRename();
    return;
  }

  // Group experiments. Keys and labels come from the shared GROUP_MODES table
  // (js/core.js) so the rail cannot key or name the same group differently.
  const groupMode = GROUP_MODES[groupBy];
  const groups = new Map();
  for (const e of exps) {
    const key = groupMode ? groupMode.keyOf(e) : '';
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(e);
  }

  let html = '';
  for (const [key, items] of groups) {
    const isCollapsed = collapsedGroups.has(key);
    let groupLabel = groupLabelHtml(groupBy, key, items);
    // A commit hash means little on its own, so the branch rides along with it.
    if (groupBy === 'git_commit' && key !== NO_GROUP && items[0].git_branch) {
      groupLabel += ' <span class="group-meta">' + esc(items[0].git_branch) + '</span>';
    }
    html += '<tr class="group-header" onclick="toggleGroup(\'' + escJsAttr(key) + '\')"><td colspan="' + renderedCols().length + '">';
    html += '<span class="group-toggle">' + (isCollapsed ? '\u25B6' : '\u25BC') + '</span> ';
    html += '<span class="group-label">' + groupLabel + '</span>';
    html += '<span class="group-meta"> \u2014 ' + items.length + ' run' + (items.length > 1 ? 's' : '') + '</span>';
    html += '</td></tr>';
    if (!isCollapsed) {
      html += items.map(renderExpRow).join('');
    }
  }
  tbody.innerHTML = html + moreRow;
  restoreRename();
}
