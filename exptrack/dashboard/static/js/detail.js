

// Shared wrapper for the three "there is no diff body here" notices (compacted
// / capture failed / body unavailable), so the styling lives in one place.
// `msg` is pre-escaped by the caller; `note` is the parenthesised aside.
function _diffNotice(msg, note) {
  return '<div style="padding:16px;color:var(--yellow,#e8a735);font-style:italic">' + msg
    + (note ? ' <span style="color:var(--muted);font-size:12px">(' + note + ')</span>' : '')
    + '</div>';
}


// Where Compare was opened from, so its Back goes there. Compare is a
// full-canvas view that puts down whatever raised it, and its Back was hardwired
// to the experiments list — so comparing runs picked in the parameter matrix
// cost you the table you had assembled them in, with no way back to it but
// re-opening Analyze and re-ticking every row.
let _compareOrigin = '';

// `'run'` means the comparison was started from an open run (the rail's
// Compare buttons, Tools → Compare with…, Compare with previous): Back returns
// to that run, the place the reader compared *from*.
let _compareOriginRun = '';
function _setCompareOrigin(origin, runId) {
  _compareOrigin = origin === 'run' && !runId ? '' : (origin || '');
  _compareOriginRun = _compareOrigin === 'run' ? runId : '';
  const btn = document.getElementById('compare-back');
  if (!btn) return;
  btn.textContent = _compareOrigin === 'matrix' ? '← Back to parameter matrix'
    : _compareOrigin === 'run' ? '← Back to run'
      : _compareOrigin === 'studies' ? '← Back to Compare studies' : '← Back to experiments';
}

// Compare's Back. The matrix keeps its own picks (`_matrixSelected` survives
// closing the view), so returning re-renders the table with the selection still
// ticked and the floating bar still counting it.
function closeCompareView() {
  if (_compareOrigin === 'matrix') {
    _setCompareOrigin('');
    openParamMatrix({replaceHash: true});
    return;
  }
  // A step's runs opened from Compare studies: back to that comparison.
  if (_compareOrigin === 'studies') {
    _setCompareOrigin('');
    reopenStudyCompare();
    return;
  }
  if (_compareOrigin === 'run' && _compareOriginRun) {
    const id = _compareOriginRun;
    _setCompareOrigin('');
    // Replaces the compare entry, as the matrix's Back does: a push left
    // #run → #compare → #run, so the browser's Back went back *into* Compare.
    refreshDetail(id, {keepSidebar: true});
    return;
  }
  showWelcome();
}

// Open the comparison for an explicit set of runs: two go to the pair view,
// three or more to the aggregate multi view.
//
// The ids are a parameter, not a read of the global `selectedIds`, because
// this has more than one caller and only one of them *is* the table selection.
// The parameter matrix carries its own set of picks, and passing them by
// assigning the global set (which is what it used to do) silently rewrote the
// user's table selection as a side effect of comparing.
// The run-id grammar the server speaks: `<project-id>:<run-id>`, with a bare
// id meaning the project this dashboard is currently on. Mirrors
// `projects.split_qualified_id` — ids only, never a path.
function splitQualifiedRunId(value) {
  const s = String(value);
  const at = s.indexOf(':');
  if (at < 0) return {project: '', id: s};
  return {project: s.slice(0, at), id: s.slice(at + 1)};
}

async function compareRuns(ids, origin) {
  // Said, not swallowed. The commonest way to get here with one run is a
  // cross-project attempt through the table: switching project reloads the
  // page, so the run ticked in the first project is gone by the time the
  // second is ticked — and a Compare that did nothing at all read as broken.
  if (!ids || ids.length < 2) {
    owlSay('Compare needs at least two runs. To compare runs from different ' +
           'projects, open Compare and use Choose runs… — its Project ' +
           'selector keeps your picks while you switch.');
    return;
  }
  owlSpeak('compare');
  // Read before the view changes: once Compare is up, no run is open.
  const fromRun = origin === 'run' ? _openRunId() : '';
  showCompareView();
  // *After* raising the view: showCompareView resets the origin to the
  // experiments list, since that is where the toolbar button comes from.
  _setCompareOrigin(origin, fromRun);
  // Pre-tick the runs being compared in the multi picker — `selectedIds` is
  // the right set only when the table is what we were called from. The picker
  // is deliberately not awaited: it pages the whole run list on a cold Compare
  // view, and the comparison the user is waiting for needs none of that.
  //
  // Only the runs from *this* project: the picker lists this project's runs
  // under bare ids, so a run named with another project's id has no row there
  // to tick — and ticking its bare half would tick whichever local run
  // happened to carry that id. Every existing caller passes bare ids, so this
  // is the whole set for them, exactly as before.
  switchCompareTab('multi',
                   new Set(ids.filter(i => !splitQualifiedRunId(i).project)));
  doMultiCompare(ids);
}

async function compareSelected() {
  await compareRuns([...selectedIds]);
}

async function compareWithPrevious(prevId, curId) {
  await compareRuns([prevId, curId], 'run');
}

// Tools → "Compare with other runs…": the one run picker, with the open run
// already ticked, for the run that isn't near this one in the rail.
function openCompareWithPicker(id) {
  openRunPicker({
    crossProject: true,
    title: 'Compare this run with…',
    mode: 'multi',
    preselect: [id],
    confirmLabel: 'Compare these runs',
    minPicks: 2,
    minReason: 'Pick at least one other run',
    // Back returns to this run only if it is still one of those compared.
    onConfirm: ids => compareRuns(ids, ids.includes(id) ? 'run' : ''),
  });
}

function filterExps(status) {
  if (status) owlSpeak('filter');
  currentFilter = status;
  renderStatusChips();
  loadExperiments();
}

// Runs available to the Compare pickers *and* to the shared run picker
// (js/run_picker.js). Cached so the filter box can re-narrow the options
// without a round-trip, and so switching Compare tabs doesn't refetch the whole
// list. Each entry carries its pre-built option label (`lbl`), a lowercased
// haystack for matching (`hay`) and the run itself (`e`), so filtering and
// rendering never rebuild either.
//
// One cache for both surfaces on purpose: two would mean the picker and the
// filter box beside it could be searching different sets of runs, and "no
// match" would mean different things in each.
let _cmpExps = [];
let _cmpTotal = 0;
let _cmpHasMore = false;

// ...but keyed by *project*. One cache served every picker, and a run list is
// the one thing in this dashboard that is entirely a property of the project
// it was paged from — so the pickers would go on offering project A's runs
// while the user browsed project B, and every id in them would resolve against
// the wrong database. The page reloads on a project switch today, and that is
// exactly the kind of incidental protection that stops being true the moment a
// switch becomes in-place; the cache must not be the thing relying on it.
const _cmpCacheByProject = {};

// `projectId` is '' for the project the page is on, which `_activeProjectId`
// also spells '' until the user has picked one — so both forms collapse to one
// slot and the page's project can never end up with two caches under two names.
function _cmpCacheKey(projectId) {
  return projectId || _activeProjectId || '_default';
}

function _cmpCacheUse() {
  const c = _cmpCacheByProject[_cmpCacheKey()];
  _cmpExps = c ? c.exps : [];
  _cmpTotal = c ? c.total : 0;
  _cmpHasMore = c ? c.hasMore : false;
}

// Drop the *current* project's copy only: a mutation in one project says
// nothing about what another project's run list holds.
function _cmpCacheClear() {
  delete _cmpCacheByProject[_cmpCacheKey()];
  _cmpCacheUse();
}

// Page one project's run list into the cache and return its
// `{exps, total, hasMore}` entry — `null` if nothing could be loaded and there
// was nothing cached to fall back on.
//
// `projectId` falsy means the project the page is on; anything else is fetched
// with that project named on the *request* rather than by moving the page onto
// it, which is what lets the run picker browse another project without every
// other view following it there.
//
// This pages with offsets rather than asking for one huge `limit`: the server
// caps a single request, so an over-large ask comes back short — and a short
// response is indistinguishable from "that is all of them", which would leave
// the filter box quietly searching a subset while reporting it had loaded
// everything. Pages are sequential because each needs the previous offset.
async function _loadProjectRuns(projectId, force, all) {
  const key = _cmpCacheKey(projectId);
  const cached = _cmpCacheByProject[key] || null;
  if (cached && cached.exps.length && !force) return cached;
  let rows = [];
  let lastPageFull = false;
  let guard = 0;
  do {
    const page = await api('/api/experiments?limit=' + EXP_PAGE_SIZE +
                           '&offset=' + rows.length, projectId);
    // api() returns null on failure and has already reported it. Keep what we
    // have rather than replacing a good list with an empty one.
    if (!Array.isArray(page)) break;
    rows = rows.concat(page);
    lastPageFull = page.length >= EXP_PAGE_SIZE;
  } while (all && lastPageFull && guard++ < 100);
  if (!rows.length) return cached;
  // `expTotal` counts the *page's* project, so it is an answer for that one
  // only — claiming it for a foreign project would print another project's run
  // count under this one's list.
  const total = projectId ? rows.length : Math.max(expTotal, rows.length);
  // `hasMore` is "the last page came back full", nothing more. Adding
  // `&& total > rows.length` made it *always false* for a foreign project,
  // because `total` is `rows.length` there — so a truncated foreign list
  // rendered neither the "searching the N most recent runs" notice nor the
  // Load-all button, and the picker answered "No run matches" for a run that
  // exists. A wrong answer with no error is the worst failure this surface
  // has; the page project's own count is already carried by `total`.
  const exps = _cmpEntries(rows);
  // `byId` so a label lookup (`_cmpLabelFor`, called per staged chip) is not a
  // scan of the whole project's list per chip.
  const entry = {exps: exps, total: total, hasMore: lastPageFull,
                 byId: new Map(exps.map(x => [x.id, x]))};
  _cmpCacheByProject[key] = entry;
  return entry;
}

// Auto-named runs differ only in a tail the <option> used to cut off, so a
// hundred-entry dropdown read as a hundred copies of the same line. Keep the
// full name and append the run's distinguishing params, so the options are
// actually distinguishable, and let the filter box below narrow them.
function _cmpOptionLabel(e) {
  const bits = [e.id.slice(0, 6), e.name];
  const ps = Object.entries(e.params || {})
    .filter(([k]) => isUserParamKey(k))
    .slice(0, 3)
    .map(([k, v]) => paramColLabel(k) + '=' + v);
  if (ps.length) bits.push(ps.join(' '));
  bits.push(e.status, fmtDt(e.created_at));
  return bits.join('  |  ');
}

