/* Yarkon Rental Logger - client.
 * Every write goes to the local outbox first (localStorage), then is sent to
 * the server in the background until the server confirms it. */
'use strict';

const APP_VERSION = '1.1.0';
const POLL_MS = 5000;
const UNDO_MS = 5000;
const LATE_MIN = 60;
const WEEKDAYS = ['ראשון', 'שני', 'שלישי', 'רביעי', 'חמישי', 'שישי', 'שבת']; // index = Date.getDay()
const WEATHER = ['שמש', 'מעונן', 'גשם'];
const DAYTYPES = ['רגיל', 'חג', 'חופשה'];
const ACTION_HE = { take: 'יציאה', return: 'החזרה' };
const OTHER = 'אחר';
const DEFAULT_TYPES = ['רכב גולף 4', 'רכב גולף 6', 'באגי יחיד', 'באגי זוגי', 'באגי 4', 'באגי 6', 'אופניים', 'אחר'];

/* ---------------- storage (never throws) ---------------- */
const store = {
  get(k, def) { try { const v = localStorage.getItem('rl.' + k); return v === null ? def : JSON.parse(v); } catch (e) { return def; } },
  set(k, v) { try { localStorage.setItem('rl.' + k, JSON.stringify(v)); } catch (e) { /* full or blocked */ } },
  del(k) { try { localStorage.removeItem('rl.' + k); } catch (e) { } },
};

/* ---------------- time (always Asia/Jerusalem) ---------------- */
const tzFmt = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'Asia/Jerusalem', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
});
function nowParts() {
  const p = {}; for (const x of tzFmt.formatToParts(new Date())) p[x.type] = x.value;
  return { date: `${p.year}-${p.month}-${p.day}`, time: `${p.hour}:${p.minute}:${p.second}`, ms: String(new Date().getMilliseconds()).padStart(3, '0') };
}
const today = () => nowParts().date;
const nowHM = () => nowParts().time.slice(0, 5);
const nowStamp = () => { const n = nowParts(); return `${n.date} ${n.time}.${n.ms}`; };
const tsMs = (s) => Date.parse(String(s).replace(' ', 'T').slice(0, 19) + 'Z');
const weekdayOf = (date) => WEEKDAYS[new Date(date + 'T12:00:00Z').getUTCDay()];
const fmtDate = (d) => d ? `${d.slice(8, 10)}.${d.slice(5, 7)}` : '';
const hm = (ts) => ts ? String(ts).slice(11, 16) : '';
function uuid() {
  if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
  const b = new Uint8Array(16); crypto.getRandomValues(b); b[6] = (b[6] & 15) | 64; b[8] = (b[8] & 63) | 128;
  const h = [...b].map(x => x.toString(16).padStart(2, '0')).join('');
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}
const shortType = (t) => t ? t.replace(/^רכב /, '') : '';

/* ---------------- DOM helpers ---------------- */
const $ = (id) => document.getElementById(id);
function el(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') e.className = v;
    else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else if (k === 'html') e.innerHTML = v;
    else e.setAttribute(k, v === true ? '' : v);
  }
  for (const k of kids.flat()) if (k !== null && k !== undefined && k !== false) e.append(k.nodeType ? k : document.createTextNode(k));
  return e;
}
const show = (e, on = true) => e.classList.toggle('hidden', !on);

/* ---------------- state ---------------- */
const S = {
  device: store.get('device') || (() => { const d = uuid(); store.set('device', d); return d; })(),
  name: store.get('name', ''),
  day: store.get('day', null),            // active day date 'YYYY-MM-DD'
  outbox: store.get('outbox', []),         // [{op_id, type, data, acked?}]
  snap: null,                              // server snapshot of active day
  etag: null,
  types: store.get('types', DEFAULT_TYPES),
  online: null,
  inflight: new Set(),
  tab: 'monitor',
  history: store.get('history', []),
  lastVersion: 0,
};

function saveOutbox() { store.set('outbox', S.outbox); }

/* ---------------- pairing (mirror of app/pairing.py) ---------------- */
function pairEvents(events) {
  const key = (e) => [e.event_time || '', e.created_at || '', e.id || ''];
  const cmp = (a, b) => { const x = key(a), y = key(b); for (let i = 0; i < 3; i++) { if (x[i] < y[i]) return -1; if (x[i] > y[i]) return 1; } return 0; };
  const evs = events.filter(e => !e.deleted_at).sort(cmp);
  const takes = new Map(evs.filter(e => e.action === 'take').map(e => [e.id, e]));
  const num = (e) => { const n = e.vehicle_number == null ? '' : String(e.vehicle_number).trim(); return n || null; };
  const claimed = new Set(), linked = new Set(), rentalOfTake = new Map(), rentals = [];
  for (const e of evs) {
    if (e.action === 'return' && e.return_of) {
      const t = takes.get(e.return_of);
      if (t && !claimed.has(t.id)) { claimed.add(t.id); linked.add(e.id); rentalOfTake.set(t.id, { take: t, ret: e, status: 'ok' }); }
    }
  }
  const openByNum = new Map();
  for (const e of evs) {
    if (e.action === 'take') {
      if (claimed.has(e.id)) { rentals.push(rentalOfTake.get(e.id)); continue; }
      const r = { take: e, ret: null, status: 'open' };
      rentals.push(r);
      const n = num(e);
      if (n !== null) { const prev = openByNum.get(n); if (prev) prev.status = 'no_return'; openByNum.set(n, r); }
    } else {
      if (linked.has(e.id)) continue;
      const n = num(e);
      const r = n !== null ? openByNum.get(n) : undefined;
      if (r) { openByNum.delete(n); r.ret = e; r.status = 'ok'; }
      else rentals.push({ take: null, ret: e, status: 'no_take' });
    }
  }
  return rentals;
}
window.pairEvents = pairEvents; // for tests

