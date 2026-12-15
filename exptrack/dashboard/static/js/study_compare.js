// ── Compare studies ──────────────────────────────────────────────────────────
// Whole studies side by side: one row group per *step* (train with train, test
// with test), one column per study, one row per metric. The matching rule and
// the numbers come from the server (`POST /api/study-compare`,
// core/study_compare.py); this file only draws the answer and carries the
// reader's choices — baseline, match rule, pairings — in the address.
//
// The address is `#studies=<a>,<b>&base=<a>&match=<auto|tags|json>&pair=<k>~<k>,…`.
// Every name is percent-encoded *including* `~ ' ( ) * !`, which
// encodeURIComponent leaves alone, so a name can hold any separator the hash
// uses. Entering the view pushes the address; a change made inside it
// (baseline, match, a pairing) replaces it, so Back leaves the view.
//
// No name or step key is ever spliced into an inline handler: every action is
// a `data-sc-act` attribute carrying *indexes* into the answer on screen, read
// by one delegated listener. A study called `O'Neil<b>` cannot break a handler
// that never sees it.

let _scState = null;       // {studies, baseline, match: 'auto'|'tags'|{params}, pairs}
let _scResult = null;      // the last answer drawn
let _scToken = 0;          // a newer request supersedes an older one
let _scMoreOpen = new Set();   // step keys showing their "more" metrics
let _scMatchOpen = false;      // the Matched-by chooser is open
let _scPairFor = -1;           // step index whose "Pair with…" list is open

// ── The address ─────────────────────────────────────────────────────────────

