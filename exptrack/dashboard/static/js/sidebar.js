

// ── Sidebar ──────────────────────────────────────────────────────────────────
// Honour the collapsed/open state toggleSidebar() persists. Without this the
// write was dead: the sidebar always booted collapsed regardless of how the
// user last left it. Absent/unknown value keeps the collapsed default, which
// is also what the markup ships with (`#exp-sidebar.collapsed`) so a first
// visit never flashes an open rail before this runs.
//
// Storage goes through `_storageGet`/`_storageSet` rather than `localStorage`
// directly: in a private window, with site data blocked, or during a
// thumbnail capture, the accessor itself *throws*. This is the first call in
// init.js, so a raw read took the whole boot sequence down with it — no
// table, no rail, no error. The helpers swallow that and return '', which
// lands on the collapsed default.
const _SIDEBAR_KEY = 'exptrack-sidebar';

function restoreSidebarState() {
  const sb = document.getElementById('exp-sidebar');
  if (!sb) return;
  sb.classList.toggle('collapsed', _storageGet(_SIDEBAR_KEY) !== 'open');
}

function toggleSidebar() {
  const sb = document.getElementById('exp-sidebar');
  if (!sb) return;
  sb.classList.toggle('collapsed');
  _storageSet(_SIDEBAR_KEY, sb.classList.contains('collapsed') ? 'collapsed' : 'open');
  if (!sb.classList.contains('collapsed')) _revealOpenRun();
  const countEl = document.getElementById('sidebar-count');
  if (countEl) countEl.textContent = allExperiments.length + ' exp';
}

function renderStatusChips() {
  const el = document.getElementById('status-chips');
  if (!el) return;
  const chips = [
    {label: 'All', val: ''},
    {label: 'Done', val: 'done'},
    {label: 'Failed', val: 'failed'},
    {label: 'Running', val: 'running'}
  ];
  el.innerHTML = chips.map(c =>
    '<button class="' + (currentFilter===c.val?'active':'') + '" onclick="filterExps(\'' + c.val + '\')">' + c.label + '</button>'
  ).join('');
}

// The rail lists the *same* set as the table, date range included — so a
// project filtered to 7d on the main page showed only 7d of runs in the rail,
// with the control that did it two views away. One filter, reachable from
// either surface: these chips drive the same `setDateRange`, and the group bar
// and the rail stay in step because both re-render from it.
function renderRangeChips() {
  const el = document.getElementById('sidebar-range-chips');
  if (!el) return;
  const chips = [
    {label: 'All time', val: ''},
    {label: 'Today', val: 'today'},
    {label: 'Yesterday', val: 'yesterday'},
    {label: '7d', val: '7d'},
    {label: '30d', val: '30d'},
  ];
  const key = _rangeKey(dateRange);
  el.innerHTML = chips.map(c =>
    '<button class="' + (key === c.val ? 'active' : '') + '" data-range="'
    + c.val + '" onclick="setDateRange(\'' + c.val + '\')">' + c.label + '</button>'
  ).join('')
    + '<button class="' + (key === 'custom' ? 'active' : '') + '" data-range="custom"'
    + ' onclick="openCustomRange(this)" title="Pick the days to show">'
    + esc(key === 'custom' ? customRangeLabel(dateRange) : 'Custom…') + '</button>';
}

// ── The open run in the rail ─────────────────────────────────────────────────
// The run on screen, or '' when the canvas holds anything else. Everything the
// rail does about "the open run" — the mark, the pin, the compare buttons —
// keys on this rather than `currentDetailId`, which stays set under Compare,
// the matrix and Trash and would mark (or compare against) a run nobody is
// looking at.
// Set by refreshDetail once a run's data has loaded under its full id. Until
// then the "open run" may be a `#run=<prefix>` or an id that turns out not to
// exist, and comparing against it would fail.
let _detailLoadedId = '';
function _openRunId() {
  const el = document.getElementById('detail-view');
  if (!currentDetailId || currentDetailId !== _detailLoadedId) return '';
  if (!el || el.style.display === 'none') return '';
  if (document.body.classList.contains('sessions-active') ||
      document.body.classList.contains('trash-active')) return '';
  return currentDetailId;
}

