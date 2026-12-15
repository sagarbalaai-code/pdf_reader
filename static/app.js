const $ = (s) => document.querySelector(s);
const viewer = $('#viewer'), statusEl = $('#status'), captionEl = $('#caption');
const playBtn = $('#play'), speedEl = $('#speed'), voiceEl = $('#voice'), providerEl = $('#provider');
let providerMap = {};

let doc = null, items = [], idx = -1, audio = null, playing = false, waiting = false;
let hits = [], pageOvs = [], wordEl = null, lastActive = -1, lastMark = '';
let events = null, lastFocus = 0, previewAudio = null;

const pct = (v, total) => (v / total * 100) + '%';

function place(el, rect, page) {
  el.style.left = pct(rect[0], page.w);
  el.style.top = pct(rect[1], page.h);
  el.style.width = pct(rect[2] - rect[0], page.w);
  el.style.height = pct(rect[3] - rect[1], page.h);
}

function buildViewer() {
  viewer.innerHTML = '';
  hits = []; pageOvs = [];
  for (const p of doc.pages) {
    const el = document.createElement('div');
    el.className = 'page';
    const img = document.createElement('img');
    img.src = `/api/doc/${doc.id}/pages/${p.n}.png`;
    img.alt = `Page ${p.n + 1}`;
    img.loading = 'lazy';
    const ov = document.createElement('div');
    ov.className = 'ov';
    el.append(img, ov);
    viewer.appendChild(el);
    pageOvs[p.n] = ov;
  }
  wordEl = document.createElement('div');
  wordEl.className = 'word';
  wordEl.hidden = true;

  items.forEach((it, i) => {
    const h = document.createElement('div');
    h.className = 'hit' + (it.kind === 'image' ? ' img' : '');
    place(h, it.rect, doc.pages[it.page]);
    h.onclick = () => { playing = true; setPlayUI(); startItem(i); };
    pageOvs[it.page].appendChild(h);
    hits[i] = h;
  });
}

function setPlayUI() {
  playBtn.textContent = playing ? 'Pause' : 'Play';
}

function updateStatus() {
  if (!doc || waiting) return;
  if (!doc.complete) {
    const ready = items.filter((x) => x.ready).length;
    statusEl.textContent = `Preparing audio ${ready}/${items.length}…`;
  } else if (playing) {
    statusEl.textContent = `Reading ${Math.min(idx + 1, items.length)} / ${items.length}`;
  } else {
    statusEl.textContent = idx >= items.length ? 'Finished' : idx >= 0 ? 'Paused' : 'Ready — press Play';
  }
}

function setActive(i) {
  if (lastActive >= 0 && hits[lastActive]) hits[lastActive].classList.remove('active');
  lastActive = i;
  if (hits[i]) hits[i].classList.add('active');
}

function stopAudio() {
  if (!audio) return;
  audio.pause();
  audio.onended = audio.ontimeupdate = null;
  audio = null;
}

function focusItem(i) {
  if (!doc || i === lastFocus) return;
  lastFocus = i;
  fetch(`/api/doc/${doc.id}/focus/${i}`, { method: 'POST' }).catch(() => {});
}

function startItem(i) {
  stopAudio();
  if (i >= items.length) {
    idx = items.length; playing = false; waiting = false;
    wordEl.hidden = true; captionEl.hidden = true;
    setPlayUI(); updateStatus();
    return;
  }
  idx = i;
  lastMark = '';
  focusItem(i);
  setActive(i);
  const it = items[i];
  if (!it.ready) {
    waiting = true;
    statusEl.textContent = 'Preparing audio…';
    return;
  }
  waiting = false;
  if (!it.audio) { startItem(i + 1); return; }
  audio = new Audio(it.audio);
  audio.playbackRate = parseFloat(speedEl.value);
  audio.ontimeupdate = () => highlight(it, audio.currentTime * 1000);
  audio.onended = () => { if (playing) startItem(idx + 1); };
  audio.play().catch(() => {});
  highlight(it, 0);
  updateStatus();
}

function highlight(it, t) {
  if (it.kind === 'image') {
    wordEl.hidden = true;
    captionEl.textContent = it.text;
    captionEl.hidden = !it.text;
    const mark = `img:${idx}`;
    if (mark !== lastMark) { lastMark = mark; ensureVisible(hits[idx]); }
    return;
  }
  captionEl.hidden = true;
  const starts = it.timings || [];
  if (!starts.length || !it.words.length) { wordEl.hidden = true; return; }
  let k = 0;
  for (let j = 0; j < starts.length; j++) {
    if (starts[j] <= t) k = j; else break;
  }
  const mark = `${idx}:${k}`;
  if (mark === lastMark) return;
  lastMark = mark;
  if (wordEl.parentElement !== pageOvs[it.page]) pageOvs[it.page].appendChild(wordEl);
  place(wordEl, it.words[k].rect, doc.pages[it.page]);
  wordEl.hidden = false;
  ensureVisible(wordEl);
}

function ensureVisible(el) {
  const r = el.getBoundingClientRect();
  if (r.top < 90 || r.bottom > innerHeight - 60) {
    el.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }
}

function togglePlay() {
  if (!doc || !items.length) return;
  if (playing) {
    playing = false; waiting = false;
    if (audio) audio.pause();
    setPlayUI(); updateStatus();
    return;
  }
  playing = true; setPlayUI();
  if (idx >= items.length) idx = 0;
  startItem(idx < 0 ? 0 : idx);
}

function jump(delta) {
  if (!doc || !items.length) return;
  playing = true; setPlayUI();
  startItem(Math.max(0, Math.min(items.length - 1, (idx < 0 ? 0 : idx) + delta)));
}