function _scEnc(s) {
  return encodeURIComponent(String(s))
    .replace(/[!'()*~]/g, c => '%' + c.charCodeAt(0).toString(16).toUpperCase());
}

// Pure: the hash for a state. Defaults (baseline = first study, auto match,
// no pairs) are left out, so the common link stays short.
function studyCompareHash(state) {
  const names = (state && state.studies) || [];
  let h = '#studies=' + names.map(_scEnc).join(',');
  if (state.baseline && state.baseline !== names[0]) h += '&base=' + _scEnc(state.baseline);
  const m = state.match;
  if (m === 'tags') h += '&match=tags';
  else if (m && typeof m === 'object') h += '&match=' + _scEnc(JSON.stringify({params: m.params || []}));
  const pairs = state.pairs || [];
  if (pairs.length) h += '&pair=' + pairs.map(p => _scEnc(p[0]) + '~' + _scEnc(p[1])).join(',');
  return h;
}

// Pure: the state a hash names, or null when it names none (fewer than two
// studies, a malformed escape). A baseline that is not one of the studies
// falls back to the first, as the server would.
function parseStudyCompareHash(hash) {
  const h = String(hash || '');
  if (!h.startsWith('#studies=')) return null;
  const kv = {};
  h.slice(1).split('&').forEach(p => {
    const i = p.indexOf('=');
    if (i > 0) kv[p.slice(0, i)] = p.slice(i + 1);
  });
  try {
    const studies = [];
    String(kv.studies || '').split(',').filter(Boolean).forEach(s => {
      const n = decodeURIComponent(s);
      if (n && !studies.includes(n)) studies.push(n);
    });
    if (studies.length < 2) return null;
    let baseline = kv.base ? decodeURIComponent(kv.base) : studies[0];
    if (!studies.includes(baseline)) baseline = studies[0];
    let match = 'auto';
    if (kv.match === 'tags') match = 'tags';
    else if (kv.match && kv.match !== 'auto') {
      // A rule we cannot read is a broken link, never quietly "auto": the
      // server never substitutes a match rule, and neither does the address.
      const o = JSON.parse(decodeURIComponent(kv.match));
      if (!o || !Array.isArray(o.params)) return null;
      match = {params: o.params.map(String)};
    }
    const pairs = kv.pair ? kv.pair.split(',').map(x => x.split('~'))
      .filter(x => x.length === 2).map(x => [decodeURIComponent(x[0]), decodeURIComponent(x[1])]) : [];
    return {studies, baseline, match, pairs};
  } catch (e) {
    return null;
  }
}

// ── Opening and moving inside the view ──────────────────────────────────────

// Enter the view. `opts.replaceHash` marks a restore or a return (Back from a
// drill-down Compare), which must not add a history entry.
function openStudyCompare(names, opts) {
  const o = opts || {};
  const studies = [];
  (names || []).forEach(n => { if (n && !studies.includes(n)) studies.push(String(n)); });
  stopAutoRefresh();
  releaseCanvas();
  _scState = {
    studies,
    baseline: studies.includes(o.baseline) ? o.baseline : studies[0],
    match: o.match || 'auto',
    pairs: Array.isArray(o.pairs) ? o.pairs : [],
  };
  _scMoreOpen = new Set();
  _scMatchOpen = false;
  _scPairFor = -1;
  _pushViewHash(studyCompareHash(_scState), !!o.replaceHash);
  const view = document.getElementById('study-compare-view');
  if (view) {
    view.style.display = '';
    view.innerHTML = _scShellHtml(studies);
    if (!view._scWired) {
      view.addEventListener('click', _scOnClick);
      view._scWired = true;
    }
  }
  _scLoad();
}

function openStudyCompareFromPanel() {
  if (studyPicks.length < 2) { owlSay('Tick two or more studies to compare.'); return; }
  openStudyCompare(studyPicks.slice());
}

// A change made inside the view: a move, not an entry, so it replaces.
function _scUpdate(patch) {
  if (!_scState) return;
  _scState = Object.assign({}, _scState, patch);
  _scPairFor = -1;
  _pushViewHash(studyCompareHash(_scState), true);
  _scLoad();
}

function _scShellHtml(names) {
  return '<div class="compare-header sc-head">' +
    '<button class="back-link" data-sc-act="back">&larr; Back</button>' +
    '<h3>' + names.map(n => esc(n)).join(' <span class="sc-vs">vs</span> ') + '</h3>' +
    '</div><div id="study-compare-body"><div class="sc-loading">Comparing studies…</div></div>';
}

function _scSetBody(html) {
  const body = document.getElementById('study-compare-body');
  if (body) body.innerHTML = html;
}

function _scBusy(on) {
  const body = document.getElementById('study-compare-body');
  if (!body || !body.classList) return;
  if (on) body.classList.add('sc-busy'); else body.classList.remove('sc-busy');
}

function _scFailureReason(data) {
  if (!data) return 'the server did not answer.';
  if (data.error) return String(data.error);
  return 'the answer had no steps in it.';
}

// The failure takes the table's place — never a blank view. Back is in the
// shell above it.
function _scShowFailure(reason) {
  _scSetBody('<div class="cmp-failure" role="alert"><strong>Couldn’t compare studies</strong> — ' +
    esc(reason) + '</div>');
}

async function _scLoad() {
  const st = _scState;
  if (!st) return;
  const token = ++_scToken;
  // A re-request dims the table and blocks its actions until the answer lands.
  _scBusy(true);
  let data = null;
  try {
    // Copy/Export text comes with every answer: one request, and the buttons
    // never have to re-ask for what is already on screen.
    data = await postApi('/api/study-compare', {
      studies: st.studies, baseline: st.baseline, match: st.match,
      pairs: st.pairs, include_export: true,
    });
  } catch (e) {
    data = {error: String(e)};
  }
  if (token !== _scToken) return;
  _scBusy(false);
  if (!data || data.error || !Array.isArray(data.steps)) {
    _scResult = null;
    _scShowFailure(_scFailureReason(data));
    return;
  }
  _scResult = data;
  renderStudyCompare(data);
}

function renderStudyCompare(result) {
  _scSetBody(studyCompareHtml(result, _scState, {
    moreOpen: _scMoreOpen, matchOpen: _scMatchOpen, pairFor: _scPairFor,
  }));
}

// ── Pure rendering ──────────────────────────────────────────────────────────

// Green when better by the metric's polarity, red when worse; '' when the
// metric has no direction (a logged setting) or nothing moved.
function studyDeltaClass(direction, delta) {
  if (!direction || !delta || !isFinite(delta)) return '';
  return direction * delta > 0 ? 'is-better' : 'is-worse';
}

// The server's direction, unless the reader flipped this metric's polarity
// (as in Compare).
// Not metricJudgedDirection: there an override judges a logged setting, but
// here a logged setting is never judged, even with a reader override.
function _scDirection(m) {
  if (m.logged_setting) return 0;
  const ov = _metricPolarityOverrides()[m.key];
  if (ov === 'lower') return -1;
  if (ov === 'higher') return 1;
  return m.direction || 0;
}

function _scFinite(v) { return typeof v === 'number' && isFinite(v); }

// Why a cell has no value, in words: no run of the study in this step, every
// such run failed, or the runs did not log this metric. Failure comes from the
// server's `failed` ids: the dashboard holds only the first page of runs.
function _scMissing(step, study) {
  const ids = (step.runs || {})[study] || [];
  if (!ids.length) return {text: 'no run', title: 'No run of ' + study + ' falls in this step'};
  const failed = new Set(((step.failed || {})[study]) || []);
  if (ids.every(id => failed.has(id))) {
    return {text: 'all failed', title: 'Every run of ' + study + ' in this step failed, so there is no value'};
  }
  return {text: 'not logged', title: 'No finished run of ' + study + ' in this step logged this metric'};
}

function _scCellHtml(step, m, name, si, ci, baseline) {
  const agg = (m.values || {})[name];
  const ids = (step.runs || {})[name] || [];
  let inner;
  if (!agg || !_scFinite(agg.mean)) {
    const why = _scMissing(step, name);
    inner = '<span class="sc-missing" title="' + esc(why.title) + '">— ' + esc(why.text) + '</span>';
  } else {
    inner = esc(fmtMetricVal(agg.mean));
    if (_scFinite(agg.sd)) inner += ' ± ' + esc(fmtMetricVal(agg.sd));
    inner += ' <span class="sc-n" title="runs averaged">n=' + esc(agg.n) + '</span>';
    const base = (m.values || {})[baseline];
    const dir = _scDirection(m);
    if (name !== baseline && dir && base && _scFinite(base.mean)) {
      const d = agg.mean - base.mean;
      if (metricMoved(base.mean, agg.mean)) {
        const cls = studyDeltaClass(dir, d);
        inner += ' <span class="sc-delta ' + cls + '" title="' +
          (cls === 'is-better' ? 'better' : 'worse') + ' than ' + esc(baseline) + ' (' +
          (dir < 0 ? 'lower' : 'higher') + ' is better)">' + esc(fmtDeltaNum(d)) + '</span>';
      } else {
        inner += ' <span class="sc-delta" title="same as ' + esc(baseline) + '">±0</span>';
      }
    }
  }
  if (!ids.length) return '<td class="num sc-val">' + inner + '</td>';
  const what = ids.length === 1 ? 'Open this run' : 'Compare these ' + ids.length + ' runs';
  return '<td class="num sc-val"><button class="sc-val-btn" data-sc-act="runs" data-step="' + si +
    '" data-col="' + ci + '" title="' + esc(what) + '">' + inner + '</button></td>';
}

function _scValueText(v) {
  if (v === null || v === undefined) return '';
  return typeof v === 'object' ? JSON.stringify(v) : String(v);
}

function _scPooledHtml(pooled) {
  const parts = Object.keys(pooled || {}).map(k =>
    k + ': ' + (pooled[k] || []).map(_scValueText).join(', '));
  if (!parts.length) return '';
  return '<div class="sc-pooled" title="These settings vary inside the step and were averaged over">pooled over ' +
    esc(parts.join('; ')) + '</div>';
}

// A step missing from at least one study: a candidate for "Pair with…".
function _scUnmatched(step, names) {
  return names.some(n => !((step.runs || {})[n] || []).length);
}

function _scPairListHtml(steps, si, names) {
  const me = steps[si];
  const mine = names.filter(n => ((me.runs || {})[n] || []).length);
  const opts = [];
  steps.forEach((s, j) => {
    if (j === si || !_scUnmatched(s, names)) return;
    const has = names.filter(n => ((s.runs || {})[n] || []).length);
    if (!has.some(n => !mine.includes(n))) return;   // adds no study this step lacks
    opts.push('<button class="sc-pair-pick" data-sc-act="pair-pick" data-step="' + si +
      '" data-other="' + j + '">' + esc(s.label) + ' <span class="sc-sub">(' +
      esc(has.join(', ')) + ')</span></button>');
  });
  return '<div class="sc-pair-list">' + (opts.length ? opts.join('')
    : '<span class="sc-sub">No other unmatched step to pair with.</span>') +
    ' <button class="sc-link" data-sc-act="pair-close">Cancel</button></div>';
}

function _scStepCellHtml(step, si, names, steps, o, nMore, rowspan) {
  const counts = names.map(n => ((step.runs || {})[n] || []).length);
  let html = '<td class="sc-step" rowspan="' + rowspan + '">' +
    '<div class="sc-step-label">' + esc(step.label) + '</div>' +
    '<div class="sc-sub" title="' + esc(names.map((n, i) => n + ': ' + counts[i]).join('\n')) + '">runs ' +
    counts.join(' · ') + '</div>' + _scPooledHtml(step.pooled);
  if ((step.merged || []).length) {
    html += '<div class="sc-sub">paired with ' + step.merged.length + ' other step' +
      (step.merged.length === 1 ? '' : 's') +
      ' <button class="sc-link" data-sc-act="unpair" data-step="' + si + '">Unpair</button></div>';
  }
  const acts = [];
  if (_scUnmatched(step, names)) {
    acts.push('<button class="sc-link" data-sc-act="pair" data-step="' + si + '">Pair with…</button>');
  }
  if (nMore) {
    const open = o.moreOpen && o.moreOpen.has(step.key);
    acts.push('<button class="sc-link" data-sc-act="more" data-step="' + si + '">' +
      (open ? 'Fewer metrics' : nMore + ' more metric' + (nMore === 1 ? '' : 's')) + '</button>');
  }
  if (acts.length) html += '<div class="sc-step-acts">' + acts.join(' ') + '</div>';
  if (o.pairFor === si) html += _scPairListHtml(steps, si, names);
  return html + '</td>';
}

function _scMetricNameHtml(m) {
  const dir = _scDirection(m);
  return esc(m.key) + (m.logged_setting
    ? ' <span class="metric-logged" title="A logged value of a setting, not a result">logged</span>'
    : dir ? ' <span class="sc-arrow" title="' + (dir < 0 ? 'lower' : 'higher') + ' is better">' +
      (dir < 0 ? '↓' : '↑') + '</span>' : '');
}

function _scStepRowsHtml(step, si, names, baseline, steps, o) {
  const all = step.metrics || [];
  const nMore = all.filter(m => m.more).length;
  const open = o.moreOpen && o.moreOpen.has(step.key);
  const shown = all.filter(m => !m.more || open);
  const span = Math.max(1, shown.length);
  const stepCell = _scStepCellHtml(step, si, names, steps, o, nMore, span);
  if (!shown.length) {
    return '<tr class="sc-step-start">' + stepCell + '<td class="sc-sub" colspan="' +
      (names.length + 1) + '">No metric logged in this step' + (nMore ? ' by every study' : '') + '</td></tr>';
  }
  return shown.map((m, i) => '<tr data-metric="' + esc(m.key) + '"' + (i === 0 ? ' class="sc-step-start"' : '') + '>' +
    (i === 0 ? stepCell : '') + '<td class="sc-metric">' + _scMetricNameHtml(m) + '</td>' +
    names.map((n, ci) => _scCellHtml(step, m, n, si, ci, baseline)).join('') + '</tr>').join('');
}

function _scColHeadHtml(s, ci, baseline) {
  const counts = (s.n_runs || 0) + ' run' + (s.n_runs === 1 ? '' : 's') +
    (s.n_failed ? ' · ' + s.n_failed + ' failed' : '');
  return '<th class="num sc-col">' + labelSwatchHtml('study', s.name) +
    '<span class="sc-col-name">' + esc(s.name) + '</span>' +
    '<div class="sc-sub">' + esc(counts) + '</div>' +
    (s.name === baseline ? '<div class="sc-base-tag">baseline</div>'
      : '<button class="sc-link" data-sc-act="base" data-col="' + ci + '">make baseline</button>') +
    '</th>';
}

function _scAnd(list) {
  return list.length < 2 ? (list[0] || '') : list.slice(0, -1).join(', ') + ' and ' + list[list.length - 1];
}

function _scNotesHtml(result) {
  const notes = [];
  const ex = result.excluded || {};
  const left = [];
  if (ex.running) left.push(ex.running + ' running');
  if (ex.arg_error) left.push(ex.arg_error + ' with argument errors');
  if (left.length) notes.push('Left out: ' + left.join(', ') + '.');
  const groups = new Map();
  (result.shared_runs || []).forEach(r => {
    const k = JSON.stringify(r.studies || []);
    groups.set(k, (groups.get(k) || 0) + 1);
  });
  groups.forEach((n, k) => {
    const st = JSON.parse(k);
    notes.push(n + ' run' + (n === 1 ? ' is' : 's are') + ' in ' + (st.length === 2 ? 'both ' : '') +
      _scAnd(st) + ', so ' + (n === 1 ? 'it counts' : 'they count') + ' in each.');
  });
  const ign = (result.pairs_ignored || []).length;
  if (ign) notes.push(ign + ' pairing' + (ign === 1 ? '' : 's') + ' named a step that no longer exists and ' +
    (ign === 1 ? 'was' : 'were') + ' ignored.');
  return notes.length ? '<div class="sc-notes">' + notes.map(t => '<div>' + esc(t) + '</div>').join('') + '</div>' : '';
}

// Every key the "these settings" choice offers: the server's candidates plus
// any the current rule names, sorted, so an index means the same key on both
// sides of a click.
function _scCandidateKeys(result, state) {
  const keys = new Set((result && result.candidates) || []);
  const m = state && state.match;
  if (m && typeof m === 'object') (m.params || []).forEach(k => keys.add(k));
  return [...keys].sort();
}

function _scMatchPopHtml(result, state) {
  const m = state.match;
  const mode = m === 'tags' ? 'tags' : (m && typeof m === 'object') ? 'params' : 'auto';
  const chosen = new Set(mode === 'params' ? m.params : (result.matched_by || []).slice(1));
  const keys = _scCandidateKeys(result, state);
  const radio = (v, label) => '<label class="sc-match-opt"><input type="radio" name="sc-match" value="' + v + '"' +
    (mode === v ? ' checked' : '') + '> ' + label + '</label>';
  return '<div class="sc-match-pop">' +
    radio('auto', 'Auto <span class="sc-sub">— script, plus settings that split a study’s runs</span>') +
    radio('tags', 'Tags <span class="sc-sub">— script, plus the tags every study uses</span>') +
    radio('params', 'These settings <span class="sc-sub">— script, plus:</span>') +
    '<div class="sc-match-keys">' + (keys.length ? keys.map((k, i) =>
      '<label><input type="checkbox" class="sc-match-key" data-i="' + i + '"' +
      (chosen.has(k) ? ' checked' : '') + '> ' + esc(k) + '</label>').join('')
      : '<span class="sc-sub">No setting varies inside these studies.</span>') + '</div>' +
    '<div class="sc-match-actions"><button class="btn-sm" data-sc-act="match-apply">Apply</button> ' +
    '<button class="btn-sm" data-sc-act="match-open">Cancel</button></div></div>';
}

// Pure: the view body for an answer. `o` = {moreOpen: Set<step key>,
// matchOpen, pairFor: step index}.
function studyCompareHtml(result, state, o) {
  o = o || {};
  const studies = result.studies || [];
  const names = studies.map(s => s.name);
  const baseline = names.includes(result.baseline) ? result.baseline : (state && state.baseline) || names[0];
  const steps = result.steps || [];
  const matched = (result.matched_by || ['script']).join(' + ');
  let html = '<div class="sc-bar">' +
    '<span class="sc-matched">Matched by: <button class="btn-sm" data-sc-act="match-open" aria-expanded="' +
    (o.matchOpen ? 'true' : 'false') + '">' + esc(matched) + ' ▾</button></span>' +
    '<span class="sc-bar-acts"><button class="btn-sm" data-sc-act="copy" title="Copy the table (pastes as a table in Word/OneNote, as Markdown elsewhere)">Copy</button>' +
    '<button class="btn-sm" data-sc-act="export-csv">Export CSV</button>' +
    '<button class="btn-sm" data-sc-act="export-md">Export .md</button></span></div>';
  if (o.matchOpen) html += _scMatchPopHtml(result, state || {});
  html += _scNotesHtml(result);
  html += '<div class="sc-table-wrap"><table class="sc-table"><thead><tr><th>Step</th><th>Metric</th>' +
    studies.map((s, ci) => _scColHeadHtml(s, ci, baseline)).join('') + '</tr></thead><tbody>';
  if (!steps.length) {
    html += '<tr><td colspan="' + (names.length + 2) + '" class="sc-sub">These studies have no finished runs to compare.</td></tr>';
  }
  steps.forEach((step, si) => { html += _scStepRowsHtml(step, si, names, baseline, steps, o); });
  return html + '</tbody></table></div>';
}

// ── Actions ─────────────────────────────────────────────────────────────────

function _scInt(el, attr) { return Number(el.getAttribute(attr)); }

function _scApplyMatch(view) {
  const picked = view.querySelector('input[name="sc-match"]:checked');
  const mode = picked ? picked.value : 'auto';
  let match = mode;
  if (mode === 'params') {
    const keys = _scCandidateKeys(_scResult, _scState);
    match = {params: [...view.querySelectorAll('.sc-match-key')]
      .filter(b => b.checked).map(b => keys[_scInt(b, 'data-i')]).filter(k => k !== undefined)};
  }
  _scMatchOpen = false;
  // Step keys change with the rule, so pairings made under the old one go.
  _scUpdate({match, pairs: []});
}

function _scOpenRuns(step, name) {
  const ids = ((step && step.runs) || {})[name] || [];
  if (!ids.length) return;
  if (ids.length === 1) { showDetail(ids[0]); return; }
  compareRuns(ids, 'studies');
}

function _scExport(kind) {
  const ex = _scResult && _scResult.export;
  const text = ex && (kind === 'csv' ? ex.csv : ex.markdown);
  if (!text) { owlSay('Nothing to export yet.'); return; }
  const stem = 'exptrack_studies_' + _scResult.studies.length;
  if (kind === 'csv') saveOrDownload(text, stem + '.csv', 'text/csv');
  else saveOrDownload(text, stem + '.md', 'text/markdown');
}

function _scCopy() {
  const ex = _scResult && _scResult.export;
  if (!ex || !ex.markdown) { owlSay('Nothing to copy yet.'); return; }
  copyRich(ex.markdown, ex.html || '', 'the study comparison');
}

function _scOnClick(ev) {
  const el = ev.target && ev.target.closest ? ev.target.closest('[data-sc-act]') : null;
  if (!el) return;
  const act = el.getAttribute('data-sc-act');
  if (act === 'back') { showWelcome(); return; }
  const res = _scResult;
  if (!res || !_scState) return;
  const steps = res.steps || [];
  const names = (res.studies || []).map(s => s.name);
  const step = steps[_scInt(el, 'data-step')];
  if (act === 'copy') _scCopy();
  else if (act === 'export-csv') _scExport('csv');
  else if (act === 'export-md') _scExport('md');
  else if (act === 'match-open') { _scMatchOpen = !_scMatchOpen; renderStudyCompare(res); }
  else if (act === 'match-apply') _scApplyMatch(ev.currentTarget || document);
  else if (act === 'base') {
    const name = names[_scInt(el, 'data-col')];
    if (name) _scUpdate({baseline: name});
  } else if (act === 'runs') _scOpenRuns(step, names[_scInt(el, 'data-col')]);
  else if (act === 'more' && step) {
    if (_scMoreOpen.has(step.key)) _scMoreOpen.delete(step.key); else _scMoreOpen.add(step.key);
    renderStudyCompare(res);
  } else if (act === 'pair' && step) {
    _scPairFor = _scPairFor === _scInt(el, 'data-step') ? -1 : _scInt(el, 'data-step');
    renderStudyCompare(res);
  } else if (act === 'pair-close') { _scPairFor = -1; renderStudyCompare(res); }
  else if (act === 'pair-pick' && step) {
    const other = steps[_scInt(el, 'data-other')];
    if (other) _scUpdate({pairs: (_scState.pairs || []).concat([[step.key, other.key]])});
  } else if (act === 'unpair' && step) {
    const gone = new Set([step.key, ...(step.merged || [])]);
    _scUpdate({pairs: (_scState.pairs || []).filter(p => !gone.has(p[0]))});
  }
}

// Compare's Back after a drill-down: the comparison the reader came from,
// replacing the `#compare=` entry rather than adding one.
function reopenStudyCompare() {
  if (!_scState) { showWelcome(); return; }
  openStudyCompare(_scState.studies, Object.assign({}, _scState, {replaceHash: true}));
}