// What a search over the run list is matched against. Deliberately wider than
// the option label: the label shows three params because a dropdown line has
// room for three, but a run is just as legitimately remembered by its fourth
// one, by its script, or by a tag. Matching only what happened to be *printed*
// made those runs unfindable — with the picker reporting "no match" for a run
// sitting in the list it just searched.
// A run's display name from the shared cache, for surfaces that hold ids and
// have to show something a human recognizes. Falls back to the id prefix rather
// than rendering nothing for a run the cache has not paged in yet.
// The cached run for a (possibly qualified) id, or null.
function _cmpExpFor(id) {
  const q = splitQualifiedRunId(id);
  const entry = _cmpCacheByProject[_cmpCacheKey(q.project)];
  const hit = entry
    ? (entry.byId ? entry.byId.get(q.id) : entry.exps.find(x => x.id === q.id))
    : null;
  return (hit && hit.e) || null;
}

function _cmpLabelFor(id) {
  // The id may be qualified, so the name is looked up in *that* project's
  // cache — searching the page's list for a foreign run finds nothing and
  // falls back to an id prefix, which is the one label that says least.
  const q = splitQualifiedRunId(id);
  const e = _cmpExpFor(id);
  const name = (e && e.name) || String(q.id).slice(0, 8);
  // Two projects can hold runs with the same name, so a foreign run's label
  // leads with where it came from.
  return q.project ? projectName(q.project) + ' / ' + name : name;
}

function _cmpHaystack(e, lbl) {
  const params = Object.entries(e.params || {})
    .filter(([k]) => isUserParamKey(k))
    .map(([k, v]) => paramColLabel(k) + '=' + v);
  return [lbl, e.script || '', (e.tags || []).join(' '), (e.studies || []).join(' '),
          params.join(' ')].join(' ').toLowerCase();
}

function _cmpEntries(exps) {
  return exps.map(e => {
    const lbl = _cmpOptionLabel(e);
    return {id: e.id, lbl: lbl, hay: _cmpHaystack(e, lbl), e: e};
  });
}

// Same honesty rule as the main table's truncation notice: a filter box that
// searches a partial set must say so, or "not found" reads as "doesn't exist".
function _renderCmpTruncNotice() {
  const el = document.getElementById('cmp-trunc');
  if (!el) return;
  if (!_cmpHasMore) { el.innerHTML = ''; el.style.display = 'none'; return; }
  const of = _cmpTotal > _cmpExps.length ? ' of ' + _cmpTotal.toLocaleString() : '';
  el.innerHTML = 'Filtering the ' + _cmpExps.length.toLocaleString()
    + ' most recent runs' + of + '. '
    + '<button class="action-btn" onclick="loadAllCompareRuns()">Load all runs</button>';
  el.style.display = 'flex';
}

// Fetch the picker list once per Compare visit. `force` re-fetches; `all` pages
// through the whole project instead of stopping after the first page.
//
// This pages with offsets rather than asking for one huge `limit`: the server
// caps a single request, so an over-large ask comes back short — and a short
// response is indistinguishable from "that is all of them", which would leave
// the filter box quietly searching a subset while reporting it had loaded
// everything. Pages are sequential because each needs the previous offset.
async function _loadCmpExps(force, all) {
  // Adopt this project's copy before deciding whether the cache is warm —
  // otherwise the check reads whatever project was loaded last.
  _cmpCacheUse();
  if (_cmpExps.length && !force) return true;
  await _loadProjectRuns('', force, all);
  // Re-read through the cache rather than from the return value: this keeps
  // the page-project globals and the cache as one fact, so the Compare filter
  // box and the picker cannot end up describing different sets.
  _cmpCacheUse();
  _renderCmpTruncNotice();
  return _cmpExps.length > 0;
}

async function loadAllCompareRuns() {
  const btn = document.querySelector('#cmp-trunc button');
  if (btn) { btn.disabled = true; btn.textContent = 'Loading…'; }
  await _loadCmpExps(true, true);
}


// Other runs holding the same path. An artifact row is a *link* to a file, not
// ownership of it — and which runs share a file is the fact that decides what a
// delete may take, so the row that offers "unlink" says it up front instead of
// leaving it to be discovered in a confirm dialog.
function _artifactLinkBadge(a) {
  const others = (a && a.linked_by) || [];
  if (!others.length) return '';
  const who = others.slice(0, 4).map(h =>
    (h.id || '').slice(0, 6) + (h.name ? ' ' + h.name : '')).join(', ');
  const more = others.length > 4 ? ', +' + (others.length - 4) + ' more' : '';
  return ' <span class="artifact-link-badge" title="Also linked by ' +
    esc(who + more) + '. Deleting this run leaves the file for ' +
    (others.length === 1 ? 'it' : 'them') + '.">also in ' + others.length +
    ' run' + (others.length === 1 ? '' : 's') + '</span>';
}

// Coarse artifact type. Mirrors core/queries.py:artifact_kind — same vocabulary,
// so the terminal, the export and the dashboard name the same file the same
// thing. Kept separate from the badge renderer because counting artifacts by
// type used to mean building badge markup and regex-parsing the class back out
// of it, which made CSS class names a parsing contract.
const ARTIFACT_KIND_EXTS = {
  image: ['png','jpg','jpeg','svg','gif','bmp','tiff','webp'],
  model: ['pt','pth','ckpt','safetensors','h5','hdf5','onnx','pkl','joblib','bin'],
  data:  ['csv','json','jsonl','parquet','tsv','npy','npz','arrow','feather'],
  log:   ['log','txt','out','err'],
};
// Badge CSS uses .img for images; every other kind is its own class name.
const ARTIFACT_KIND_CLASS = { image: 'img' };

function artifactKind(path) {
  const p = String(path || '');
  if (p.indexOf('.') === -1) return 'dir';
  const ext = p.split('.').pop().toLowerCase();
  if (!ext) return 'dir';
  for (const kind of Object.keys(ARTIFACT_KIND_EXTS)) {
    if (ARTIFACT_KIND_EXTS[kind].includes(ext)) return kind;
  }
  return 'file';
}

function artifactTypeBadge(path) {
  const kind = artifactKind(path);
  const cls = ARTIFACT_KIND_CLASS[kind] || kind;
  return '<span class="artifact-type-badge ' + cls + '">' + kind + '</span>';
}

function showAllArtifacts(expId) {
  const table = document.getElementById('artifact-table-' + expId);
  if (!table) return;
  table.classList.remove('truncated');
  const notice = document.getElementById('art-truncate-' + expId);
  if (notice) notice.remove();
}

// ── Artifact grouping ────────────────────────────────────────────────────────
//
// A checkpoint-per-epoch run registers thousands of artifacts and a flat list
// of them buries every other thing on the Overview. Rolling them up by
// containing directory turns "4000 rows" into "outputs/ckpts (4000)", which is
// the level the question is actually asked at.

// One place for every "cap a long artifact list" threshold, mirroring
// core/queries.py:ARTIFACT_LIST_LIMIT for the export cap.
const ARTIFACT_LIST_LIMIT = 25;         // plain-text export lists this many
const ARTIFACT_GROUP_THRESHOLD = 12;    // group by directory past this
const ARTIFACT_COLLAPSE_THRESHOLD = 25; // section starts collapsed past this
const ARTIFACT_TRUNCATE_THRESHOLD = 50; // flat (ungrouped) list row cap

function _artifactDir(path) {
  const p = String(path || '');
  const i = p.lastIndexOf('/');
  return i === -1 ? '.' : p.slice(0, i);
}

// Client-side mirror of core/queries.py:summarize_artifacts — one pass giving
// both the by-directory groups (largest first) and the by-type counts, for
// the Overview's grouped table.
function _summarizeArtifacts(artifacts) {
  const dirs = new Map(), kinds = {};
  for (const a of artifacts || []) {
    const d = _artifactDir(a.path);
    if (!dirs.has(d)) dirs.set(d, []);
    dirs.get(d).push(a);
    const k = artifactKind(a.path);
    kinds[k] = (kinds[k] || 0) + 1;
  }
  return {
    total: (artifacts || []).length,
    byDir: [...dirs.entries()].sort((a, b) => b[1].length - a[1].length),
    byType: Object.entries(kinds).sort((a, b) => b[1] - a[1]),
  };
}

function toggleArtifactGroup(expId, idx) {
  const table = document.getElementById('artifact-table-' + expId);
  if (!table) return;
  const body = table.querySelector('tbody[data-art-group="' + idx + '"]');
  if (body) body.classList.toggle('group-collapsed');
}

function expandAllArtifactGroups(expId) {
  const table = document.getElementById('artifact-table-' + expId);
  if (!table) return;
  table.querySelectorAll('tbody[data-art-group]')
       .forEach(b => b.classList.remove('group-collapsed'));
}

function filterArtifacts(expId, query) {
  const table = document.getElementById('artifact-table-' + expId);
  if (!table) return;
  if (query) { showAllArtifacts(expId); expandAllArtifactGroups(expId); }
  const q = (query || '').trim().toLowerCase();
  const rows = table.querySelectorAll('tr[data-artifact-search]');
  let visible = 0;
  rows.forEach(r => {
    const match = !q || (r.dataset.artifactSearch || '').includes(q);
    r.classList.toggle('filter-hidden', !match);
    if (match) visible++;
  });
  // A group whose every row was filtered out shouldn't keep its header on
  // screen claiming a count the list no longer shows.
  table.querySelectorAll('tbody[data-art-group]').forEach(b => {
    const any = [...b.querySelectorAll('tr[data-artifact-search]')]
      .some(r => !r.classList.contains('filter-hidden'));
    b.classList.toggle('filter-hidden', !!q && !any);
  });
  let hint = table.querySelector('tr.artifact-filter-hint');
  if (q && visible === 0) {
    if (!hint) {
      const tbody = table.querySelector('tbody') || table;
      tbody.insertAdjacentHTML('beforeend', '<tr class="artifact-filter-hint"><td colspan="3" style="color:var(--muted);font-size:12px;text-align:center;padding:8px">No artifacts match filter.</td></tr>');
    }
  } else if (hint) {
    hint.remove();
  }
}

