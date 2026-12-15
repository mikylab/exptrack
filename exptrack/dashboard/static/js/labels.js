// Labels (tags and studies): pure helpers shared by the labels panel, the
// table's label column and the labelling box. No DOM and no network here, so
// every function can be exercised on its own. A run carries `tags` and
// `studies` arrays; `kind` is 'tag' or 'study'.

const LABEL_PANEL_TAGS = 12;
const LABEL_PANEL_STUDIES = 8;
const LABEL_BOX_MAX_ROWS = 50;
// Studies ticked for Compare studies, in tick order (the first is the
// baseline). The panel owns this set: opening the comparison leaves it as it
// is, and a rename or removal follows it (`followLabelRename`).
const STUDY_COMPARE_MAX = 8;
let studyPicks = [];

function _labelField(kind) { return kind === 'study' ? 'studies' : 'tags'; }

// FNV-1a 32-bit over "<kind>:<name>", modulo the 8 palette tokens: the same
// label has the same colour on every screen and machine.
function labelColorIndex(kind, name) {
  const s = kind + ':' + name;
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return h % 8;
}

function labelSwatchHtml(kind, name) {
  return '<span class="lbl-sw" style="background:var(--label-c'
    + labelColorIndex(kind, name) + ')"></span>';
}

// ── The Labels cell ─────────────────────────────────────────────────────────
// One line of labels beside the name; the rest are a `+N`. The cap is
// counted in characters, never measured: the old Tags cell grew past its fixed
// column, the next <td> painted over the overflow, and the trailing editor
// button (its only one-click way in) ended up covered. The list is also
// clipped by CSS, and the buttons sit beside it, outside the clip.
const LABEL_CELL_LINES = 1;
// What a label costs beyond its name, in characters: swatch, gap, padding.
const LABEL_CELL_PAD = 5;

// How many of `names` fit in `lines` lines of `lineChars` characters each.
function labelCellFit(names, lineChars, lines) {
  let line = 1, used = 0, n = 0;
  for (const name of names) {
    const w = Math.min(String(name).length + LABEL_CELL_PAD, lineChars);
    if (used && used + w > lineChars) { line++; used = 0; }
    if (line > lines) break;
    used += w;
    n++;
  }
  return n;
}

function _labelChipInner(kind, name) {
  return labelSwatchHtml(kind, name) + '<span class="lbl-name">' + esc(name) + '</span>';
}

// The table's Labels cell: studies, then tags, each a swatch and the name (no
// `#`); a click filters (a study is picked or unpicked, a tag toggled). Then a
// `+N` for what did not fit and a `+` (Add label) on every row, both opening the
// labelling box. With {page: true} it is the run page's list instead: every
// label, none of them a filter there (the run page has no list to narrow).
function labelsCellHtml(e, opts) {
  const page = !!(opts && opts.page);
  const items = (e.studies || []).map(n => ['study', n])
    .concat((e.tags || []).map(n => ['tag', n]));
  const stop = page ? '' : 'event.stopPropagation();cancelRowClick();';
  const id = e.id;
  // Drawn on every row (never hover-only), and small: it is on the name's line.
  const add = '<button type="button" class="lbl-add" title="Add or remove tags and studies (L)"'
    + ' aria-label="Add label" onclick="' + stop + 'openLabelBox([\'' + escJsAttr(id) + '\'],this)">+</button>';
  if (page) {
    return items.map(([k, n]) => '<span class="lbl" title="' + (k === 'study' ? 'Study: ' : 'Tag: ')
      + esc(n) + '">' + _labelChipInner(k, n) + '</span>').join('') + add;
  }
  // Characters per line from the column's width, less the cell padding and
  // the button column beside the list, at ~7.5px a character (an estimate
  // on the low side drew more than fit and the clipped labels lost their +N).
  const lineChars = Math.max(8, Math.floor((renderedColWidth('labels') - 80) / 7.5));
  const fit = labelCellFit(items.map(it => it[1]), lineChars, LABEL_CELL_LINES);
  const chips = items.slice(0, fit).map(([k, n]) => {
    const on = (k === 'study' ? studyFilters : tagFilters).has(n);
    const title = on ? 'Filtering on ' + n + ' (click to clear)'
      : (k === 'study' ? 'Show only study ' : 'Show runs tagged ') + n;
    return '<button type="button" class="lbl lbl-pick' + (on ? ' is-on' : '') + '" title="' + esc(title) + '"'
      + ' onclick="' + stop + (k === 'study'
        ? 'selectStudy(\'' + escJsAttr(on ? '' : n) + '\')'
        : 'toggleLabelFilter(\'tag\',\'' + escJsAttr(n) + '\')')
      + '">' + _labelChipInner(k, n) + '</button>';
  }).join('');
  const rest = items.slice(fit);
  const more = rest.length
    ? '<button type="button" class="lbl-more" title="' + esc('Also ' + rest.map(it => it[1]).join(', '))
      + '" onclick="' + stop + 'openLabelBox([\'' + escJsAttr(id) + '\'],this)">+' + rest.length + '</button>'
    : '';
  return '<div class="lbl-cell">' + (chips ? '<div class="lbl-list">' + chips + '</div>' : '')
    + '<div class="lbl-acts">' + add + more + '</div></div>';
}

// Sort key for the Labels column: first study, then first tag, case-blind; a
// missing part sorts after a present one, and a run with no labels is null.
function labelSortKey(e) {
  const s = (e.studies || [])[0], t = (e.tags || [])[0];
  if (s == null && t == null) return null;
  const part = v => (v == null ? '\uffff' : String(v).toLowerCase());
  return part(s) + '\u0000' + part(t);
}