/* ---------------- merged view: server snapshot + local outbox ---------------- */
function pendingIds() {
  const s = new Set();
  for (const o of S.outbox) if (!o.acked && o.data && o.data.id) s.add(o.data.id);
  return s;
}
function viewEvents(dayDate) {
  const m = new Map();
  if (S.snap && S.snap.date === dayDate) for (const e of S.snap.events) m.set(e.id, e);
  for (const o of S.outbox) {
    if (o.type === 'event.upsert' && o.data.day_date === dayDate) m.set(o.data.id, { ...m.get(o.data.id), ...o.data });
    else if (o.type === 'event.upsert' && m.has(o.data.id)) m.delete(o.data.id); // moved to another day
    else if (o.type === 'event.delete') m.delete(o.data.id);
  }
  return [...m.values()];
}
function viewNotes(dayDate) {
  const m = new Map();
  if (S.snap && S.snap.date === dayDate) for (const n of S.snap.notes) m.set(n.id, n);
  for (const o of S.outbox) {
    if (o.type === 'note.upsert' && o.data.day_date === dayDate) m.set(o.data.id, { ...m.get(o.data.id), ...o.data });
    else if (o.type === 'note.delete') m.delete(o.data.id);
  }
  return [...m.values()].sort((a, b) => (b.note_time || '').localeCompare(a.note_time || ''));
}
function viewTypes() {
  let t = (S.snap && S.snap.vehicle_types) || S.types;
  for (const o of S.outbox) {
    if (o.type === 'types.set') t = o.data.types.slice();
    else if (o.type === 'types.add' && !t.includes(o.data.name)) { t = t.slice(); const i = t.indexOf(OTHER); i >= 0 ? t.splice(i, 0, o.data.name) : t.push(o.data.name); }
  }
  if (!t.includes(OTHER)) t = [...t, OTHER];
  return t;
}
function lastTypeFor(num) {
  let best = null, bestT = '';
  for (const o of S.outbox) {
    const d = o.data;
    if (o.type === 'event.upsert' && d.vehicle_number === num && d.vehicle_type && (d.event_time || '') >= bestT) { best = d.vehicle_type; bestT = d.event_time || ''; }
  }
  if (best) return best;
  return (S.snap && S.snap.last_type_by_number && S.snap.last_type_by_number[num]) || null;
}
function viewDay() {
  let d = S.snap && S.snap.date === S.day ? S.snap.day : null;
  for (const o of S.outbox) {
    if (o.data.date !== S.day) continue;
    if (o.type === 'day.upsert') d = d ? { ...o.data, ...Object.fromEntries(Object.entries(d).filter(([, v]) => v != null)) } : { ...o.data };
    else if (o.type === 'day.update') d = { ...(d || {}), ...o.data };
  }
  return d;
}

/* ---------------- outbox + sync ---------------- */
function enqueue(type, data) {
  const op = { op_id: uuid(), type, data };
  S.outbox.push(op);
  saveOutbox();
  renderStatus();
  setTimeout(flush, 0);
  return op;
}
let retryDelay = 1000, retryTimer = null, flushing = false;
async function flush() {
  if (flushing) return;
  const batch = S.outbox.filter(o => !o.acked).slice(0, 100);
  if (!batch.length) return;
  flushing = true;
  batch.forEach(o => S.inflight.add(o.op_id));
  try {
    const r = await fetch('/api/sync', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ops: batch.map(({ op_id, type, data }) => ({ op_id, type, data })) }),
    });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const res = await r.json();
    const byId = new Map(res.results.map(x => [x.op_id, x]));
    const drop = new Set();
    for (const o of batch) {
      const x = byId.get(o.op_id);
      if (!x || x.status === 'retry') continue;
      if (x.status === 'ok') { o.acked = res.version; continue; }
      drop.add(o.op_id);
      if (x.status === 'conflict') toast(x.message || 'כבר נרשם', { err: true, ms: 6000 });
      else if (x.status === 'rejected') {
        const rej = store.get('rejected', []); rej.push({ op: o, result: x, at: nowStamp() }); store.set('rejected', rej.slice(-200));
        toast('שגיאה בשמירה: ' + (x.message || ''), { err: true, ms: 6000 });
      }
    }
    S.outbox = S.outbox.filter(o => !drop.has(o.op_id));
    saveOutbox();
    setOnline(true);
    retryDelay = 1000;
    if (S.outbox.some(o => !o.acked)) setTimeout(flush, 50);
    poll(true);
  } catch (e) {
    setOnline(false);
    clearTimeout(retryTimer);
    retryTimer = setTimeout(flush, retryDelay);
    retryDelay = Math.min(retryDelay * 2, 30000);
  } finally {
    batch.forEach(o => S.inflight.delete(o.op_id));
    flushing = false;
    renderStatus();
    renderAll();
  }
}

let polling = false;
async function poll(force) {
  if (!S.day || polling) return;
  if (!force && document.visibilityState === 'hidden') return;
  polling = true;
  const date = S.day;
  try {
    const headers = {};
    if (S.etag && S.snap && S.snap.date === date) headers['If-None-Match'] = S.etag;
    const r = await fetch('/api/snapshot?date=' + encodeURIComponent(date), { headers, cache: 'no-store' });
    if (r.status === 304) { setOnline(true); return; }
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const snap = await r.json();
    if (snap.date !== S.day) return; // day switched while loading
    S.snap = snap; S.etag = r.headers.get('ETag');
    S.types = snap.vehicle_types; store.set('types', S.types);
    store.set('snap', snap);
    // acknowledged ops are now part of the snapshot
    const before = S.outbox.length;
    S.outbox = S.outbox.filter(o => !(o.acked && o.acked <= snap.version));
    if (S.outbox.length !== before) saveOutbox();
    setOnline(true);
    const changed = snap.version !== S.lastVersion;
    S.lastVersion = snap.version;
    renderAll();
    if (changed && S.tab === 'history') loadHistory();
  } catch (e) {
    setOnline(false);
  } finally {
    polling = false;
  }
}

function setOnline(on) {
  if (S.online === on) return;
  S.online = on;
  renderStatus();
  if (on && S.outbox.some(o => !o.acked)) flush();
}

