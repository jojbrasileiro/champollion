/* ============================================================
   CHAMPOLLION — frontend
   ============================================================ */

// ---------- elementos ----------
const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => document.querySelectorAll(sel);

const screenUpload = $('#screen-upload');
const screenProc   = $('#screen-processing');
const screenResult = $('#screen-result');

const dropzone   = $('#dropzone');
const fileInput  = $('#file-input');
const btnPick    = $('#btn-pick');

const procName   = $('#proc-name');
const procMeta   = $('#proc-meta');
const procExt    = $('#proc-ext');
const procPct    = $('#proc-pct');
const procEl     = $('#proc-elapsed');
const progress   = $('#progress-bar');

const player     = $('#player');
const nowSpeaker = $('#now-speaker');
const nowTime    = $('#now-time');
const tlEl       = $('#timeline');
const tlDuration = $('#tl-duration');
const legendEl   = $('#speaker-legend');
const transcript = $('#transcript');
const searchEl   = $('#search');

const btnCopy = $('#btn-copy');
const btnTxt  = $('#btn-txt');
const btnDocx = $('#btn-docx');
const btnNew  = $('#btn-new');

const resTitle    = $('#result-title');
const resDuration = $('#result-duration');
const resSpeakers = $('#result-speakers');
const resSegments = $('#result-segments');

// ---------- estado ----------
let currentSegments = [];
let currentSpeakers = [];
let currentDuration = 0;
let currentJobId = null;
let activeIdx = -1;
let autoScroll = true;
let showTimestamps = true;

// ---------- formatação ----------
function fmtTime(s) {
  if (!isFinite(s) || s < 0) s = 0;
  const m = Math.floor(s / 60);
  const sec = Math.floor(s % 60);
  return `${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}`;
}
function fmtDurationLabel(s) {
  const m = Math.floor(s / 60);
  if (m < 1) return `${Math.floor(s)} s`;
  return `${m} min`;
}

// ---------- transições de tela ----------
function show(screen) {
  [screenUpload, screenProc, screenResult].forEach(s => s.hidden = true);
  screen.hidden = false;
}

// ---------- upload ----------
function bindUploadUI() {
  dropzone.addEventListener('click', () => fileInput.click());
  btnPick.addEventListener('click', (e) => { e.stopPropagation(); fileInput.click(); });

  dropzone.addEventListener('dragover', (e) => {
    e.preventDefault();
    dropzone.classList.add('dragover');
  });
  dropzone.addEventListener('dragleave', () => dropzone.classList.remove('dragover'));
  dropzone.addEventListener('drop', (e) => {
    e.preventDefault();
    dropzone.classList.remove('dragover');
    const file = e.dataTransfer.files[0];
    if (file) handleFile(file);
  });

  fileInput.addEventListener('change', () => {
    const file = fileInput.files[0];
    if (file) handleFile(file);
  });
}

// ---------- pipeline ----------
async function handleFile(file) {
  const ext = (file.name.split('.').pop() || 'mp4').toUpperCase();
  const sizeMB = (file.size / 1024 / 1024).toFixed(1);
  procExt.textContent = ext.length <= 4 ? ext : 'VID';
  procName.textContent = file.name;
  procMeta.textContent = `${sizeMB} MB · aguardando metadados`;
  await runRealPipeline(file);
}