// The open run always has a card: when the rail's filters hide it but it is
// loaded, it is pinned above the list. Not loaded at all (a deep link to an old
// run) pins nothing — Tools → "Compare with other runs…" still finds it.
function _railWithOpenRun(filtered, all, openId) {
  if (!openId || filtered.some(e => e.id === openId)) return {list: filtered, pinned: null};
  return {list: filtered, pinned: all.find(e => e.id === openId) || null};
}

// What "Compare with open run" compares: the open run first, then the ticked
// runs, once each. The tick set itself is never changed — it belongs to the
// table and rail (dashboard-views.md).
function _openRunCompareTargets(openId, selected) {
  if (!openId) return [];
  return [openId, ...[...selected].filter(id => id !== openId)];
}

// Names put the setting that tells runs apart at the end, which a one-line
// ellipsis cut first; let them wrap, preferably at the `_` between parts.
function _wrapNameHtml(name) {
  return esc(name).replace(/_/g, '_<wbr>');
}

// Scrolls the open run's card into view — on entering a run and on opening the
// rail, never on a poll or a repaint, so the reader's scroll stays theirs.
function _revealOpenRun() {
  const card = document.querySelector('#exp-list .exp-card.active');
  if (card && card.scrollIntoView) card.scrollIntoView({block: 'nearest'});
}

async function compareWithOpenRun(id) {
  const open = _openRunId();
  if (!open) { owlSay('Open a run first, then compare it with this one.'); return; }
  await compareRuns([open, id], 'run');
}

function _renderExpCard(e, openId) {
  const isOpen = !!openId && openId === e.id;
  const active = isOpen ? ' active' : '';
  const statusCls = 'status-' + e.status;
  const isSelected = selectedIds.has(e.id);
  const id = escJsAttr(e.id);
  const cbHtml = '<label style="display:inline-flex;align-items:center;cursor:pointer;padding:2px" onclick="event.stopPropagation()"><input type="checkbox" class="exp-card-cb" ' + (isSelected?'checked':'') +
    ' onclick="toggleSelection(\'' + id + '\')" title="Select"></label>';
  const tagsHtml = (e.tags||[]).length ? '<div class="exp-card-tags">' + (e.tags||[]).map(t=>'<span class="tag">#'+esc(t)+'</span>').join('') + '</div>' : '';
  const cardStudiesHtml = (e.studies||[]).length ? '<div class="exp-card-tags">' + (e.studies||[]).map(g=>'<span class="tag" style="background:rgba(44,90,160,0.1);color:var(--blue)">'+esc(g)+'</span>').join('') + '</div>' : '';
  const cardHl = getHighlightStudy(e);
  const cardHlStyle = cardHl ? ' style="border-left:3px solid ' + cardHl.border + ';background:' + cardHl.bg + '"' : '';
  // The open run's card marks it; clicking it brings it into view rather than
  // closing the run (that toggle surprised once the card is ringed and pinned).
  const open = isOpen ? '_revealOpenRun()' : 'showDetail(\'' + id + '\')';
  const nameClick = isOpen ? '_revealOpenRun()' : 'onRowClick(\'' + id + '\')';
  const cmp = openId && !isOpen
    ? '<button class="exp-card-cmp" onclick="event.stopPropagation();compareWithOpenRun(\'' + id + '\')"'
      + ' title="Compare this run with the one you have open">Compare</button>'
    : '';
  return '<div class="exp-card' + active + '"' + cardHlStyle + ' onclick="' + open + '">' +
    '<div class="exp-card-row1">' + cbHtml +
    '<span class="status-dot ' + statusCls + '" title="' + esc(e.status || '') + '"></span>' +
    '<span class="exp-card-name" data-rename-slot="' + esc(e.id) + '" title="' + esc(e.name) + '" onclick="event.stopPropagation();' + nameClick + '" ondblclick="event.stopPropagation();cancelRowClick();startInlineRename(\'' + id + '\',this)">' + _wrapNameHtml(e.name) + '</span>' +
    cmp + '</div>' +
    '<div class="exp-card-meta">' +
      esc(e.git_branch || '') + ' &middot; ' + fmtDur(e.duration_s) + ' &middot; ' + fmtDt(e.created_at) +
    '</div>' +
    tagsHtml + cardStudiesHtml +
  '</div>';
}