async function showDetail(id) {
  // Toggle (clicking the open experiment deselects it) ONLY when that
  // experiment's detail is the view actually on screen. While the Sessions or
  // Trash tab overlays the canvas — e.g. right after promoting a node, when
  // currentDetailId may still equal `id` from an earlier visit — the detail
  // view is hidden, so a plain equality check would read the click as "close"
  // and the user would have to click a second time to actually open it. Guard
  // on real visibility so the first click lands.
  const detailEl = document.getElementById('detail-view');
  const detailVisible = detailEl && detailEl.style.display !== 'none' &&
    !document.body.classList.contains('sessions-active') &&
    !document.body.classList.contains('trash-active');
  if (currentDetailId === id && detailVisible) {
    showWelcome();
    return;
  }
  return refreshDetail(id);
}

// ── Detail loading / error states ───────────────────────────────────────────

function _detailLoadingHtml() {
  return '<div class="detail-loading">' +
    '<div class="skel skel-title"></div>' +
    '<div class="skel skel-bar" style="width:92%"></div>' +
    '<div class="skel skel-bar" style="width:70%"></div>' +
    '<div class="skel skel-bar" style="width:84%"></div>' +
    '<div class="skel skel-bar" style="width:58%"></div>' +
    '<div class="skel skel-bar" style="width:78%"></div>' +
    '</div>';
}

function _detailErrorHtml(id, msg) {
  return '<div class="detail-error">' +
    '<div style="font-size:32px">⚠️</div>' +
    '<div style="margin-top:8px;font-weight:600">' + esc(msg) + '</div>' +
    '<div><button class="action-btn retry-btn" onclick="refreshDetail(\'' + escJsAttr(id) + '\')">Retry</button> ' +
    '<button class="action-btn retry-btn" onclick="showWelcome()">Back to list</button></div>' +
    '</div>';
}

// ── Detail section builders (kept out of the big refreshDetail template) ──────

// "What was uncommitted when this run started?" — ONE panel, because there is
// only one question here and it was being answered up to three times.
//
// This page used to carry a script-scoped `Script diff vs. last commit` panel
// directly above a repository-wide `Uncommitted Changes` panel. Same baseline
// (HEAD), same file in any single-script project — so the two rendered the
// *identical* edit twice, one of them (the summary) a lossier copy of the
// other. Naming the baselines made the duplication legible; it did not make it
// less duplicated. They are now one panel that renders the full working-tree
// diff grouped by file, with the run's own script first and labelled — which is
// what the script-scoped panel was really for, and it costs no second copy.
//
// The remaining code view on this page, `What changed`, stays: it is a genuinely
// different baseline (this run vs. the previous one, snapshot-based, no git),
// and it is lazy — nothing renders until asked.
//
// Notebook cells are not here at all. Their per-cell edits are the Timeline's
// job, which renders the full structured diff; legacy `_code_change/cell_N`
// params from before that split are ignored rather than doubling the Timeline.
//
// The empty cases are not interchangeable and none of them means "no changes",
// so each one says which it is. Rendering nothing — what this did originally —
// read as "clean" for a script git cannot even see.
function _buildCodeSection(codeChanges, exp, diffData) {
  const params = exp.params || {};
  const summary = codeChanges['_code_changes'];
  const status = params['_code_status'];
  const d = diffData || {};
  // Did this run capture a script at all? The server states it
  // (`has_script_capture`) rather than leaving the client to infer it from
  // which internal param keys happen to be present. Consulting it before the
  // "matched the commit" branch is load-bearing: `git_commit` is captured for
  // every run in a repo, script or not, so that branch would otherwise fire for
  // a notebook and state, confidently and falsely, that a script it never
  // looked at was clean.
  const captured = exp.has_script_capture === undefined
    ? !!(summary || status || params['_script_hash'])   // pre-field payload
    : !!exp.has_script_capture;
  const recover = ' The full source was snapshotted, so the run is still'
    + ' reproducible — use <em>What changed</em> above to diff it against the'
    + ' previous run.';

  let body, title = 'Uncommitted changes', actions = '';
  const sentinel = _diffSentinelBody(d, summary);
  if (sentinel) {
    body = sentinel;
  } else if (d.diff) {
    title += exp.diff_lines ? ' (' + exp.diff_lines + ' lines)' : '';
    actions = _diffActionsHtml(exp);
    // Merging the two panels must not lose the script-scoped answer. A run
    // whose own script was clean, or untracked, sits in a repo that is usually
    // dirty *somewhere* — so without this the panel would show a wall of other
    // people's files and never say the one thing this run was asked about.
    const parts = _splitDiffByScript(d.diff, exp.script, exp.code_files);
    body = (captured && !parts.scriptFiles
              ? _scriptStatusNote(exp, status, recover, true) : '')
      + parts.scriptHtml
      + _otherFilesHtml(parts);
  } else if (captured) {
    body = _scriptStatusNote(exp, status, recover, false);
    if (!body) return '';
  } else {
    return '';   // notebook or label run with a clean tree: nothing to say
  }
  return '<h2 class="section-toggle" onclick="this.classList.toggle(\'collapsed\')">'
    + title + ' <span class="help-icon" title="The working tree as it stood when'
    + ' this run started, against the commit it ran on. This run\'s own script is'
    + ' listed first. For the diff against the previous run, see What changed.">?</span>'
    + actions + '</h2>'
    + '<div class="section-body">' + body + '</div>';
}

// Empty-state line for the code panel. Muted, not the amber `_diffNotice` used
// for capture failures — "matched the commit" is a normal outcome, not a fault.
function _codeDiffNote(html) {
  return '<div class="code-empty-note">' + html + '</div>';
}

// A diff marker is a status, never diff text ('compacted', 'capture_failed',
// 'unavailable'). Returns the panel body for one, or '' when the diff is real.
function _diffSentinelBody(d, summary) {
  if (!d.diff) return '';
  if (d.sentinel === 'compacted') {
    // The full diff is gone but the script summary may have outlived it — the
    // two are reclaimed by different commands (`compact` vs
    // `compact --code-changes`). Show the summary only when it is still real
    // text: once it has been compacted too it is a `[compacted…]` marker, and
    // feeding a status string to the diff renderer drew it as diff content,
    // split across lines on its `; ` separator. The notice above already says
    // the diff was compacted, so a second marker adds nothing.
    const haveSummary = summary && !String(summary).startsWith('[compacted');
    return _diffNotice(esc(d.diff), d.commit
      ? 'To recover: git diff ' + esc(d.commit) + '~1 ' + esc(d.commit) : '')
      + (haveSummary ? '<div class="code-changes"><div class="change-item">'
        + _renderCodeChangeParts(summary) + '</div></div>' : '');
  }
  if (d.sentinel === 'capture_failed') {
    return _diffNotice('Uncommitted changes could not be captured for this run',
      'git diff failed at capture time — not the same as a clean tree');
  }
  if (d.sentinel === 'unavailable') {
    return _diffNotice('The stored diff for this run is no longer available',
      'its deduplicated body was removed — not the same as a clean tree');
  }
  return '';
}

