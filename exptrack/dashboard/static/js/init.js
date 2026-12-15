

// Init — sidebar starts collapsed unless the user left it open (it also opens
// when entering the detail view).
restoreSidebarState();
syncHighlightCheckbox();
syncFilterControls();
renderTableHeader();

// Run navigator keyboard nav: ←/→ step through runs while the detail view is open.
// Ignored while typing in a field so it never fights inline editing/search.
document.addEventListener('keydown', (e) => {
  if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  const t = e.target;
  if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable)) return;
  // A modal or a pinned side panel is its own focus context — stepping the run
  // behind it (re-rendering the panel under an open confirm dialog) is never
  // what an arrow key means there.
  if (document.querySelector('.dc-overlay, .img-modal-overlay, #exptrack-login-overlay')) return;
  const cmpEl = document.getElementById('compare-view');
  if (cmpEl && cmpEl.style.display !== 'none') return;
  const detailEl = document.getElementById('detail-view');
  const detailVisible = detailEl && detailEl.style.display !== 'none' &&
    !document.body.classList.contains('sessions-active') &&
    !document.body.classList.contains('trash-active');
  if (!detailVisible || !currentDetailId) return;
  // Only when the page itself (or something inside the detail view) has focus —
  // not while the user is working in a pinned Todos/Commands panel.
  const active = document.activeElement;
  if (active && active !== document.body && !detailEl.contains(active)) return;
  e.preventDefault();
  filmstripStep(e.key === 'ArrowLeft' ? -1 : 1);
});

// Page shortcuts. `/` jumps to the search box of the view in front (the run
// list's, otherwise the run rail's); `L` opens the labelling box for the
// ticked runs, else the open run; `?` lists the shortcuts. Same typing
// guard as the arrows above, so a `/` typed into a field stays a character.
const _SHORTCUTS = [
  ['/', 'search runs'],
  ['\u2190 / \u2192', 'previous / next run (on a run page)'],
  ['L', 'label the ticked runs, or the open run'],
  ['Esc', 'close a picker, menu or dialog'],
  ['?', 'show these shortcuts'],
];
document.addEventListener('keydown', (e) => {
  if (e.key !== '/' && e.key !== '?' && e.key !== 'l' && e.key !== 'L') return;
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  const t = e.target;
  // A ticked row's checkbox keeps the focus after the click; it is not typing.
  const ticking = t && t.tagName === 'INPUT' && (t.type === 'checkbox' || t.type === 'radio');
  if (t && !ticking && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable)) return;
  if (document.querySelector('.dc-overlay, .img-modal-overlay, #exptrack-login-overlay')) return;
  if (e.key === 'l' || e.key === 'L') {
    if (openLabelBoxFromKey()) e.preventDefault();
    return;
  }
  if (e.key === '?') {
    e.preventDefault();
    toast('Keyboard shortcuts\n' + _SHORTCUTS.map(([k, d]) => k + '  \u2014  ' + d).join('\n'), 'info');
    return;
  }
  const visible = el => el && el.offsetParent !== null;
  const box = [document.getElementById('main-search'), document.querySelector('#search-input')]
    .find(visible);
  if (!box) return;
  e.preventDefault();
  box.focus();
  if (box.select) box.select();
});

function _bootDashboard() {
  // `loadProjects()` is the only load exempt from project activation, so it is
  // the only one that survives a stored project id the server no longer knows
  // — and the only one that can recover it. Every other load carries that id
  // and 400s. The auth probe already asked the server whether the id resolves
  // (`_pingProjectState`), so when it does not, the loads wait for the
  // recovery instead of all failing first: firing them anyway left an empty
  // table under a "Couldn't load data … 400" banner for as long as the first,
  // uncached /api/projects took. The healthy case stays parallel.
  if (_activeProjectId && _pingProjectState && _pingProjectState !== 'ok') {
    loadProjects().then(() => _bootProjectData());
  } else {
    // A probe that said nothing (an older server, the login overlay's path)
    // keeps the old safety net: re-run the loads against a recovered id.
    loadProjects().then(res => { if (res && res.recovered) _bootProjectData(); });
    _bootProjectData();
  }
  if (_toolboxPinned) _syncToolboxUI();
}

function _bootProjectData() {
  loadTimezoneConfig();
  loadMetricSettings();
  loadCaptureSettings();
  loadAllTags();
  loadAllStudies();
  loadResultTypes();
  loadStats();
  loadExperiments().then(() => {
    restoreLabelFilters();
    if (highlightMode) { buildHighlightColors(); renderHighlightLegend(); }
    // The address names the view a reload or a shared link should reopen — a
    // comparison, the matrix or a run. Runs after the list so the pickers
    // have their cache; the compare view injects any id the cache doesn't
    // hold, so an old run in a shared link still opens.
    _restoreViewFromHash();
    // A custom date range remembered from last time reaches as far back as
    // choosing it does, not just as far as the first page of runs.
    _loadBackTo(dateRange);
  });
}

// Gate data-loading on auth so we don't fire ~8 requests that all 401 at once
// and leave downstream renderers reading {} responses.
// Drawn from the remembered list first, so a reload (every project switch is
// one) does not blank the project box while /api/projects answers.
_renderCachedProjectSwitcher();
ensureAuth().then(ok => { if (ok) _bootDashboard(); });