// One descriptor per sidebar grouping mode, in menu order — the *view-specific*
// half only: the button's icon and tooltip, the menu label, and this mode's own
// collapse state. How a run is keyed and labelled comes from the shared
// GROUP_MODES table in core.js, so the rail and the main table can never key or
// name the same group differently.
//
// `set` is a function, not the Set itself: these are module-level `let`s in
// core.js, and capturing the value at load time would freeze this table against
// whatever the sets are replaced with later. Each mode gets its own set so
// collapsing a date cannot silently collapse a study of the same name.
const SIDEBAR_GROUP_MODES = [
  { id: '', icon: '☷', title: 'Group runs', menuLabel: 'None' },
  { id: 'study', icon: '☷', title: 'Grouped by study', menuLabel: 'Study',
    storageKey: 'exptrack-expanded-studies', set: () => expandedStudyGroups },
  { id: 'script', icon: '\u{1F4C4}', title: 'Grouped by script', menuLabel: 'Script',
    storageKey: 'exptrack-expanded-scripts', set: () => expandedScriptGroups },
  { id: 'day', icon: '\u{1F4C5}', title: 'Grouped by day', menuLabel: 'Day',
    storageKey: 'exptrack-expanded-days', set: () => expandedDayGroups },
  { id: 'git_branch', icon: '⑂', title: 'Grouped by git branch', menuLabel: 'Git branch',
    storageKey: 'exptrack-expanded-branches', set: () => expandedBranchGroups },
];

function _sidebarGroupMode(mode) {
  return SIDEBAR_GROUP_MODES.find(m => m.id === mode) || SIDEBAR_GROUP_MODES[0];
}

function renderExpList() {
  renderRangeChips();
  // Scoped to the list this render owns — see renderExperiments().
  const restoreRename = _preserveActiveRename('exp-list');
  const list = document.getElementById('exp-list');
  if (!list) { restoreRename(); return; }
  const filtered = getFilteredExperiments();

  const mode = _sidebarGroupMode(sidebarGroupBy);
  const btn = document.getElementById('sidebar-group-btn');
  if (btn) {
    btn.classList.toggle('active', !!sidebarGroupBy);
    btn.title = mode.title;
    btn.textContent = mode.icon;
  }

  const moreBtn = expHasMore
    ? '<button class="btn-secondary exp-loadmore-btn" onclick="loadMoreExperiments()">Load more</button>'
    : '';

  const openId = _openRunId();
  const card = e => _renderExpCard(e, openId);
  const {pinned} = _railWithOpenRun(filtered, allExperiments, openId);
  const pinHtml = pinned
    ? '<div class="exp-card-pin-note">Open run (hidden by your filters)</div>' + card(pinned)
    : '';
  if (!sidebarGroupBy) {
    list.innerHTML = pinHtml + filtered.map(card).join('') + moreBtn;
  } else {
    const expandedSet = mode.set();
    const groups = new Map();
    for (const e of filtered) {
      const key = GROUP_MODES[mode.id].keyOf(e);
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(e);
    }
    let html = '';
    for (const [key, items] of groups) {
      const isCollapsed = !expandedSet.has(key);
      const arrow = isCollapsed ? '▶' : '▼';
      const label = groupLabelHtml(mode.id, key, items);
      html += '<div class="sidebar-study-header' + (isCollapsed ? ' collapsed' : '') + '" onclick="toggleStudyGroup(\'' + escJsAttr(key) + '\')">' +
        '<span class="sidebar-study-toggle">' + arrow + '</span>' +
        '<span class="sidebar-study-name">' + label + '</span>' +
        '<span class="sidebar-study-count">' + items.length + '</span>' +
      '</div>';
      if (!isCollapsed) {
        html += items.map(card).join('');
      } else {
        // A collapsed group still shows the open run, without changing what
        // the reader chose to keep collapsed.
        const openItem = items.find(e => e.id === openId);
        if (openItem) html += card(openItem);
      }
    }
    list.innerHTML = pinHtml + html + moreBtn;
  }

  // Update sidebar count
  const countEl = document.getElementById('sidebar-count');
  if (countEl) countEl.textContent = filtered.length + ' exp';

  // Render sidebar actions bar
  renderSidebarActionsBar();
  restoreRename();
}