function applyItem(i, d) {
  const it = items[i];
  if (!it) return;
  it.ready = !!d.ready;
  it.audio = d.audio;
  it.timings = d.timings;
  it.text = d.text;
}

function onEvent(id, raw) {
  if (!doc || doc.id !== id) return;
  const d = JSON.parse(raw);
  if (d.type === 'snapshot') {
    d.items.forEach((it, i) => applyItem(i, it));
    doc.complete = d.complete;
    if (waiting && items[idx] && items[idx].ready) startItem(idx);
    else updateStatus();
    if (d.complete && events) { events.close(); events = null; }
  } else if (d.type === 'item') {
    applyItem(d.index, d);
    if (waiting && idx === d.index && items[idx].ready) startItem(idx);
    else updateStatus();
  } else if (d.type === 'complete') {
    doc.complete = true;
    if (events) { events.close(); events = null; }
    updateStatus();
  }
}

function connect(id) {
  events = new EventSource(`/api/doc/${id}/events`);
  events.onmessage = (e) => onEvent(id, e.data);
}

function reset() {
  if (events) events.close();
  events = null;
  stopAudio();
  if (previewAudio) { previewAudio.pause(); previewAudio = null; }
  doc = null; items = []; idx = -1; playing = false; waiting = false;
  lastActive = -1; lastMark = ''; lastFocus = 0;
  hits = []; pageOvs = [];
  viewer.innerHTML = '';
  captionEl.hidden = true;
  playBtn.textContent = 'Play';
  for (const id of ['play', 'prev', 'next']) $('#' + id).disabled = true;
}

function startDoc(d) {
  doc = d;
  items = doc.items;
  buildViewer();
  if (!items.length) {
    statusEl.textContent = 'No readable text found';
    return;
  }
  for (const id of ['play', 'prev', 'next']) $('#' + id).disabled = false;
  updateStatus();
  connect(doc.id);
  viewer.scrollIntoView();
}

async function submit(formData, url, label) {
  reset();
  statusEl.textContent = label;
  const r = await fetch(url, { method: 'POST', body: formData });
  if (!r.ok) {
    const body = await r.json().catch(() => ({}));
    statusEl.textContent = body.detail || 'Request failed';
    return false;
  }
  startDoc(await r.json());
  return true;
}

$('#file').onchange = async (e) => {
  const file = e.target.files[0];
  if (!file) return;
  e.target.value = '';
  const fd = new FormData();
  fd.append('file', file);
  fd.append('provider', providerEl.value);
  fd.append('voice', voiceEl.value);
  await submit(fd, '/api/upload', 'Reading PDF…');
};

const pastePanel = $('#pastePanel'), pasteText = $('#pasteText');
$('#pasteBtn').onclick = () => {
  pastePanel.hidden = !pastePanel.hidden;
  if (!pastePanel.hidden) pasteText.focus();
};
$('#closePaste').onclick = () => { pastePanel.hidden = true; };
$('#readText').onclick = async () => {
  const text = pasteText.value.trim();
  if (!text) { pasteText.focus(); return; }
  const fd = new FormData();
  fd.append('text', text);
  fd.append('provider', providerEl.value);
  fd.append('voice', voiceEl.value);
  if (await submit(fd, '/api/text', 'Preparing text…')) pastePanel.hidden = true;
};

function fillVoices() {
  const p = providerMap[providerEl.value];
  voiceEl.innerHTML = '';
  for (const v of p.voices) {
    const o = document.createElement('option');
    o.value = v.id;
    o.textContent = v.label;
    voiceEl.appendChild(o);
  }
  const saved = localStorage.getItem(`voice:${p.id}`);
  voiceEl.value = p.voices.some((v) => v.id === saved) ? saved : p.default;
}

function warmupLocal() {
  if (providerEl.value === 'kokoro')
    fetch(`/api/warmup/kokoro/${voiceEl.value}`, { method: 'POST' }).catch(() => {});
}

async function loadVoices() {
  const d = await (await fetch('/api/voices')).json();
  providerMap = Object.fromEntries(d.providers.map((p) => [p.id, p]));
  for (const p of d.providers) {
    const o = document.createElement('option');
    o.value = p.id;
    o.textContent = p.label;
    providerEl.appendChild(o);
  }
  const saved = localStorage.getItem('provider');
  providerEl.value = providerMap[saved] ? saved : d.default_provider;
  fillVoices();
  warmupLocal();
}

function voiceChanged() {
  if (doc) statusEl.textContent = 'Voice saved — applies to your next upload';
}
providerEl.onchange = () => {
  localStorage.setItem('provider', providerEl.value);
  fillVoices();
  warmupLocal();
  voiceChanged();
};
voiceEl.onchange = () => {
  localStorage.setItem(`voice:${providerEl.value}`, voiceEl.value);
  warmupLocal();
  voiceChanged();
};
$('#previewVoice').onclick = () => {
  if (playing) togglePlay();
  if (previewAudio) previewAudio.pause();
  previewAudio = new Audio(`/api/preview/${providerEl.value}/${voiceEl.value}`);
  previewAudio.play().catch(() => {});
};

loadVoices();
playBtn.onclick = togglePlay;
$('#prev').onclick = () => jump(-1);
$('#next').onclick = () => jump(1);
speedEl.onchange = () => { if (audio) audio.playbackRate = parseFloat(speedEl.value); };
document.addEventListener('keydown', (e) => {
  if (e.code === 'Space' && e.target === document.body) { e.preventDefault(); togglePlay(); }
});