// ---------- pipeline REAL (com backend) ----------
async function runRealPipeline(file) {
  show(screenProc);
  resetSteps();

  // upload
  setStepState('upload', 'active');
  const form = new FormData();
  form.append('file', file);
  const elapsedStart = performance.now();
  const tick = setInterval(() => {
    procEl.textContent = fmtTime((performance.now() - elapsedStart) / 1000);
  }, 250);

  let jobId;
  try {
    const resp = await fetch('/api/jobs', { method: 'POST', body: form });
    if (!resp.ok) throw new Error(`Upload falhou (${resp.status})`);
    const data = await resp.json();
    jobId = data.job_id;
  } catch (err) {
    clearInterval(tick);
    return showError(err.message || 'Falha no upload');
  }
  setStepState('upload', 'done');
  setProgress(15);

  // SSE
  await new Promise((resolve, reject) => {
    const es = new EventSource(`/api/jobs/${jobId}/events`);
    let stepProgress = { upload: 100, audio: 0, stt: 0, llm: 0 };

    es.onmessage = (msg) => {
      const evt = JSON.parse(msg.data);

      if (evt.kind === 'step') {
        setStepState(evt.key, evt.state);
        if (evt.state === 'done') stepProgress[evt.key] = 100;
        if (evt.state === 'active') stepProgress[evt.key] = 30;
        setProgress(computeProgress(stepProgress));
      } else if (evt.kind === 'meta') {
        procMeta.textContent = `duração ${fmtTime(evt.duration)} · em processamento`;
      } else if (evt.kind === 'done') {
        clearInterval(tick);
        setProgress(100);
        es.close();
        finishReal(file.name, jobId, evt);
        resolve();
      } else if (evt.kind === 'error') {
        clearInterval(tick);
        es.close();
        showError(evt.message);
        reject(new Error(evt.message));
      }
    };

    es.onerror = () => {
      // se o servidor já fechou após "done", isso é esperado
      if (es.readyState === EventSource.CLOSED) return;
      clearInterval(tick);
      es.close();
      showError('Conexão com o servidor perdida');
      reject(new Error('SSE erro'));
    };
  }).catch(() => {});
}

function resetSteps() {
  ['upload', 'audio', 'stt', 'llm'].forEach(k => setStepState(k, ''));
  setProgress(0);
  procPct.textContent = '0%';
  procEl.textContent = '00:00';
}

function setProgress(pct) {
  progress.style.width = `${pct}%`;
  procPct.textContent = `${Math.round(pct)}%`;
}

function computeProgress(state) {
  // pesos por etapa: upload 10, audio 15, stt 50, llm 25
  const w = { upload: 10, audio: 15, stt: 50, llm: 25 };
  let total = 0;
  for (const k of Object.keys(w)) total += (state[k] / 100) * w[k];
  return total;
}

function showError(msg) {
  alert(`Erro: ${msg}`);
  show(screenUpload);
}

function finishReal(displayName, jobId, evt) {
  const segs = evt.segments || [];
  const speakers = (evt.speakers || []).map((s, i) => ({
    name: s.name,
    color: `var(--sp-${(i % 5) + 1})`,
    seconds: s.seconds,
    pct: s.pct,
  }));

  currentSegments = segs.map((s, i) => ({ ...s, idx: i }));
  currentSpeakers = speakers;
  currentDuration = evt.duration || 0;

  resTitle.textContent = displayName.replace(/\.[^.]+$/, '').replace(/[-_]/g, ' ');
  resDuration.textContent = fmtDurationLabel(currentDuration);
  resSpeakers.textContent = `${speakers.length} interlocutor${speakers.length > 1 ? 'es' : ''}`;
  resSegments.textContent = `${currentSegments.length} blocos`;

  currentJobId = jobId;
  player.src = `/api/jobs/${jobId}/video`;
  renderSpeakerLegend();
  renderTimeline();
  renderTranscript();
  updateReprocessVisibility();
  show(screenResult);
}

function setStepState(key, state) {
  const el = document.querySelector(`.step[data-key="${key}"]`);
  if (!el) return;
  el.classList.remove('active', 'done');
  if (state) el.classList.add(state);
  const status = el.querySelector('.step-status');
  status.textContent = state === 'active' ? 'em andamento'
                     : state === 'done'   ? 'concluído'
                     : 'aguardando';
}

// ---------- render: legenda de speakers ----------
function renderSpeakerLegend() {
  legendEl.innerHTML = '';
  currentSpeakers.forEach((s, i) => {
    const pill = document.createElement('div');
    pill.className = 'legend-pill';
    pill.dataset.idx = i;
    pill.innerHTML = `
      <span class="legend-dot" style="background:${s.color}"></span>
      <span class="legend-name" title="clique para renomear">${escapeHtml(s.name)}</span>
      <span class="legend-pct">${s.pct}%</span>
    `;
    pill.querySelector('.legend-name').addEventListener('click', () => beginRename(pill, i));
    legendEl.appendChild(pill);
  });
}