/* ---------------- toast ---------------- */
let toastTimer = null;
function toast(text, opts = {}) {
  const t = $('toast');
  $('toast-text').textContent = text;
  t.classList.toggle('err', !!opts.err);
  const u = $('toast-undo');
  show(u, !!opts.undo);
  u.onclick = opts.undo ? () => { opts.undo(); hideToast(); } : null;
  show(t, true);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(hideToast, opts.ms || UNDO_MS);
}
function hideToast() { show($('toast'), false); }

function undoEvent(op) {
  const i = S.outbox.findIndex(o => o.op_id === op.op_id);
  if (i >= 0 && !S.outbox[i].acked && !S.inflight.has(op.op_id)) {
    S.outbox.splice(i, 1); saveOutbox();
  } else {
    enqueue('event.delete', { id: op.data.id, client_updated_at: nowStamp() });
  }
  renderAll(); renderStatus();
  toast('בוטל', { ms: 2000 });
}
function savedText(d) {
  const parts = [ACTION_HE[d.action]];
  if (d.vehicle_number) parts.push('רכב ' + d.vehicle_number);
  if (d.vehicle_type) parts.push(shortType(d.vehicle_type));
  parts.push(hm(d.event_time));
  return 'נשמר: ' + parts.join(' · ');
}

/* ---------------- modal / confirm ---------------- */
function openModal(build) {
  const body = $('modal-body');
  body.innerHTML = '';
  build(body);
  show($('modal'), true);
}
function closeModal() { show($('modal'), false); $('modal-body').innerHTML = ''; }
$('modal').addEventListener('click', (e) => { if (e.target.id === 'modal') closeModal(); });
function confirmBox(text, okText, onOk, danger = true) {
  openModal(b => {
    b.append(el('h2', {}, text),
      el('div', { class: 'btn-row' },
        el('button', { class: 'btn ' + (danger ? 'danger fill' : 'primary'), onclick: () => { closeModal(); onOk(); } }, okText),
        el('button', { class: 'btn ghost', onclick: closeModal }, 'ביטול')));
  });
}

/* ---------------- start of day ---------------- */
const startState = { weekday: null, weather: null, daytype: null };
function chipGroup(container, values, getter, setter, allowNone = true) {
  container.innerHTML = '';
  for (const v of values) {
    container.append(el('button', {
      type: 'button', class: 'chip' + (getter() === v ? ' on' : ''),
      onclick: () => { setter(getter() === v && allowNone ? null : v); chipGroup(container, values, getter, setter, allowNone); },
    }, v));
  }
}
function showStart(msg) {
  S.day = null; store.del('day');
  show($('screen-start'), true); show($('screen-main'), false); show($('tabs'), false); show($('topbar'), false);
  $('st-date').value = today();
  $('st-time').value = nowHM();
  $('st-name').value = S.name;
  startState.weekday = weekdayOf(today()); startState.weather = null; startState.daytype = null;
  renderStartChips();
  const b = $('start-existing');
  if (msg) { b.textContent = msg; show(b, true); } else show(b, false);
  checkStartDate();
}
function renderStartChips() {
  chipGroup($('st-weekday'), WEEKDAYS, () => startState.weekday, v => { startState.weekday = v; }, false);
  chipGroup($('st-weather'), WEATHER, () => startState.weather, v => { startState.weather = v; });
  chipGroup($('st-daytype'), DAYTYPES, () => startState.daytype, v => { startState.daytype = v; });
}
let startExisting = null;
async function checkStartDate() {
  const date = $('st-date').value;
  startExisting = null;
  $('st-go').textContent = 'התחל יום';
  const b = $('start-existing');
  const days = (S.snap && S.snap.days) || store.get('snap', {}).days || [];
  const list = $('start-days'); list.innerHTML = '';
  try {
    const r = await fetch('/api/snapshot?date=' + encodeURIComponent(date), { cache: 'no-store' });
    if (r.ok) {
      const snap = await r.json();
      if ($('st-date').value !== date) return;
      setOnline(true);
      if (snap.day) {
        startExisting = snap.day;
        b.textContent = `היום כבר נפתח${snap.day.logger_name ? ' ע״י ' + snap.day.logger_name : ''}${snap.day.start_time ? ' ב-' + snap.day.start_time : ''} – הצטרף אליו`;
        b.classList.remove('warn'); show(b, true);
        $('st-go').textContent = 'הצטרף ליום';
      }
      renderStartDays(snap.days || []);
      return;
    }
  } catch (e) { setOnline(false); }
  renderStartDays(days);
}
function renderStartDays(days) {
  const list = $('start-days'); list.innerHTML = '';
  const others = days.filter(d => d.date !== $('st-date').value).slice(0, 6);
  if (!others.length) return;
  list.append(el('div', { class: 'muted' }, 'ימים קיימים:'));
  for (const d of others) {
    list.append(el('button', { class: 'btn ghost', onclick: () => { $('st-date').value = d.date; startState.weekday = d.weekday || weekdayOf(d.date); renderStartChips(); checkStartDate(); } },
      `${d.weekday || ''} ${fmtDate(d.date)}${d.end_time ? ' (הסתיים)' : ''}`));
  }
}
$('st-date').addEventListener('change', () => { startState.weekday = weekdayOf($('st-date').value || today()); renderStartChips(); checkStartDate(); });
$('st-go').addEventListener('click', () => {
  const date = $('st-date').value || today();
  const name = $('st-name').value.trim();
  if (name !== S.name) { S.name = name; store.set('name', name); }
  enqueue('day.upsert', {
    date, weekday: startState.weekday || weekdayOf(date), start_time: $('st-time').value || nowHM(),
    weather: startState.weather, day_type: startState.daytype, logger_name: S.name || null,
  });
  enterDay(date);
});

function enterDay(date) {
  S.day = date; store.set('day', date);
  const cached = store.get('snap', null);
  if (!S.snap || S.snap.date !== date) { S.snap = cached && cached.date === date ? cached : null; S.etag = null; }
  show($('screen-start'), false); show($('screen-main'), true); show($('tabs'), true); show($('topbar'), true);
  resetForm();
  setTab('monitor');
  renderAll();
  poll(true);
}

