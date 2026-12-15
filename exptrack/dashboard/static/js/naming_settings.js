// ── Settings → Run names ───────────────────────────────────────────────────
// How generated run names are built: the date format, the length budget, the
// pattern, the folder names a path setting skips, and — per script — which
// settings the name shows. Every control saves on change through the same
// setters the CLI uses (`exptrack name-keys`), and the example under the title
// is the name the script's latest run would get.

let _namingState = null;      // last /api/naming payload
let _namingScript = '';       // script whose settings are on screen
let _namingPreviewTimer = null;

async function loadNamingSettings() {
  const box = document.getElementById('settings-naming');
  if (!box) return;
  const data = await api('/api/naming');
  if (!data || data.error) {
    box.innerHTML = '<div class="naming-msg">Couldn\'t load run-name settings'
      + (data && data.error ? ': ' + esc(data.error) : '') + '.</div>';
    return;
  }
  _namingState = data;
  const scripts = data.scripts || [];
  if (!scripts.some(s => s.script === _namingScript)) {
    _namingScript = scripts.length ? scripts[0].script : '';
  }
  renderNamingSettings();
}

function _namingEntry() {
  return ((_namingState && _namingState.scripts) || []).find(s => s.script === _namingScript) || null;
}

function renderNamingSettings() {
  const box = document.getElementById('settings-naming');
  if (!box || !_namingState) return;
  const n = _namingState.naming || {};
  const entry = _namingEntry();
  const dateOpts = [['mdy', '12.10.26'], ['readable', 'Dec10'], ['numeric', '1210'], ['none', 'No date']];
  let html = '<div class="naming-example" id="naming-example" title="The name the latest run of this script would get">'
    + esc(entry ? entry.example : 'No runs yet') + '</div>'
    + '<div class="settings-row"><label for="naming-date">Date format</label>'
    + '<select id="naming-date" onchange="saveNamingSetting({date_style: this.value})">'
    + dateOpts.map(o => '<option value="' + o[0] + '"' + (n.date_style === o[0] ? ' selected' : '') + '>'
      + o[1] + '</option>').join('') + '</select></div>'
    + '<div class="settings-row"><label for="naming-maxlen" title="Settings that don\'t fit are dropped from the end of the name; they still show under the run\'s title">Max length</label>'
    + '<input type="number" id="naming-maxlen" min="16" max="200" value="' + esc(n.max_len || 40) + '"'
    + ' oninput="previewNaming()" onchange="saveNamingSetting({max_len: Number(this.value)})"></div>'
    + '<div class="settings-row naming-wide"><label for="naming-pattern" title="Parts: {date} {script} {params} {id}. {script} is required; {id} is always kept">Pattern</label>'
    + '<input type="text" id="naming-pattern" spellcheck="false" value="' + esc(n.pattern || '') + '"'
    + ' oninput="previewNaming()" onchange="saveNamingSetting({pattern: this.value})"></div>'
    + '<div class="settings-row naming-wide"><label for="naming-generic" title="A path setting shows its last folder that isn\'t one of these — so experiments/new_one12/models shows new_one12">Skip folders</label>'
    + '<input type="text" id="naming-generic" spellcheck="false" value="' + esc((n.generic_dirs || []).join(', ')) + '"'
    + ' onchange="saveNamingSetting({generic_dirs: _namingSplit(this.value)})"></div>';
  html += _namingScriptHtml(entry);
  html += '<div class="naming-msg" id="naming-msg"></div>';
  box.innerHTML = html;
}