function beginRename(pill, idx) {
  const nameEl = pill.querySelector('.legend-name');
  const current = currentSpeakers[idx].name;
  const input = document.createElement('input');
  input.type = 'text';
  input.value = current;
  input.className = 'legend-input';
  input.setAttribute('maxlength', '40');
  nameEl.replaceWith(input);
  input.focus();
  input.select();

  const commit = (save) => {
    const newName = input.value.trim();
    const span = document.createElement('span');
    span.className = 'legend-name';
    span.title = 'clique para renomear';
    if (save && newName && newName !== current) {
      applyRename(current, newName, idx);
      span.textContent = newName;
    } else {
      span.textContent = current;
    }
    input.replaceWith(span);
    span.addEventListener('click', () => beginRename(pill, idx));
  };

  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') commit(true);
    else if (e.key === 'Escape') commit(false);
  });
  input.addEventListener('blur', () => commit(true));
}

function applyRename(oldName, newName, idx) {
  currentSpeakers[idx].name = newName;
  currentSegments.forEach(s => {
    if (s.speaker === oldName) s.speaker = newName;
  });
  // re-render para refletir em todos os pontos
  renderSpeakerLegend();
  renderTimeline();
  renderTranscript(searchEl.value);
  if (currentSegments[activeIdx]) {
    nowSpeaker.textContent = currentSegments[activeIdx].speaker;
  }
}

// ---------- reprocessar (modo real) ----------
function updateReprocessVisibility() {
  let btn = $('#btn-reprocess');
  if (!currentJobId) {
    if (btn) btn.remove();
    return;
  }
  if (btn) return;
  btn = document.createElement('button');
  btn.id = 'btn-reprocess';
  btn.className = 'btn-secondary';
  btn.innerHTML = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 0 1 15-6.7L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-15 6.7L3 16"/><path d="M3 21v-5h5"/></svg>reprocessar`;
  btn.addEventListener('click', reprocessJob);
  document.querySelector('.result-actions').insertBefore(btn, $('#btn-new'));
}

async function reprocessJob() {
  const btn = $('#btn-reprocess');
  if (!btn || !currentJobId) return;
  const original = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = 'reprocessando…';
  try {
    const resp = await fetch(`/api/jobs/${currentJobId}/reprocess`, { method: 'POST' });
    if (!resp.ok) throw new Error(`status ${resp.status}`);
    const data = await resp.json();
    const speakers = (data.speakers || []).map((s, i) => ({
      name: s.name,
      color: `var(--sp-${(i % 5) + 1})`,
      seconds: s.seconds,
      pct: s.pct,
    }));
    currentSegments = (data.segments || []).map((s, i) => ({ ...s, idx: i }));
    currentSpeakers = speakers;
    resSpeakers.textContent = `${speakers.length} interlocutor${speakers.length > 1 ? 'es' : ''}`;
    resSegments.textContent = `${currentSegments.length} blocos`;
    renderSpeakerLegend();
    renderTimeline();
    renderTranscript();
    flashButton(btn, '✓ atualizado');
  } catch (err) {
    alert(`Falha ao reprocessar: ${err.message}`);
  } finally {
    btn.disabled = false;
    setTimeout(() => { btn.innerHTML = original; }, 1500);
  }
}

// ---------- render: timeline ----------
function renderTimeline() {
  tlEl.innerHTML = '';
  tlDuration.textContent = fmtTime(currentDuration);

  const sMap = Object.fromEntries(currentSpeakers.map(s => [s.name, s.color]));

  currentSegments.forEach((seg, i) => {
    const block = document.createElement('div');
    block.className = 'tl-block';
    block.style.left = `${(seg.start / currentDuration) * 100}%`;
    block.style.width = `${((seg.end - seg.start) / currentDuration) * 100}%`;
    block.style.background = sMap[seg.speaker];
    block.title = `${fmtTime(seg.start)} · ${seg.speaker}`;
    block.addEventListener('click', () => seekTo(seg.start, i));
    tlEl.appendChild(block);
  });

  const playhead = document.createElement('div');
  playhead.className = 'tl-playhead';
  playhead.id = 'tl-playhead';
  playhead.style.left = '0%';
  tlEl.appendChild(playhead);
}