/* ---------------- tabs ---------------- */
function setTab(tab) {
  S.tab = tab;
  for (const t of ['monitor', 'history', 'notes', 'export', 'settings']) show($('tab-' + t), t === tab);
  for (const b of document.querySelectorAll('#tabs button')) b.classList.toggle('on', b.dataset.tab === tab);
  window.scrollTo(0, 0);
  if (tab === 'history') { renderHistoryFilters(); renderHistory(); loadHistory(); }
  if (tab === 'notes') renderNotes();
  if (tab === 'export') renderExport();
  if (tab === 'settings') renderSettings();
}
for (const b of document.querySelectorAll('#tabs button')) b.addEventListener('click', () => setTab(b.dataset.tab));

/* ---------------- menu ---------------- */
$('menu-btn').addEventListener('click', () => show($('menu'), true));
$('menu').addEventListener('click', (e) => {
  const m = e.target.dataset && e.target.dataset.m;
  if (e.target.id === 'menu' || m) show($('menu'), false);
  if (m === 'settings') setTab('settings');
  if (m === 'end') endDayDialog();
  if (m === 'refresh') { S.etag = null; poll(true); flush(); toast('מרענן...', { ms: 1500 }); }
});

/* ---------------- tab 1: form ---------------- */
const F = { action: 'take', type: null, typeAuto: false, typeManual: false, timeTouched: false };
function resetForm() {
  F.action = 'take'; F.type = null; F.typeAuto = false; F.typeManual = false; F.timeTouched = false;
  $('f-num').value = ''; $('f-other').value = '';
  $('f-time').value = nowHM();
  renderForm();
}
function renderForm() {
  for (const b of $('f-action').children) b.classList.toggle('on', b.dataset.v === F.action);
  const types = viewTypes();
  const list = F.type && !types.includes(F.type) ? [...types.slice(0, -1), F.type, OTHER] : types;
  const c = $('f-types'); c.innerHTML = '';
  for (const t of list) {
    c.append(el('button', {
      type: 'button', class: 'chip' + (F.type === t ? ' on' : ''),
      onclick: () => { F.type = F.type === t ? null : t; F.typeManual = true; F.typeAuto = false; renderForm(); },
    }, t));
  }
  show($('f-auto'), F.typeAuto && !!F.type);
  show($('f-other-wrap'), F.type === OTHER);
}
for (const b of $('f-action').children) b.addEventListener('click', () => { F.action = b.dataset.v; renderForm(); });
$('f-num').addEventListener('input', () => {
  const v = $('f-num').value.replace(/\D/g, '');
  if (v !== $('f-num').value) $('f-num').value = v;
  if (F.typeManual) return;
  const t = v ? lastTypeFor(v) : null;
  F.type = t; F.typeAuto = !!t;
  renderForm();
});
$('f-time').addEventListener('input', () => { F.timeTouched = true; });
$('f-now').addEventListener('click', () => { F.timeTouched = false; $('f-time').value = nowHM(); });
setInterval(() => { if (!F.timeTouched && document.activeElement !== $('f-time')) $('f-time').value = nowHM(); }, 15000);

function eventTimeFor(hhmm) {
  const n = nowParts();
  if (!hhmm) return `${S.day} ${n.time}`;
  // untouched time keeps the real seconds so events in the same minute stay in order
  const sec = hhmm === n.time.slice(0, 5) ? n.time.slice(5) : ':00';
  return `${S.day} ${hhmm}${sec}`;
}
$('f-save').addEventListener('click', () => {
  if (!S.day) return;
  let type = F.type;
  const other = $('f-other').value.trim();
  if (type === OTHER && other) {
    type = other;
    if (!viewTypes().includes(other)) enqueue('types.add', { name: other });
  }
  const data = {
    id: uuid(), day_date: S.day, action: F.action,
    vehicle_number: $('f-num').value.trim() || null, vehicle_type: type || null,
    event_time: eventTimeFor($('f-time').value), return_of: null,
    logger_name: S.name || null, device_id: S.device, client_updated_at: nowStamp(), created_at: nowStamp(),
  };
  const op = enqueue('event.upsert', data);
  resetForm();
  renderAll();
  toast(savedText(data), { undo: () => undoEvent(op) });
  if (navigator.vibrate) navigator.vibrate(30);
});

/* ---------------- tab 1: out now ---------------- */
function openTakes() {
  return pairEvents(viewEvents(S.day)).filter(r => r.status === 'open').map(r => r.take);
}
function elapsedText(take) {
  const n = nowParts();
  const mins = Math.max(0, Math.floor((tsMs(`${n.date} ${n.time}`) - tsMs(take.event_time)) / 60000));
  return { text: `${Math.floor(mins / 60)}:${String(mins % 60).padStart(2, '0')}`, late: mins >= LATE_MIN };
}
function renderOut() {
  const list = $('out-list');
  const takes = openTakes();
  const pend = pendingIds();
  $('out-count').textContent = takes.length;
  list.innerHTML = '';
  if (!takes.length) { list.append(el('div', { class: 'empty' }, 'אין רכבים בחוץ')); return; }
  for (const t of takes) {
    const el_ = elapsedText(t);
    list.append(el('div', { class: 'out-row' + (el_.late ? ' late' : ''), 'data-id': t.id },
      el('div', { class: 'out-main' },
        t.vehicle_number ? el('div', { class: 'out-num' }, t.vehicle_number) : el('div', { class: 'out-num none' }, 'ללא מספר'),
        el('div', { class: 'out-type' }, t.vehicle_type || '—', pend.has(t.id) ? el('span', { class: 'unsent' }, ' לא נשלח') : null)),
      el('div', { class: 'out-time' }, 'יצא ' + hm(t.event_time), el('div', { class: 'out-elapsed' }, el_.text)),
      el('button', { class: 'btn', onclick: () => quickReturn(t.id) }, 'החזרה')));
  }
}
function tickTimers() {
  const takes = new Map(openTakes().map(t => [t.id, t]));
  for (const row of document.querySelectorAll('.out-row')) {
    const t = takes.get(row.dataset.id); if (!t) continue;
    const e = elapsedText(t);
    row.querySelector('.out-elapsed').textContent = e.text;
    row.classList.toggle('late', e.late);
  }
}
setInterval(tickTimers, 10000);