// The button opens a menu rather than cycling. With two modes a cycle was
// fine; with five, reaching "Git branch" from "Study" meant clicking blind
// through three groupings you did not want, each one re-rendering the list.
function toggleSidebarGroupMenu() {
  const menu = document.getElementById('sidebar-group-menu');
  if (!menu) return;
  if (menu.style.display !== 'none') { closeSidebarGroupMenu(); return; }
  menu.innerHTML = SIDEBAR_GROUP_MODES.map(m =>
    '<div class="sgm-item' + (m.id === sidebarGroupBy ? ' active' : '') + '"' +
    ' onclick="setSidebarGroupBy(\'' + escJsAttr(m.id) + '\')">' +
    '<span class="sgm-icon">' + m.icon + '</span>' +
    '<span>' + esc(m.menuLabel || 'None') + '</span></div>').join('');
  menu.style.display = 'block';
  _dismissOnOutsideClick(menu, '#sidebar-group-btn', closeSidebarGroupMenu);
}

function closeSidebarGroupMenu() {
  const menu = document.getElementById('sidebar-group-menu');
  if (menu) menu.style.display = 'none';
}

function setSidebarGroupBy(mode) {
  sidebarGroupBy = mode;
  localStorage.setItem('exptrack-sidebar-group-by', sidebarGroupBy);
  closeSidebarGroupMenu();
  renderExpList();
}

function toggleStudyGroup(key) {
  const mode = _sidebarGroupMode(sidebarGroupBy);
  if (!mode.set) return;   // ungrouped: there are no headers to click
  const expandedSet = mode.set();
  if (expandedSet.has(key)) expandedSet.delete(key);
  else expandedSet.add(key);
  localStorage.setItem(mode.storageKey, JSON.stringify([...expandedSet]));
  renderExpList();
}

let _railMoreOpen = false;
function toggleRailMoreActions() {
  _railMoreOpen = !_railMoreOpen;
  renderSidebarActionsBar();
}

function renderSidebarActionsBar() {
  const bar = document.getElementById('sidebar-actions-bar');
  if (!bar) return;
  const n = selectedIds.size;
  // The list view floats its own bar with the same actions over the table;
  // two bars for one selection put a second copy of every button on screen.
  // The rail's bar is for the views that have none (a run, a comparison).
  const welcome = document.getElementById('welcome-state');
  if (n === 0 || (welcome && welcome.style.display !== 'none')) {
    bar.innerHTML = '';
    return;
  }
  // Compact on purpose. Every action as a full-width row made the bar ~310px
  // tall, and on a laptop screen ticking one run left room for a card and a
  // half of the run list — the list you were ticking from. Compare stays out
  // front; the bulk actions wait behind "More actions".
  let html = '<div class="sidebar-actions-bar">';
  html += '<div class="sab-head"><span class="action-count">' + n + ' selected</span>'
    + '<button class="sab-clear" onclick="deselectAll()" title="Clear the ticks">&times; Clear</button></div>';
  // With a run open, the ticked runs compare *with it* — no need to find and
  // tick the open run as well. The ticks themselves are left as they are.
  const targets = _openRunCompareTargets(_openRunId(), selectedIds);
  const withOpen = targets.length >= 2 && !selectedIds.has(targets[0]);
  if (withOpen) {
    html += '<button class="primary" onclick="compareRuns(_openRunCompareTargets(_openRunId(), selectedIds), \'run\')"'
      + ' title="The run you have open, plus the ticked runs">Compare with open run (' + targets.length + ')</button>';
  }
  if (n >= 2) {
    html += '<button class="' + (withOpen ? 'export-btn' : 'primary') + '" onclick="compareSelected()">Compare (' + n + ')</button>';
  } else if (n === 1 && !withOpen) {
    html += '<button class="primary" style="opacity:0.5" disabled title="Select 2+ to compare">Compare (need 2+)</button>';
  }
  html += '<button class="sab-more" onclick="toggleRailMoreActions()">More actions ' + (_railMoreOpen ? '▴' : '▾') + '</button>';
  html += _railMoreOpen ? ('<div class="sab-grid">'
    + '<button class="export-btn label-box-btn" onclick="openLabelBox([...selectedIds], this)"'
    + ' title="Add or remove tags and studies on the ticked runs (L)">Label…</button>'
    + _buildExportDropdown(n) + _buildCopyDropdown(n)
    + '<button class="export-btn" onclick="openBulkPrune()" title="Thin the stored metric points of the selected runs">Prune…</button>'
    + '<button class="export-btn" onclick="bulkCompact()">Compact</button>'
    + '<button class="danger" onclick="sidebarBulkDelete()">Delete (' + n + ')</button>'
    + '</div>') : '';
  html += '</div>';
  bar.innerHTML = html;
}