// ---------- render: transcrição ----------
function renderTranscript(filter = '') {
  transcript.innerHTML = '';
  transcript.classList.toggle('no-ts', !showTimestamps);

  const sMap = Object.fromEntries(currentSpeakers.map(s => [s.name, s.color]));
  const q = filter.trim().toLowerCase();

  currentSegments.forEach((seg, i) => {
    if (q && !seg.text.toLowerCase().includes(q) && !seg.speaker.toLowerCase().includes(q)) return;

    const div = document.createElement('div');
    div.className = 'segment';
    div.dataset.idx = i;

    let text = escapeHtml(seg.text);
    if (q) {
      const re = new RegExp(`(${escapeRegex(q)})`, 'gi');
      text = text.replace(re, '<mark>$1</mark>');
    }

    div.innerHTML = `
      <div class="seg-head">
        <span class="seg-speaker">
          <span class="seg-dot" style="background:${sMap[seg.speaker]}"></span>
          ${seg.speaker}
        </span>
        <span class="seg-time">${fmtTime(seg.start)}</span>
      </div>
      <div class="seg-text">${text}</div>
    `;
    div.addEventListener('click', () => seekTo(seg.start, i));
    transcript.appendChild(div);
  });
}

function escapeHtml(s) {
  return s.replace(/[&<>"']/g, c => ({ '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;' }[c]));
}
function escapeRegex(s) { return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); }

// ---------- player ↔ transcrição ----------
function seekTo(seconds, idx) {
  player.currentTime = seconds;
  player.play().catch(()=>{});
  setActive(idx);
}

function setActive(idx) {
  if (idx === activeIdx) return;
  activeIdx = idx;
  $$('.segment').forEach(el => el.classList.remove('active'));
  const el = transcript.querySelector(`.segment[data-idx="${idx}"]`);
  if (el) {
    el.classList.add('active');
    if (autoScroll) {
      el.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
  }

  const seg = currentSegments[idx];
  if (seg) {
    nowSpeaker.textContent = seg.speaker;
    const sMap = Object.fromEntries(currentSpeakers.map(s => [s.name, s.color]));
    nowSpeaker.style.borderLeftColor = sMap[seg.speaker];
  }
}

function bindPlayerSync() {
  player.addEventListener('timeupdate', () => {
    const t = player.currentTime;
    nowTime.textContent = fmtTime(t);

    // atualiza playhead da timeline
    const ph = $('#tl-playhead');
    if (ph) ph.style.left = `${(t / currentDuration) * 100}%`;

    // descobre segmento ativo
    const idx = currentSegments.findIndex(s => t >= s.start && t < s.end);
    if (idx >= 0 && idx !== activeIdx) setActive(idx);
  });
}

// ---------- toolbar (busca + toggles) ----------
function bindToolbar() {
  searchEl.addEventListener('input', (e) => renderTranscript(e.target.value));

  $$('.toggle').forEach(btn => {
    btn.addEventListener('click', () => {
      btn.classList.toggle('active');
      const key = btn.dataset.toggle;
      if (key === 'timestamps') showTimestamps = btn.classList.contains('active');
      if (key === 'autoscroll') autoScroll = btn.classList.contains('active');
      if (key === 'timestamps') transcript.classList.toggle('no-ts', !showTimestamps);
    });
  });
}

// ---------- export / actions ----------
function buildTxt() {
  return currentSegments.map(s =>
    `[${fmtTime(s.start)}] ${s.speaker}\n${s.text}\n`
  ).join('\n');
}

function downloadBlob(content, filename, type) {
  const blob = new Blob([content], { type });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

function bindActions() {
  btnCopy.addEventListener('click', async () => {
    await navigator.clipboard.writeText(buildTxt());
    flashButton(btnCopy, 'copiado!');
  });
  btnTxt.addEventListener('click', () => downloadBlob(buildTxt(), 'ata.txt', 'text/plain'));
  btnDocx.addEventListener('click', () => {
    // gera .doc via HTML-Word; alvo é Word/Pages
    const html = `<html><body><h1>${resTitle.textContent}</h1>` +
      currentSegments.map(s =>
        `<p><strong>[${fmtTime(s.start)}] ${escapeHtml(s.speaker)}</strong><br/>${escapeHtml(s.text)}</p>`
      ).join('') + `</body></html>`;
    downloadBlob(html, 'ata.doc', 'application/msword');
  });
  btnNew.addEventListener('click', () => {
    player.pause();
    player.removeAttribute('src');
    currentJobId = null;
    updateReprocessVisibility();
    show(screenUpload);
  });
}

function flashButton(btn, msg) {
  const original = btn.innerHTML;
  btn.innerHTML = msg;
  btn.style.color = 'var(--ok)';
  setTimeout(() => {
    btn.innerHTML = original;
    btn.style.color = '';
  }, 1400);
}

// ---------- boot ----------
bindUploadUI();
bindPlayerSync();
bindToolbar();
bindActions();