function quickReturn(takeId) {
  const take = openTakes().find(t => t.id === takeId);
  if (!take) { toast('הרכב כבר הוחזר', { err: true }); renderOut(); return; }
  const n = nowParts();
  const data = {
    id: uuid(), day_date: S.day, action: 'return',
    vehicle_number: take.vehicle_number || null, vehicle_type: take.vehicle_type || null,
    event_time: `${S.day} ${n.time}`, return_of: take.id,
    logger_name: S.name || null, device_id: S.device, client_updated_at: nowStamp(), created_at: nowStamp(),
  };
  const op = enqueue('event.upsert', data);
  renderAll();
  toast(savedText(data), { undo: () => undoEvent(op) });
  if (navigator.vibrate) navigator.vibrate(30);
}

/* ---------------- status + top bar ---------------- */
function renderStatus() {
  const dot = $('conn-dot');
  dot.classList.toggle('ok', S.online === true);
  dot.classList.toggle('off', S.online === false);
  $('conn-text').textContent = S.online === false ? 'אין חיבור' : (S.online ? 'מחובר' : '...');
  const n = S.outbox.filter(o => !o.acked).length;
  const p = $('pending');
  p.textContent = `${n} ממתינים לשליחה`;
  show(p, n > 0);
}
function renderTop() {
  const d = viewDay();
  $('tb-day').textContent = `${(d && d.weekday) || weekdayOf(S.day)} ${fmtDate(S.day)}${d && d.end_time ? ' · הסתיים ' + d.end_time : ''}${S.name ? ' · ' + S.name : ''}`;
}
function renderAll() {
  if (!S.day) return;
  renderTop();
  if (S.tab === 'monitor') { renderOut(); if (!F.type || F.typeAuto || F.typeManual) renderForm(); }
  if (S.tab === 'notes') renderNotes();
  if (S.tab === 'history') renderHistory();
}

/* ---------------- end of day ---------------- */
function endDayDialog() {
  const out = openTakes();
  openModal(b => {
    b.append(el('h2', {}, 'סיום יום ' + fmtDate(S.day)));
    const t = el('input', { type: 'time', value: nowHM() });
    b.append(el('label', { class: 'fld' }, 'שעת סיום', t));
    if (out.length) {
      b.append(el('div', { class: 'banner warn' }, `עדיין בחוץ: ${out.length} רכבים`,
        el('div', { class: 'small' }, out.map(x => `${x.vehicle_number || 'ללא מספר'} (${hm(x.event_time)})`).join(' · '))));
    }
    b.append(el('div', { class: 'btn-row' },
      el('button', {
        class: 'btn danger fill', onclick: () => {
          enqueue('day.update', { date: S.day, end_time: t.value || nowHM(), logger_name: S.name || null });
          closeModal();
          const d = S.day;
          showStart(`יום ${fmtDate(d)} הסתיים ב-${t.value || nowHM()}`);
        },
      }, out.length ? 'סיים בכל זאת' : 'סיים יום'),
      el('button', { class: 'btn ghost', onclick: closeModal }, 'חזור')));
  });
}
$('s-end-day').addEventListener('click', endDayDialog);
$('s-day-switch').addEventListener('click', () => showStart());