// ── View switching ───────────────────────────────────────────────────────────

// Everything that can hold the canvas: the full-screen views (DOM siblings, so
// raising one means putting the others down), plus `matrix-bar`, the matrix's
// floating selection bar, which is laid out outside `#matrix-view` and would
// otherwise strand itself over whatever comes up next.
//
// The body classes matter as much as the display values: `sessions-active` and
// `matrix-active` suppress their neighbours from CSS with `!important`, which
// no inline `style.display` on the target can override. Leave one set and the
// view you raise stays invisible.
// Background: docs/design/patterns/dashboard-views.md
const CANVAS_VIEWS = ['welcome-state', 'detail-view', 'compare-view',
                      'matrix-view', 'trash-view', 'sessions-tab', 'matrix-bar',
                      'study-compare-view'];
const CANVAS_CLASSES = ['sessions-active', 'matrix-active', 'trash-active'];

// Put every canvas view down so the caller can raise exactly its own.
//
// Deliberately *not* built out of `closeSessionsTab()`/`closeTrashView()`:
// those restore whichever view they were opened from, which is the opposite of
// what a switcher about to raise its own view wants.
function releaseCanvas() {
  CANVAS_CLASSES.forEach(c => document.body.classList.remove(c));
  CANVAS_VIEWS.forEach(id => {
    const el = document.getElementById(id);
    if (el) el.style.display = 'none';
  });
  // The list is down, so its floating selection bar went with it.
  renderSidebarActionsBar();
  // No run is on screen now: the rail drops the open run's mark and its
  // compare buttons.
  renderExpList();
}

// ── Browser history ──────────────────────────────────────────────────────────
// The dashboard is one page, and the only thing it ever wrote to history was a
// `replaceState` — the boot-time strip of `?token=` and the compare hash. So no
// in-app navigation created a history entry, and the browser's Back button (the
// reflex for leaving a full-screen view) did not go back a view: it left the
// dashboard entirely. Landing back on the page then meant a URL with no
// `?token=` in it, which works only while localStorage still holds the token —
// and when it doesn't, the arrival is the login prompt.
//
// The two full-canvas views reachable by a deliberate click therefore push an
// entry, and `popstate` puts the named view back up. Deliberately a hash: it
// never reaches the server, so no run id or token lands in an access log, and
// it needs no route. Sessions (`#sessions`, `#sessions=<id>`) and Trash
// (`#trash`) are addressed too: without them, a run opened from a session tree
// pushed `#run=` on top of whatever came *before* Sessions, so Back skipped the
// tree and landed on the comparison or list the reader had left long ago.
// `replace` is for *returning* to a view rather than entering one: Compare's
// Back going home to the matrix is a step back, so pushing an entry for it
// would leave the browser's own Back bouncing between the two.
function _pushViewHash(hash, replace) {
  try {
    if (window.location.hash === hash) return;
    const url = hash || (window.location.pathname + window.location.search);
    if (replace) window.history.replaceState(null, '', url);
    else window.history.pushState(null, '', url);
  } catch (e) {
    // A sandboxed iframe can refuse history writes; the view itself is
    // unaffected, so this must never surface as an error.
    void e;
  }
}