// The commit hash, linked to that commit on the hosted repository when the
// server could build a URL for it (origin on GitHub/GitLab/Bitbucket). Only an
// https URL is ever made a link.
function _commitHtml(exp) {
  const sha = esc((exp.git_commit || '--').slice(0, 7));
  const url = exp.git_commit_url || '';
  if (!url || !/^https:\/\//.test(url)) return sha;
  return '<a href="' + esc(url) + '" target="_blank" rel="noopener noreferrer" '
    + 'title="Open this commit on ' + esc(url.split('/')[2] || 'the host') + '">'
    + sha + ' ↗</a>';
}

function _diffActionsHtml(exp) {
  return '<span style="float:right;font-size:12px;font-weight:normal">'
    + '<button class="action-btn" style="padding:1px 8px" onclick="event.stopPropagation();exportDiff(\''
    + exp.id + '\')">Export</button>'
    + '<button class="action-btn" style="padding:1px 8px;margin-left:4px" onclick="event.stopPropagation();copyDiff(\''
    + exp.id + '\')" title="Copy this diff as markdown">Copy</button>'
    + '<button class="action-btn" style="padding:1px 8px;margin-left:4px" onclick="event.stopPropagation();exportPatch(\''
    + exp.id + '\')" title="Download the raw diff as a .patch file for git apply">Export .patch</button>'
    + '<button class="action-btn" style="padding:1px 8px;margin-left:4px" onclick="event.stopPropagation();compactDiff(\''
    + exp.id + '\')">Compact</button></span>';
}

// What this panel says about the run's *own* script when the script isn't among
// the changed files. The repo being dirty elsewhere is not an answer to "did the
// code I ran differ from the commit?", and that question is why the run detail
// shows a diff at all. One implementation for both callers — a tree with other
// changes (`dirty`, which adds where to look) and a wholly clean one — since
// the three statuses and their wording drift the moment they are written twice.
function _scriptStatusNote(exp, status, recover, dirty) {
  const name = esc(pathBase(exp.script)) || 'This script';
  if (status === 'untracked') {
    return _codeDiffNote('<code>' + name + '</code> isn\'t tracked by git, so'
      + ' there\'s no committed version to diff against.' + recover);
  }
  if (status === 'no_git') {
    return _codeDiffNote('This project isn\'t a git repository, so there\'s no'
      + ' commit to diff against.' + recover);
  }
  if (exp.git_commit) {
    return _codeDiffNote('<code>' + name + '</code> had no uncommitted changes'
      + ' — it matched commit <code>' + esc(exp.git_commit.slice(0, 7))
      + '</code> when it ran.'
      + (dirty ? ' The changes below are elsewhere in the tree.' : ''));
  }
  return '';
}

// Everything in the working tree that isn't the run's script. Folded away by
// default when the script itself is what the reader came for, so the panel
// leads with this run's code instead of whatever else was dirty at the time.
function _otherFilesHtml(parts) {
  if (parts.headerless) return '<div class="diff-view">' + parts.otherHtml + '</div>';
  if (!parts.otherFiles) return '';
  const n = parts.otherFiles;
  // One wording for both run types. "Other" reads against this run's own code,
  // which for a script is the group above and for a notebook is the Timeline's
  // cells — either way these are the files that aren't it.
  const label = 'Other file' + (n === 1 ? '' : 's')
    + ' in the working tree (' + n + ')';
  // Folded only when the run's own script is itself in the diff — there the
  // script group above is the answer and these are background.
  //
  // Whenever the script contributed nothing, these files ARE the changes: you
  // ran train.py and tweaked helper.py, and the tweak is the whole reason the
  // run differs from the last one. The panel this replaced rendered every file
  // expanded, so folding them here made the one edit that mattered *less*
  // visible than before the merge. Notebook runs are the same case — no script
  // group, so the tree is all there is.
  const open = parts.scriptFiles ? '' : ' open';
  return '<details class="dfile-others"' + open + '><summary>' + label
    + '</summary>' + parts.otherHtml + '</details>';
}

function _buildVarSection(varChanges) {
  if (!Object.keys(varChanges).length) return '';
  const scalars = {}, arrays = {}, other = {};
  for (const [k, v] of Object.entries(varChanges)) {
    const sv = String(v);
    if (sv.startsWith('ndarray(') || sv.startsWith('Tensor(') || sv.startsWith('DataFrame(') || sv.startsWith('Series(')) {
      arrays[k] = v;
    } else if (sv.startsWith("'") || sv.startsWith('"') || !isNaN(Number(sv)) || sv === 'True' || sv === 'False') {
      scalars[k] = v;
    } else {
      other[k] = v;
    }
  }
  let html = '<h2 class="section-toggle" onclick="this.classList.toggle(\'collapsed\')">Variables (' + Object.keys(varChanges).length + ')</h2><div class="section-body"><div class="var-changes">';
  const renderGroup = (title, vars) => {
    if (!Object.keys(vars).length) return '';
    let h = '<div class="var-section-title">' + title + ' (' + Object.keys(vars).length + ')</div><table>';
    for (const [k, v] of Object.entries(vars)) {
      let displayVal = String(v);
      if (displayVal.startsWith(k + ' = ')) displayVal = displayVal.slice(k.length + 3);
      h += '<tr><td class="var-name">' + esc(k) + '</td><td>= ' + esc(displayVal) + '</td></tr>';
    }
    return h + '</table>';
  };
  html += renderGroup('Scalars', scalars);
  html += renderGroup('Arrays & Tensors', arrays);
  html += renderGroup('Other', other);
  return html + '</div></div>';
}

function _buildDatasetsSection(datasets) {
  const keys = Object.keys(datasets || {});
  if (!keys.length) return '';
  let html = '<h2 class="section-toggle" onclick="this.classList.toggle(\'collapsed\')">Datasets (' + keys.length + ') <span class="help-icon" title="Fingerprints of dataset files/dirs passed as params, captured at run end. A changed hash means the input data changed between runs.">?</span></h2><div class="section-body"><table class="params-table"><tr><th>Param</th><th>Path</th><th>Size</th><th>Fingerprint</th></tr>';
  for (const k of keys) {
    const m = datasets[k] || {};
    const info = m.kind === 'dir' ? (m.n_files + ' files' + (m.truncated ? '+' : '')) : 'file';
    const full = m.hash || '';
    const isPartial = full.startsWith('partial:');
    const hash = full.replace('partial:', '').slice(0, 12);
    html += '<tr><td>' + esc(k) + '</td>' +
      '<td class="artifact-path-cell" title="' + esc(m.path || '') + '">' + esc(m.path || '') +
      ' <span style="color:var(--muted);font-size:11px">(' + info + ')</span></td>' +
      '<td>' + fmtBytes(m.size || 0) + '</td>' +
      '<td title="' + esc(full) + '" style="font-family:var(--font-mono);font-size:11px">' + esc(hash) +
      (isPartial ? ' <span style="color:var(--muted)" title="partial hash (large file)">~</span>' : '') + '</td></tr>';
  }
  return html + '</table></div>';
}

// The library versions the run imported (core/environment.py) — what a
// reader reproducing the number has to install. Copy gives the pip form.
function _buildEnvironmentSection(env) {
  if (!env) return '';
  const pkgs = env.packages || {};
  const keys = Object.keys(pkgs);
  const pip = keys.map(k => k + '==' + pkgs[k]).join('\n');
  let html = '<h2 class="section-toggle collapsed" onclick="this.classList.toggle(\'collapsed\')">Environment ('
    + keys.length + ' package' + (keys.length === 1 ? '' : 's') + ')'
    + ' <span class="help-icon" title="The __version__ of each third-party package this run imported, recorded at finish.">?</span>'
    + (keys.length ? '<span class="section-actions" onclick="event.stopPropagation()"><button class="copy-btn" title="Copy as name==version lines (requirements style). Module names, which usually but not always match the pip package name." onclick="copyRich(this.dataset.pip, \'\', \'the package list\')" data-pip="' + esc(pip) + '">Copy</button></span>' : '')
    + '</h2><div class="section-body"><table class="params-table">'
    + '<tr><td>Python</td><td>' + esc(((env.implementation || '') + ' ' + (env.python || '')).trim()) + '</td></tr>'
    + '<tr><td>Platform</td><td>' + esc(env.platform || '--') + '</td></tr>';
  for (const k of keys) {
    html += '<tr><td>' + esc(k) + '</td><td style="font-family:var(--font-mono)">' + esc(pkgs[k]) + '</td></tr>';
  }
  return html + '</table></div>';
}

// The previous-same-script experiment can only change by a *new* run being
// created for that script — never by editing metrics/params/tags on the run
// currently being viewed. refreshDetail runs on every such edit and on every
// auto-refresh poll, so this single-slot cache (keyed by experiment id) keeps
// those from re-querying it every time.
let _prevByScriptCache = { id: null, data: null };

// A failed run's traceback, folded to its last lines: where the script broke
// and the error itself. Shown whole, a run started before the wrapper's own
// frames were trimmed spent a dozen lines on `runpy` above that, and the
// panel pushed the tabs a screen down on every tab of the run.
const _TB_TAIL_LINES = 6;
function _errorTracebackHtml(text) {
  const lines = String(text).replace(/\s+$/, '').split('\n');
  if (lines.length <= _TB_TAIL_LINES + 2) {
    return '<pre class="error-panel-tb">' + esc(text) + '</pre>';
  }
  // From the innermost frame (where it broke) to the end: a fixed tail of an
  // older run still showed the `<frozen runpy>` frames above it.
  let from = lines.length - _TB_TAIL_LINES;
  for (let i = lines.length - 1; i >= 0; i--) {
    if (/^\s*File "/.test(lines[i])) { from = i; break; }
  }
  return '<pre class="error-panel-tb tb-tail">' + esc(lines.slice(Math.max(0, from)).join('\n')) + '</pre>'
    + '<pre class="error-panel-tb tb-full">' + esc(text) + '</pre>'
    + '<button class="error-panel-more" onclick="toggleErrorTraceback(this)" data-n="' + lines.length + '">'
    + 'Show the whole traceback (' + lines.length + ' lines)</button>';
}

function toggleErrorTraceback(btn) {
  const panel = btn.closest('.error-panel');
  if (!panel) return;
  const open = panel.classList.toggle('tb-open');
  btn.textContent = open ? 'Show only the last lines'
    : 'Show the whole traceback (' + btn.dataset.n + ' lines)';
}

async function refreshDetail(id, opts) {
  // `opts.keepSidebar` marks a lateral move between runs (the filmstrip, the
  // vs-previous links, returning from the matrix) rather than an entry into the
  // detail view. The name is historical: opening a run no longer touches the
  // rail at all — it stays however the reader left it — so the flag now only
  // decides whether the run's address is pushed or replaced.
  const lateral = opts && opts.keepSidebar;
  const isInitialEntry = currentDetailId !== id ||
    document.getElementById('detail-view').style.display === 'none';
  // The panel HTML below is rebuilt from scratch with Overview active, so an
  // in-place refresh (auto-refresh poll on a running run, logging a metric, a
  // tag edit) would yank the user off whatever tab they opened — it's restored
  // after the rewrite.
  //
  // Moving to a *different* run used to reset that to Overview. But comparing
  // two runs' images means opening one, Images, back, opening the next,
  // Images — the tab is the question you are asking, and it does not change
  // because the run did. The tab now survives the move; the restore below
  // falls back to Overview if the new run has no such tab.
  // A rebuild would delete an open notes editor with the draft in it.
  _commitOpenNoteEdit();
  // Another run: its params card starts collapsed and unfiltered. A poll of
  // the same run keeps what the reader opened.
  if (currentDetailId !== id) {
    _paramsExpanded = false; _paramsFilter = ''; _notesCapOpen = false;
    _filesCounts = {expId: '', images: null, data: null, artifacts: 0};
    _filesFilter = ''; imageSearch = '';
  }
  currentDetailId = id;
  showDetailView();
  // An address, so a reload reopens this run instead of the experiments list,
  // and the browser's Back steps out of it. Lateral moves replace the entry so
  // Back leaves the run view rather than walking the filmstrip.
  if (isInitialEntry) _pushViewHash(_currentRunHash(id), lateral);
  renderExpList();

  // Show a loading skeleton only on first entry to this experiment, so an
  // in-place refresh (logging a metric, auto-poll) doesn't flicker the panel.
  const _panel = document.getElementById('detail-panel');
  if (_panel && isInitialEntry) _panel.innerHTML = _detailLoadingHtml();

  const needsPrevFetch = _prevByScriptCache.id !== id;
  let exp, metricsData, diffData, prevByScript;
  try {
    [exp, metricsData, diffData, prevByScript] = await Promise.all([
      api('/api/experiment/' + id),
      api('/api/metrics/' + id),
      api('/api/diff/' + id),
      needsPrevFetch ? api('/api/experiment/' + id + '/prev-by-script') : Promise.resolve(_prevByScriptCache.data),
    ]);
    if (needsPrevFetch) _prevByScriptCache = { id, data: prevByScript };
  } catch (err) {
    // User navigated to another experiment while we were fetching — don't
    // clobber the panel they're now looking at.
    if (currentDetailId !== id) return;
    if (_panel) _panel.innerHTML = _detailErrorHtml(id, 'Could not load experiment (network error).');
    return;
  }
  // The fetches above are async; a later click may have changed currentDetailId
  // before our responses landed. Bail before any DOM write so a slow response
  // for experiment A can't overwrite the panel now showing experiment B.
  if (currentDetailId !== id) return;
  // A missing run is `{error: "not found"}` with no id. `exp.error` alone is
  // not a failure: on a failed run it is the captured traceback, and testing
  // it here turned every failed run into an error screen that couldn't open.
  if (!exp || !exp.id) {
    if (_panel) _panel.innerHTML = _detailErrorHtml(id, (exp && exp.error) || 'Experiment not found.');
    return;
  }
  // Opened as `#run=<prefix>` (a pasted link, a reload), the run was so far
  // named by that prefix, and every `currentDetailId === exp.id` check — the
  // sidebar highlight, stage/study/inline-edit refreshes, the notes repaint —
  // silently missed. From here on it is named by its full id.
  if (exp.id !== id) {
    currentDetailId = exp.id;
    _pushViewHash(_currentRunHash(exp.id), true);
  }
  // The run is open from here: the rail marks it (it was drawn before the
  // data, and under a prefix, unmarked) and brings it into view on entry.
  if (_detailLoadedId !== exp.id) {
    _detailLoadedId = exp.id;
    renderExpList();
    if (isInitialEntry) _revealOpenRun();
  }

  const regularParams = {};
  const codeChanges = {};
  const varChanges = {};
  let cellsRan = null;
  for (const [k, v] of Object.entries(exp.params)) {
    if (k === '_code_changes' || k.startsWith('_code_change/')) {
      codeChanges[k] = v;
    } else if (k.startsWith('_var/')) {
      varChanges[k.slice(5)] = v;
    } else if (k.startsWith('_result:')) {
      // Legacy _result:* params — skip (migrated to metrics table)
    } else if (k === '_script_hash' || k === '_cells_ran' || k === '_result_source') {
      if (k === '_cells_ran') cellsRan = v;
    } else if (isUserParamKey(k)) {
      regularParams[k] = v;
    }
    // Anything else is `_`-prefixed bookkeeping with a home of its own
    // (`_tags` → the tag list, `_code_snapshot` → the Code changes panel,
    // `_dataset_manifest` → Datasets) and is not a param the user set.
  }

  const paramSources = exp.param_sources || {};
  const paramRows = Object.entries(regularParams).map(([k,v]) => {
    const src = paramSources[k] || 'auto';
    const isManual = src === 'manual';
    const keyColor = isManual ? 'var(--tl-metric)' : 'var(--blue)';
    const keyAttrs = isManual
      ? ` class="editable-hint" ondblclick="startParamRename('${exp.id}','${escJsAttr(k)}',this)" title="Double-click to rename"`
      : '';
    const valAttrs = isManual
      ? ` class="editable-hint" ondblclick="startParamEdit('${exp.id}','${escJsAttr(k)}',this)" title="Double-click to edit"`
      : '';
    const delBtn = isManual
      ? `<span class="result-del-x" onclick="event.stopPropagation();deleteParam('${exp.id}','${escJsAttr(k)}')" title="Delete">&times;</span>`
      : '';
    return `<tr class="param-row" data-pkey="${esc(k)}" data-pval="${esc(JSON.stringify(v))}"><td style="color:${keyColor}"${keyAttrs}>${esc(k)}</td><td${valAttrs}>${esc(JSON.stringify(v))}</td><td><span class="source-badge ${src}">${src}</span> ${delBtn}</td></tr>`;
  }).join('');

  // "What changed" card — auto-diffs params against the previous run of the
  // same script, so a run left with its auto-generated name still shows what
  // was actually tried differently (no rename required).
  let whatChangedHtml = '';
  if (prevByScript && prevByScript.id) {
    const prevParams = prevByScript.params || {};
    const changeKeys = [...new Set([...Object.keys(regularParams), ...Object.keys(prevParams)])]
      .filter(isUserParamKey).sort();
    const changedRows = changeKeys.map(k => paramDiffRow(k, prevParams, regularParams))
      .filter(r => r.differs).map(r => r.html);
    const paramsBody = changeTableHtml(['Param', 'Previous', 'This run'], changedRows,
      'No parameter changes since the previous run — same config, different attempt.');

    const prevMetrics = prevByScript.metrics || {};
    // exp.metrics is already fetched for this page load — reuse it for the
    // current run's last-per-key values instead of a second server round trip
    // (shares latestMetricsMap with compare.js's m1/m2 derivation).
    const curMetrics = latestMetricsMap(exp.metrics);
    const metricKeys = [...new Set([...Object.keys(curMetrics), ...Object.keys(prevMetrics)])].sort();
    const metricRows = metricKeys.map(k => {
      const before = prevMetrics[k], after = curMetrics[k];
      // A metric present on only one run isn't a value change — it was simply
      // not measured on the other side. Skip it so the card doesn't flood with
      // "—→value" rows when the previous run logged no (or different) metrics.
      if (before === undefined || after === undefined) return null;
      const dir = metricJudgedDirection(k, [exp, prevByScript]);
      const { differs, html: delta } = metricDelta(before, after, k, dir);
      if (!differs) return null;
      const [sb, sa] = fmtMetricPair(before, after);
      const logged = dir === 0 ? ' <span class="metric-logged">logged</span>' : '';
      return `<tr><td>${esc(abbrevMetric(k))}${logged}</td><td>${esc(sb)}</td><td>${esc(sa)}</td><td>${delta}</td></tr>`;
    }).filter(Boolean);
    const metricsBody = changeTableHtml(['Metric', 'Previous', 'This run', 'Delta'], metricRows);

    // How much earlier, not just when: a minute-resolution timestamp doesn't say
    // which of the two runs came first (see relEarlier).
    const prevAge = relEarlier(prevByScript.created_at, exp.created_at);
    const prevWhen = prevAge || fmtDt(prevByScript.created_at);
    // Collapsed: the "vs previous run" strip at the top of the page is the
    // summary, and this card is its full diff (the strip links here). Both
    // open showed the same comparison twice, one screen apart. Once opened it
    // stays open across this run's rebuilds (a live run's poll, an edit), which
    // re-render Overview and used to snap it shut under the reader.
    const wcOpen = _whatChangedOpenFor === exp.id;
    whatChangedHtml = `<div class="what-changed-card" id="what-changed-card">
      <h2 class="section-toggle${wcOpen ? '' : ' collapsed'}" onclick="_toggleWhatChanged(this, '${escJsAttr(exp.id)}')">What changed — full diff <span style="font-weight:normal;font-size:12px;color:var(--muted)" title="${esc(prevByScript.name)} — started ${esc(fmtDtFull(prevByScript.created_at))}">vs "${esc(shortRunLabel(prevByScript.name, undefined, prevByScript.script))}" — ${esc(prevWhen)}</span>${_baselineFailedTag(prevByScript.status)}
        <span class="section-actions" onclick="event.stopPropagation()"><button class="copy-btn" onclick="copyWhatChanged('${escJsAttr(prevByScript.id)}','${escJsAttr(exp.id)}')" title="Copy what changed — pastes as tables into OneNote or Word, as markdown elsewhere">Copy</button><button class="copy-btn" onclick="exportWhatChanged('${escJsAttr(prevByScript.id)}','${escJsAttr(exp.id)}')" title="Download what changed as markdown, with the code patch">Export</button><button class="copy-btn" onclick="compareWithPrevious('${prevByScript.id}','${exp.id}')" title="Open full side-by-side compare">Compare</button></span>
      </h2>
      <div class="section-body">${_baselineFailedNote(prevByScript.status, metricRows.length)}${paramsBody}${metricsBody}
        <div class="wc-code" id="wc-code-${esc(exp.id)}">${_wcCodeBlockHtml(prevByScript.id, exp.id)}</div>
      </div>
    </div>`;
  }
  if (!whatChangedHtml) whatChangedHtml = _whatChangedEmptyHtml(exp);

  const addParamForm = `<div class="artifact-add-form" style="margin-top:8px" id="add-param-form-${exp.id}">
    <input type="text" id="param-key-${exp.id}" placeholder="Key" style="width:160px" onkeydown="if(event.key==='Enter')addParam('${exp.id}')">
    <input type="text" id="param-val-${exp.id}" placeholder="Value (JSON or text)" style="width:200px" onkeydown="if(event.key==='Enter')addParam('${exp.id}')">
    <button onclick="addParam('${exp.id}')">+ Add Param</button>
  </div>`;

  // Build unified metrics rows grouped by prefix (train/*, test/*, val/*, etc.)
  function buildMetricRow(m, showFullKey) {
    const src = m.source || 'auto';
    const isManual = src === 'manual';
    const keyColor = isManual ? 'var(--tl-metric)' : 'var(--green)';
    const delBtn = `<span class="result-del-x" onclick="event.stopPropagation();deleteMetric('${exp.id}','${escJsAttr(m.key)}')" title="Delete all">&times;</span>`;
    const editAttr = isManual ? ` class="editable-hint" ondblclick="startResultEdit('${exp.id}','${escJsAttr(m.key)}',this)" title="Double-click to edit"` : '';
    const displayKey = showFullKey ? abbrevMetric(m.key) : abbrevMetric(m.key.includes('/') ? m.key.split('/').slice(1).join('/') : m.key);
    const sMin = m.step_min, sMax = m.step_max;
    const stepStr = sMin == null ? '--' : (sMin === sMax ? String(sMin) : sMin + '-' + sMax);
    return `<tr><td style="color:${keyColor}" class="editable-hint" ondblclick="startMetricRename('${exp.id}','${escJsAttr(m.key)}',this)" title="${esc(m.key)} — double-click to rename">${esc(displayKey)}${metricShadowsSetting(m.key, [exp]) ? ' <span class="metric-logged" title="A logged value of the setting of the same name, not a result">logged</span>' : ''}</td><td${editAttr}>${m.last?.toFixed(4) ?? '--'}</td><td>${m.min?.toFixed(4) ?? '--'}</td><td>${m.max?.toFixed(4) ?? '--'}</td><td style="font-size:12px;color:var(--muted)">${stepStr}</td><td><span class="source-badge ${src}">${src}</span> ${delBtn}</td></tr>`;
  }
  // Group metrics by prefix
  const metricGroups = {};
  for (const m of exp.metrics) {
    const slashIdx = m.key.indexOf('/');
    const group = slashIdx > 0 ? m.key.slice(0, slashIdx) : '';
    (metricGroups[group] = metricGroups[group] || []).push(m);
  }
  const groupKeys = Object.keys(metricGroups).sort((a, b) => a === '' ? 1 : b === '' ? -1 : a.localeCompare(b));
  let metricRows = '';
  const thead = '<tr><th>Key</th><th>Last</th><th>Min</th><th>Max</th><th>Steps</th><th>Source</th></tr>';
  if (groupKeys.length <= 1) {
    // No grouping needed — single flat table, show abbreviated full key
    metricRows = exp.metrics.map(m => buildMetricRow(m, true)).join('');
    if (metricRows) metricRows = '<table class="metrics-table">' + thead + metricRows + '</table>';
  } else {
    // Grouped tables with prefix headers
    for (const g of groupKeys) {
      const label = g || 'Other';
      const items = metricGroups[g];
      metricRows += '<div class="metric-group"><h3 class="metric-group-header" onclick="this.parentElement.classList.toggle(\'collapsed\')">' + esc(label) + ' <span style="font-weight:normal;font-size:12px">(' + items.length + ')</span></h3>';
      metricRows += '<table class="metrics-table">' + thead;
      for (const m of items) metricRows += buildMetricRow(m);
      metricRows += '</table></div>';
    }
  }

  const artTotal = exp.artifacts.length;
  const artSummary = _summarizeArtifacts(exp.artifacts);
  const artGrouped = artTotal > ARTIFACT_GROUP_THRESHOLD && artSummary.byDir.length > 1;
  // Grouping *is* the truncation, so the flat "first 50 rows" cap is switched
  // off when it applies. Running both meant a group could be expanded and still
  // show nothing, because its rows sat past the flat cutoff.
  const artTruncated = !artGrouped && artTotal > ARTIFACT_TRUNCATE_THRESHOLD;
  // `i` is only meaningful for the flat list; the grouped branch never
  // truncates, so it passes no index and no row is marked overflow.
  const artRowHtml = (a, i) => {
    const kind = artifactKind(a.path);
    const viewBtn = (kind === 'log' || kind === 'data')
      ? `<button onclick="viewLogFile('${escJsAttr(a.path)}','${escJsAttr(a.label)}')" title="View contents">view</button>`
      : '';
    const searchKey = ((a.label || '') + ' ' + (a.path || '')).toLowerCase();
    const overflow = i >= ARTIFACT_TRUNCATE_THRESHOLD ? ' overflow' : '';
    return `<tr data-artifact-search="${esc(searchKey)}" class="artifact-row-tr${overflow}"><td><div class="artifact-row">${artifactTypeBadge(a.path)} ${esc(a.label)}${_artifactLinkBadge(a)}</div></td><td class="artifact-path-cell" title="${esc(a.path)}">${esc(a.path)}</td><td><div class="artifact-actions">${viewBtn}<button onclick="editArtifact('${exp.id}','${escJsAttr(a.label)}','${escJsAttr(a.path)}')">edit</button><button class="art-del" title="Remove this record from the run. The file on disk is not touched." onclick="unlinkArtifact('${exp.id}','${escJsAttr(a.label)}','${escJsAttr(a.path)}')">unlink</button></div></td></tr>`;
  };
  const artGroupRowHtml = (a) => artRowHtml(a, 0);

  // Group by directory once there are enough artifacts for a flat list to stop
  // being readable — and only when they actually live in more than one place,
  // since a single group header over the whole list adds nothing.
  let artRows;
  if (artGrouped) {
    artRows = artSummary.byDir.map(([dir, items], gi) => {
      // Big groups start collapsed; a small one is cheaper to just show.
      const collapsed = items.length > 5 ? ' group-collapsed' : '';
      const header = `<tr class="artifact-group-row" onclick="toggleArtifactGroup('${exp.id}',${gi})">`
        + `<td colspan="3"><span class="art-group-caret"></span>`
        + `<span class="art-group-dir">${esc(dir)}</span>`
        + `<span class="art-group-count">${items.length}</span></td></tr>`;
      return `<tbody data-art-group="${gi}" class="artifact-group${collapsed}">`
        + header + items.map(artGroupRowHtml).join('') + '</tbody>';
    }).join('');
  } else {
    artRows = '<tbody>' + exp.artifacts.map(artRowHtml).join('') + '</tbody>';
  }

  const artTruncateNotice = artTruncated
    ? `<div class="artifact-truncate-notice" id="art-truncate-${exp.id}">
         <span>Showing ${ARTIFACT_TRUNCATE_THRESHOLD} of ${artTotal} artifacts.</span>
         <button onclick="showAllArtifacts('${exp.id}')">Show all ${artTotal}</button>
       </div>`
    : '';
  const artTableClass = artTruncated ? 'params-table truncated' : 'params-table';
  // Header summary + start-collapsed, so a run with thousands of checkpoints
  // doesn't push params, metrics and charts off the screen on open.
  const artTypeSummary = artTotal > ARTIFACT_GROUP_THRESHOLD
    ? ' · ' + artSummary.byType.map(([k, n]) => n + ' ' + k).join(', ')
    : '';
  const artSectionClass = artTotal > ARTIFACT_COLLAPSE_THRESHOLD
    ? 'section-toggle collapsed' : 'section-toggle';

  const addArtifactForm = `<div class="artifact-add-form" id="add-artifact-form-${exp.id}">
    <input type="text" id="art-label-${exp.id}" placeholder="Label (e.g. model_v2)" style="width:210px">
    <input type="text" id="art-path-${exp.id}" placeholder="Path (e.g. outputs/model.pt)" style="width:280px">
    <button onclick="addArtifact('${exp.id}')">+ Add Artifact</button>
  </div>`;

  const logResultForm = `<div class="artifact-add-form" style="margin-top:8px;align-items:center;gap:4px" id="log-result-form-${exp.id}">
    <input type="text" id="result-key-${exp.id}" list="metric-suggestions-${exp.id}" placeholder="Metric key" style="width:150px" autocomplete="off">
    <datalist id="metric-suggestions-${exp.id}"></datalist>
    <input type="text" id="result-val-${exp.id}" placeholder="Value" style="width:80px" onkeydown="if(event.key==='Enter')logMetric('${exp.id}')">
    <input type="text" id="result-step-${exp.id}" placeholder="Step" style="width:55px;font-size:12px" title="Optional step number">
    <button onclick="logMetric('${exp.id}')">+ Log</button>
    <button onclick="openManageResultTypes()" style="background:transparent;color:var(--muted);border:none;font-size:16px;padding:0 4px;cursor:pointer;line-height:1" title="Manage metric types">&#9881;</button>
  </div>`;

  // Section blocks (built by dedicated helpers to keep this function readable)
  const codeHtml = _buildCodeSection(codeChanges, exp, diffData);
  const varHtml = _buildVarSection(varChanges);
  const datasetsHtml = _buildDatasetsSection(exp.datasets) + _buildEnvironmentSection(exp.environment);

  // The working-tree diff is rendered by _buildCodeSection above — one panel,
  // not a second copy of the same lines against the same commit. `diffCompacted`
  // is still needed for the one-line Uncommitted stat in the info grid.
  const diffCompacted = diffData.sentinel === 'compacted';

  // Reproduce box — show the command in the user's preferred form (plain
  // `python …` vs tracked `exptrack run …`) with a toggle when both apply.
  let reproHtml;
  if (exp.command) {
    const reproCmd = _preferredReproForm(exp.command);
    const alt = _reproFormAlt(reproCmd);
    const toggleBtn = alt
      ? '<button class="copy-btn" onclick="toggleReproduceForm()" title="Switch between plain python and tracked exptrack run">⇄ ' + (_reproIsTracked(reproCmd) ? 'python' : 'exptrack') + '</button>'
      : '';
    reproHtml = '<div class="reproduce-box"><div class="reproduce-header"><span class="label">Reproduce</span><span>'
      + toggleBtn
      + '<button class="copy-btn" onclick="saveReproduceToCommands(\'' + exp.id + '\')" title="Save to Commands notepad">&gt;_ Save</button>'
      + '<button class="copy-btn" data-cmd="' + esc(reproCmd).replace(/"/g, '&quot;') + '" onclick="navigator.clipboard.writeText(this.dataset.cmd).then(()=>owlSay(\'Copied!\'))">Copy</button>'
      + '</span></div><code class="reproduce-cmd editable-hint" id="detail-command" ondblclick="startDetailCommandEdit(\'' + exp.id + '\')" title="Double-click to edit">'
      + esc(reproCmd) + '</code></div>';
  } else {
    reproHtml = '<div class="reproduce-box"><div class="reproduce-header"><span class="label">Reproduce</span></div><code class="reproduce-cmd editable-hint" id="detail-command" ondblclick="startDetailCommandEdit(\'' + exp.id + '\')" title="Double-click to add command" style="color:var(--muted);cursor:pointer">double-click to add command</code></div>';
  }

  // The run's studies then tags, as in the table's Labels cell, with
  // `+ label` opening the labelling box (also the L key's anchor). A label
  // here is not a filter: the run page has no list to narrow.
  const labelsHtml = '<span class="detail-labels" id="detail-labels-area">'
    + labelsCellHtml(exp, {page: true}) + '</span>';

  // Session origin back-link: when a run came from (or is linked to) a Session
  // Trees node, show a breadcrumb back to the session/checkpoint/branch so the
  // run can be traced to its exploratory context (link was tree→exp only).
  const so = exp.session_origin;
  const sessionOriginHtml = so ? (
    '<div class="session-origin-banner" onclick="openSessionNode(\'' +
      escJsAttr(so.session_id) + '\',\'' + escJsAttr(so.node_id) + '\')" ' +
      'title="Open this run&#39;s session node">' +
      '<span class="so-icon">☰</span>' +
      '<span class="so-text">From session <strong>' + esc(so.session_name) + '</strong>' +
      // The session can be in the Trash while this run stays live — it's then
      // absent from the sessions list, so without this the banner points at
      // something the user can't otherwise reach or account for.
      (so.session_deleted ? ' <span class="so-trashed">in Trash</span>' : '') +
      (so.node_type && so.node_type !== 'root' ? ' · <span class="so-type">' + esc(so.node_type) + '</span>' : '') +
      (so.lineage && so.lineage.length ? ' · ' + so.lineage.map(esc).join(' → ') : '') +
      '</span><span class="so-go">view tree →</span></div>'
  ) : '';

  // Branch context: the other experiments tried from the same parent checkpoint,
  // with their captured results — so a promoted run keeps the exploratory
  // context it came out of (what else was tried, how it compared).
  const _sibs = (so && so.siblings) || [];
  const branchContextHtml = (so && _sibs.filter(x => !x.is_this).length) ? (
    '<div class="branch-context">' +
      '<div class="bc-title">Branches tried from the same checkpoint</div>' +
      _sibs.map(s => {
        const cls = 'bc-sib' + (s.is_this ? ' this' : '');
        const nameL = '<a class="bc-sib-name" onclick="openSessionNode(\'' +
          escJsAttr(so.session_id) + '\',\'' + escJsAttr(s.node_id) + '\');return false">' +
          esc(s.label || '(unlabeled)') + '</a>';
        const tag = s.is_this ? '<span class="bc-sib-tag this">this run</span>'
          : (s.node_type === 'abandoned' ? '<span class="bc-sib-tag ab">abandoned</span>' : '');
        const res = s.result ? '<span class="bc-sib-res" title="' + esc(s.result) + '">⤷ ' + esc(s.result) + '</span>' : '';
        const expL = s.exp_id ? '<a class="bc-sib-exp" onclick="showDetail(\'' +
          escJsAttr(s.exp_id) + '\');return false">→ exp ' + esc(s.exp_id.slice(0, 8)) + '</a>' : '';
        return '<div class="' + cls + '">' + nameL + tag + res + expL + '</div>';
      }).join('') +
    '</div>'
  ) : '';

  // Failure traceback: when a run failed, show the full captured traceback
  // (file + line) in a prominent panel so the cause is visible without
  // digging through the params table or the stderr.log file.
  // `exp.error` is the captured traceback, but a run failed via
  // `fail("message")` has only the short `error` param — panelling on the
  // traceback alone left those runs showing the failure as an ordinary param
  // row, which reads like config rather than "this run broke". Show the panel
  // when either exists, with the traceback preferred as the body.
  const errShort = (exp.params && exp.params.error != null) ? String(exp.params.error) : '';
  const errBody = exp.error || errShort;
  const errorHtml = (exp.status === 'failed' && errBody) ? (
    '<div class="error-panel"><div class="error-panel-head">' +
      '<span class="error-panel-icon">✕</span> Run failed' +
      '<button class="copy-btn" data-tb="' + esc(errBody).replace(/"/g,'&quot;') +
      '" onclick="navigator.clipboard.writeText(this.dataset.tb).then(()=>owlSay(\'Copied!\'))">Copy</button>' +
      '</div>' + _errorTracebackHtml(errBody) +
      (!exp.error ? '<div class="error-panel-note">No traceback was captured for this run.</div>' : '') +
      '</div>'
  ) : '';

  const _restoreRename = _preserveActiveRename('detail-panel');
  // A same-run rebuild (a live run's poll, an edit) rewrites the whole panel.
  // The panes on screen beside Overview hold state a rebuild would wipe — a
  // scrolled data table, an open Folders popover, a loaded timeline — so their
  // nodes are carried across, and `_showDetailTab` does not reload them.
  _keptPanes = {};
  if (!isInitialEntry) {
    for (const t of [currentDetailTab, _resolveSplit(currentDetailTab, detailSplit)]) {
      const el = t && t !== 'overview' && document.getElementById('detail-tab-' + t);
      if (el) _keptPanes[t] = el;
    }
  }
  const _restoreFocus = _holdDetailFocus();
  // #main-content is the scroller, and emptying the panel below collapses its
  // content — the browser then clamps scrollTop to 0. On a running experiment
  // that happens every metric poll, so anything below the fold scrolls itself
  // back to the top every 5 seconds. Restored right after the write, while the
  // new content (same shape, so the same height) is already laid out. A fresh
  // entry into a run should start at the top, so only an in-place refresh keeps
  // the offset.
  const _scroller = document.getElementById('main-content');
  const _keptScroll = (_scroller && !isInitialEntry) ? _scroller.scrollTop : 0;
  // Applied again after the tab restore below, which swaps which tab div is
  // displayed and can collapse the height a second time.
  const _restoreScroll = () => { if (_keptScroll) _scroller.scrollTop = _keptScroll; };
  document.getElementById('detail-panel').innerHTML = `
    <div class="detail" style="border:none;padding:4px 16px;margin:0">
      <!-- Run navigator: flip through runs in the current list -->
      <div id="detail-nav" class="run-nav"></div>

      ${_detailHeaderHtml(exp, prevByScript && prevByScript.id)}

      <!-- "What changed vs the previous run of this script" strip (L2) -->
      <div id="vs-prev-strip" class="vs-prev-strip" style="display:none"></div>
      <!-- vs the pinned reference run. A second strip rather than a toggle:
           lineage and target answer different questions and routinely disagree,
           and each names its own baseline. -->
      <div id="vs-ref-strip" class="vs-prev-strip vs-ref-strip" style="display:none"></div>

      ${sessionOriginHtml}
      ${branchContextHtml}
      ${errorHtml}

      <div class="tabs" id="detail-tabs">
        <button class="tab" data-tab="overview" onclick="switchDetailTab('overview','${escJsAttr(exp.id)}')">Overview</button>
        <button class="tab" data-tab="charts" onclick="switchDetailTab('charts','${escJsAttr(exp.id)}')">Charts</button>
        <button class="tab" data-tab="files" onclick="switchDetailTab('files','${escJsAttr(exp.id)}')">Files</button>
        <button class="tab" data-tab="code" onclick="switchDetailTab('code','${escJsAttr(exp.id)}')">Code</button>
        <button class="tab-split" onclick="toggleDetailSplit('${escJsAttr(exp.id)}')" title="Show a second tab beside this one">⫼ Split</button>
      </div>
      <div class="detail-panes" id="detail-panes">
      <div id="split-head" class="split-head"></div>

      <div id="detail-tab-overview">${_overviewHtml(exp, {
        whatChangedHtml, metricRows, logResultForm, reproHtml, labelsHtml, diffData, diffCompacted,
        paramsCard: _paramsCardHtml(exp, paramRows, addParamForm, Object.keys(regularParams).length),
      })}</div>

      <div id="detail-tab-charts" style="display:none"></div>
      <div id="detail-tab-files" style="display:none">${_filesShellHtml(exp)}</div>
      <div id="detail-tab-code" style="display:none">${_codeShellHtml(exp)}</div>
      ${_toolShellHtml('compare-within', 'Compare within', exp)}
      ${_toolShellHtml('confusion', 'Confusion matrix', exp)}
      </div>
    </div>
  `;
  for (const t in _keptPanes) {
    const fresh = document.getElementById('detail-tab-' + t);
    if (fresh) fresh.replaceWith(_keptPanes[t]);
  }
  _restoreScroll();
  _restoreRename();

  // What left Overview: the diff and what-changed card to Code › Changes,
  // variables / datasets / environment to Code › Env, artifacts to Files.
  const _chEl = document.getElementById('detail-code-changes');
  if (_chEl) _chEl.innerHTML = _codeChangesHtml(exp, codeHtml, prevByScript && prevByScript.id);
  const _envEl = document.getElementById('detail-code-env');
  if (_envEl) _envEl.innerHTML = _codeEnvHtml(exp, varHtml, datasetsHtml);
  const _artEl = document.getElementById('detail-files-artifacts');
  _filesCounts.artifacts = exp.artifacts.length;
  if (_artEl) _artEl.innerHTML = (artTotal ? '<table class="' + artTableClass + '" id="artifact-table-' + esc(exp.id)
    + '"><thead><tr><th>File</th><th>Path</th><th style="width:80px"></th></tr></thead>' + artRows + '</table>' + artTruncateNotice
    : '<p class="muted-note">No artifacts yet.</p>') + addArtifactForm;
  _applyParamsCap();

  // Prev / N of M / next through the current run list.
  renderRunNavigator(exp.id);

  // Populate the two baseline strips (async; guarded against navigation).
  loadVsPrevious(exp.id);
  // Gated on the detail payload, which already resolved whether a reference
  // exists: with none configured — the default — this would otherwise be a
  // request and a query every 5 seconds on a live run's poll, to be told no.
  if (exp.reference) loadVsReference(exp.id);
  else { const strip = document.getElementById('vs-ref-strip');
         if (strip) strip.style.display = 'none'; }

  // Cache metrics data for Charts tab and render overview preview
  _chartsMetricsData = metricsData;

  // Put the reader back on the tab and sub-view they were on (a poll rebuild
  // wrote fresh markup). Runs after _chartsMetricsData is cached so a restored
  // Charts tab renders against this refresh's data, not the previous one's.
  // Names were already resolved, so an unknown tab is Overview by now.
  _detailExp = exp;
  _showDetailTab(currentDetailTab, exp.id);
  _keptPanes = {};
  _restoreScroll();
  _restoreFocus();

  // Populate result type dropdown
  populateResultTypeDropdown(exp.id);

  // Start auto-refresh if experiment is running
  if (exp.status === 'running') {
    startAutoRefresh(exp.id);
  } else {
    stopAutoRefresh();
  }
}


// "What changed" as a document: the pair's comparison, rendered server-side by
// the same route Compare's Copy and Export use, so the card, Compare and the
// file can never disagree about what changed between the two runs. Older run
// first, matching the card's Previous / This run columns.
async function _whatChangedDocument(prevId, curId, patch) {
  const d = await postApi('/api/multi-compare',
                          {ids: [prevId, curId], metric_goals: metricPolarityGoals(),
                           document: true, patch: patch});
  if (!d || d.error || !d.markdown) {
    owlSay('Could not build what changed' + (d && d.error ? ': ' + d.error : '.'));
    return null;
  }
  return d;
}

async function copyWhatChanged(prevId, curId) {
  const d = await _whatChangedDocument(prevId, curId, false);
  if (d) await copyRich(d.markdown, d.html || '', 'what changed');
}

async function exportWhatChanged(prevId, curId) {
  const d = await _whatChangedDocument(prevId, curId, true);
  if (!d) return;
  await saveOrDownload(d.markdown, 'exptrack_what_changed_' + String(curId).slice(0, 8) + '.md',
                       'text/markdown');
  owlSay('What changed exported.');
}

// ── "vs previous run" strip (L2) ─────────────────────────────────────────────

// The code diff behind the "What changed" card. The card answers "what did I do
// differently?" — params and metrics only got half of that, since the most
// common edit in the tweak-one-line loop is to the code itself. Fetched on
// demand (a run's snapshot can be hundreds of KB, and most visits don't open
// it) and rendered with the same word-level diff renderer the Compare view uses.
// The code diff against the previous run, as a section like every other: an
// arrow header (click to open or close) with Copy diff and Export .patch on its
// right, over a body the diff opens into. Used on the Overview card and in
// Code › Changes. It was a Show/Hide button beside the arrow sections, two
// different controls for the same job.
function _wcCodeBlockHtml(prevId, curId) {
  return '<div class="wc-code-block">'
    + '<h2 class="section-toggle collapsed wc-code-head" onclick="loadWhatChangedCode(\'' + escJsAttr(prevId) + '\',\'' + escJsAttr(curId) + '\',this)"'
    + ' title="Diff this run&#39;s code against the previous run&#39;s — the script snapshot, or the notebook cells that differ">'
    + 'Code changes since the previous run<span class="section-sub wc-code-sub"></span>'
    + '<span class="section-actions" onclick="event.stopPropagation()">' + _wcCodeActionsHtml(prevId, curId) + '</span></h2>'
    + '<div class="wc-code-body" style="display:none"></div></div>';
}

async function loadWhatChangedCode(prevId, curId, head) {
  const body = head.closest('.wc-code-block').querySelector('.wc-code-body');
  const open = head.classList.toggle('collapsed') === false;
  body.style.display = open ? '' : 'none';
  if (!open || body.dataset.loaded) return;       // fetched once, then just shown/hidden
  const sub = head.querySelector('.wc-code-sub');
  sub.textContent = 'loading…';
  const data = await api('/api/compare?id1=' + encodeURIComponent(prevId)
    + '&id2=' + encodeURIComponent(curId));
  sub.textContent = '';
  if (!data || data.error) {
    body.innerHTML = _apiFailedHtml('the code changes');
    return;
  }
  // The renderer is Compare's, which brings its own "Code changes" summary;
  // here the arrow header is that summary, so its count moves up and the
  // inner one is hidden (CSS). '' means neither run captured code to compare.
  body.innerHTML = _renderCompareCodeDiff(data.code_diff, data.exp1, data.exp2)
    || '<p style="color:var(--muted);font-size:13px">No code captured for one of '
     + 'these runs, so there is nothing to diff. Scripts are snapshotted at run '
     + 'time; notebook runs compare their executed cells.</p>';
  body.querySelectorAll(':scope > details').forEach(d => { d.open = true; });
  const count = body.querySelector(':scope > details > summary .cmp-code-count, :scope > details > summary .cmp-code-none');
  if (count) sub.textContent = count.textContent;
  body.dataset.loaded = '1';
}

// Copy and Export for the code diff against the previous run, on their own —
// the card's Copy/Export carry the whole write-up, and the uncommitted-diff
// buttons in Code › Changes only show when the tree was dirty. The patch is
// the pair's, the same one Compare's Export .patch writes.
function _wcCodeActionsHtml(prevId, curId) {
  const a = escJsAttr(prevId), b = escJsAttr(curId);
  return '<span class="wc-code-actions">'
    + '<button class="copy-btn" onclick="copyWhatChangedDiff(\'' + a + '\',\'' + b + '\')" title="Copy the code diff against the previous run">Copy diff</button>'
    + '<button class="copy-btn" onclick="exportWhatChangedPatch(\'' + a + '\',\'' + b + '\')" title="Download the diff as a .patch for git apply to the previous run&#39;s code">Export .patch</button>'
    + '</span>';
}

async function _whatChangedPatch(prevId, curId) {
  const d = await _whatChangedDocument(prevId, curId, true);
  if (d && !d.patch) owlSay('No code diff against the previous run (no code change, or no code captured).');
  return d && d.patch ? d : null;
}

async function copyWhatChangedDiff(prevId, curId) {
  const d = await _whatChangedPatch(prevId, curId);
  if (d) await copyRich(d.patch, '<pre>' + esc(d.patch) + '</pre>', 'code diff');
}

async function exportWhatChangedPatch(prevId, curId) {
  const d = await _whatChangedPatch(prevId, curId);
  if (!d) return;
  await saveOrDownload(d.patch, 'exptrack_code_changes_' + String(curId).slice(0, 8) + '.patch', 'text/x-diff');
  owlSay('Saved the patch — apply it with git apply to the previous run\'s code.');
}


// ── Auto-refresh for running experiments ────────────────────────────────────

let _autoRefreshExpId = null;
let _autoRefreshMetricCount = 0;
// Set for the whole fetch-and-render cycle, so a tick that fires while the
// previous one is still working is skipped rather than stacked on top of it.
// The interval is 5s and a poll can take longer than that — a large run, a
// slow filesystem, a tunnel — and without this the requests pile up, each one
// re-rendering the panel underneath the last.
let _autoRefreshInFlight = false;

// Restarting only clears the timer. It used to call stopAutoRefresh, which
// also removes #live-badge — so a running run lost its badge the moment the
// panel that drew it finished rendering.
function startAutoRefresh(expId) {
  _clearAutoRefreshTimer();
  _autoRefreshExpId = expId;
  _autoRefreshMetricCount = 0;
  _autoRefreshInFlight = false;
  autoRefreshTimer = setInterval(() => _autoRefreshPoll(), 5000);
}

function _clearAutoRefreshTimer() {
  if (autoRefreshTimer) {
    clearInterval(autoRefreshTimer);
    autoRefreshTimer = null;
  }
}

function stopAutoRefresh() {
  _clearAutoRefreshTimer();
  _autoRefreshExpId = null;
  const badge = document.getElementById('live-badge');
  if (badge) badge.remove();
}

// ── Param mutations (manual params only) ────────────────────────────────────

async function addParam(id) {
  const keyEl = document.getElementById('param-key-' + id);
  const valEl = document.getElementById('param-val-' + id);
  if (!keyEl || !valEl) return;
  const key = keyEl.value.trim();
  const value = valEl.value;
  if (!key) { owlSay('Enter a param key'); return; }
  const d = await postApi('/api/experiment/' + id + '/add-param', {key, value});
  if (d.ok) {
    keyEl.value = ''; valEl.value = '';
    refreshDetail(id);
    loadExperiments();
    owlSay('Added param ' + key);
  } else {
    toast(d.error || 'Failed to add param');
  }
}

async function deleteParam(id, key) {
  if (!confirm('Delete param "' + key + '"?')) return;
  const d = await postApi('/api/experiment/' + id + '/delete-param', {key});
  if (d.ok) { refreshDetail(id); loadExperiments(); }
  else toast(d.error || 'Failed to delete param');
}

function startParamEdit(id, key, td) {
  if (td.querySelector('input')) return;
  const savedHtml = td.innerHTML;
  // td contains JSON.stringify(value) — pull current text as the editing seed
  const currentText = td.textContent.trim();
  const input = document.createElement('input');
  input.type = 'text';
  input.value = currentText;
  input.style.cssText = 'width:100%;font-size:13px;padding:2px 4px;font-family:inherit;box-sizing:border-box';
  td.innerHTML = '';
  td.appendChild(input);
  input.focus();
  input.select();
  const restore = () => { td.innerHTML = savedHtml; };
  const save = async () => {
    input.onblur = null;
    const val = input.value;
    if (val.trim() === currentText) { restore(); return; }
    const d = await postApi('/api/experiment/' + id + '/edit-param', {key, value: val});
    if (d.ok) { refreshDetail(id); loadExperiments(); }
    else { restore(); toast(d.error || 'Failed'); }
  };
  input.onblur = save;
  input.onkeydown = (e) => {
    if (e.key === 'Enter') { e.preventDefault(); save(); }
    else if (e.key === 'Escape') { input.onblur = null; restore(); }
  };
}

function startParamRename(id, key, td) {
  if (td.querySelector('input')) return;
  const savedHtml = td.innerHTML;
  const input = document.createElement('input');
  input.type = 'text';
  input.value = key;
  input.style.cssText = 'width:100%;padding:2px 4px;font:inherit;border:1px solid var(--blue);border-radius:3px;background:var(--card-bg);color:var(--fg)';
  td.innerHTML = '';
  td.appendChild(input);
  input.focus();
  input.select();
  const finish = async (save) => {
    input.onblur = null;
    if (save) {
      const newKey = input.value.trim();
      if (newKey && newKey !== key) {
        const d = await postApi('/api/experiment/' + id + '/rename-param', {old_key: key, new_key: newKey});
        if (d.ok) { refreshDetail(id); loadExperiments(); owlSay('Renamed: ' + newKey); return; }
        else toast(d.error || 'Failed to rename');
      }
    }
    td.innerHTML = savedHtml;
  };
  input.onkeydown = e => { if (e.key === 'Enter') finish(true); else if (e.key === 'Escape') finish(false); };
  input.onblur = () => finish(false);
}

async function _autoRefreshPoll() {
  if (!_autoRefreshExpId || currentDetailId !== _autoRefreshExpId) {
    stopAutoRefresh();
    return;
  }
  if (_autoRefreshInFlight) return;  // previous tick still running
  _autoRefreshInFlight = true;
  try {
    const exp = await api('/api/experiment/' + _autoRefreshExpId);
    // api() returns null on a failed request (it has already surfaced the
    // error bar) — reading .error off that throws into the catch below, which
    // swallows it, so one bad poll used to look identical to a healthy one.
    // `exp.error` is a failed run's traceback, not a failed request: a watched
    // run that crashed must still reach the status check below.
    if (!exp || !exp.id) return;

    // The run may have been closed, or switched away from, while we waited.
    if (!_autoRefreshExpId || currentDetailId !== _autoRefreshExpId) return;

    // Check if experiment finished. Capture the id first: stopAutoRefresh()
    // nulls _autoRefreshExpId, so reading it afterwards refreshed with null —
    // the panel became an "Experiment not found" card the moment a watched
    // run completed.
    if (exp.status !== 'running') {
      const finishedId = _autoRefreshExpId;
      stopAutoRefresh();
      await refreshDetail(finishedId);
      return;
    }

    // Check if metrics or timeline changed — refresh relevant tabs
    const newMetricCount = (exp.metrics || []).reduce((s, m) => s + (m.n || 1), 0);
    const metricsChanged = newMetricCount !== _autoRefreshMetricCount;
    _autoRefreshMetricCount = newMetricCount;

    if (metricsChanged) {
      // Refresh the active tab if it shows metrics. Charts reloads just its own
      // container — a full refreshDetail would rebuild the entire panel (and
      // every other tab's DOM) to update one chart.
      // Awaited so the in-flight guard covers the render, not just the fetch.
      // In a split both may be on screen; the Overview rebuild re-shows
      // both panes, so Charts is reloaded on its own only without it.
      if (_detailTabVisible('overview') && !_noteEdit) {
        // Not while notes are being written on this page: the rebuild commits
        // and closes the editor, which on a live run meant every few seconds.
        // The next poll after the editor closes catches up.
        await refreshDetail(_autoRefreshExpId);
      } else if (_detailTabVisible('charts')) {
        await loadChartsTab(_autoRefreshExpId);
      }
    }
  } catch (e) {
    // Silently ignore poll errors — api() has already surfaced the failure.
  } finally {
    _autoRefreshInFlight = false;
  }
}