/* ---------------- tab 2: history ---------------- */
function renderHistoryFilters() {
  const days = (S.snap && S.snap.days) || [];
  const sel = $('h-day'), cur = sel.value;
  sel.innerHTML = '';
  sel.append(el('option', { value: '' }, 'כל הימים'));
  for (const d of days) sel.append(el('option', { value: d.date }, `${d.weekday || ''} ${fmtDate(d.date)}`));
  sel.value = cur;
  const ts = $('h-type'), curT = ts.value;
  ts.innerHTML = '';
  ts.append(el('option', { value: '' }, 'כל הסוגים'));
  for (const t of viewTypes()) ts.append(el('option', { value: t }, t));
  ts.value = curT;
}
let histMode = store.get('histMode', 'events'); // events | pairs | vehicles
const vOpen = new Set();
function historyFilters() {
  return { date: $('h-day').value, number: $('h-num').value.trim(), type: $('h-type').value, action: $('h-action').value };
}
function serverFilters() {
  const f = historyFilters();
  // pairing needs both the take and the return, so in the paired views only day + number go to the server
  return histMode === 'events' ? f : { date: f.date, number: f.number };
}
let histSeq = 0;
async function loadHistory() {
  const f = serverFilters();
  const q = new URLSearchParams(Object.entries(f).filter(([, v]) => v));
  q.set('limit', '10000');
  const seq = ++histSeq;
  try {
    const r = await fetch('/api/events?' + q.toString(), { cache: 'no-store' });
    if (!r.ok) throw new Error();
    const res = await r.json();
    if (seq !== histSeq) return;
    S.history = res.events;
    if (!f.date && !f.number && !f.type && !f.action) store.set('history', res.events);
    $('h-info').textContent = '';
  } catch (e) {
    if (seq !== histSeq) return;
    $('h-info').textContent = 'אין חיבור – מוצג מידע שמור';
  }
  renderHistory();
}
function historyBase() {
  const m = new Map(S.history.map(e => [e.id, e]));
  for (const o of S.outbox) {
    if (o.type === 'event.upsert') m.set(o.data.id, { ...m.get(o.data.id), ...o.data });
    else if (o.type === 'event.delete') m.delete(o.data.id);
  }
  return [...m.values()];
}
const byTimeDesc = (a, b) => (b.event_time || '').localeCompare(a.event_time || '') || (b.created_at || '').localeCompare(a.created_at || '');
function viewHistory() {
  const f = historyFilters();
  return historyBase().filter(e =>
    (!f.date || e.day_date === f.date) && (!f.number || e.vehicle_number === f.number) &&
    (!f.type || e.vehicle_type === f.type) && (!f.action || e.action === f.action)).sort(byTimeDesc);
}
/* takes paired with returns, per day (same rules as the Excel export) */
function historyRentals() {
  const f = historyFilters();
  const byDay = new Map();
  for (const e of historyBase()) {
    if (f.date && e.day_date !== f.date) continue;
    if (f.number && e.vehicle_number !== f.number) continue;
    if (!byDay.has(e.day_date)) byDay.set(e.day_date, []);
    byDay.get(e.day_date).push(e);
  }
  const out = [];
  for (const [day, evs] of byDay) {
    for (const r of pairEvents(evs)) {
      const src = r.take || r.ret;
      const type = (r.take && r.take.vehicle_type) || (r.ret && r.ret.vehicle_type) || null;
      if (f.type && type !== f.type) continue;
      const num = (r.take && r.take.vehicle_number) || (r.ret && r.ret.vehicle_number) || null;
      out.push({ ...r, day, num, type, sortTime: src.event_time || '' });
    }
  }
  return out.sort((a, b) => b.sortTime.localeCompare(a.sortTime));
}
function rentalMinutes(r) {
  if (r.take && r.ret) return Math.round((tsMs(r.ret.event_time) - tsMs(r.take.event_time)) / 60000);
  if (r.take && r.status === 'open' && r.day === today()) {
    const n = nowParts(); return Math.max(0, Math.floor((tsMs(`${n.date} ${n.time}`) - tsMs(r.take.event_time)) / 60000));
  }
  return null;
}
const fmtMin = (m) => m == null ? '' : (m >= 60 ? `${Math.floor(m / 60)}:${String(m % 60).padStart(2, '0')}` : `${m} ד׳`);
function rentalStatus(r) {
  if (r.status === 'ok') return { text: 'הוחזר', cls: 'ok' };
  if (r.status === 'open' && r.day === today()) return { text: 'בחוץ', cls: 'open' };
  if (r.status === 'no_take') return { text: 'החזרה ללא יציאה', cls: 'flag' };
  return { text: 'יציאה ללא החזרה', cls: 'flag' };
}
function pairRow(r, showNum = true) {
  const st = rentalStatus(r);
  const mins = rentalMinutes(r);
  const pend = pendingIds();
  const unsent = (r.take && pend.has(r.take.id)) || (r.ret && pend.has(r.ret.id));
  return el('button', { class: 'p-row' + (st.cls === 'flag' ? ' flag' : st.cls === 'open' ? ' open' : ''), onclick: () => openRental(r) },
    showNum ? (r.num ? el('span', { class: 'p-num' }, r.num) : el('span', { class: 'p-num none' }, 'ללא מספר'))
      : el('span', { class: 'p-meta' }, fmtDate(r.day)),
    el('span', {},
      el('div', { class: 'p-times' }, `${r.take ? hm(r.take.event_time) : '?'} ← ${r.ret ? hm(r.ret.event_time) : (st.cls === 'open' ? '…' : '?')}`),
      el('div', { class: 'p-meta' }, [showNum ? fmtDate(r.day) : null, r.type].filter(Boolean).join(' · '),
        unsent ? el('span', { class: 'unsent' }, ' לא נשלח') : null)),
    el('span', { class: 'p-dur' }, fmtMin(mins), el('span', { class: 'p-badge ' + st.cls }, st.text)));
}
function openRental(r) {
  openModal(b => {
    b.append(el('h2', {}, `${r.num ? 'רכב ' + r.num : 'ללא מספר'} · ${fmtDate(r.day)}`),
      el('div', { class: 'muted' }, [r.type, fmtMin(rentalMinutes(r)), rentalStatus(r).text].filter(Boolean).join(' · ')));
    for (const [label, e] of [['יציאה', r.take], ['החזרה', r.ret]]) {
      if (e) {
        b.append(el('div', { class: 'ev-line' },
          el('span', {}, el('b', {}, `${label} ${hm(e.event_time)}`), e.logger_name ? ` · ${e.logger_name}` : ''),
          el('button', { class: 'btn', onclick: () => editEvent(e) }, 'ערוך')));
      } else {
        b.append(el('div', { class: 'ev-line' }, el('span', { class: 'muted' }, `${label}: לא נרשמה`)));
      }
    }
    if (r.take && !r.ret && r.status === 'open' && r.day === S.day) {
      b.append(el('button', { class: 'btn primary', onclick: () => { closeModal(); quickReturn(r.take.id); loadHistory(); } }, 'החזרה עכשיו'));
    }
    b.append(el('button', { class: 'btn ghost', onclick: closeModal }, 'סגור'));
  });
}
function renderHistory() {
  for (const b of $('h-mode').children) b.classList.toggle('on', b.dataset.v === histMode);
  show($('h-action'), histMode === 'events');
  const list = $('h-list');
  list.innerHTML = '';
  if (histMode === 'events') return renderEventList(list);
  const rentals = historyRentals();
  if (!rentals.length) { list.append(el('div', { class: 'empty' }, 'אין השכרות')); return; }
  const done = rentals.filter(r => r.status === 'ok');
  const total = done.reduce((s, r) => s + rentalMinutes(r), 0);
  list.append(el('div', { class: 'summary' },
    el('span', {}, 'השכרות: ', el('b', {}, String(rentals.filter(r => r.take).length))),
    el('span', {}, 'הוחזרו: ', el('b', {}, String(done.length))),
    done.length ? el('span', {}, 'ממוצע: ', el('b', {}, fmtMin(Math.round(total / done.length)))) : null,
    el('span', {}, 'לא תקינות: ', el('b', {}, String(rentals.filter(r => rentalStatus(r).cls === 'flag').length)))));
  if (histMode === 'pairs') {
    for (const r of rentals.slice(0, 500)) list.append(pairRow(r));
    return;
  }
  // per vehicle
  const groups = new Map();
  for (const r of rentals) {
    const k = r.num || '';
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(r);
  }
  const keys = [...groups.keys()].sort((a, b) => (a === '') - (b === '') || (Number(a) - Number(b)) || a.localeCompare(b));
  for (const k of keys) {
    const rs = groups.get(k);
    const ok = rs.filter(r => r.status === 'ok');
    const mins = ok.reduce((s, r) => s + rentalMinutes(r), 0);
    const takes = rs.filter(r => r.take).length;
    const isOut = rs.some(r => rentalStatus(r).cls === 'open');
    const flags = rs.filter(r => rentalStatus(r).cls === 'flag').length;
    const types = [...new Set(rs.map(r => r.type).filter(Boolean))].join(', ');
    const open = vOpen.has(k);
    const body = el('div', { class: 'v-body' + (open ? '' : ' hidden') }, rs.map(r => pairRow(r, false)));
    const head = el('button', {
      class: 'v-head', onclick: () => { open ? vOpen.delete(k) : vOpen.add(k); renderHistory(); },
    },
      k ? el('span', { class: 'p-num' }, k) : el('span', { class: 'p-num none' }, 'ללא מספר'),
      el('span', { class: 'v-info' },
        el('div', {}, el('b', {}, takes === 1 ? 'השכרה אחת' : `${takes} השכרות`), ok.length ? ` · ${fmtMin(mins)} סה״כ` : '', isOut ? ' · ' : '', isOut ? el('span', { class: 'p-badge open', style: 'display:inline' }, 'בחוץ') : null),
        el('div', { class: 'p-meta' }, types || '—', flags ? ` · ${flags} לא תקינות` : '')),
      el('span', { class: 'v-chev' }, open ? '▴' : '▾'));
    list.append(el('div', { class: 'v-group' }, head, body));
  }
}
function renderEventList(list) {
  const rows = viewHistory();
  const pend = pendingIds();
  if (!rows.length) { list.append(el('div', { class: 'empty' }, 'אין רשומות')); return; }
  for (const e of rows.slice(0, 500)) {
    list.append(el('button', { class: 'h-row', onclick: () => editEvent(e) },
      el('span', { class: 'h-act ' + e.action }, ACTION_HE[e.action]),
      el('span', { class: 'h-mid' }, el('b', {}, e.vehicle_number || '—'), ' ', e.vehicle_type || '',
        el('div', { class: 'h-meta' }, `${fmtDate(e.day_date)}${e.logger_name ? ' · ' + e.logger_name : ''}`, pend.has(e.id) ? el('span', { class: 'unsent' }, ' לא נשלח') : null)),
      el('span', { class: 'h-time' }, hm(e.event_time))));
  }
}
for (const b of $('h-mode').children) b.addEventListener('click', () => {
  if (histMode === b.dataset.v) return;
  histMode = b.dataset.v; store.set('histMode', histMode);
  renderHistory(); loadHistory();
});
for (const id of ['h-day', 'h-type', 'h-action']) $(id).addEventListener('change', loadHistory);
let hNumTimer = null;
$('h-num').addEventListener('input', () => { renderHistory(); clearTimeout(hNumTimer); hNumTimer = setTimeout(loadHistory, 400); });