// Drop a view hash without adding an entry — leaving a view is not a place to
// come back to.
function _clearViewHash() {
  try {
    if (_isViewHash(String(window.location.hash || ''))) {
      window.history.replaceState(null, '', window.location.pathname + window.location.search);
    }
  } catch (e) { void e; }
}

// Every hash `_restoreViewFromHash` knows — so leaving a view clears exactly
// what entering one can write, and a new view adds itself in one place.
function _isViewHash(h) {
  return ['#compare=', '#run=', '#sessions', '#studies='].some(p => h.startsWith(p))
    || h === '#matrix' || h === '#trash';
}

// Put the experiment list back up, with the selection bar that belongs to it.
// The close paths (matrix, Sessions, Trash, showWelcome) each did this by
// hand, and the matrix's left the rail's duplicate selection bar on screen.
function _showListView() {
  const welcome = document.getElementById('welcome-state');
  if (welcome) welcome.style.display = '';
  renderSidebarActionsBar();
}

// A run's detail view: `#run=<id>&tab=<tab>`. Run detail had no address, so a
// reload — or the browser's Back out of a comparison opened from it — always
// landed on the experiments list, however deep the reader had gone.
function _runViewHash(id, tab, view, split) {
  let h = '#run=' + encodeURIComponent(id);
  if (tab && tab !== 'overview') h += '&tab=' + encodeURIComponent(tab);
  if (tab && view) h += '&view=' + encodeURIComponent(view);
  if (split) h += '&split=' + encodeURIComponent(split);
  return h;
}

// Resolved through `_resolveDetailTab`, so a pre-2.1 link (`tab=timeline`,
// `tab=images`, `tab=logs`) lands on the tab that now holds that content.
function _parseRunViewHash(hash) {
  const m = /^#run=([^&]+)(?:&tab=([^&]+))?(?:&view=([^&]+))?(?:&split=([^&]+))?$/.exec(hash);
  if (!m) return null;
  try {
    const r = _resolveDetailTab(m[2] ? decodeURIComponent(m[2]) : '',
                                m[3] ? decodeURIComponent(m[3]) : '');
    const split = _resolveSplit(r.tab, m[4] ? decodeURIComponent(m[4]) : '');
    return {id: decodeURIComponent(m[1]), tab: r.tab, view: r.view, split: split};
  } catch (e) { return null; }
}

// The run's address as the page stands: tab, its view, and the split pane.
function _currentRunHash(id) {
  return _runViewHash(id, currentDetailTab, currentDetailView[currentDetailTab] || '', detailSplit);
}

// Put up the view the address names. The one parser for every view hash, so
// a reload, a shared link and the Back button cannot disagree about what one
// means. Returns true when a view was restored.
async function _restoreViewFromHash() {
  const hash = String(window.location.hash || '');
  // `restoreCompareFromUrl` owns the `#compare=` vocabulary.
  if (hash.startsWith('#compare=')) return restoreCompareFromUrl();
  if (hash === '#matrix') { openParamMatrix(); return true; }
  if (hash === '#trash') { openTrashView(); return true; }
  if (hash.startsWith('#studies=')) {
    // Compare studies: restoring the address, so it replaces, never pushes.
    const st = parseStudyCompareHash(hash);
    if (!st) {
      owlSay('That Compare studies link is broken — it needs two or more study ' +
             'names and a readable match rule. Tick studies in the panel to compare them.');
      return false;
    }
    openStudyCompare(st.studies, Object.assign({}, st, {replaceHash: true}));
    return true;
  }
  const sess = /^#sessions(?:=([^&]+))?$/.exec(hash);
  if (sess) {
    let sid = '';
    try { sid = sess[1] ? decodeURIComponent(sess[1]) : ''; } catch (e) { sid = ''; }
    // Restoring the address, not entering it: replace, never push.
    if (sid) await openSessionNode(sid, null, {replaceHash: true});
    else toggleSessionsTab({replaceHash: true});
    return true;
  }
  const run = _parseRunViewHash(hash);
  if (run) {
    // Restored *before* the render, which reopens whatever tab and view these
    // name and falls back to Overview / the default view if this run has none.
    currentDetailTab = run.tab;
    if (run.view) currentDetailView[run.tab] = run.view;
    detailSplit = run.split;
    await refreshDetail(run.id);
    return true;
  }
  return false;
}

