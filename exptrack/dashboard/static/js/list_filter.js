// The run list's filter field and its actions (the group bar's Compare… and ⋯).
//
// The search box is the filter: the study and tags being filtered on show in
// it as tokens, ahead of the typed words. A filter used to be set in three
// places (this box, the labels panel's own find box, the date buttons) and none
// of them said what was narrowing the list. Typing `#tr` or `study:ba` offers
// the matching labels; picking one makes it a token. Any other text is the
// word search it always was (parseSearchQuery / runMatchesSearch).

const FILTER_SUGGEST_MAX = 8;

// ── Pure helpers ────────────────────────────────────────────────────────────

// Study first (a study is where you are), then the tags in pick order.
function filterTokens(selStudy, selTags) {
  const out = selStudy ? [{kind: 'study', name: selStudy}] : [];
  (selTags || []).forEach(name => out.push({kind: 'tag', name}));
  return out;
}

function filterTokensHtml(tokens) {
  return (tokens || []).map(t => {
    const what = t.kind === 'study' ? 'study ' : 'tag ';
    return '<span class="ff-token" title="' + esc((t.kind === 'study' ? 'Study: ' : 'Tag: ') + t.name) + '">'
      + labelSwatchHtml(t.kind, t.name) + '<span class="ff-token-name">' + esc(t.name) + '</span>'
      + '<button type="button" class="ff-token-x" aria-label="Stop filtering on ' + esc(what + t.name) + '"'
      + ' onmousedown="event.preventDefault()"'
      + ' onclick="removeFilterToken(\'' + escJsAttr(t.kind) + '\',\'' + escJsAttr(t.name) + '\')">&times;</button>'
      + '</span>';
  }).join('');
}

// The `#…` or `study:…` word the caret is at the end of, or null. `q` keeps the
// typed case (matching is case-blind); start/end bound the whole word.
function labelWordAt(value, caret) {
  const v = String(value || '');
  const at = Math.max(0, Math.min(caret == null ? v.length : caret, v.length));
  const start = v.lastIndexOf(' ', at - 1) + 1;
  let end = v.indexOf(' ', at);
  if (end < 0) end = v.length;
  if (end !== at) return null;
  const word = v.slice(start, end);
  if (word.startsWith('#')) return {kind: 'tag', q: word.slice(1), start, end};
  if (word.toLowerCase().startsWith('study:')) return {kind: 'study', q: word.slice(6), start, end};
  return null;
}

// Labels of the word's kind that contain its text, names starting with it
// first, then by name; labels already filtered on are left out.
function filterSuggestions(word, names, selected) {
  if (!word) return [];
  const q = word.q.toLowerCase();
  const skip = new Set((selected && selected[word.kind]) || []);
  const pool = ((names && names[word.kind]) || []).filter(n => !skip.has(n) && n.toLowerCase().includes(q));
  const starts = n => n.toLowerCase().startsWith(q) ? 0 : 1;
  return pool.sort((a, b) => starts(a) - starts(b) || (a.toLowerCase() < b.toLowerCase() ? -1 : 1))
    .slice(0, FILTER_SUGGEST_MAX).map(name => ({kind: word.kind, name}));
}

// The field's text with the label word taken out (it became a token).
function stripLabelWord(value, word) {
  const v = String(value || '');
  return (v.slice(0, word.start) + v.slice(word.end)).replace(/\s{2,}/g, ' ').trim();
}

// ── The field ───────────────────────────────────────────────────────────────

let _filterSuggest = {word: null, items: [], hi: 0};

function _filterInput() { return document.getElementById('main-search'); }

// Called with the labels panel (renderLabelPanel), so every repaint of the
// list repaints the tokens too.
function renderFilterField() {
  const el = document.getElementById('filter-tokens');
  if (!el) return;
  el.innerHTML = filterTokensHtml(filterTokens([...studyFilters][0] || '', [...tagFilters]));
  const input = _filterInput();
  if (input) {
    input.placeholder = (tagFilters.size || studyFilters.size) ? 'Search these runs…'
      : 'Search runs, or type # for a tag, study: for a study';
  }
}

function removeFilterToken(kind, name) {
  if (kind === 'study') selectStudy('');
  else if (tagFilters.has(name)) toggleLabelFilter('tag', name);
  const input = _filterInput();
  if (input) input.focus();
}