function editEvent(e) {
  const st = { action: e.action, type: e.vehicle_type };
  openModal(b => {
    b.append(el('h2', {}, 'עריכת רשומה'));
    const seg = el('div', { class: 'seg' });
    const drawSeg = () => {
      seg.innerHTML = '';
      for (const a of ['take', 'return']) seg.append(el('button', { class: (a === 'return' ? 'ret' : 'take') + (st.action === a ? ' on' : ''), onclick: () => { st.action = a; drawSeg(); } }, ACTION_HE[a]));
    };
    drawSeg();
    const num = el('input', { type: 'text', inputmode: 'numeric', value: e.vehicle_number || '' });
    const date = el('input', { type: 'date', value: e.day_date });
    const time = el('input', { type: 'time', value: hm(e.event_time) });
    const chips = el('div', { class: 'chips types' });
    const drawChips = () => {
      chips.innerHTML = '';
      const types = viewTypes();
      const list = st.type && !types.includes(st.type) ? [...types, st.type] : types;
      for (const t of list) chips.append(el('button', { type: 'button', class: 'chip' + (st.type === t ? ' on' : ''), onclick: () => { st.type = st.type === t ? null : t; drawChips(); } }, t));
    };
    drawChips();
    b.append(seg, el('div', { class: 'row2' }, el('label', { class: 'fld' }, 'מספר רכב', num), el('label', { class: 'fld' }, 'שעה', time)),
      el('label', { class: 'fld' }, 'תאריך', date), el('div', { class: 'fld' }, 'סוג רכב', chips),
      el('div', { class: 'muted small' }, `נרשם ע״י ${e.logger_name || '—'}`),
      el('div', { class: 'btn-row' },
        el('button', {
          class: 'btn primary', onclick: () => {
            const d = date.value || e.day_date;
            const t = time.value || hm(e.event_time);
            const sec = t === hm(e.event_time) && d === e.day_date ? String(e.event_time).slice(16, 19) || ':00' : ':00';
            const data = {
              id: e.id, day_date: d, action: st.action, vehicle_number: num.value.replace(/\D/g, '') || null,
              vehicle_type: st.type || null, event_time: `${d} ${t}${sec}`, return_of: e.return_of || null,
              logger_name: e.logger_name || null, device_id: e.device_id || S.device, client_updated_at: nowStamp(), created_at: e.created_at,
            };
            enqueue('event.upsert', data);
            closeModal(); renderAll(); toast('עודכן', { ms: 2000 });
          },
        }, 'שמור'),
        el('button', { class: 'btn ghost', onclick: closeModal }, 'ביטול')),
      el('button', {
        class: 'btn danger', onclick: () => confirmBox('למחוק את הרשומה?', 'מחק', () => {
          enqueue('event.delete', { id: e.id, client_updated_at: nowStamp() });
          renderAll(); toast('נמחק', { ms: 2000 });
        }),
      }, 'מחק רשומה'));
  });
}

