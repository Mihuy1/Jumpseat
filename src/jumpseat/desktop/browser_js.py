"""The in-page half of `browser.py`: what an accessibility tree would say about the DOM."""

SCRIPT = r"""
(() => {
const ROLES = {button: 'button', switch: 'checkbox', checkbox: 'checkbox', radio: 'radio',
  link: 'link', tab: 'tab', row: 'row', listitem: 'row', option: 'row', treeitem: 'row',
  gridcell: 'row', menuitem: 'menuitem', menuitemcheckbox: 'menuitem',
  menuitemradio: 'menuitem', combobox: 'combobox', slider: 'slider', textbox: 'textfield',
  searchbox: 'textfield'};
const CONTAINERS = '[role=row],[role=listitem],[role=dialog],[role=alertdialog],' +
  '[role=toolbar],[role=menu],[role=group],[role=region],[role=list],[role=listbox],' +
  '[role=grid],[role=navigation],[role=form],nav,main,aside,header,form,dialog';
const LISTS = '[role=grid],[role=table],[role=tree],[role=treegrid],[role=listbox],[role=list],' +
  'table,ul,ol';
const clean = s => (s || '').replace(/\s+/g, ' ').trim().slice(0, 200);
const OPTIONS = '[role=option],[role=menuitem],[role=menuitemradio],[role=menuitemcheckbox]';
const nodes = new Map();
let next = 1;

function roleOf(e) {
  const explicit = ROLES[e.getAttribute('role')];
  if (explicit) return explicit;
  switch (e.tagName) {
    case 'BUTTON': case 'SUMMARY': return 'button';
    case 'A': return e.hasAttribute('href') ? 'link' : null;
    case 'TEXTAREA': return 'textarea';
    case 'SELECT': return 'combobox';
    case 'INPUT':
      if (e.type === 'hidden') return null;
      if (e.type === 'checkbox' || e.type === 'radio') return e.type;
      if (e.type === 'range') return 'slider';
      if (['button', 'submit', 'reset'].includes(e.type)) return 'button';
      return 'textfield';
  }
  return e.getAttribute('contenteditable') === 'true' ? 'textarea' : null;
}

function labelledBy(e) {
  const ids = e.getAttribute('aria-labelledby');
  if (ids) return clean(ids.split(' ').map(i => document.getElementById(i)?.textContent).join(' '));
  return clean(e.getAttribute('aria-label'));
}

function nameOf(e, role) {
  const own = labelledBy(e);
  if (own) return own;
  if (e.labels?.length) return clean(e.labels[0].textContent);
  if (['textfield', 'textarea'].includes(role)) return clean(e.placeholder || e.title);
  if (e.tagName === 'INPUT') return clean(e.value || e.title);
  return clean(e.innerText || e.title || e.querySelector('img')?.alt);
}

function visibleRect(e) {
  if (!e.checkVisibility({opacityProperty: true, visibilityProperty: true})) return null;
  const r = e.getBoundingClientRect();
  let [l, t, right, b] = [Math.max(r.left, 0), Math.max(r.top, 0),
    Math.min(r.right, innerWidth), Math.min(r.bottom, innerHeight)];
  for (let p = e.parentElement; p && p !== document.body; p = p.parentElement) {
    if (getComputedStyle(e).position === 'fixed') break;
    if (getComputedStyle(p).overflow === 'visible') continue;
    const c = p.getBoundingClientRect();
    [l, t] = [Math.max(l, c.left), Math.max(t, c.top)];
    [right, b] = [Math.min(right, c.right), Math.min(b, c.bottom)];
  }
  if (right - l < 3 || b - t < 3) return null;
  const hit = document.elementFromPoint((l + right) / 2, (t + b) / 2);
  if (!hit || !(e.contains(hit) || hit.closest('label')?.control === e)) return null;
  return [l, t, right - l, b - t];
}

function contextOf(e) {
  for (let p = e.parentElement?.closest(CONTAINERS); p; p = p.parentElement?.closest(CONTAINERS)) {
    const name = labelledBy(p);
    if (name) return name;
  }
  return '';
}

function describe(e) {
  const role = roleOf(e) || 'text';
  const rect = visibleRect(e);
  if (!rect) return null;
  const secure = e.tagName === 'INPUT' && e.type === 'password';
  const name = role === 'text' ? clean(e.innerText) : nameOf(e, role);
  let value = null, checked = null;
  if (['textfield', 'textarea'].includes(role) && !secure) value = e.value ?? e.innerText;
  if (role === 'slider') value = e.getAttribute('aria-valuetext') || e.value;
  if (role === 'combobox')
    value = e.tagName === 'SELECT' ? e.selectedOptions[0]?.label ?? ''
      : e.tagName === 'INPUT' ? e.value : clean(e.innerText);
  if (role === 'checkbox' || role === 'radio' || e.hasAttribute('aria-checked')) {
    const state = e.getAttribute('aria-checked');
    checked = e.tagName === 'INPUT' ? (e.indeterminate ? null : e.checked)
      : state === 'true' ? true : state === 'false' ? false : null;
  }
  const expansion = e.getAttribute('aria-expanded');
  const expanded = expansion === 'true' ? true : expansion === 'false' ? false : null;
  const summary = e.tagName === 'SUMMARY' && e.parentElement?.tagName === 'DETAILS' &&
    e === e.parentElement.querySelector(':scope > summary');
  const folds = ['button', 'link', 'row', 'checkbox', 'combobox'].includes(role);
  const open_state = !folds ? null : expanded ?? (summary ? e.parentElement.open : null);
  const popup = role === 'combobox' ? e.getAttribute('aria-controls') || ''
    : e.matches(OPTIONS) ? e.parentElement?.closest('[role=listbox],[role=menu]')?.id || '' : '';
  const menu = role === 'combobox' && expanded && document.getElementById(popup);
  const canEdit = ['textfield', 'textarea'].includes(role) || role === 'combobox' && (e.tagName === 'INPUT' || e.isContentEditable);
  if (!e.__uid) e.__uid = next++;
  nodes.set(e.__uid, e);
  const range = role === 'slider' && e.type === 'range';
  return {uid: e.__uid, role, name, rect, value, checked, secure, context: contextOf(e),
    expanded, open_state, popup, option_count: menu ? menu.querySelectorAll(OPTIONS).length : null,
    href: role === 'link' && e.tagName === 'A' ? e.href : '',
    low: range ? +(e.min || 0) : null, high: range ? +(e.max || 100) : null,
    enabled: !e.disabled && e.getAttribute('aria-disabled') !== 'true',
    focused: document.activeElement === e,
    selected: e.getAttribute('aria-selected') === 'true' || e.hasAttribute('aria-current'),
    editable: canEdit && !e.readOnly && !e.disabled,
    native_id: e.id || '', list: role === 'row' ? listOf(e) : ''};
}

function listOf(e) {
  const list = e.parentElement?.closest(LISTS);
  if (!list) return '';
  if (!list.__uid) list.__uid = next++;
  return String(list.__uid);
}

// What the page says about each list as a whole, whatever part of it is in view.
function listInfos(elements) {
  const infos = {};
  for (const list of document.body.querySelectorAll(LISTS)) {
    if (!list.checkVisibility() || list.closest('[aria-hidden=true]')) continue;
    const rows = [...list.querySelectorAll('*')].filter(
      e => roleOf(e) === 'row' && e.parentElement.closest(LISTS) === list);
    if (!rows.length && !list.__uid) continue;
    if (!list.__uid) list.__uid = next++;
    const id = String(list.__uid);
    const marked = rows.some(r => r.hasAttribute('aria-selected') || r.hasAttribute('aria-current'));
    const on = r => r.getAttribute('aria-selected') === 'true' || r.hasAttribute('aria-current');
    infos[id] = {selected: marked ? rows.filter(on).length : null,
      unseen: Math.max(rows.length - elements.filter(d => d.list === id).length, 0),
      focused: list.contains(document.activeElement)};
  }
  return infos;
}

const hasOwnText = e => [...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());

function observe() {
  nodes.clear();
  const elements = [], covered = [];
  let shortened = false;
  for (const e of document.body.querySelectorAll('*')) {
    if (e.closest('[aria-hidden=true]')) continue;
    const role = roleOf(e);
    if (!role) {
      if (e.closest('svg,script,style,label') || covered.some(c => c.contains(e))) continue;
      if (e.closest('button,a[href],[role=button],[role=row],[role=menuitem],[role=tab],' +
          '[role=link],[role=option],[role=combobox],[role=switch]')) continue;
      if (!hasOwnText(e)) continue;
      covered.push(e);
    }
    const d = describe(e);
    if (!d || !(d.name || role)) continue;
    // A long page loses texts and buttons, never rows, fields or what is selected.
    if (elements.length < 400 || role === 'row' || d.editable || d.selected || d.focused)
      elements.push(d);
    else shortened = true;
  }
  const modal = [...document.querySelectorAll('[aria-modal=true],[role=alertdialog],dialog:modal')]
    .filter(d => d.checkVisibility()).pop();
  return {elements, title: document.title, shortened,
    lists: listInfos(elements),
    dialog: modal ? labelledBy(modal) || clean(modal.innerText) : ''};
}

function at([x, y]) {
  for (let e = document.elementFromPoint(x, y); e && e !== document.body; e = e.parentElement) {
    if (roleOf(e) || hasOwnText(e)) return describe(e);
    if (e.tagName === 'LABEL' && e.control) return describe(e.control);
  }
  return null;
}

function assign([uid, text]) {
  const e = nodes.get(uid);
  if (e.tagName === 'SELECT') {
    const option = [...e.options].find(o => o.label.toLowerCase() === text.toLowerCase());
    if (!option) return false;
    e.value = option.value;
  } else if (e.tagName === 'INPUT' && e.type === 'range' && text.trim() && !isNaN(text)) {
    e.value = text;
  } else return false;
  e.dispatchEvent(new Event('input', {bubbles: true}));
  e.dispatchEvent(new Event('change', {bubbles: true}));
  return true;
}

window.__jumpseat = {observe, at, assign,
  check: uid => { const e = nodes.get(uid); return e?.isConnected ? describe(e) : null; },
  connected: uid => !!nodes.get(uid)?.isConnected,
  hasFocus: uid => document.activeElement === nodes.get(uid),
  secureFocus: () => document.activeElement?.type === 'password'};
})();
"""