function _paintFilterSuggest() {
  const box = document.getElementById('filter-suggest');
  if (!box) return;
  const {items, hi} = _filterSuggest;
  if (!items.length) { box.hidden = true; box.innerHTML = ''; return; }
  box.innerHTML = items.map((it, i) =>
    '<button type="button" class="ff-suggest-item' + (i === hi ? ' is-hi' : '') + '" role="option"'
    + ' aria-selected="' + (i === hi ? 'true' : 'false') + '" onmousedown="event.preventDefault()"'
    + ' data-i="' + i + '" onclick="pickFilterSuggestion(+this.dataset.i)">' + labelSwatchHtml(it.kind, it.name)
    + '<span class="ff-suggest-name">' + esc(it.name) + '</span>'
    + '<span class="ff-suggest-kind">' + (it.kind === 'study' ? 'study' : 'tag') + '</span></button>').join('');
  box.hidden = false;
}

function closeFilterSuggest() {
  _filterSuggest = {word: null, items: [], hi: 0};
  _paintFilterSuggest();
}

function onFilterInput(input) {
  onMainSearch(input.value);
  const word = labelWordAt(input.value, input.selectionStart);
  _filterSuggest = {word, hi: 0, items: filterSuggestions(word,
    {tag: _labelNames('tag'), study: _labelNames('study')},
    {tag: [...tagFilters], study: [...studyFilters]})};
  _paintFilterSuggest();
  // The panel narrows to the labels being typed, as its own find box used to.
  const q = word ? word.q : '';
  if (q !== _labelPanelQuery) { _labelPanelQuery = q; renderLabelPanel(); }
}

function pickFilterSuggestion(i) {
  const it = _filterSuggest.items[i];
  const input = _filterInput();
  if (!it || !input) return;
  const word = _filterSuggest.word;
  input.value = word ? stripLabelWord(input.value, word) : input.value;
  closeFilterSuggest();
  _labelPanelQuery = '';
  searchQuery = input.value;
  if (it.kind === 'study') selectStudy(it.name);
  else if (!tagFilters.has(it.name)) toggleLabelFilter('tag', it.name);
  else rerender();
  input.focus();
}

function onFilterKeydown(ev) {
  const input = ev.target;
  const s = _filterSuggest;
  if (s.items.length && (ev.key === 'ArrowDown' || ev.key === 'ArrowUp')) {
    ev.preventDefault();
    s.hi = (s.hi + (ev.key === 'ArrowDown' ? 1 : s.items.length - 1)) % s.items.length;
    _paintFilterSuggest();
  } else if (s.items.length && (ev.key === 'Enter' || ev.key === 'Tab')) {
    ev.preventDefault();
    pickFilterSuggestion(s.hi);
  } else if (ev.key === 'Escape' && s.items.length) {
    ev.preventDefault();
    closeFilterSuggest();
  } else if (ev.key === 'Backspace' && !input.value && input.selectionStart === 0) {
    // An empty field: Backspace takes off the last token, as in any token box.
    const tags = [...tagFilters];
    if (tags.length) { ev.preventDefault(); removeFilterToken('tag', tags[tags.length - 1]); }
    else if (studyFilters.size) { ev.preventDefault(); removeFilterToken('study', ''); }
  }
}

// ── The group bar's actions ─────────────────────────────────────────────────

// With a label filter or a search narrowing the list to two runs or more, the
// comparison is of those runs; otherwise there is no set to compare and the
// run picker opens. (The study header used to carry its own copy of this.)
function compareFromList() {
  const narrowed = tagFilters.size > 0 || studyFilters.size > 0 || String(searchQuery || '').trim() !== '';
  const shown = getFilteredExperiments();
  if (narrowed && shown.length >= 2) compareRuns(shown.map(e => e.id));
  else showCompareView();
}

function closeListMenu() {
  const m = document.getElementById('list-more-menu');
  if (m) m.hidden = true;
  const b = document.getElementById('list-more-btn');
  if (b) b.setAttribute('aria-expanded', 'false');
  document.removeEventListener('mousedown', _listMenuOutside, true);
}

function _listMenuOutside(ev) {
  const wrap = document.getElementById('list-more');
  if (wrap && !wrap.contains(ev.target)) closeListMenu();
}

function toggleListMenu(btn) {
  const m = document.getElementById('list-more-menu');
  if (!m) return;
  if (!m.hidden) { closeListMenu(); return; }
  m.hidden = false;
  btn.setAttribute('aria-expanded', 'true');
  const first = m.querySelector('button');
  if (first) first.focus();
  setTimeout(() => document.addEventListener('mousedown', _listMenuOutside, true), 0);
}

function listMenuKey(ev) {
  if (ev.key === 'Escape') {
    ev.preventDefault();
    closeListMenu();
    const b = document.getElementById('list-more-btn');
    if (b) b.focus();
  }
}