/* ---------------- tab 3: notes ---------------- */
function renderNotes() {
  const list = $('n-list');
  const notes = viewNotes(S.day);
  const pend = pendingIds();
  list.innerHTML = '';
  if (!notes.length) { list.append(el('div', { class: 'empty' }, 'אין הערות ליום הזה')); return; }
  for (const n of notes) {
    list.append(el('button', { class: 'n-row', onclick: () => editNote(n) },
      el('div', { class: 'n-meta' }, `${hm(n.note_time)}${n.logger_name ? ' · ' + n.logger_name : ''}`, pend.has(n.id) ? el('span', { class: 'unsent' }, ' לא נשלח') : null),
      n.text));
  }
}
$('n-add').addEventListener('click', () => {
  const text = $('n-text').value.trim();
  if (!text) return;
  const n = nowParts();
  enqueue('note.upsert', {
    id: uuid(), day_date: S.day, note_time: `${S.day} ${n.time}`, text,
    logger_name: S.name || null, device_id: S.device, client_updated_at: nowStamp(),
  });
  $('n-text').value = '';
  renderNotes();
  toast('ההערה נשמרה', { ms: 2000 });
});
function editNote(n) {
  openModal(b => {
    const ta = el('textarea', { rows: 5 }); ta.value = n.text;
    b.append(el('h2', {}, 'עריכת הערה · ' + hm(n.note_time)), ta,
      el('div', { class: 'btn-row' },
        el('button', {
          class: 'btn primary', onclick: () => {
            enqueue('note.upsert', { ...n, text: ta.value, client_updated_at: nowStamp() });
            closeModal(); renderNotes();
          },
        }, 'שמור'),
        el('button', { class: 'btn ghost', onclick: closeModal }, 'ביטול')),
      el('button', {
        class: 'btn danger', onclick: () => confirmBox('למחוק את ההערה?', 'מחק', () => {
          enqueue('note.delete', { id: n.id, client_updated_at: nowStamp() }); renderNotes();
        }),
      }, 'מחק הערה'));
  });
}

/* ---------------- tab 4: export ---------------- */
let exportMode = 'all';
for (const b of $('x-mode').children) b.addEventListener('click', () => { exportMode = b.dataset.v; renderExport(); });
function renderExport() {
  for (const b of $('x-mode').children) b.classList.toggle('on', b.dataset.v === exportMode);
  show($('x-range'), exportMode === 'range');
  if (!$('x-from').value) $('x-from').value = S.day || today();
  if (!$('x-to').value) $('x-to').value = S.day || today();
  const n = S.outbox.filter(o => !o.acked).length;
  const w = $('x-warn');
  w.textContent = n ? `שים לב: ${n} רשומות מהמכשיר הזה עוד לא נשלחו לשרת ולא יופיעו בקובץ.` : '';
  show(w, n > 0);
}
$('x-go').addEventListener('click', () => {
  let url = '/api/export.xlsx';
  if (exportMode === 'range') url += `?from=${$('x-from').value}&to=${$('x-to').value}`;
  window.location.href = url;
});

/* ---------------- settings ---------------- */
function renderSettings() {
  $('s-name').value = S.name;
  const d = viewDay();
  $('s-day').textContent = d ? `${d.weekday || ''} ${fmtDate(S.day)} · התחלה ${d.start_time || '—'}${d.end_time ? ' · סיום ' + d.end_time : ''}${d.weather ? ' · ' + d.weather : ''}${d.day_type ? ' · ' + d.day_type : ''}` : fmtDate(S.day);
  $('s-version').textContent = `גרסה ${APP_VERSION} · מכשיר ${S.device.slice(0, 8)}`;
  const types = viewTypes();
  const c = $('s-types'); c.innerHTML = '';
  const setTypes = (t) => { enqueue('types.set', { types: t }); renderSettings(); };
  types.forEach((t, i) => {
    const isOther = t === OTHER;
    c.append(el('div', { class: 's-type' }, el('span', {}, t),
      !isOther && i > 0 ? el('button', { 'aria-label': 'למעלה', onclick: () => { const a = types.slice(); [a[i - 1], a[i]] = [a[i], a[i - 1]]; setTypes(a); } }, '↑') : null,
      !isOther && i < types.length - 2 ? el('button', { 'aria-label': 'למטה', onclick: () => { const a = types.slice(); [a[i + 1], a[i]] = [a[i], a[i + 1]]; setTypes(a); } }, '↓') : null,
      !isOther ? el('button', { 'aria-label': 'שנה שם', onclick: () => renameType(t) }, '✎') : null,
      !isOther ? el('button', { 'aria-label': 'הסר', onclick: () => confirmBox(`להסיר את "${t}" מהרשימה?`, 'הסר', () => setTypes(types.filter(x => x !== t))) }, '✕') : null));
  });
}
function renameType(t) {
  openModal(b => {
    const inp = el('input', { type: 'text', value: t, maxlength: 40 });
    b.append(el('h2', {}, 'שינוי שם סוג'), inp, el('p', { class: 'muted small' }, 'רשומות קיימות לא משתנות.'),
      el('div', { class: 'btn-row' },
        el('button', { class: 'btn primary', onclick: () => { const v = inp.value.trim(); if (v) enqueue('types.set', { types: viewTypes().map(x => x === t ? v : x) }); closeModal(); renderSettings(); } }, 'שמור'),
        el('button', { class: 'btn ghost', onclick: closeModal }, 'ביטול')));
  });
}
$('s-add-type').addEventListener('click', () => {
  const v = $('s-new-type').value.trim();
  if (!v) return;
  enqueue('types.add', { name: v });
  $('s-new-type').value = '';
  renderSettings();
});
$('s-name-save').addEventListener('click', () => {
  S.name = $('s-name').value.trim(); store.set('name', S.name);
  renderTop(); toast('השם נשמר', { ms: 2000 });
});

/* ---------------- boot ---------------- */
window.addEventListener('online', () => { flush(); poll(true); });
window.addEventListener('offline', () => setOnline(false));
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') { flush(); poll(true); } });
setInterval(() => poll(false), POLL_MS);
setInterval(() => { if (S.outbox.some(o => !o.acked)) flush(); }, 15000);

if ('serviceWorker' in navigator && (location.protocol === 'https:' || location.hostname === 'localhost')) {
  navigator.serviceWorker.register('/sw.js').catch(() => { });
}

(function boot() {
  const snap = store.get('snap', null);
  if (snap) { S.snap = snap; S.types = snap.vehicle_types || S.types; }
  // the active day only carries over within the same date; a new date shows the start screen
  if (S.day && S.day === today()) enterDay(S.day);
  else showStart();
  renderStatus();
  flush();
})();
