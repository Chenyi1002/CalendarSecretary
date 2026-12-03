'use strict';

const el = (id) => document.getElementById(id);
const TOKEN = document.querySelector('meta[name="workspace"]').content;
const SESSION_ID = (() => {
  try {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
  } catch {}
  return `tab-${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
})();
const HOME_CALENDAR = '日程秘书';
const WEEKDAYS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
const MAX_CHIPS = 3;

// ------------------------------------------------------------------ dates
const pad = (n) => String(n).padStart(2, '0');
const dayKey = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const parseKey = (k) => new Date(+k.slice(0, 4), +k.slice(5, 7) - 1, +k.slice(8, 10), 12);
const shift = (d, n) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n, 12);
const startOfMonth = (d) => new Date(d.getFullYear(), d.getMonth(), 1, 12);
const mondayOf = (d) => shift(d, -((d.getDay() + 6) % 7));
const today = () => parseKey(new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Shanghai' }));
const weekdayOf = (d) => WEEKDAYS[(d.getDay() + 6) % 7];
const humanDay = (d) => `${d.getMonth() + 1}月${d.getDate()}日 ${weekdayOf(d)}`;

// ------------------------------------------------------------------- state
let anchor = startOfMonth(today());
let selected = today();
let items = [];
let hiddenCals = new Set();
let sequence = 0;
let previewEvents = null;
let recording = false;
let voiceBusy = false;
let voiceStartPromise = null;
let toastTimer = null;

// --------------------------------------------------------------------- api
async function api(path, body) {
  let response;
  try {
    response = await fetch('/' + path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Workspace': TOKEN },
      body: JSON.stringify(body || {}),
    });
  } catch {
    throw new Error('本地服务已休眠，双击桌面上的「日程秘书」重新打开');
  }
  const text = await response.text();
  let data = {};
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    throw new Error(text || '请求失败');
  }
  if (!response.ok) throw new Error((data && data.error) || '请求失败');
  return data;
}

// 每个标签页登记一个会话；最后一个页面关闭后服务自动退出并卸载模型。
function sessionOpen() {
  api('session/open', { id: SESSION_ID }).catch(() => {});
}
function sessionPing() {
  api('session/ping', { id: SESSION_ID }).catch(() => {});
}
function sessionClose() {
  const payload = JSON.stringify({ id: SESSION_ID, token: TOKEN });
  const blob = new Blob([payload], { type: 'application/json' });
  try {
    if (navigator.sendBeacon && navigator.sendBeacon('/session/close', blob)) return;
  } catch {}
  try {
    fetch('/session/close', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: payload,
      keepalive: true,
    });
  } catch {}
}

window.addEventListener('pagehide', sessionClose);
window.addEventListener('pageshow', (event) => { if (event.persisted) sessionOpen(); });
document.addEventListener('visibilitychange', () => { if (!document.hidden) sessionPing(); });
setInterval(sessionPing, 30000);
sessionOpen();

function toast(message) {
  const box = el('toast');
  box.textContent = message;
  box.hidden = false;
  requestAnimationFrame(() => box.classList.add('show'));
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    box.classList.remove('show');
    setTimeout(() => { box.hidden = true; }, 200);
  }, 3400);
}

// ------------------------------------------------------------------ layout
const isMobile = () => window.matchMedia('(max-width: 820px)').matches;
const visible = (ev) => !hiddenCals.has(ev.calendar || '');
const compareEvents = (a, b) =>
  Number(b.allDay) - Number(a.allDay) ||
  String(a.start).localeCompare(String(b.start)) ||
  String(a.title).localeCompare(String(b.title), 'zh-CN');

function renderWeekdays() {
  const row = el('weekdays');
  row.replaceChildren();
  for (const name of WEEKDAYS) {
    const span = document.createElement('span');
    span.textContent = name;
    row.appendChild(span);
  }
}

function buildChip(ev) {
  const chip = document.createElement('button');
  chip.type = 'button';
  chip.className = 'chip' + (ev.allDay ? ' allday' : '');
  chip.style.setProperty('--c', ev.calendarColor || '#007aff');
  const time = ev.allDay ? '全天' : `${ev.start.slice(11, 16)}–${ev.end.slice(11, 16)}`;
  chip.title = `${time} ${ev.title}${ev.location ? ' · ' + ev.location : ''}`;
  chip.setAttribute('aria-label', `${time}，${ev.title}${ev.location ? '，' + ev.location : ''}`);
  const title = document.createElement('span');
  title.className = 'chip-title';
  title.textContent = ev.title || '未命名';
  chip.appendChild(title);
  chip.addEventListener('click', (event) => {
    event.stopPropagation();
    selectDay(parseKey(ev.start.slice(0, 10)));
  });
  return chip;
}

function renderMonth(byDay) {
  const grid = el('grid');
  grid.replaceChildren();
  const first = mondayOf(anchor);
  const todayK = dayKey(today());
  const selectedK = dayKey(selected);

  for (let i = 0; i < 42; i += 1) {
    const date = shift(first, i);
    const key = dayKey(date);
    const limit = isMobile() ? (window.innerHeight < 760 ? 2 : 3) : MAX_CHIPS;
    const cell = document.createElement('div');
    cell.className = 'day';
    cell.tabIndex = -1;
    cell.dataset.key = key;
    if (date.getMonth() !== anchor.getMonth() || date.getFullYear() !== anchor.getFullYear()) {
      cell.classList.add('outside');
    }
    if (key === todayK) cell.classList.add('today');
    if (key === selectedK) cell.classList.add('selected');

    const top = document.createElement('div');
    top.className = 'day-top';
    const num = document.createElement('span');
    num.className = 'num';
    num.textContent = String(date.getDate());
    const add = document.createElement('button');
    add.type = 'button';
    add.className = 'add';
    add.textContent = '+';
    add.title = '在这一天添加日程';
    add.setAttribute('aria-label', `在 ${humanDay(date)} 添加日程`);
    add.addEventListener('click', (event) => {
      event.stopPropagation();
      selectDay(date);
      openPanel();
      el('phrase').focus();
    });
    top.append(num, add);

    const chips = document.createElement('div');
    chips.className = 'chips';
    const dayEvents = byDay.get(key) || [];
    for (const ev of dayEvents.slice(0, limit)) chips.appendChild(buildChip(ev));
    if (dayEvents.length > limit) {
      const more = document.createElement('button');
      more.type = 'button';
      more.className = 'more';
      more.textContent = `还有 ${dayEvents.length - limit} 项`;
      more.title = `查看当天全部 ${dayEvents.length} 项日程`;
      more.addEventListener('click', (event) => {
        event.stopPropagation();
        selectDay(date);
      });
      chips.appendChild(more);
    }

    cell.append(top, chips);
    cell.setAttribute('aria-label', `${humanDay(date)}，${dayEvents.length} 项日程`);
    cell.addEventListener('click', () => {
      cell.focus({ preventScroll: true });
      selectDay(date);
    });
    cell.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') selectDay(date);
    });
    grid.appendChild(cell);
  }
}

function renderSidebar(byDay) {
  const monthPrefix = `${anchor.getFullYear()}-${pad(anchor.getMonth() + 1)}`;
  const counts = new Map();
  for (const ev of items) {
    if (!String(ev.start).startsWith(monthPrefix)) continue;
    counts.set(ev.calendar || '其他', (counts.get(ev.calendar || '其他') || 0) + 1);
  }
  const names = [...new Set(items.map((ev) => ev.calendar || '其他'))]
    .filter((name) => name !== HOME_CALENDAR)
    .sort((a, b) => a.localeCompare(b, 'zh-CN'));
  names.unshift(HOME_CALENDAR);
  const homeEvent = items.find((ev) => ev.calendar === HOME_CALENDAR);
  const list = el('calendarList');
  list.replaceChildren();
  for (const name of names) {
    const row = document.createElement('button');
    row.type = 'button';
    row.className = 'cal-row';
    row.setAttribute('aria-pressed', String(!hiddenCals.has(name)));
    const dot = document.createElement('span');
    dot.className = 'cal-dot';
    dot.style.background = name === HOME_CALENDAR
      ? (homeEvent?.calendarColor || '#ff3b30')
      : (items.find((ev) => ev.calendar === name)?.calendarColor || '#007aff');
    const label = document.createElement('span');
    label.className = 'cal-name';
    label.textContent = name;
    const count = document.createElement('span');
    count.className = 'cal-count';
    count.textContent = String(counts.get(name) || 0);
    row.append(dot, label, count);
    row.addEventListener('click', () => {
      if (hiddenCals.has(name)) hiddenCals.delete(name);
      else hiddenCals.add(name);
      render();
    });
    list.appendChild(row);
  }
}

function renderDay(byDay) {
  const key = dayKey(selected);
  el('dayEyebrow').textContent = `${selected.getFullYear()}年${selected.getMonth() + 1}月`
    + (key === dayKey(today()) ? ' · 今天' : '');
  el('dayTitle').textContent = humanDay(selected);

  const list = el('dayEvents');
  list.replaceChildren();
  const events = (byDay.get(key) || []).filter(visible);
  if (!events.length) {
    const empty = document.createElement('div');
    empty.className = 'empty-day';
    empty.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><rect x="3.5" y="5" width="17" height="15.5" rx="3"/><path d="M3.5 9.5h17M8 3.5v3M16 3.5v3"/></svg>'
      + '<strong>这一天没有安排</strong><span>按住空格说一句，或输入文字添加。</span>';
    list.appendChild(empty);
    return;
  }

  for (const ev of events) {
    const row = document.createElement('div');
    row.className = 'event-row';
    row.style.setProperty('--c', ev.calendarColor || '#007aff');
    const bar = document.createElement('span');
    bar.className = 'event-bar';
    const main = document.createElement('div');
    main.className = 'event-main';
    const title = document.createElement('strong');
    title.textContent = ev.title || '未命名';
    const meta = document.createElement('div');
    meta.className = 'event-meta';
    const time = document.createElement('span');
    time.textContent = ev.allDay ? '全天' : `${ev.start.slice(11, 16)} – ${ev.end.slice(11, 16)}`;
    const calendar = document.createElement('span');
    calendar.className = 'cal';
    calendar.textContent = ev.calendar || '';
    meta.appendChild(time);
    if (ev.location) {
      const place = document.createElement('span');
      place.textContent = ev.location;
      meta.appendChild(place);
    }
    meta.appendChild(calendar);
    main.append(title, meta);
    row.append(bar, main);

    if (ev.writable !== false) {
      const del = document.createElement('button');
      del.type = 'button';
      del.className = 'del';
      del.textContent = '×';
      del.title = '删除这个日程';
      del.setAttribute('aria-label', `删除 ${ev.title}`);
      del.addEventListener('click', async () => {
        if (!window.confirm(`删除「${ev.title}」？`)) return;
        del.disabled = true;
        try {
          await api('delete', { id: ev.id });
          toast('已从 iCloud 日历删除');
          await loadMonth();
        } catch (error) {
          del.disabled = false;
          toast('删除失败：' + error.message);
        }
      });
      row.appendChild(del);
    }
    list.appendChild(row);
  }
}

function render() {
  el('monthLabel').textContent = `${anchor.getFullYear()}年${anchor.getMonth() + 1}月`;
  const t = today();
  const byDay = new Map();
  for (const ev of items) {
    if (!visible(ev)) continue;
    const key = String(ev.start).slice(0, 10);
    if (!byDay.has(key)) byDay.set(key, []);
    byDay.get(key).push(ev);
  }
  for (const events of byDay.values()) events.sort(compareEvents);
  const first = mondayOf(anchor);
  const last = shift(first, 41);
  const todays = byDay.get(dayKey(t)) || [];
  let subline = `今天 · ${t.getMonth() + 1}月${t.getDate()}日 ${weekdayOf(t)}`;
  if (dayKey(t) >= dayKey(first) && dayKey(t) <= dayKey(last)) {
    subline += todays.length ? ` · ${todays.length} 项安排` : ' · 暂无安排';
  }
  el('subline').textContent = subline;

  renderMonth(byDay);
  renderSidebar(byDay);
  renderDay(byDay);
}

// -------------------------------------------------------------------- data
async function loadMonth() {
  const first = mondayOf(anchor);
  const last = shift(first, 41);
  const request = ++sequence;
  el('loading').hidden = false;
  el('refresh').disabled = true;
  try {
    const data = await api('range', { start: dayKey(first), end: dayKey(last) });
    if (request !== sequence) return;
    items = Array.isArray(data) ? data : [];
    render();
  } catch (error) {
    if (request !== sequence) return;
    toast('读取日历失败：' + error.message);
    render();
  } finally {
    if (request === sequence) {
      el('loading').hidden = true;
      el('refresh').disabled = false;
    }
  }
}

function selectDay(date) {
  selected = date;
  if (date.getFullYear() !== anchor.getFullYear() || date.getMonth() !== anchor.getMonth()) {
    anchor = startOfMonth(date);
    loadMonth();
  } else {
    render();
  }
  if (isMobile()) openPanel();
}

// ------------------------------------------------------------------ review
function alarmLabel(ev) {
  if (!ev.alarm_minutes) return '不提醒';
  if (ev.all_day && ev.alarm_minutes === 15 * 60) return '前一天 09:00 提醒';
  return `提前 ${ev.alarm_minutes} 分钟提醒`;
}

function eventSpan(ev) {
  if (ev.all_day) return `${ev.start.slice(0, 10)} 全天`;
  const sameDay = ev.start.slice(0, 10) === ev.end.slice(0, 10);
  return sameDay
    ? `${ev.start.slice(5, 10).replace('-', '月')}日 ${ev.start.slice(11, 16)} – ${ev.end.slice(11, 16)}`
    : `${ev.start.slice(0, 16)} – ${ev.end.slice(0, 16)}`;
}

function renderReview(data) {
  const box = el('review');
  box.replaceChildren();
  const card = document.createElement('div');
  card.className = 'review-card';
  const heading = document.createElement('p');
  heading.className = 'review-title';
  heading.textContent = previewEvents.length ? `将写入 ${previewEvents.length} 项` : '没有识别到日程';
  card.appendChild(heading);

  if (previewEvents.length) {
    const list = document.createElement('ul');
    list.className = 'review-list';
    for (const ev of previewEvents) {
      const li = document.createElement('li');
      const name = document.createElement('b');
      name.textContent = ev.title;
      const meta = document.createElement('span');
      const bits = [eventSpan(ev)];
      if (ev.location) bits.push(ev.location);
      bits.push(alarmLabel(ev));
      meta.textContent = bits.join(' · ');
      li.append(name, meta);
      list.appendChild(li);
    }
    card.appendChild(list);
  }

  if (Array.isArray(data.notes) && data.notes.length) {
    const notes = document.createElement('ul');
    notes.className = 'review-notes';
    for (const note of data.notes) {
      const li = document.createElement('li');
      li.textContent = note;
      notes.appendChild(li);
    }
    card.appendChild(notes);
  }

  if (previewEvents.length) {
    const commit = document.createElement('button');
    commit.type = 'button';
    commit.className = 'commit';
    commit.textContent = '写入 iCloud 日历';
    commit.addEventListener('click', async () => {
      commit.disabled = true;
      commit.textContent = '正在写入…';
      try {
        const message = await api('save', { events: previewEvents, source: el('phrase').value.trim() });
        toast(message || '已写入 iCloud 日历');
        const firstKey = String(previewEvents[0].start).slice(0, 10);
        selected = parseKey(firstKey);
        anchor = startOfMonth(selected);
        el('phrase').value = '';
        el('review').replaceChildren();
        previewEvents = null;
        await loadMonth();
      } catch (error) {
        commit.disabled = false;
        commit.textContent = '写入 iCloud 日历';
        toast('写入失败：' + error.message);
      }
    });
    card.appendChild(commit);
  }
  box.appendChild(card);
}

async function doPreview() {
  const phrase = el('phrase');
  const text = phrase.value.trim();
  if (!text) {
    phrase.focus();
    toast('先输入或说一句日程');
    return;
  }
  const button = el('previewButton');
  button.disabled = true;
  el('voiceButton').disabled = true;
  const box = el('review');
  box.innerHTML = '<div class="review-card"><p class="review-title">正在用本地模型解析…</p></div>';
  previewEvents = null;
  try {
    const data = await api('preview', { text });
    previewEvents = Array.isArray(data.events) ? data.events : [];
    renderReview(data);
  } catch (error) {
    box.replaceChildren();
    toast('解析失败：' + error.message);
  } finally {
    button.disabled = false;
    el('voiceButton').disabled = false;
  }
}

// ------------------------------------------------------------------- voice
async function startVoice() {
  if (recording || voiceBusy) return;
  recording = true;
  el('voiceOverlay').hidden = false;
  el('voiceHint').textContent = '松开即可结束';
  el('voiceButton').classList.add('recording');
  voiceStartPromise = api('voice/start', {}).catch((error) => {
    recording = false;
    el('voiceOverlay').hidden = true;
    el('voiceButton').classList.remove('recording');
    toast(error.message);
    return null;
  });
}

async function stopVoice() {
  if (!recording) return;
  recording = false;
  const started = voiceStartPromise;
  voiceStartPromise = null;
  voiceBusy = true;
  el('voiceHint').textContent = '正在识别…';
  try {
    if (!(await started)) return;
    const data = await api('voice/stop', {});
    el('voiceOverlay').hidden = true;
    const text = String(data.text || '').trim();
    if (!text) {
      toast('没有听清，按住空格再说一次');
      return;
    }
    el('phrase').value = text;
    doPreview();
  } catch (error) {
    el('voiceOverlay').hidden = true;
    toast(error.message);
  } finally {
    voiceBusy = false;
    el('voiceButton').classList.remove('recording');
  }
}

function isTypingTarget(target) {
  return !!(target && target.closest && target.closest('textarea, input, select, button, [contenteditable="true"]'));
}

// ------------------------------------------------------------------ wiring
el('prev').addEventListener('click', (event) => {
  event.currentTarget.blur();
  anchor = new Date(anchor.getFullYear(), anchor.getMonth() - 1, 1, 12);
  selected = new Date(anchor);
  loadMonth();
});
el('next').addEventListener('click', (event) => {
  event.currentTarget.blur();
  anchor = new Date(anchor.getFullYear(), anchor.getMonth() + 1, 1, 12);
  selected = new Date(anchor);
  loadMonth();
});
el('today').addEventListener('click', (event) => {
  event.currentTarget.blur();
  const t = today();
  anchor = startOfMonth(t);
  selected = t;
  loadMonth();
});
el('refresh').addEventListener('click', (event) => {
  event.currentTarget.blur();
  loadMonth();
});

el('previewButton').addEventListener('click', (event) => {
  event.currentTarget.blur();
  doPreview();
});
el('phrase').addEventListener('input', () => {
  if (previewEvents) {
    previewEvents = null;
    el('review').replaceChildren();
  }
});
el('phrase').addEventListener('keydown', (event) => {
  if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') {
    event.preventDefault();
    doPreview();
  }
});

el('voiceButton').addEventListener('pointerdown', (event) => {
  event.preventDefault();
  try { event.currentTarget.setPointerCapture(event.pointerId); } catch {}
  startVoice();
});
el('voiceButton').addEventListener('pointerup', (event) => {
  event.preventDefault();
  stopVoice();
});
el('voiceButton').addEventListener('pointercancel', stopVoice);
el('voiceButton').addEventListener('contextmenu', (event) => event.preventDefault());
el('voiceButton').addEventListener('keydown', (event) => {
  if (event.code === 'Space' || event.key === 'Enter') {
    event.preventDefault();
    startVoice();
  }
});
el('voiceButton').addEventListener('keyup', (event) => {
  if (event.code === 'Space' || event.key === 'Enter') {
    event.preventDefault();
    stopVoice();
  }
});

document.addEventListener('keydown', (event) => {
  if (event.code === 'Escape') {
    if (recording) stopVoice();
    else closePanel();
    return;
  }
  if (event.code !== 'Space' || event.repeat) return;
  if (event.isComposing || isTypingTarget(event.target)) return;
  event.preventDefault();
  startVoice();
});
document.addEventListener('keyup', (event) => {
  if (event.code !== 'Space') return;
  if (event.isComposing || isTypingTarget(event.target)) return;
  event.preventDefault();
  stopVoice();
});
window.addEventListener('blur', () => { if (recording) stopVoice(); });
document.addEventListener('visibilitychange', () => {
  if (document.hidden && recording) stopVoice();
});

function openPanel() { el('panel').classList.add('open'); }
function closePanel() { el('panel').classList.remove('open'); }
el('panelClose').addEventListener('click', (event) => {
  event.currentTarget.blur();
  closePanel();
});

renderWeekdays();
loadMonth();