async function _onPopView() {
  if (!(await _restoreViewFromHash())) showWelcome();
}

window.addEventListener('popstate', _onPopView);

function showWelcome() {
  currentDetailId = '';
  stopAutoRefresh();
  releaseCanvas();
  _clearViewHash();
  _showListView();
  // However the reader left the rail — this used to force it shut on every
  // return to the list, undoing an explicit open.
  restoreSidebarState();
  renderExpList();
  if (allExperiments.length === 0) owlSpeak('empty');
}

function showCompareView() {
  stopAutoRefresh();
  releaseCanvas();
  document.getElementById('compare-view').style.display = '';
  // Opened from the toolbar, so Back means the experiments list. Callers that
  // came from somewhere else (the matrix) set their own origin *after* this.
  _setCompareOrigin('');
  populateMultiCompareSelector();
}

function showDetailView() {
  releaseCanvas();
  document.getElementById('detail-view').style.display = '';
}

// ── Unified selection ─────────────────────────────────────────────────────────
function toggleSelection(id) {
  if (selectedIds.has(id)) selectedIds.delete(id);
  else selectedIds.add(id);
  renderExpList();
  renderExperiments();
}

function selectAllVisible() {
  const visibleExps = getFilteredExperiments();
  if (selectedIds.size === visibleExps.length) {
    selectedIds.clear();
  } else {
    visibleExps.forEach(e => selectedIds.add(e.id));
  }
  renderExpList();
  renderExperiments();
}

function deselectAll() {
  selectedIds.clear();
  renderExpList();
  renderExperiments();
}

function toggleHighlightMode(checked) {
  highlightMode = checked;
  localStorage.setItem('exptrack-highlight', highlightMode ? 'true' : 'false');
  if (highlightMode) {
    buildHighlightColors();
  } else {
    highlightColors = {};
  }
  renderHighlightLegend();
  renderExpList();
  renderExperiments();
}

function buildHighlightColors() {
  const palette = [
    'rgba(124,58,237,0.10)', 'rgba(44,90,160,0.10)', 'rgba(45,125,70,0.10)',
    'rgba(212,130,15,0.10)', 'rgba(192,57,43,0.10)', 'rgba(255,193,7,0.10)',
    'rgba(0,150,136,0.10)', 'rgba(233,30,99,0.10)'
  ];
  const borderPalette = [
    '#7c3aed', '#2c5aa0', '#2d7d46', '#d4820f',
    '#c0392b', '#b8860b', '#009688', '#e91e63'
  ];
  highlightColors = {};
  const studies = new Set();
  for (const e of allExperiments) {
    if (e.studies && e.studies.length) {
      e.studies.forEach(g => studies.add(g));
    }
  }
  let i = 0;
  for (const g of [...studies].sort()) {
    highlightColors[g] = { bg: palette[i % palette.length], border: borderPalette[i % borderPalette.length] };
    i++;
  }
}

function getHighlightStudy(e) {
  if (!highlightMode) return null;
  if (e.studies && e.studies.length) {
    const s = e.studies[0];
    return highlightColors[s] || null;
  }
  return null;
}

function renderHighlightLegend() {
  const el = document.getElementById('highlight-legend');
  if (!el) return;
  if (!highlightMode || Object.keys(highlightColors).length === 0) {
    el.innerHTML = '';
    return;
  }
  let html = '';
  for (const [grp, col] of Object.entries(highlightColors)) {
    html += '<span class="highlight-legend-item"><span class="highlight-legend-swatch" style="background:' + col.border + '"></span>' + esc(grp) + '</span>';
  }
  el.innerHTML = html;
}

function syncHighlightCheckbox() {
  const cb = document.getElementById('highlight-toggle');
  if (cb) cb.checked = highlightMode;
}