// The key two spellings share when they are "the same label" to a reader.
function labelNormKey(name) {
  return String(name || '').toLowerCase().replace(/^#/, '').replace(/[\s\-_.]/g, '');
}

// The existing label the typed name would duplicate by another spelling, or
// null. An exact match is not a near-duplicate: it is the label itself.
function findNearDuplicate(name, existing) {
  const key = labelNormKey(name);
  if (!key) return null;
  const typed = String(name || '').replace(/^#/, '');
  for (const e of existing || []) {
    if (e !== typed && labelNormKey(e) === key) return e;
  }
  return null;
}

function labelLibrary(kind, exps) {
  const field = _labelField(kind);
  const counts = new Map();
  for (const e of exps || []) {
    for (const n of new Set(e[field] || [])) counts.set(n, (counts.get(n) || 0) + 1);
  }
  return [...counts].map(([name, count]) => ({kind, name, count}));
}

// Pinned first (in pin order), then by count descending then name; a label no
// run carries sorts after every one that has runs.
function orderLibrary(items, pinned) {
  const pins = pinned || [];
  const pinPos = it => pins.indexOf(it.kind + ':' + it.name);
  return (items || []).slice().sort((a, b) => {
    const pa = pinPos(a), pb = pinPos(b);
    if ((pa >= 0) !== (pb >= 0)) return pa >= 0 ? -1 : 1;
    if (pa >= 0 && pb >= 0 && pa !== pb) return pa - pb;
    if ((a.count > 0) !== (b.count > 0)) return a.count > 0 ? -1 : 1;
    if (a.count !== b.count) return b.count - a.count;
    return a.name < b.name ? -1 : a.name > b.name ? 1 : 0;
  });
}

// The panel's sort modes, per section. Pins lead every mode but the reader's
// own order, which already says where each label goes.
const LABEL_SORTS = [['runs', 'Most runs'], ['az', 'A\u2013Z'], ['recent', 'Recently used'],
  ['order', 'My order']];

// `order` is the reader's list of names (My order); `recency` maps a name to
// the newest created_at among the runs carrying it. An unknown mode is 'runs'.
function sortLibrary(items, mode, pinned, order, recency) {
  if (mode === 'order') {
    const pos = n => { const i = (order || []).indexOf(n); return i < 0 ? Infinity : i; };
    const rest = orderLibrary(items, []);
    return rest.slice().sort((a, b) => {
      const pa = pos(a.name), pb = pos(b.name);
      if (pa !== pb) return pa - pb;
      return rest.indexOf(a) - rest.indexOf(b);
    });
  }
  if (mode !== 'az' && mode !== 'recent') return orderLibrary(items, pinned);
  const pins = pinned || [];
  const pinPos = it => pins.indexOf(it.kind + ':' + it.name);
  const name = (a, b) => {
    const x = a.name.toLowerCase(), y = b.name.toLowerCase();
    return x < y ? -1 : x > y ? 1 : 0;
  };
  const when = it => (recency && recency.get(it.name)) || '';
  return (items || []).slice().sort((a, b) => {
    const pa = pinPos(a), pb = pinPos(b);
    if ((pa >= 0) !== (pb >= 0)) return pa >= 0 ? -1 : 1;
    if (pa >= 0 && pb >= 0 && pa !== pb) return pa - pb;
    if (mode === 'recent') {
      const wa = when(a), wb = when(b);
      if (wa !== wb) return wa > wb ? -1 : 1;
    }
    return name(a, b);
  });
}

// `names` in the order on screen, with `name` moved one place by dir (-1/+1).
function moveLabelInOrder(names, name, dir) {
  const out = (names || []).slice();
  const i = out.indexOf(name), j = i + dir;
  if (i < 0 || j < 0 || j >= out.length) return out;
  out[i] = out[j];
  out[j] = name;
  return out;
}

// My order after a rename (source → target) or a removal (target ''): the
// label keeps its place, and a merge keeps the target's.
function renameInOrder(list, source, target) {
  const out = [];
  (list || []).forEach(n => {
    const q = n === source ? target : n;
    if (q && !out.includes(q)) out.push(q);
  });
  return out;
}

function labelRecency(kind, exps) {
  const field = _labelField(kind);
  const out = new Map();
  (exps || []).forEach(e => (e[field] || []).forEach(n => {
    const t = String(e.created_at || '');
    if (!out.has(n) || t > out.get(n)) out.set(n, t);
  }));
  return out;
}

function labelTriState(exps, kind, name) {
  const field = _labelField(kind);
  const of = (exps || []).length;
  const n = (exps || []).filter(e => (e[field] || []).includes(name)).length;
  return {state: of > 0 && n === of ? 'all' : n > 0 ? 'some' : 'none', n, of};
}

// Pins live per project, so one project's favourites never show in another.
function _pinnedLabelsKey() { return 'exptrack-pinned-labels:' + (_activeProjectId || ''); }

function getPinnedLabels() {
  try {
    const v = JSON.parse(_storageGet(_pinnedLabelsKey()) || '[]');
    return Array.isArray(v) ? v.filter(x => typeof x === 'string') : [];
  } catch (e) { return []; }
}

function setPinnedLabels(list) {
  _storageSet(_pinnedLabelsKey(), JSON.stringify(list || []));
}

// Each section's sort and My order, per project like the pins.
function _labelSortKey() { return 'exptrack-label-sort:' + (_activeProjectId || ''); }
function _labelOrderKey() { return 'exptrack-label-order:' + (_activeProjectId || ''); }

function _readLabelPref(key) {
  try {
    const v = JSON.parse(_storageGet(key) || '{}');
    return v && typeof v === 'object' && !Array.isArray(v) ? v : {};
  } catch (e) { return {}; }
}

function getLabelSort() {
  const v = _readLabelPref(_labelSortKey());
  const ok = m => LABEL_SORTS.some(s => s[0] === m);
  return {tag: ok(v.tag) ? v.tag : 'runs', study: ok(v.study) ? v.study : 'runs'};
}

function setLabelSort(kind, mode) {
  const v = getLabelSort();
  v[kind] = mode;
  _storageSet(_labelSortKey(), JSON.stringify(v));
  renderLabelPanel();
}

function getLabelOrder() {
  const v = _readLabelPref(_labelOrderKey());
  const list = x => (Array.isArray(x) ? x.filter(n => typeof n === 'string') : []);
  return {tag: list(v.tag), study: list(v.study)};
}

function followLabelOrder(kind, source, target) {
  const order = getLabelOrder();
  if (!order[kind].includes(source)) return;
  order[kind] = renameInOrder(order[kind], source, target);
  _storageSet(_labelOrderKey(), JSON.stringify(order));
}

// ↑/↓ in Edit labels: the section's order as it is on screen, one label moved,
// becomes My order.
function moveLabel(kind, name, dir) {
  const shown = [...document.querySelectorAll('#label-panel-body .lp-edit-name[data-kind="' + kind + '"]')]
    .map(el => el.dataset.name);
  const order = getLabelOrder();
  order[kind] = moveLabelInOrder(shown, name, dir);
  _storageSet(_labelOrderKey(), JSON.stringify(order));
  const sort = getLabelSort();
  if (sort[kind] !== 'order') { sort[kind] = 'order'; _storageSet(_labelSortKey(), JSON.stringify(sort)); }
  renderLabelPanel();
  const moved = document.querySelector('#label-panel-body .lp-move[data-kind="' + kind + '"][data-name="'
    + (window.CSS && CSS.escape ? CSS.escape(name) : name) + '"][data-dir="' + dir + '"]');
  if (moved && !moved.disabled) moved.focus();
}

// ── The library panel (list view, left of the table) ────────────────────────
// It replaced a "Filter by tag or study…" box whose list only existed while
// the box had focus, and a ⚙ Manage drawer that renamed by one POST per run.
// The whole library is visible here with counts, every row has a visible ⋯
// (never hover-only), and rename/merge/remove go through one request each.

const _LABEL_PANEL_KEY = 'exptrack-label-panel-collapsed';
// The label word being typed in the filter field (list_filter.js), which
// narrows the panel to matching labels.
let _labelPanelQuery = '';
const _labelPanelExpanded = {tag: false, study: false};

// Remembered once toggled; until then a window too narrow for the panel and
// the table's essential columns side by side (name, labels, status, result,
// metrics, started at their minimums: ~1100px) starts with it shut.
const LABEL_PANEL_MIN_WINDOW = 1100;
function _labelPanelCollapsed() {
  const v = _storageGet(_LABEL_PANEL_KEY);
  if (v === '1' || v === '0') return v === '1';
  return window.innerWidth < LABEL_PANEL_MIN_WINDOW;
}

function toggleLabelPanel() {
  _storageSet(_LABEL_PANEL_KEY, _labelPanelCollapsed() ? '0' : '1');
  // The table's width changes with the panel's, so its columns refit
  // (renderExperiments draws the panel too).
  renderExperiments();
}

function toggleLabelPanelMore(kind) {
  _labelPanelExpanded[kind] = !_labelPanelExpanded[kind];
  renderLabelPanel();
}

// Edit labels: rows become name boxes with move and remove; nothing filters.
let _labelEditMode = false;

function toggleLabelEdit() {
  _labelEditMode = !_labelEditMode;
  renderLabelPanel();
}

// "In lr sweep · train or validation · 12 runs".
function labelFilterSummary(study, tags, n) {
  const parts = [];
  if (study) parts.push('In ' + study);
  const t = tags || [];
  if (t.length) parts.push(t.length === 1 ? t[0] : t.slice(0, -1).join(', ') + ' or ' + t[t.length - 1]);
  parts.push(n + ' run' + (n === 1 ? '' : 's'));
  return parts.join(' · ');
}

// The study row's compare tick. The name travels in `data-study` (escaped as
// an attribute), never inside the handler.
function _labelPanelPickHtml(name, picks) {
  const on = picks.includes(name);
  const full = !on && picks.length >= STUDY_COMPARE_MAX;
  return '<span class="lp-cmp-slot"><input type="checkbox" class="lp-cmp" data-study="' + esc(name) + '"' +
    (on ? ' checked' : '') + (full ? ' disabled' : '') + ' onchange="toggleStudyPick(this)"' +
    ' title="' + esc(full ? 'At most ' + STUDY_COMPARE_MAX + ' studies can be compared'
      : on ? 'Untick to leave this study out of the comparison' : 'Tick to compare this study') + '"' +
    ' aria-label="Compare ' + esc(name) + '"></span>';
}

function _labelPanelRowHtml(kind, it, selected, pinned, picks) {
  const what = kind === 'study' ? 'study' : 'tag';
  const tip = (selected ? 'Stop filtering on ' : (kind === 'study' ? 'Show only the runs in ' : 'Show runs tagged ')) + it.name;
  // A study is one place: picking the selected one again goes back to All runs.
  // Each name is spliced into its handler through escJsAttr() at the splice.
  return '<div class="lp-row' + (selected ? ' is-sel' : '') + (it.count ? '' : ' is-zero') + '"' +
    ' data-name="' + esc(it.name) + '">' +
    (kind === 'study' ? _labelPanelPickHtml(it.name, picks || []) : '') +
    '<button class="lp-pick" onclick="' + (kind === 'study'
      ? 'selectStudy(\'' + escJsAttr(selected ? '' : it.name) + '\')'
      : 'toggleLabelFilter(\'' + escJsAttr(kind) + '\',\'' + escJsAttr(it.name) + '\')') +
    '" title="' + esc(tip) + '"' +
    ' aria-pressed="' + (selected ? 'true' : 'false') + '">' +
    labelSwatchHtml(kind, it.name) +
    '<span class="lp-name">' + esc(it.name) + '</span>' +
    (pinned ? '<span class="lp-pin" title="Pinned to top" aria-label="pinned">&#x2022;</span>' : '') +
    '<span class="lp-count">' + it.count + '</span></button>' +
    '<button class="lp-more" onclick="event.stopPropagation();openLabelMenu(\'' + escJsAttr(kind) + '\',\'' + escJsAttr(it.name) + '\',this)"' +
    ' title="Rename, merge, pin or remove this ' + what + '" aria-label="Actions for ' + esc(it.name) + '"' +
    ' aria-haspopup="menu">&#x22EF;</button></div>';
}

// Which rows a section shows: every match while searching; otherwise the first
// `cap` in library order, plus anything selected further down, so a filter in
// effect is never hidden behind "Show N more".
function _labelPanelVisible(items, cap, selected, query, expanded) {
  const q = String(query || '').trim().replace(/^#/, '').toLowerCase();
  if (q) return {rows: items.filter(it => it.name.toLowerCase().includes(q)), hidden: 0};
  if (expanded || items.length <= cap) return {rows: items, hidden: 0, canFold: items.length > cap};
  const rows = items.slice(0, cap);
  items.slice(cap).forEach(it => { if (selected.includes(it.name)) rows.push(it); });
  return {rows, hidden: items.length - rows.length};
}

// Edit labels: the name is a box (Enter or leaving it renames, Esc puts it
// back), ↑/↓ move it (that section becomes My order), × removes it from every
// run. The name travels in data-* attributes; only × splices it into a handler.
function _labelPanelEditRowHtml(kind, it, i, n) {
  const move = (dir, label, glyph, off) => '<button type="button" class="lp-move" data-kind="' + esc(kind) + '"'
    + ' data-name="' + esc(it.name) + '" data-dir="' + dir + '" aria-label="Move ' + esc(it.name) + ' ' + label + '"'
    + ' title="Move ' + label + '"' + (off ? ' disabled' : '')
    + ' onclick="moveLabel(\'' + escJsAttr(kind) + '\',\'' + escJsAttr(it.name) + '\',' + dir + ')">' + glyph + '</button>';
  return '<div class="lp-row lp-row-edit" data-name="' + esc(it.name) + '">'
    + move(-1, 'up', '&#x2191;', i === 0) + move(1, 'down', '&#x2193;', i === n - 1)
    + labelSwatchHtml(kind, it.name)
    + '<input type="text" class="lp-edit-name" data-kind="' + esc(kind) + '" data-name="' + esc(it.name) + '"'
    + ' value="' + esc(it.name) + '" aria-label="Rename ' + esc(it.name) + '" autocomplete="off"'
    + ' onkeydown="labelEditKey(event,this)" onblur="labelEditCommit(this)">'
    + '<span class="lp-count">' + it.count + '</span>'
    + '<button type="button" class="lp-remove" aria-label="Remove ' + esc(it.name) + ' from every run"'
    + ' title="Remove from every run" onclick="removeLabelEverywhere(\'' + escJsAttr(kind) + '\',\''
    + escJsAttr(it.name) + '\')">&times;</button>'
    + '</div>';
}

function _labelSortSelectHtml(kind, mode) {
  return '<select class="lp-sort" aria-label="Sort ' + (kind === 'study' ? 'studies' : 'tags') + '"'
    + ' onchange="setLabelSort(\'' + escJsAttr(kind) + '\',this.value)">'
    + LABEL_SORTS.map(([v, l]) => '<option value="' + v + '"' + (v === mode ? ' selected' : '') + '>'
      + l + '</option>').join('') + '</select>';
}

function _labelPanelSectionHtml(kind, st) {
  const items = kind === 'tag' ? st.tags : st.studies;
  if (st.editing) {
    return items.map((it, i) => _labelPanelEditRowHtml(kind, it, i, items.length)).join('');
  }
  const sel = kind === 'tag' ? st.selTags : (st.selStudy ? [st.selStudy] : []);
  const cap = kind === 'tag' ? LABEL_PANEL_TAGS : LABEL_PANEL_STUDIES;
  const picks = kind === 'study' ? (st.picks || []) : [];
  // A ticked study is never folded away behind "Show N more" either.
  const vis = _labelPanelVisible(items, cap, sel.concat(picks), st.query, st.expanded[kind]);
  let html = '';
  vis.rows.forEach(it => {
    html += _labelPanelRowHtml(kind, it, sel.includes(it.name), st.pinned.includes(kind + ':' + it.name), picks);
  });
  if (vis.hidden > 0) {
    html += '<button class="lp-toggle-more" onclick="toggleLabelPanelMore(\'' + escJsAttr(kind) + '\')">Show ' +
      vis.hidden + ' more</button>';
  } else if (vis.canFold) {
    html += '<button class="lp-toggle-more" onclick="toggleLabelPanelMore(\'' + escJsAttr(kind) + '\')">Show fewer</button>';
  }
  return html;
}

// Under the Studies section: the way into Compare studies once two are ticked.
function _labelPanelCompareHtml(picks) {
  if (picks.length >= 2) {
    return '<button class="lp-cmp-go" onclick="openStudyCompareFromPanel()">Compare studies (' +
      picks.length + ')</button>';
  }
  if (picks.length === 1) return '<div class="lp-hint">Tick another study to compare it with.</div>';
  return '';
}

// A ticked study deleted elsewhere is dropped, never left as an invisible
// pick — but only once the library has loaded, when an empty one means none.
function pruneStudyPicks(picks, known, loaded) {
  if (!loaded) return picks;
  const k = new Set(known);
  return picks.filter(n => k.has(n));
}

// Tick or untick a study for comparison; `el` is the checkbox, whose
// `data-study` names it.
function toggleStudyPick(el) {
  const name = el && el.getAttribute ? el.getAttribute('data-study') : '';
  if (!name) return;
  if (studyPicks.includes(name)) studyPicks = studyPicks.filter(n => n !== name);
  else if (studyPicks.length < STUDY_COMPARE_MAX) studyPicks = studyPicks.concat([name]);
  renderLabelPanel();
}

// Pure: the panel body from a plain state object, so it can be tested alone.
// st = {tags, studies (ordered {kind,name,count}), allCount, selTags, selStudy,
//       query, expanded: {tag, study}, pinned, shownCount, picks}
function labelPanelHtml(st) {
  const q = String(st.query || '').trim();
  const sort = st.sort || {tag: 'runs', study: 'runs'};
  const title = (kind, text) => '<div class="lp-title"><span>' + text + '</span>'
    + _labelSortSelectHtml(kind, sort[kind]) + '</div>';
  let html = '<div class="lp-section">' + title('study', 'Studies');
  if (!st.editing && (!q || 'all runs'.includes(q.toLowerCase()))) {
    html += '<div class="lp-row lp-row-all' + (st.selStudy ? '' : ' is-sel') + '">' +
      '<span class="lp-cmp-slot"></span>' +
      '<button class="lp-pick" onclick="selectStudy(\'\')" title="Show runs from every study"' +
      ' aria-pressed="' + (st.selStudy ? 'false' : 'true') + '">' +
      '<span class="lbl-sw lp-sw-none"></span><span class="lp-name">All runs</span>' +
      '<span class="lp-count">' + st.allCount + '</span></button>' +
      '<span class="lp-more-gap"></span></div>';
  }
  html += _labelPanelSectionHtml('study', st) + (st.editing ? '' : _labelPanelCompareHtml(st.picks || [])) + '</div>';
  if (!st.tags.length && !st.studies.length) {
    html += '<div class="lp-hint">No tags or studies yet. Tick runs and choose ' +
      '<strong>Label…</strong>, or use the <strong>+</strong> beside a run\'s name.</div>';
  } else {
    html += '<div class="lp-section">' + title('tag', 'Tags');
    html += st.tags.length ? _labelPanelSectionHtml('tag', st)
      : '<div class="lp-empty">No tags yet.</div>';
    html += '</div>';
  }
  if (q) {
    const ql = q.replace(/^#/, '').toLowerCase();
    const any = st.tags.concat(st.studies).some(it => it.name.toLowerCase().includes(ql));
    if (!any) html += '<div class="lp-empty">No tag or study matches “' + esc(q) + '”.</div>';
  }
  if (st.tags.length || st.studies.length) {
    html += '<button type="button" class="lp-edit-toggle' + (st.editing ? ' is-on' : '') + '"'
      + ' onclick="toggleLabelEdit()" aria-pressed="' + (st.editing ? 'true' : 'false') + '">'
      + (st.editing ? 'Done' : 'Edit labels') + '</button>';
  }
  if (!st.editing && (st.selStudy || st.selTags.length)) {
    html += '<div class="lp-status"><span>' + esc(labelFilterSummary(st.selStudy, st.selTags, st.shownCount)) +
      '</span> <button class="lp-clear" onclick="clearLabelFilters()">Clear</button></div>';
  }
  return html;
}

// The runs the list would show with one kind of label filter lifted, so each
// row's count is "what you'd get": a tag's count is within the chosen study,
// a study's (and All runs') within the chosen tags.
function _filteredWithoutLabel(kind) {
  const saved = kind === 'tag' ? tagFilters : studyFilters;
  if (kind === 'tag') tagFilters = new Set(); else studyFilters = new Set();
  try { return getFilteredExperiments(); }
  finally { if (kind === 'tag') tagFilters = saved; else studyFilters = saved; }
}

// Every known label of a kind (the loaded runs plus the server's library, so a
// label no listed run carries still shows at 0), counted within `exps`.
function _labelPanelItems(kind, exps) {
  const counts = new Map();
  ((kind === 'tag' ? allKnownTags : allKnownStudies) || []).forEach(k => counts.set(k.name, 0));
  const field = _labelField(kind);
  (allExperiments || []).forEach(e => (e[field] || []).forEach(n => { if (!counts.has(n)) counts.set(n, 0); }));
  labelLibrary(kind, exps).forEach(it => counts.set(it.name, it.count));
  return [...counts].map(([name, count]) => ({kind, name, count}));
}

function renderLabelPanel() {
  const panel = document.getElementById('label-panel');
  if (!panel) return;
  const collapsed = _labelPanelCollapsed();
  panel.classList.toggle('collapsed', collapsed);
  const strip = document.getElementById('label-panel-strip-note');
  const filtered = tagFilters.size > 0 || studyFilters.size > 0;
  const shownCount = getFilteredExperiments().length;
  const selStudy = [...studyFilters][0] || '';
  const selTags = [...tagFilters];
  if (strip) {
    strip.textContent = filtered ? '\u25CF' : '';
    strip.title = filtered ? labelFilterSummary(selStudy, selTags, shownCount) : '';
  }
  if (typeof renderFilterField === 'function') renderFilterField();
  if (collapsed) return;
  const body = document.getElementById('label-panel-body');
  if (!body) return;
  // A name being edited is not repainted under the typing (a live poll
  // re-renders the list); leaving the box commits, and that repaints.
  const active = document.activeElement;
  if (_labelEditMode && active && active.classList && active.classList.contains('lp-edit-name')
      && body.contains(active)) return;
  const pinned = getPinnedLabels();
  const sort = getLabelSort(), order = getLabelOrder();
  studyPicks = pruneStudyPicks(studyPicks, _labelNames('study'), allKnownStudiesLoaded);
  const byStudy = _filteredWithoutLabel('study');
  const all = Array.isArray(allExperiments) ? allExperiments : [];
  const sorted = (kind, exps) => sortLibrary(_labelPanelItems(kind, exps), sort[kind], pinned,
    order[kind], labelRecency(kind, all));
  body.innerHTML = labelPanelHtml({
    tags: sorted('tag', _filteredWithoutLabel('tag')),
    studies: sorted('study', byStudy),
    allCount: byStudy.length, selTags, selStudy, query: _labelPanelQuery,
    expanded: _labelPanelExpanded, pinned, shownCount, picks: studyPicks,
    sort, editing: _labelEditMode,
  });
}

// Leaving a name box in Edit labels: the rename/merge rules of Rename… (an
// existing name merges), except that a near-duplicate is never saved from
// here: it is said, and the name is put back.
async function labelEditCommit(input) {
  const kind = input.dataset.kind, source = input.dataset.name;
  if (input.dataset.busy) return;
  if (input.dataset.skip) { delete input.dataset.skip; input.value = source; return; }
  const typed = String(input.value || '').trim().replace(/^#/, '');
  const plan = labelRenamePlan(source, typed, _labelNames(kind).filter(n => n !== source));
  if (!plan.target) { input.value = source; return; }
  if (plan.merge && plan.target !== typed) {
    input.value = source;
    toast('You already have ' + plan.target + '. Type it exactly to merge ' + source + ' into it.', 'info');
    return;
  }
  input.dataset.busy = '1';
  const ok = await renameOrMergeLabel(kind, source, plan.target);
  delete input.dataset.busy;
  if (!ok) input.value = source;
}

function labelEditKey(ev, input) {
  if (ev.key === 'Enter') { ev.preventDefault(); input.blur(); }
  else if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); input.dataset.skip = '1'; input.blur(); }
}

// ── ⋯ menu: Rename…, Merge into…, Pin to top / Unpin, Remove from all runs ──

let _labelPop = null;

function closeLabelMenu() {
  if (_labelPop) { _labelPop.remove(); _labelPop = null; }
  document.removeEventListener('mousedown', _labelPopOutside, true);
  document.removeEventListener('keydown', _labelPopKey, true);
}

function _labelPopOutside(ev) {
  if (_labelPop && !_labelPop.contains(ev.target) && !(_labelPop._anchor && _labelPop._anchor.contains(ev.target))) {
    closeLabelMenu();
  }
}

function _labelPopKey(ev) {
  if (ev.key === 'Escape' && _labelPop) { ev.preventDefault(); closeLabelMenu(); }
}

function _placeLabelPop(pop, anchor) {
  const r = anchor && anchor.getBoundingClientRect ? anchor.getBoundingClientRect() : null;
  const left = r ? Math.min(r.left, window.innerWidth - pop.offsetWidth - 8) : (window.innerWidth - pop.offsetWidth) / 2;
  const top = r ? (r.bottom + 4 + pop.offsetHeight > window.innerHeight ? r.top - pop.offsetHeight - 4 : r.bottom + 4) : 120;
  pop.style.left = Math.max(8, left) + 'px';
  pop.style.top = Math.max(8, top) + 'px';
}

function _labelNames(kind) {
  const names = new Set();
  ((kind === 'tag' ? allKnownTags : allKnownStudies) || []).forEach(k => names.add(k.name));
  (allExperiments || []).forEach(e => (e[_labelField(kind)] || []).forEach(n => names.add(n)));
  return [...names];
}

function _labelRunCount(kind, name) {
  const known = ((kind === 'tag' ? allKnownTags : allKnownStudies) || []).find(k => k.name === name);
  if (known) return known.count || 0;
  return (allExperiments || []).filter(e => (e[_labelField(kind)] || []).includes(name)).length;
}

function openLabelMenu(kind, name, anchor) {
  closeLabelMenu();
  const pop = document.createElement('div');
  pop.className = 'label-pop';
  pop.setAttribute('role', 'menu');
  pop._anchor = anchor;
  const pinned = getPinnedLabels().includes(kind + ':' + name);
  pop.innerHTML =
    '<div class="label-pop-title">' + labelSwatchHtml(kind, name) + '<span>' + esc(name) + '</span></div>' +
    '<button class="label-pop-item" role="menuitem" data-act="rename">Rename…</button>' +
    '<button class="label-pop-item" role="menuitem" data-act="merge">Merge into…</button>' +
    '<button class="label-pop-item" role="menuitem" data-act="pin">' + (pinned ? 'Unpin' : 'Pin to top') + '</button>' +
    '<button class="label-pop-item is-danger" role="menuitem" data-act="remove">Remove from all runs</button>';
  document.body.appendChild(pop);
  _labelPop = pop;
  _placeLabelPop(pop, anchor);
  pop.querySelectorAll('.label-pop-item').forEach(b => {
    b.onclick = () => {
      const act = b.getAttribute('data-act');
      if (act === 'rename' || act === 'merge') _openLabelRename(kind, name, anchor, act);
      else if (act === 'pin') { closeLabelMenu(); toggleLabelPin(kind, name); }
      else { closeLabelMenu(); removeLabelEverywhere(kind, name); }
    };
  });
  const first = pop.querySelector('.label-pop-item');
  if (first) first.focus();
  pop.addEventListener('keydown', ev => {
    if (ev.key !== 'ArrowDown' && ev.key !== 'ArrowUp') return;
    ev.preventDefault();
    const items = [...pop.querySelectorAll('.label-pop-item')];
    const i = items.indexOf(document.activeElement);
    const next = ev.key === 'ArrowDown' ? (i + 1) % items.length : (i - 1 + items.length) % items.length;
    items[next].focus();
  });
  setTimeout(() => {
    document.addEventListener('mousedown', _labelPopOutside, true);
    document.addEventListener('keydown', _labelPopKey, true);
  }, 0);
}

function toggleLabelPin(kind, name) {
  const key = kind + ':' + name;
  const pins = getPinnedLabels();
  setPinnedLabels(pins.includes(key) ? pins.filter(p => p !== key) : pins.concat([key]));
  renderLabelPanel();
}

// What saving a typed name does: rename to a new name, or merge into the label
// of that kind it equals or near-duplicates (case, spaces, - _ .). target ''
// means there is nothing to save.
function labelRenamePlan(source, typed, existing) {
  const t = String(typed || '').trim().replace(/^#/, '');
  if (!t || t === source) return {target: '', merge: false, label: 'Rename'};
  const others = (existing || []).filter(e => e !== source);
  const hit = others.includes(t) ? t : findNearDuplicate(t, others);
  if (hit) return {target: hit, merge: true, label: 'Merge into ' + hit};
  return {target: t, merge: false, label: 'Rename'};
}

const _LABEL_CONFIG_NAMES = {primary_metric: 'primary metric', reference_run: 'reference run'};

// A study merge where both had a primary metric or reference run keeps the
// target's (`config_kept_target`); the source's is dropped, and the toast says so.
function labelMergeToast(merged, source, target, res) {
  const runs = (res && res.runs) || 0, trashed = (res && res.trashed) || 0;
  const kept = ((res && res.config_kept_target) || []).map(k => _LABEL_CONFIG_NAMES[k] || k);
  return (merged ? 'Merged ' + source + ' into ' : 'Renamed ' + source + ' to ') + target +
    ' (' + runs + ' run' + (runs === 1 ? '' : 's') + (trashed > 0 ? ' and ' + trashed + ' in trash' : '') + ')' +
    (kept.length ? '. Kept ' + target + "'s " + kept.join(' and ') + '; ' + source + "'s " +
      (kept.length === 1 ? 'was' : 'were') + ' dropped' : '');
}

// The confirm counts live runs, so the toast does too; trashed runs that lost
// the label are said apart.
function labelRemoveToast(name, res) {
  const runs = (res && res.runs) || 0, trashed = (res && res.trashed) || 0;
  return 'Removed ' + name + ' from ' + runs + ' run' + (runs === 1 ? '' : 's') +
    (trashed > 0 ? ' and ' + trashed + ' in trash' : '');
}

// Rename… and Merge into… share one small form under the ⋯: a name box, the
// other labels of the kind to pick from, and a button that says what Enter
// will do. Typing a name that already exists turns the rename into a merge.
function _openLabelRename(kind, source, anchor, mode) {
  closeLabelMenu();
  const what = kind === 'study' ? 'study' : 'tag';
  const others = _labelNames(kind).filter(n => n !== source);
  const pop = document.createElement('div');
  pop.className = 'label-pop label-pop-form';
  pop.setAttribute('role', 'dialog');
  pop._anchor = anchor;
  pop.innerHTML =
    '<div class="label-pop-title">' + (mode === 'merge' ? 'Merge ' : 'Rename ') + labelSwatchHtml(kind, source) +
    '<span>' + esc(source) + '</span>' + (mode === 'merge' ? ' into' : '') + '</div>' +
    '<input type="text" class="label-pop-input" autocomplete="off" aria-label="' +
    (mode === 'merge' ? 'Merge into ' + what : 'New ' + what + ' name') + '"' +
    ' placeholder="' + (mode === 'merge' ? 'Find a ' + what + '…' : 'New name') + '">' +
    '<div class="label-pop-note"></div>' +
    '<div class="label-pop-list"></div>' +
    '<div class="label-pop-actions"><button class="label-pop-cancel">Cancel</button>' +
    '<button class="label-pop-save primary" disabled>Rename</button></div>';
  document.body.appendChild(pop);
  _labelPop = pop;
  const input = pop.querySelector('.label-pop-input');
  const note = pop.querySelector('.label-pop-note');
  const list = pop.querySelector('.label-pop-list');
  const save = pop.querySelector('.label-pop-save');
  let forceNew = false;
  let plan = {target: '', merge: false};
  const paint = () => {
    const typed = input.value.trim().replace(/^#/, '');
    plan = labelRenamePlan(source, typed, others);
    if (forceNew && plan.merge && plan.target !== typed) plan = {target: typed, merge: false, label: 'Rename'};
    if (mode === 'merge' && !plan.merge) plan = {target: '', merge: false, label: 'Merge'};
    save.textContent = plan.target ? plan.label : (mode === 'merge' ? 'Merge' : 'Rename');
    save.disabled = !plan.target;
    note.innerHTML = '';
    if (mode === 'rename' && plan.merge && plan.target !== typed) {
      note.innerHTML = 'You already have <strong>' + esc(plan.target) + '</strong>. ' +
        '<button class="label-pop-link">Rename to “' + esc(typed) + '” anyway</button>';
      note.querySelector('.label-pop-link').onclick = () => { forceNew = true; paint(); input.focus(); };
    } else if (plan.merge) {
      note.textContent = 'Every run with ' + source + ' gets ' + plan.target + ' instead.';
    }
    const q = typed.toLowerCase();
    const hits = others.filter(n => !q || n.toLowerCase().includes(q))
      .sort((a, b) => _labelRunCount(kind, b) - _labelRunCount(kind, a)).slice(0, 8);
    list.innerHTML = mode === 'merge' ? hits.map(n =>
      '<button class="label-pop-pick' + (plan.target === n ? ' is-sel' : '') + '" data-name="' + esc(n) + '">' +
      labelSwatchHtml(kind, n) + '<span class="lp-name">' + esc(n) + '</span>' +
      '<span class="lp-count">' + _labelRunCount(kind, n) + '</span></button>').join('') : '';
    list.querySelectorAll('.label-pop-pick').forEach(b => {
      b.onclick = () => { input.value = b.getAttribute('data-name'); forceNew = false; paint(); input.focus(); };
    });
    _placeLabelPop(pop, anchor);
  };
  const submit = async () => {
    // Enter while the first save is in flight must not post it again.
    if (!plan.target || save.disabled) return;
    save.disabled = true;
    const ok = await renameOrMergeLabel(kind, source, plan.target);
    if (ok) closeLabelMenu(); else save.disabled = false;
  };
  if (mode === 'rename') { input.value = source; }
  input.oninput = () => { forceNew = false; paint(); };
  input.onkeydown = ev => {
    if (ev.key === 'Enter') { ev.preventDefault(); submit(); }
  };
  save.onclick = submit;
  pop.querySelector('.label-pop-cancel').onclick = closeLabelMenu;
  paint();
  input.focus();
  input.select();
  setTimeout(() => {
    document.addEventListener('mousedown', _labelPopOutside, true);
    document.addEventListener('keydown', _labelPopKey, true);
  }, 0);
}

async function _reloadLabels(kind) {
  await (kind === 'tag' ? loadAllTags() : loadAllStudies());
  await loadExperiments();
  loadTodos(); loadCommands();
}

// One request rewrites every run (trashed included) and the todo/command
// references; the old loop sent one /edit-tag per run and could leave a run
// carrying the same tag twice. Returns true when it saved.
async function renameOrMergeLabel(kind, source, target) {
  const merged = _labelNames(kind).includes(target);
  const res = await postApi('/api/merge-label', {kind, source, target});
  if (!res || res.error || !res.ok) {
    toast('Could not ' + (merged ? 'merge ' : 'rename ') + source + ': ' + ((res && res.error) || 'no response'), 'error');
    return false;
  }
  followLabelRename(kind, source, target);
  await _reloadLabels(kind);
  toast(labelMergeToast(merged, source, target, res), 'ok');
  return true;
}

async function removeLabelEverywhere(kind, name) {
  const count = _labelRunCount(kind, name);
  const what = kind === 'study' ? 'study' : 'tag';
  if (!confirm('Remove the ' + what + ' "' + name + '" from ' + count + ' run' + (count === 1 ? '' : 's') +
               '? This cannot be undone.')) return;
  const res = kind === 'study'
    ? await postApi('/api/studies/delete', {name})
    : await postApi('/api/delete-tag-global', {tag: name});
  if (!res || res.error || !res.ok) {
    toast('Could not remove ' + name + ': ' + ((res && res.error) || 'no response'), 'error');
    return;
  }
  followLabelRename(kind, name, '');
  await _reloadLabels(kind);
  toast(labelRemoveToast(name, res), 'ok');
}

// ── The labelling box ───────────────────────────────────────────────────────
// One box for tags and studies, for one run or many: + label on a row, Label…
// in a selection bar, or the L key. Each row is a tri-state box over the runs
// (✓ all have it, – some, empty none) and a click saves at once. It replaced
// two bulk boxes (Tag…, Add to study…) that only added, never showed which
// runs already had a label, and made "final" beside "Final" without a word.

let _labelBox = null;

// The run objects for *ids*: the loaded list, else the open run's detail (a
// deep link to a run older than the loaded pages).
function _labelBoxRuns(ids) {
  const byId = new Map((allExperiments || []).map(e => [e.id, e]));
  return (ids || []).map(id => byId.get(id) ||
    (_detailExp && _detailExp.id === id ? _detailExp : null)).filter(Boolean);
}

function _labelBoxTyped(query) { return String(query || '').trim().replace(/^#/, ''); }

// The existing label the typed text *is*, of either kind: the exact name, else
// the same name by another spelling (case, spaces, - _ .). -1 otherwise. Only
// these may sit first under Enter: a prefix match ("lr" → lr-sweep) promoted
// here once made Enter label the runs with a different, existing label.
function _labelBoxClosest(typed, items) {
  if (!typed) return -1;
  const key = labelNormKey(typed);
  let i = items.findIndex(it => it.name === typed);
  if (i < 0) i = items.findIndex(it => labelNormKey(it.name) === key);
  return i;
}

// Where the highlight starts after typing: on the label the text names (exact
// or another spelling), else on the first "+ New" item, else the first row.
function labelBoxStartHi(query, rows, items) {
  const typed = _labelBoxTyped(query);
  const top = rows[0];
  if (typed && top && (top.near || top.name === typed)) return 0;
  const n = items.findIndex(it => it.type === 'new');
  return n >= 0 ? n : 0;
}

// Pure over the globals it reads: the rows for *query*, both kinds, each with
// its tri-state over *ids*. The closest match (of either kind) is first and
// flagged `near` when it is another spelling; then tags, then studies, pinned
// then most used. At most LABEL_BOX_MAX_ROWS, and a long tag list never
// crowds the studies out (each kind keeps at least half when both overflow).
function labelBoxRows(query, ids) {
  const runs = _labelBoxRuns(ids);
  const pinned = getPinnedLabels();
  const typed = _labelBoxTyped(query);
  const low = typed.toLowerCase(), key = labelNormKey(typed);
  const hit = it => !typed || it.name.toLowerCase().includes(low) || (key && labelNormKey(it.name).includes(key));
  const tags = orderLibrary(_labelPanelItems('tag', allExperiments).filter(hit), pinned);
  const studies = orderLibrary(_labelPanelItems('study', allExperiments).filter(hit), pinned);
  const all = tags.concat(studies);
  const ci = _labelBoxClosest(typed, all);
  const top = ci >= 0 ? all[ci] : null;
  const half = Math.floor(LABEL_BOX_MAX_ROWS / 2);
  const sTake = Math.min(studies.length, Math.max(LABEL_BOX_MAX_ROWS - tags.length, half));
  const tTake = Math.min(tags.length, LABEL_BOX_MAX_ROWS - sTake);
  let picked = tags.slice(0, tTake).concat(studies.slice(0, sTake));
  if (top) {
    picked = picked.filter(it => it !== top);
    if (picked.length >= LABEL_BOX_MAX_ROWS) picked.pop();
    picked.unshift(top);
  }
  return picked.map(it => ({
    kind: it.kind, name: it.name, tri: labelTriState(runs, it.kind, it.name),
    near: it === top && it.name !== typed,
  }));
}

// What the typed name offers per kind: null when there is nothing to create
// (empty, or a label of that kind already has exactly that name), otherwise
// {near}: the existing label of *that kind* it duplicates by spelling, or null.
function labelBoxNewOptions(query) {
  const typed = _labelBoxTyped(query);
  const one = kind => {
    if (!typed) return null;
    const names = _labelNames(kind);
    if (names.includes(typed)) return null;
    return {near: findNearDuplicate(typed, names)};
  };
  return {typed, tag: one('tag'), study: one('study')};
}

function labelToggleToast(added, name, n, already) {
  const runs = n + ' run' + (n === 1 ? '' : 's');
  let msg = added ? 'Added ' + name + ' to ' + runs : 'Removed ' + name + ' from ' + runs;
  if (added && already > 0) msg += ' (' + already + ' already had it)';
  return msg;
}

// Empty or – → every run gets it; ✓ → every run loses it. Saves at once,
// updates the loaded rows in place and repaints without the loader. A failed
// request changes nothing on screen. Returns true when it saved.
async function applyLabelToggle(kind, name, ids) {
  const runs = _labelBoxRuns(ids);
  const remove = labelTriState(runs, kind, name).state === 'all';
  const res = remove
    ? await postApi('/api/bulk-remove-label', {kind, name, ids})
    : kind === 'study'
      ? await postApi('/api/bulk-add-to-study', {study: name, ids})
      : await postApi('/api/bulk-tag', {tag: name, ids});
  if (!res || res.error || !res.ok) {
    toast('Could not ' + (remove ? 'remove ' : 'add ') + name + ': ' + ((res && res.error) || 'no response'), 'error');
    return false;
  }
  const field = _labelField(kind);
  const idSet = new Set(ids);
  const touched = new Set(runs);
  (allExperiments || []).forEach(e => { if (idSet.has(e.id)) touched.add(e); });
  touched.forEach(e => {
    const cur = (e[field] || []).filter(n => n !== name);
    e[field] = remove ? cur : (e[field] || []).includes(name) ? e[field] : cur.concat([name]);
  });
  rerender();
  _labelBoxPaint();
  toast(remove ? labelToggleToast(false, name, res.removed || 0)
    : labelToggleToast(true, name, res.added || 0, res.already || 0), 'ok');
  const open = _openRunId();
  if (open && idSet.has(open)) refreshDetail(open);
  await (kind === 'tag' ? loadAllTags() : loadAllStudies());
  renderLabelPanel();
  _labelBoxPaint();
  return true;
}

function closeLabelBox() {
  if (_labelBox) { _labelBox.el.remove(); _labelBox = null; }
  document.removeEventListener('mousedown', _labelBoxOutside, true);
  document.removeEventListener('keydown', _labelBoxEsc, true);
}

function _labelBoxOutside(ev) {
  const b = _labelBox;
  if (b && !b.el.contains(ev.target) && !(b.anchor && b.anchor.contains && b.anchor.contains(ev.target))) {
    closeLabelBox();
  }
}

function _labelBoxEsc(ev) {
  if (ev.key === 'Escape' && _labelBox) { ev.preventDefault(); ev.stopPropagation(); closeLabelBox(); }
}

function _labelBoxTriHtml(tri) {
  const mark = tri.state === 'all' ? '&#x2713;' : tri.state === 'some' ? '&#x2013;' : '';
  return '<span class="lb-tri is-' + tri.state + '" aria-hidden="true">' + mark + '</span>';
}

// The rows and "+ New" items the arrow keys walk, in screen order.
function _labelBoxItems(rows, opts) {
  const items = rows.map(r => ({type: 'row', kind: r.kind, name: r.name, row: r}));
  ['tag', 'study'].forEach(kind => {
    if (opts[kind] && !opts[kind].near) items.push({type: 'new', kind, name: opts.typed});
  });
  return items;
}

// The Enter hint only while Enter would act on that row (the highlight is
// still on the first row), and in the words of what it does: Enter toggles,
// so on a label every run already has it removes it.
function _labelBoxNearHtml(kind, near, typed, first, hi) {
  const what = kind === 'study' ? 'study' : 'tag';
  return '<div class="lb-near" role="note">You already have the ' + what + ' ' +
    labelSwatchHtml(kind, near) + '<strong>' + esc(near) + '</strong> (' + _labelRunCount(kind, near) + ' run' +
    (_labelRunCount(kind, near) === 1 ? '' : 's') + ').' +
    (hi === 0 && first && first.kind === kind && first.name === near
      ? (first.tri && first.tri.state === 'all' ? ' Enter removes it from these runs ·' : ' Enter adds it ·')
      : '') +
    ' <button class="label-pop-link" data-create="' + esc(kind) + '">create ' + what +
    ' “' + esc(typed) + '” anyway</button></div>';
}

function _labelBoxPaint() {
  const b = _labelBox;
  if (!b) return;
  const rows = labelBoxRows(b.input.value, b.ids);
  const opts = labelBoxNewOptions(b.input.value);
  // A save reorders the rows (counts change); the highlight stays on its label.
  const was = b.items && b.items[b.hi];
  b.items = _labelBoxItems(rows, opts);
  if (!was) b.hi = labelBoxStartHi(b.input.value, rows, b.items);
  else {
    const i = b.items.findIndex(it => it.kind === was.kind && it.name === was.name);
    if (i >= 0) b.hi = i;
  }
  if (b.hi >= b.items.length) b.hi = b.items.length - 1;
  if (b.hi < 0 && b.items.length) b.hi = 0;
  let html = '', kind = '';
  const n = (b.ids || []).length;
  rows.forEach((r, i) => {
    if (r.kind !== kind) {
      kind = r.kind;
      html += '<div class="lb-head">' + (kind === 'study' ? 'Studies' : 'Tags') + '</div>';
    }
    html += '<div class="lb-row' + (i === b.hi ? ' is-hi' : '') + '" data-i="' + i + '" role="checkbox"' +
      ' aria-checked="' + (r.tri.state === 'all' ? 'true' : r.tri.state === 'some' ? 'mixed' : 'false') + '"' +
      ' title="' + esc(r.tri.state === 'all' ? 'Remove from ' + (n === 1 ? 'this run' : 'all ' + n + ' runs')
        : 'Add to ' + (n === 1 ? 'this run' : 'all ' + n + ' runs')) + '">' +
      _labelBoxTriHtml(r.tri) + labelSwatchHtml(r.kind, r.name) +
      '<span class="lp-name">' + esc(r.name) + '</span>' +
      '<span class="lp-count">' + r.tri.n + ' of ' + r.tri.of + '</span></div>';
  });
  if (!rows.length && !opts.typed) html += '<div class="lb-empty">No tags or studies yet. Type a name to create one.</div>';
  const first = rows[0];
  let news = '';
  ['tag', 'study'].forEach(k => {
    const o = opts[k];
    if (!o) return;
    if (o.near) { html += _labelBoxNearHtml(k, o.near, opts.typed, first, b.hi); return; }
    const i = b.items.findIndex(it => it.type === 'new' && it.kind === k);
    news += '<div class="lb-row lb-new' + (i === b.hi ? ' is-hi' : '') + '" data-i="' + i + '" role="button">' +
      '+ New ' + (k === 'study' ? 'study' : 'tag') + ' “' + esc(opts.typed) + '”</div>';
  });
  if (news) html += '<div class="lb-news">' + news + '</div>';
  b.list.innerHTML = html;
  const hiEl = b.list.querySelector('.lb-row.is-hi');
  if (hiEl && hiEl.scrollIntoView) hiEl.scrollIntoView({block: 'nearest'});
}

async function _labelBoxActivate(i) {
  const b = _labelBox;
  if (!b || b.busy || !b.items || !b.items[i]) return;
  b.hi = i;
  b.busy = true;
  try { await applyLabelToggle(b.items[i].kind, b.items[i].name, b.ids); }
  finally { if (_labelBox === b) { b.busy = false; _labelBoxPaint(); b.input.focus(); } }
}

async function _labelBoxCreate(kind) {
  const b = _labelBox;
  if (!b || b.busy) return;
  const typed = _labelBoxTyped(b.input.value);
  if (!typed) return;
  b.busy = true;
  try { await applyLabelToggle(kind, typed, b.ids); }
  finally { if (_labelBox === b) { b.busy = false; _labelBoxPaint(); b.input.focus(); } }
}

function _labelBoxKeydown(ev) {
  const b = _labelBox;
  if (!b) return;
  const len = (b.items || []).length;
  if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
    ev.preventDefault();
    if (!len) return;
    b.hi = ev.key === 'ArrowDown' ? (b.hi + 1) % len : (b.hi - 1 + len) % len;
    b.navigated = true;
    _labelBoxPaint();
  } else if (ev.key === 'Enter' || (ev.key === ' ' && (b.navigated || !b.input.value))) {
    // A space types a space in a name ("siteB model comparison") unless the
    // arrows have moved the highlight since the last keystroke.
    ev.preventDefault();
    if (b.hi >= 0) _labelBoxActivate(b.hi);
  }
}

// ids: the runs to label; anchor: the element the box opens under (null
// centres it near the top).
function openLabelBox(ids, anchor) {
  closeLabelBox();
  closeLabelMenu();
  const list = [...new Set(ids || [])];
  if (!list.length) { toast('Tick some runs first.'); return; }
  const n = list.length;
  const el = document.createElement('div');
  el.className = 'label-pop label-box';
  el.setAttribute('role', 'dialog');
  el.setAttribute('aria-label', 'Label ' + n + ' run' + (n === 1 ? '' : 's'));
  el.innerHTML =
    '<div class="label-pop-title">Label ' + (n === 1 ? 'this run' : n + ' runs') + '</div>' +
    '<input type="text" class="label-pop-input" autocomplete="off" spellcheck="false"' +
    ' aria-label="Find or create a tag or study" placeholder="Find or create a tag or study">' +
    '<div class="lb-list"></div>';
  document.body.appendChild(el);
  const input = el.querySelector('.label-pop-input');
  _labelBox = {el, ids: list, anchor, input, list: el.querySelector('.lb-list'), hi: 0, items: [],
    busy: false, navigated: false};
  input.oninput = () => {
    if (_labelBox) { _labelBox.hi = 0; _labelBox.items = []; _labelBox.navigated = false; }
    _labelBoxPaint();
  };
  input.onkeydown = _labelBoxKeydown;
  // Clicks keep the focus in the text box, so typing carries on after one.
  el.addEventListener('mousedown', ev => { if (ev.target !== input) ev.preventDefault(); });
  el.addEventListener('click', ev => {
    const create = ev.target.closest('[data-create]');
    if (create) { _labelBoxCreate(create.getAttribute('data-create')); return; }
    const row = ev.target.closest('.lb-row');
    if (row) _labelBoxActivate(Number(row.getAttribute('data-i')));
  });
  _labelBoxPaint();
  _placeLabelPop(el, anchor);
  input.focus();
  setTimeout(() => {
    document.addEventListener('mousedown', _labelBoxOutside, true);
    document.addEventListener('keydown', _labelBoxEsc, true);
  }, 0);
}

// The run page's label area.
function _labelBoxRunAnchor() {
  return document.getElementById('detail-labels-area');
}

// The L key: the ticked runs if any, else the run open on its page, else
// nothing. Returns true when it opened the box.
function openLabelBoxFromKey() {
  if (selectedIds.size) {
    const btn = [...document.querySelectorAll('.label-box-btn')].find(b => b.offsetParent !== null) || null;
    openLabelBox([...selectedIds], btn);
    return true;
  }
  const open = _openRunId();
  if (open) { openLabelBox([open], _labelBoxRunAnchor()); return true; }
  return false;
}

// ── The study header ────────────────────────────────────────────────────────
// What a selected study is, in one line. `studyExps` is every loaded run in the
// study before the tag, search, date and failed filters; `shownCount` is what
// the list shows, so a narrowed list says "showing N" without the header
// pretending the study shrank. Pure: the varying keys come from
// paramColCandidates (the table's own scan), user params only.
const STUDY_HEADER_SETTINGS = 3;
const STUDY_SEED_RE = /(^|_)seed$|^rng$/i;

function studySummary(studyExps, shownCount, name) {
  const exps = Array.isArray(studyExps) ? studyExps : [];
  const total = exps.length;
  const plural = (n, w) => n + ' ' + w + (n === 1 ? '' : 's');
  const fmt = v => (v !== null && typeof v === 'object') ? JSON.stringify(v)
    : String(v);
  const parts = [plural(total, 'run')];
  if (shownCount < total) parts.push('showing ' + shownCount);
  // Scripts by file name, as the table's script groups name them.
  const scriptOf = e => (e.script ? pathBase(e.script) : '');
  const scripts = [...new Set(exps.map(scriptOf).filter(Boolean))];
  if (scripts.length) {
    parts.push(scripts.slice(0, 2).join(', ') + (scripts.length > 2 ? ' +' + (scripts.length - 2) : ''));
  }
  const has = (e, key) => e.params && e.params[key] != null;
  // A setting is judged over the runs of the scripts that have it: in a study
  // of train.py and calibrate.py, train.py's `epochs 10` is a constant, not a
  // range, because calibrate.py has no epochs. Within those scripts a run
  // without it still counts ("k 1 or unset").
  const judge = key => {
    const withKey = new Set(exps.filter(e => has(e, key)).map(scriptOf));
    const scope = exps.filter(e => withKey.has(scriptOf(e)));
    const v = scope.filter(e => has(e, key)).map(e => e.params[key]);
    const distinct = new Set(v.map(fmt));
    return {v, distinct, unset: v.length < scope.length,
            varies: distinct.size > 1 || v.length < scope.length};
  };
  const cands = paramColCandidates(exps).map(c => Object.assign({}, c, judge(c.key)))
    .filter(c => c.v.length);
  const seed = cands.find(c => STUDY_SEED_RE.test(c.key));
  const rest = cands.filter(c => !STUDY_SEED_RE.test(c.key));
  rest.filter(c => !c.varies).slice(0, STUDY_HEADER_SETTINGS).forEach(c => {
    parts.push(c.key + ' ' + fmt(c.v[0]));
  });
  const varying = [];
  if (seed) varying.push(plural(seed.distinct.size, 'seed'));
  for (const c of rest.filter(c => c.varies)) {
    const nums = c.v.every(x => typeof x === 'number' && isFinite(x));
    if (c.distinct.size === 1) varying.push(c.key + ' ' + fmt(c.v[0]) + ' or unset');
    else varying.push(nums ? c.key + ' ' + Math.min(...c.v) + '\u2013' + Math.max(...c.v)
      : c.key + ': ' + c.distinct.size + ' values');
  }
  const seedKey = seed && seed.key;
  // Seeds are listed last: the swept setting reads first.
  const seedPart = seedKey ? varying.shift() : null;
  varying.splice(seedKey ? STUDY_HEADER_SETTINGS - 1 : STUDY_HEADER_SETTINGS);
  if (seedPart) varying.push(seedPart);
  parts.push(...varying);
  const failed = exps.filter(e => e.status === 'failed').length;
  if (failed) parts.push(failed + ' failed');
  return {title: name || '', parts};
}

// Above the table while a study is selected; empty otherwise. It says what the
// study is; Analyze and Compare… in the group bar act on the runs showing.
function renderStudyHeader() {
  const el = document.getElementById('study-header');
  if (!el) return;
  const name = [...studyFilters][0];
  if (!name) { el.style.display = 'none'; el.innerHTML = ''; return; }
  const inStudy = (Array.isArray(allExperiments) ? allExperiments : [])
    .filter(e => labelFilterMatch(e, new Set(), studyFilters));
  const s = studySummary(inStudy, getFilteredExperiments().length, name);
  el.style.display = '';
  el.innerHTML = '<div class="sh-main"><div class="sh-title">' + labelSwatchHtml('study', name)
    + '<span>' + esc(name) + '</span></div>'
    + '<div class="sh-parts">' + esc(s.parts.join(' \u00b7 ')) + '</div></div>';
}