function _namingScriptHtml(entry) {
  const scripts = (_namingState && _namingState.scripts) || [];
  if (!scripts.length) return '<div class="naming-msg">Per-script settings appear here once a script has runs.</div>';
  let html = '<div class="settings-row"><label>Name settings for</label>';
  html += scripts.length > 1
    ? '<select onchange="_namingScript = this.value; renderNamingSettings()">'
      + scripts.map(s => '<option value="' + esc(s.script) + '"' + (s.script === _namingScript ? ' selected' : '')
        + '>' + esc(s.script) + '</option>').join('') + '</select>'
    : '<span class="naming-script">' + esc(entry.script) + '</span>';
  html += '</div>';
  const keys = entry.keys || [];
  if (!keys.length) {
    html += '<div class="naming-hint">Using the settings that changed since the previous run.</div>';
  } else {
    html += '<div class="naming-keys">' + keys.map((k, i) =>
      '<span class="name-chip naming-key">'
      + (i ? '<button class="naming-key-btn" title="Show earlier in the name" aria-label="Move ' + esc(k) + ' earlier"'
        + ' onclick="moveNamingKey(' + i + ')">‹</button>' : '')
      + '<span class="name-chip-val">' + esc(k) + '</span>'
      + '<button class="naming-key-btn" title="Remove from the name" aria-label="Remove ' + esc(k) + '"'
      + ' onclick="removeNamingKey(\'' + escJsAttr(k) + '\')">×</button></span>'
    ).join('') + '</div>';
  }
  const free = (entry.param_keys || []).filter(k => !keys.includes(k));
  html += '<div class="naming-actions">';
  if (free.length) {
    html += '<select onchange="addNamingKey(this.value)" aria-label="Add a setting to the name">'
      + '<option value="">Add setting…</option>'
      + free.map(k => '<option value="' + esc(k) + '">' + esc(k) + '</option>').join('') + '</select>';
  }
  if (keys.length) {
    html += '<button class="action-btn" onclick="setNamingKeys([])" title="Go back to naming by what changed since the previous run">Use what changed</button>';
  }
  return html + '</div>';
}

function _namingSplit(text) {
  return String(text || '').split(/[,\s]+/).map(s => s.trim()).filter(Boolean);
}

function _namingMsg(text) {
  const el = document.getElementById('naming-msg');
  if (el) el.textContent = text || '';
}

async function saveNamingSetting(change) {
  const res = await postApi('/api/config/naming', change);
  if (!res || res.error) {
    _namingMsg(res && res.error ? res.error : 'Couldn\'t save the setting.');
    return;
  }
  await loadNamingSettings();
}

// The example follows what is typed before it is saved; nothing is written.
function previewNaming() {
  clearTimeout(_namingPreviewTimer);
  _namingPreviewTimer = setTimeout(async () => {
    const entry = _namingEntry();
    if (!entry) return;
    const pattern = (document.getElementById('naming-pattern') || {}).value;
    const maxLen = Number((document.getElementById('naming-maxlen') || {}).value);
    const res = await postApi('/api/naming/preview',
      {script: entry.script, naming: {pattern: pattern, max_len: maxLen}});
    const ex = document.getElementById('naming-example');
    if (!res || res.error) {
      _namingMsg(res && res.error ? res.error : 'Couldn\'t preview the name.');
      return;
    }
    _namingMsg('');
    if (ex) ex.textContent = res.example;
  }, 250);
}

async function setNamingKeys(keys) {
  const entry = _namingEntry();
  if (!entry) return;
  const res = await postApi('/api/naming/script-keys', {script: entry.script, keys: keys});
  if (!res || res.error) {
    _namingMsg(res && res.error ? res.error : 'Couldn\'t save the name settings.');
    return;
  }
  _namingState.scripts = res.scripts || [];
  renderNamingSettings();
}

function addNamingKey(key) {
  const entry = _namingEntry();
  if (!entry || !key) return;
  setNamingKeys((entry.keys || []).concat([key]));
}

function removeNamingKey(key) {
  const entry = _namingEntry();
  if (!entry) return;
  setNamingKeys((entry.keys || []).filter(k => k !== key));
}

function moveNamingKey(i) {
  const entry = _namingEntry();
  if (!entry || i < 1) return;
  const keys = (entry.keys || []).slice();
  [keys[i - 1], keys[i]] = [keys[i], keys[i - 1]];
  setNamingKeys(keys);
}
