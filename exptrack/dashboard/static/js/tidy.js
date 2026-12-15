// Settings → Tidy: what looks safe to clean up, grouped, with a reason each.
// The same report as `exptrack tidy` (core/tidy.py). Moving runs to the Trash
// is undoable; only "Delete for good" removes anything, and only what has been
// in the Trash past the grace period.

let _tidyReport = null;
const _TIDY_RUN_GROUPS = ['crashed', 'duplicates', 'stale'];

function _tidyItemRow(it) {
  const size = it.bytes ? fmtBytes(it.bytes) : '';
  const label = it.path
    ? '<span class="storage-key" title="' + esc(it.path) + '">' +
        esc(it.path.split(/[\\/]/).slice(-2).join('/')) + '</span>'
    : '<span class="storage-key storage-exp-link" onclick="showDetail(\'' +
        escJsAttr(it.id) + '\')" title="' + esc(it.name || '') + '">' +
        esc(it.name || it.id.slice(0, 6)) + '</span>';
  return '<div class="storage-row storage-row-sub">' + label +
    '<span class="storage-val">' + esc(size) + '</span></div>' +
    '<div class="tidy-why">' + esc(it.reason) + '</div>';
}

function _tidyGroupHtml(g, settings) {
  const isTrash = g.key === 'trash';
  const verb = isTrash ? 'Delete for good…' : 'Move to Trash';
  const tip = isTrash
    ? 'Permanently delete what has been in the Trash over ' + settings.trash_days + ' days'
    : (_TIDY_RUN_GROUPS.includes(g.key)
        ? 'Hide these runs in the Trash; Restore brings them back'
        : 'Move these files to ' + (_tidyReport.files_go_to || 'the Trash'));
  return '<div class="storage-head">' + esc(g.title) + ' — ' + g.count +
      (g.bytes ? ', ' + esc(fmtBytes(g.bytes)) : '') +
      '<button class="tidy-act' + (isTrash ? ' danger' : '') + '" title="' + esc(tip) +
      '" onclick="' + (isTrash ? 'tidyEmptyTrash()' : 'tidyApplyGroup(\'' +
      escJsAttr(g.key) + '\')') + '">' + esc(verb) + '</button></div>' +
    // Every item, scrolled: the button acts on all of them, so all are shown.
    '<div class="storage-sub tidy-list">' + g.items.map(_tidyItemRow).join('') + '</div>';
}

async function loadTidy() {
  const el = document.getElementById('settings-tidy');
  if (!el) return;
  el.innerHTML = '<div class="storage-note">Looking…</div>';
  try {
    const res = await postApi('/api/tidy');
    if (!res || !res.ok) { el.textContent = 'Could not look: ' + ((res && res.error) || 'no response'); return; }
    // Stars live in this browser (localStorage), so the server cannot protect
    // them: a starred run, and its checkpoints, are taken out here before
    // they are shown or sent back, and counted in the "never suggested" line.
    let starred = 0;
    for (const g of res.groups) {
      if (g.key === 'trash') continue;
      const before = g.items.length;
      g.items = g.items.filter(it => !(it.id && pinnedIds.has(it.id)));
      starred += before - g.items.length;
      g.count = g.items.length;
      g.bytes = g.items.reduce((n, it) => n + (it.bytes || 0), 0);
    }
    _tidyReport = res;
    const groups = res.groups.filter(g => g.count);
    const p = res.protected;
    const kept = '<div class="storage-note">Never suggested: ' + p.count + ' of ' + p.runs +
      ' runs (running, starred, tagged, noted, in a study, pinned, named by you, staged, ' +
      'in a session, or among their script\'s ' + res.settings.keep_best + ' best)' +
      (starred ? '; ' + starred + ' item(s) of starred runs left out' : '') +
      '. Stars are kept in this browser: the CLI cannot see them.</div>';
    el.innerHTML = groups.length
      ? groups.map(g => _tidyGroupHtml(g, res.settings)).join('') + kept
      : '<div class="storage-row"><span>Nothing to tidy.</span></div>' + kept;
  } catch (e) {
    el.textContent = 'Could not look: ' + e.message;
  }
}

async function tidyApplyGroup(key) {
  const g = _tidyReport && _tidyReport.groups.find(x => x.key === key);
  if (!g || !g.count) return;
  const runs = _TIDY_RUN_GROUPS.includes(key);
  const where = runs ? 'the Trash (Restore brings them back)'
    : (_tidyReport.files_go_to || 'the Trash');
  const list = runs ? '' : '\n\n' + g.items.slice(0, 20).map(it => it.path).join('\n') +
    (g.items.length > 20 ? '\n… and ' + (g.items.length - 20) + ' more listed above' : '');
  if (!confirm('Move ' + g.count + ' ' + (runs ? 'run(s)' : 'item(s)') + ' (' + g.title +
               ') to ' + where + '?' + list)) return;
  try {
    // Exactly what was listed: the server re-checks each one is still a
    // candidate, so a run tagged since this loaded is left alone.
    const items = g.items.map(it => it.id && runs ? it.id : it.path);
    const res = await postApi('/api/tidy/apply', {group: key, items: items});
    if (!res || !res.ok) { toast('Error: ' + ((res && res.error) || 'failed')); return; }
    owlSay('Moved ' + (runs ? res.runs + ' run(s)' : res.files + ' item(s)') +
           (res.bytes ? ' (' + fmtBytes(res.bytes) + ')' : '') +
           (res.failed ? ' — ' + res.failed + ' left in place' : ''));
    if (runs) loadExperiments();
  } catch (e) {
    toast('Failed: ' + e.message);
  } finally {
    loadTidy();
    loadStorageInfo();
  }
}

async function tidyEmptyTrash() {
  const g = _tidyReport && _tidyReport.groups.find(x => x.key === 'trash');
  if (!g || !g.count) return;
  if (!confirm('Permanently delete ' + g.count + ' item(s) that have been in the Trash over ' +
               _tidyReport.settings.trash_days + ' days' +
               (g.bytes ? ' (' + fmtBytes(g.bytes) + ')' : '') +
               '?\n\nThis cannot be undone.')) return;
  try {
    // Exactly what the confirm counted: nothing that crossed the grace
    // period since this loaded is deleted unseen.
    const items = g.items.map(it => it.id || it.path);
    const res = await postApi('/api/tidy/empty-trash', {items: items});
    if (!res || !res.ok) { toast('Error: ' + ((res && res.error) || 'failed')); return; }
    owlSay('Deleted ' + res.runs + ' run(s) and ' + res.files + ' trash item(s)' +
           (res.bytes ? ', ' + fmtBytes(res.bytes) + ' freed' : ''));
  } catch (e) {
    toast('Failed: ' + e.message);
  } finally {
    loadTidy();
    loadStorageInfo();
  }
}
