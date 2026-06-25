/* ============================================================
   CHAMPOLLION — frontend
   ============================================================ */

// ---------- helpers ----------
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

// ---------- elementos ----------
const authOverlay = $('#auth-overlay');
const authForm    = $('#auth-form');
const authEmail   = $('#auth-email');
const authPwd     = $('#auth-password');
const authError   = $('#auth-error');
const authSubmit  = $('#auth-submit');

const shell       = $('#shell');
const userEmailEl = $('#user-email');
const userAvatar  = $('#user-avatar');
const btnLogout   = $('#btn-logout');
const btnNewJob   = $('#btn-new-job');
const sidebarJobs = $('#sidebar-jobs');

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

// trim (corte de início/fim)
const tlHandleStart = $('#tl-handle-start');
const tlHandleEnd   = $('#tl-handle-end');
const tlLabelStart  = $('#tl-handle-start-label');
const tlLabelEnd    = $('#tl-handle-end-label');
const tlVeilStart   = $('#tl-veil-start');
const tlVeilEnd     = $('#tl-veil-end');
const btnDetectTrim = $('#btn-detect-trim');
const btnResetTrim  = $('#btn-reset-trim');
const trimBanner    = $('#trim-banner');
const trimBannerText = $('#trim-banner-text');
const btnTrimApply  = $('#btn-trim-apply');
const btnTrimDismiss = $('#btn-trim-dismiss');

const btnCopy   = $('#btn-copy');
const btnTxt    = $('#btn-txt');
const btnDocx   = $('#btn-docx');
const btnDelete = $('#btn-delete');

const resTitle      = $('#result-title');
const resDuration   = $('#result-duration');
const resSpeakers   = $('#result-speakers');
const resSegments   = $('#result-segments');
const resProcessed  = $('#result-processed');
const resProcSep    = $('#result-processed-sep');
const resExpiry     = $('#result-expiry');

// ---------- estado ----------
let me = null;
let jobs = [];           // lista da sidebar
let currentJob = null;   // {id, title, expires_at, ...}
let currentSegments = [];
let currentSpeakers = [];
let currentDuration = 0;
let activeIdx = -1;
let autoScroll = true;
let showTimestamps = true;
let expiryTimer = null;
// modo fixo: apenas o pipeline com diarização (AssemblyAI)
const currentQuality = 'equilibrado';

// trim atual aplicado ao job; null = sem corte (mostra tudo)
let currentTrim = null;       // { start, end, source }
let pendingTrim = null;       // sugestão do LLM aguardando confirmação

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
function fmtProcessing(s) {
  if (!s || s <= 0) return null;
  if (s < 60) return `processada em ${Math.round(s)}s`;
  const m = Math.floor(s / 60);
  const sec = Math.round(s % 60);
  return sec > 0 ? `processada em ${m}m ${sec}s` : `processada em ${m}m`;
}
function fmtRelativeRemaining(expiresAt) {
  const now = Math.floor(Date.now() / 1000);
  const sec = Math.max(0, expiresAt - now);
  if (sec <= 0) return 'expirado';
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  if (h > 0) return `expira em ${h}h ${m}m`;
  return `expira em ${m}m`;
}
function escapeHtml(s) {
  return s.replace(/[&<>"']/g, c => ({ '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;' }[c]));
}
function escapeRegex(s) { return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); }

// ---------- transições de tela ----------
function show(screen) {
  [screenUpload, screenProc, screenResult].forEach(s => s.hidden = true);
  screen.hidden = false;
}

// ============================================================
//  AUTH
// ============================================================
async function boot() {
  try {
    const r = await fetch('/api/me');
    if (r.status === 401) return showLogin();
    if (!r.ok) throw new Error(`/api/me ${r.status}`);
    me = await r.json();
    enterApp();
  } catch (err) {
    showLogin();
  }
}

function showLogin() {
  shell.hidden = true;
  authOverlay.hidden = false;
  setTimeout(() => authEmail.focus(), 50);
}

async function enterApp() {
  authOverlay.hidden = true;
  shell.hidden = false;
  userEmailEl.textContent = me.email;
  userAvatar.textContent = (me.email[0] || '·').toUpperCase();
  show(screenUpload);
  await refreshJobs();

  const jobId = new URLSearchParams(location.search).get('job');
  if (jobId) openJob(jobId);
}

authForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  authError.hidden = true;
  authSubmit.disabled = true;
  try {
    const r = await fetch('/api/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email: authEmail.value, password: authPwd.value }),
    });
    if (!r.ok) {
      const d = await r.json().catch(() => ({}));
      throw new Error(d.detail || 'falha no login');
    }
    me = await r.json();
    await enterApp();
  } catch (err) {
    authError.textContent = err.message;
    authError.hidden = false;
  } finally {
    authSubmit.disabled = false;
  }
});

btnLogout.addEventListener('click', async () => {
  await fetch('/api/auth/logout', { method: 'POST' });
  me = null;
  jobs = [];
  currentJob = null;
  history.replaceState(null, '', location.pathname);
  showLogin();
});

// ============================================================
//  SIDEBAR · lista de jobs
// ============================================================
async function refreshJobs() {
  try {
    const r = await fetch('/api/jobs');
    if (!r.ok) throw new Error('falha ao listar');
    jobs = await r.json();
  } catch (err) {
    jobs = [];
  }
  renderSidebar();
}

function renderSidebar() {
  sidebarJobs.innerHTML = '';
  if (jobs.length === 0) {
    sidebarJobs.innerHTML = '<div class="sidebar-empty">suas transcrições aparecem aqui</div>';
    return;
  }
  // agrupar por data (Hoje / Ontem / Mais antigas)
  const groups = { 'hoje': [], 'ontem': [], 'anteriores': [] };
  const now = new Date();
  const dStart = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime() / 1000;
  const today = dStart(now);
  const yesterday = today - 86400;
  for (const j of jobs) {
    if (j.created_at >= today) groups['hoje'].push(j);
    else if (j.created_at >= yesterday) groups['ontem'].push(j);
    else groups['anteriores'].push(j);
  }
  for (const [label, list] of Object.entries(groups)) {
    if (!list.length) continue;
    const g = document.createElement('div');
    g.className = 'sidebar-group';
    g.innerHTML = `<div class="sidebar-group-title">${label}</div>`;
    for (const j of list) g.appendChild(renderJobItem(j));
    sidebarJobs.appendChild(g);
  }
}

function renderJobItem(j) {
  const el = document.createElement('div');
  el.className = 'sidebar-job';
  if (currentJob && currentJob.id === j.id) el.classList.add('active');
  el.dataset.id = j.id;
  const title = j.title || j.filename || j.id;
  el.innerHTML = `
    <span class="sidebar-job-status ${j.status}"></span>
    <span class="sidebar-job-title">${escapeHtml(title)}</span>
    <span class="sidebar-job-expiry">${fmtRelativeRemaining(j.expires_at).replace('expira em ', '')}</span>
    <button class="sidebar-job-del" title="excluir" aria-label="excluir">
      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
    </button>
  `;
  el.addEventListener('click', () => openJob(j.id));
  el.querySelector('.sidebar-job-del').addEventListener('click', async (e) => {
    e.stopPropagation();
    if (!confirm(`Excluir "${title}"?`)) return;
    try {
      const r = await fetch(`/api/jobs/${j.id}`, { method: 'DELETE' });
      if (!r.ok) throw new Error(`status ${r.status}`);
      if (currentJob && currentJob.id === j.id) {
        currentJob = null;
        history.replaceState(null, '', location.pathname);
        show(screenUpload);
      }
      refreshJobs();
    } catch (err) {
      alert(`Falha ao excluir: ${err.message}`);
    }
  });
  return el;
}

btnNewJob.addEventListener('click', () => {
  currentJob = null;
  history.replaceState(null, '', location.pathname);
  show(screenUpload);
  renderSidebar();
});

// ============================================================
//  ABRIR JOB EXISTENTE
// ============================================================
async function openJob(jobId) {
  try {
    const r = await fetch(`/api/jobs/${jobId}`);
    if (!r.ok) throw new Error(`status ${r.status}`);
    const d = await r.json();
    if (d.status !== 'done') {
      alert(`Job em status "${d.status}". Volte mais tarde.`);
      return;
    }
    history.replaceState(null, '', `${location.pathname}?job=${jobId}`);
    finishReal(d.title || d.filename, jobId, d);
  } catch (err) {
    alert(`Não foi possível abrir: ${err.message}`);
  }
}

// ============================================================
//  UPLOAD + PIPELINE REAL
// ============================================================
function bindUploadUI() {
  dropzone.addEventListener('click', () => fileInput.click());
  btnPick.addEventListener('click', (e) => { e.stopPropagation(); fileInput.click(); });
  dropzone.addEventListener('dragover', (e) => { e.preventDefault(); dropzone.classList.add('dragover'); });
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

async function handleFile(file) {
  const ext = (file.name.split('.').pop() || 'mp4').toUpperCase();
  const sizeMB = (file.size / 1024 / 1024).toFixed(1);
  procExt.textContent = ext.length <= 4 ? ext : 'VID';
  procName.textContent = file.name;
  procMeta.textContent = `${sizeMB} MB · aguardando metadados`;
  await runRealPipeline(file);
}

async function runRealPipeline(file) {
  show(screenProc);
  resetSteps();
  setStepState('upload', 'active');

  const form = new FormData();
  form.append('file', file);
  form.append('quality_mode', currentQuality);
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

  // recarrega sidebar com o novo job (status queued)
  refreshJobs();

  await new Promise((resolve, reject) => {
    const es = new EventSource(`/api/jobs/${jobId}/events`);
    const stepProgress = { upload: 100, audio: 0, stt: 0, llm: 0 };

    es.onmessage = (msg) => {
      const evt = JSON.parse(msg.data);
      if (evt.kind === 'step') {
        setStepState(evt.key, evt.state);
        if (evt.state === 'done') stepProgress[evt.key] = 100;
        if (evt.state === 'active') stepProgress[evt.key] = 30;
        setProgress(computeProgress(stepProgress));
      } else if (evt.kind === 'llm_progress') {
        const { done, total } = evt;
        stepProgress.llm = total > 0 ? (done / total) * 100 : 0;
        setStepState('llm', 'active', `batch ${done}/${total}`);
        setProgress(computeProgress(stepProgress));
      } else if (evt.kind === 'meta') {
        procMeta.textContent = `duração ${fmtTime(evt.duration)} · em processamento`;
      } else if (evt.kind === 'done') {
        clearInterval(tick);
        setProgress(100);
        es.close();
        fetchAndOpen(jobId, file.name);
        resolve();
      } else if (evt.kind === 'error') {
        clearInterval(tick);
        es.close();
        showError(evt.message);
        reject(new Error(evt.message));
      }
    };
    es.onerror = () => {
      if (es.readyState === EventSource.CLOSED) return;
      clearInterval(tick);
      es.close();
      showError('Conexão com o servidor perdida');
      reject(new Error('SSE erro'));
    };
  }).catch(() => {});
}

async function fetchAndOpen(jobId, fallbackTitle) {
  try {
    const r = await fetch(`/api/jobs/${jobId}`);
    if (!r.ok) throw new Error(`status ${r.status}`);
    const d = await r.json();
    history.replaceState(null, '', `${location.pathname}?job=${jobId}`);
    finishReal(d.title || fallbackTitle, jobId, d);
    refreshJobs();
  } catch (err) {
    alert(`Erro ao abrir resultado: ${err.message}`);
  }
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
  const w = { upload: 10, audio: 15, stt: 50, llm: 25 };
  let total = 0;
  for (const k of Object.keys(w)) total += (state[k] / 100) * w[k];
  return total;
}

function showError(msg) {
  alert(`Erro: ${msg}`);
  show(screenUpload);
}

function setStepState(key, state, statusOverride) {
  const el = document.querySelector(`.step[data-key="${key}"]`);
  if (!el) return;
  el.classList.remove('active', 'done');
  if (state) el.classList.add(state);
  const status = el.querySelector('.step-status');
  if (statusOverride) {
    status.textContent = statusOverride;
    return;
  }
  status.textContent = state === 'active' ? 'em andamento'
                     : state === 'done'   ? 'concluído'
                     : 'aguardando';
}

// ============================================================
//  RENDER DO RESULTADO
// ============================================================
function finishReal(displayName, jobId, data) {
  const segs = data.segments || [];
  const speakers = (data.speakers || []).map((s, i) => ({
    name: s.name,
    color: `var(--sp-${(i % 5) + 1})`,
    seconds: s.seconds,
    pct: s.pct,
  }));

  currentSegments = segs.map((s, i) => ({ ...s, idx: i }));
  currentSpeakers = speakers;
  currentDuration = data.duration || 0;
  currentJob = {
    id: jobId,
    title: data.title || displayName,
    expires_at: data.expires_at,
  };

  resTitle.textContent = currentJob.title;
  resDuration.textContent = fmtDurationLabel(currentDuration);
  resSpeakers.textContent = `${speakers.length} interlocutor${speakers.length > 1 ? 'es' : ''}`;
  resSegments.textContent = `${currentSegments.length} blocos`;
  const procLabel = fmtProcessing(data.processing_seconds);
  if (procLabel) {
    resProcessed.textContent = procLabel;
    resProcessed.hidden = false;
    resProcSep.hidden = false;
  } else {
    resProcessed.hidden = true;
    resProcSep.hidden = true;
  }
  startExpiryTimer();

  currentTrim = data.trim || null;
  pendingTrim = null;
  hideTrimBanner();

  player.src = `/api/jobs/${jobId}/video`;
  renderSpeakerLegend();
  renderTimeline();
  renderTrimHandles();
  renderTranscript();
  updateReprocessVisibility();
  show(screenResult);

  // marca ativo na sidebar
  $$('.sidebar-job').forEach(el => el.classList.toggle('active', el.dataset.id === jobId));
}

function startExpiryTimer() {
  if (expiryTimer) clearInterval(expiryTimer);
  const update = () => {
    if (!currentJob || !currentJob.expires_at) return;
    resExpiry.textContent = fmtRelativeRemaining(currentJob.expires_at);
  };
  update();
  expiryTimer = setInterval(update, 60000); // 1 min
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
  renderSpeakerLegend();
  renderTimeline();
  renderTranscript(searchEl.value);
  if (currentSegments[activeIdx]) {
    nowSpeaker.textContent = currentSegments[activeIdx].speaker;
  }
}

// ---------- reprocessar ----------
function updateReprocessVisibility() {
  let btn = $('#btn-reprocess');
  if (!currentJob) { if (btn) btn.remove(); return; }
  if (btn) return;
  btn = document.createElement('button');
  btn.id = 'btn-reprocess';
  btn.className = 'btn-secondary';
  btn.innerHTML = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 0 1 15-6.7L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-15 6.7L3 16"/><path d="M3 21v-5h5"/></svg>reprocessar`;
  btn.addEventListener('click', reprocessJob);
  document.querySelector('.result-actions').insertBefore(btn, btnDelete);
}

async function reprocessJob() {
  const btn = $('#btn-reprocess');
  if (!btn || !currentJob) return;
  const jobId = currentJob.id;
  const titleForUI = currentJob.title || currentJob.filename || 'reprocessando';

  // mesma tela de progresso, com upload/audio/stt marcados como "reusado"
  show(screenProc);
  resetSteps();
  setStepState('upload', 'done', 'reusado');
  setStepState('audio',  'done', 'reusado');
  setStepState('stt',    'done', 'reusado');
  setStepState('llm',    'active', 'preparando');
  procName.textContent = `Reprocessando · ${titleForUI}`;
  procExt.textContent = 'LLM';
  procMeta.textContent = 'limpeza nova sobre os segments do STT (sem re-transcrever)';
  setProgress(75);

  const elapsedStart = performance.now();
  const tick = setInterval(() => {
    procEl.textContent = fmtTime((performance.now() - elapsedStart) / 1000);
  }, 250);

  try {
    const resp = await fetch(`/api/jobs/${jobId}/reprocess`, { method: 'POST' });
    if (!resp.ok) {
      const detail = await resp.json().catch(() => ({}));
      throw new Error(detail.detail || `status ${resp.status}`);
    }
  } catch (err) {
    clearInterval(tick);
    alert(`Falha ao reprocessar: ${err.message}`);
    fetchAndOpen(jobId, titleForUI);
    return;
  }

  await new Promise((resolve, reject) => {
    const es = new EventSource(`/api/jobs/${jobId}/events`);
    const stepProgress = { upload: 100, audio: 100, stt: 100, llm: 0 };

    es.onmessage = (msg) => {
      const evt = JSON.parse(msg.data);
      if (evt.kind === 'step') {
        // backend reemite upload/audio/stt como done — preserva rótulo "reusado"
        if (['upload', 'audio', 'stt'].includes(evt.key)) {
          setStepState(evt.key, 'done', 'reusado');
          stepProgress[evt.key] = 100;
        } else {
          setStepState(evt.key, evt.state);
          if (evt.state === 'done')   stepProgress[evt.key] = 100;
          if (evt.state === 'active') stepProgress[evt.key] = 30;
        }
        setProgress(computeProgress(stepProgress));
      } else if (evt.kind === 'llm_progress') {
        const { done, total } = evt;
        stepProgress.llm = total > 0 ? (done / total) * 100 : 0;
        const label = done >= total ? 'finalizando' : `batch ${done}/${total}`;
        setStepState('llm', 'active', label);
        procMeta.textContent = `LLM · ${done} de ${total} batches concluídos`;
        setProgress(computeProgress(stepProgress));
      } else if (evt.kind === 'meta') {
        procMeta.textContent = `duração ${fmtTime(evt.duration)} · reprocessando LLM`;
      } else if (evt.kind === 'done') {
        clearInterval(tick);
        setProgress(100);
        es.close();
        fetchAndOpen(jobId, titleForUI);
        resolve();
      } else if (evt.kind === 'error') {
        clearInterval(tick);
        es.close();
        alert(`Falha ao reprocessar: ${evt.message}`);
        fetchAndOpen(jobId, titleForUI);
        reject(new Error(evt.message));
      }
    };
    es.onerror = () => {
      if (es.readyState === EventSource.CLOSED) return;
      clearInterval(tick);
      es.close();
      alert('Conexão com o servidor perdida durante o reprocesso');
      fetchAndOpen(jobId, titleForUI);
      reject(new Error('SSE erro'));
    };
  }).catch(() => {});
}

// ---------- editar título (contentEditable, sem substituir o elemento) ----------
resTitle.addEventListener('click', () => {
  if (!currentJob || resTitle.contentEditable === 'true') return;
  const original = resTitle.textContent;
  resTitle.contentEditable = 'true';
  resTitle.focus();
  const range = document.createRange();
  range.selectNodeContents(resTitle);
  const sel = window.getSelection();
  sel.removeAllRanges();
  sel.addRange(range);

  const finish = async (save) => {
    resTitle.contentEditable = 'false';
    resTitle.removeEventListener('keydown', onKey);
    resTitle.removeEventListener('blur', onBlur);
    const newTitle = resTitle.textContent.trim();
    if (!save || !newTitle || newTitle === original) {
      resTitle.textContent = original;
      return;
    }
    currentJob.title = newTitle;
    resTitle.textContent = newTitle;
    try {
      await fetch(`/api/jobs/${currentJob.id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ title: newTitle }),
      });
      refreshJobs();
    } catch (e) {
      console.warn('rename', e);
      resTitle.textContent = original;
    }
  };
  const onKey = (e) => {
    if (e.key === 'Enter') { e.preventDefault(); finish(true); resTitle.blur(); }
    else if (e.key === 'Escape') { finish(false); resTitle.blur(); }
  };
  const onBlur = () => finish(true);
  resTitle.addEventListener('keydown', onKey);
  resTitle.addEventListener('blur', onBlur);
});

// ---------- delete ----------
btnDelete.addEventListener('click', async () => {
  if (!currentJob) return;
  if (!confirm(`Excluir "${currentJob.title}"? Vídeo, áudio e transcrição serão apagados.`)) return;
  try {
    const r = await fetch(`/api/jobs/${currentJob.id}`, { method: 'DELETE' });
    if (!r.ok) throw new Error(`status ${r.status}`);
    currentJob = null;
    history.replaceState(null, '', location.pathname);
    show(screenUpload);
    refreshJobs();
  } catch (err) {
    alert(`Falha ao excluir: ${err.message}`);
  }
});

// ---------- render: timeline ----------
function renderTimeline() {
  // preserva handles/veils estáticos do HTML; remove só blocos e playhead anteriores
  $$('.tl-block, #tl-playhead', tlEl).forEach(el => el.remove());
  tlDuration.textContent = fmtTime(currentDuration);
  const sMap = Object.fromEntries(currentSpeakers.map(s => [s.name, s.color]));
  currentSegments.forEach((seg, i) => {
    const block = document.createElement('div');
    block.className = 'tl-block';
    if (!segmentInTrim(seg)) block.classList.add('trimmed');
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

  // pra desenhar marcadores antes/depois dos segments certos
  let prevInTrim = false;
  let lastInTrimIdx = -1;
  if (currentTrim) {
    for (let i = currentSegments.length - 1; i >= 0; i--) {
      if (segmentInTrim(currentSegments[i])) { lastInTrimIdx = i; break; }
    }
  }

  currentSegments.forEach((seg, i) => {
    if (q && !seg.text.toLowerCase().includes(q) && !seg.speaker.toLowerCase().includes(q)) return;
    const inTrim = segmentInTrim(seg);

    // marcador de INÍCIO: antes do primeiro segment que entrou no trim
    if (currentTrim && inTrim && !prevInTrim) {
      transcript.appendChild(renderTrimMarker('start', currentTrim.start));
    }

    const div = document.createElement('div');
    div.className = 'segment';
    if (!inTrim) div.classList.add('trimmed');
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
          ${escapeHtml(seg.speaker)}
        </span>
        <span class="seg-time">${fmtTime(seg.start)}</span>
        <span class="seg-trim-pins">
          <button type="button" class="pin pin-start" data-action="trim-start" title="marcar início do corte aqui">▼ início</button>
          <button type="button" class="pin pin-end" data-action="trim-end" title="marcar fim do corte aqui">▲ fim</button>
        </span>
      </div>
      <div class="seg-text">${text}</div>
    `;
    // clique no corpo do segment = seek; clique nos pins não propaga
    div.addEventListener('click', (e) => {
      const pin = e.target.closest('.pin');
      if (pin) {
        e.stopPropagation();
        if (pin.dataset.action === 'trim-start') setTrimStartAt(seg);
        else if (pin.dataset.action === 'trim-end') setTrimEndAt(seg);
        return;
      }
      seekTo(seg.start, i);
    });
    transcript.appendChild(div);

    // marcador de FIM: depois do último segment dentro do trim
    if (currentTrim && i === lastInTrimIdx) {
      transcript.appendChild(renderTrimMarker('end', currentTrim.end));
    }

    prevInTrim = inTrim;
  });
}

function renderTrimMarker(kind, atSeconds) {
  const m = document.createElement('div');
  m.className = `trim-marker trim-marker-${kind}`;
  const label = kind === 'start' ? '▼ início do corte' : '▲ fim do corte';
  m.innerHTML = `
    <span class="trim-marker-line"></span>
    <span class="trim-marker-pill" title="arraste para ajustar">${label} · ${fmtTime(atSeconds)} <span class="trim-marker-grip">⋮⋮</span></span>
    <span class="trim-marker-line"></span>
  `;
  const pill = m.querySelector('.trim-marker-pill');
  pill.addEventListener('pointerdown', (e) => beginMarkerDrag(e, kind));
  return m;
}

function beginMarkerDrag(e, kind) {
  if (!currentTrim) return;
  e.preventDefault();
  e.stopPropagation();
  document.body.classList.add('dragging-marker');

  let lastTargetIdx = -1;
  let lastPointerY = e.clientY;
  let scrollVel = 0;       // px/frame; positivo = desce, negativo = sobe
  let scrollRAF = null;

  // limites de auto-scroll: quanto mais perto da borda, mais rápido (mas suave)
  const EDGE_PX = 110;        // zona de gatilho próxima das bordas
  const MAX_VELOCITY = 4;     // px por frame (~240 px/s a 60 Hz)

  const computeScrollVelocity = (clientY) => {
    const rect = transcript.getBoundingClientRect();
    if (clientY < rect.top + EDGE_PX) {
      const closeness = (rect.top + EDGE_PX - clientY) / EDGE_PX;  // 0..1
      return -MAX_VELOCITY * Math.min(1, closeness);
    }
    if (clientY > rect.bottom - EDGE_PX) {
      const closeness = (clientY - (rect.bottom - EDGE_PX)) / EDGE_PX;
      return MAX_VELOCITY * Math.min(1, closeness);
    }
    return 0;
  };

  const updateTrimAtPointer = (clientY) => {
    const target = findSegmentAtY(clientY);
    if (!target || target.idx === lastTargetIdx) return;
    lastTargetIdx = target.idx;
    const seg = currentSegments[target.idx];
    if (!seg) return;

    if (kind === 'start') {
      const endRef = currentTrim ? currentTrim.end : currentDuration;
      if (seg.start >= endRef - 0.5) return;
      currentTrim = { start: seg.start, end: endRef, source: 'manual' };
    } else {
      const startRef = currentTrim ? currentTrim.start : 0;
      if (seg.end <= startRef + 0.5) return;
      currentTrim = { start: startRef, end: seg.end, source: 'manual' };
    }
    renderTrimHandles();
    renderTimeline();
    renderTranscript(searchEl.value);
  };

  const ensureScrollLoop = () => {
    if (scrollRAF) return;
    const step = () => {
      if (scrollVel === 0) { scrollRAF = null; return; }
      const before = transcript.scrollTop;
      transcript.scrollTop = before + scrollVel;
      // se não conseguiu rolar (chegou ao topo/fim), encerra
      if (transcript.scrollTop === before) { scrollRAF = null; return; }
      // ao rolar, segments diferentes ficam sob o ponteiro → reprocessa
      updateTrimAtPointer(lastPointerY);
      scrollRAF = requestAnimationFrame(step);
    };
    scrollRAF = requestAnimationFrame(step);
  };

  const onMove = (ev) => {
    lastPointerY = ev.clientY;
    updateTrimAtPointer(ev.clientY);
    scrollVel = computeScrollVelocity(ev.clientY);
    if (scrollVel !== 0) ensureScrollLoop();
  };

  const onUp = async () => {
    document.removeEventListener('pointermove', onMove);
    document.removeEventListener('pointerup', onUp);
    document.body.classList.remove('dragging-marker');
    scrollVel = 0;
    if (scrollRAF) { cancelAnimationFrame(scrollRAF); scrollRAF = null; }
    await persistTrim(currentTrim);
  };

  document.addEventListener('pointermove', onMove);
  document.addEventListener('pointerup', onUp);
}

function findSegmentAtY(clientY) {
  // varre os .segment renderizados; retorna o primeiro cujo bottom esteja
  // abaixo do ponteiro (i.e., o segmento "atual" sob o cursor)
  const segs = transcript.querySelectorAll('.segment');
  for (let i = 0; i < segs.length; i++) {
    const r = segs[i].getBoundingClientRect();
    if (clientY < r.bottom) {
      return { idx: parseInt(segs[i].dataset.idx, 10), el: segs[i] };
    }
  }
  if (segs.length) {
    const last = segs[segs.length - 1];
    return { idx: parseInt(last.dataset.idx, 10), el: last };
  }
  return null;
}

async function setTrimStartAt(seg) {
  const end = currentTrim ? currentTrim.end : currentDuration;
  if (seg.start >= end - 0.5) return;  // não pode passar do fim
  currentTrim = {
    start: seg.start,
    end,
    source: 'manual',
  };
  renderTrimHandles();
  renderTimeline();
  renderTranscript(searchEl.value);
  await persistTrim(currentTrim);
}

async function setTrimEndAt(seg) {
  const start = currentTrim ? currentTrim.start : 0;
  if (seg.end <= start + 0.5) return;
  currentTrim = {
    start,
    end: seg.end,
    source: 'manual',
  };
  renderTrimHandles();
  renderTimeline();
  renderTranscript(searchEl.value);
  await persistTrim(currentTrim);
}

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
    if (autoScroll) el.scrollIntoView({ behavior: 'smooth', block: 'center' });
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
    const ph = $('#tl-playhead');
    if (ph) ph.style.left = `${(t / currentDuration) * 100}%`;
    // respeita o trim durante playback: pula intro / pausa no fim
    if (currentTrim && !player.paused) {
      if (t < currentTrim.start - 0.05) { player.currentTime = currentTrim.start; return; }
      if (t > currentTrim.end + 0.05)  { player.pause(); player.currentTime = currentTrim.end; return; }
    }
    const idx = currentSegments.findIndex(s => t >= s.start && t < s.end);
    if (idx >= 0 && idx !== activeIdx) setActive(idx);
  });
}

// ============================================================
//  TRIM — corte de início/fim
// ============================================================
function trimRange() {
  return {
    start: currentTrim ? currentTrim.start : 0,
    end:   currentTrim ? currentTrim.end   : currentDuration,
  };
}

function segmentInTrim(seg) {
  if (!currentTrim) return true;
  return seg.end > currentTrim.start && seg.start < currentTrim.end;
}

function renderTrimHandles() {
  if (!currentDuration) { hideHandles(); return; }

  // sem trim ativo: alças nas pontas, sem veils — usuário arrasta pra criar
  const hasTrim = !!currentTrim;
  const start = hasTrim ? currentTrim.start : 0;
  const end   = hasTrim ? currentTrim.end   : currentDuration;

  const sPct = Math.max(0, Math.min(100, (start / currentDuration) * 100));
  const ePct = Math.max(0, Math.min(100, (end / currentDuration) * 100));

  tlHandleStart.hidden = false;
  tlHandleEnd.hidden = false;
  tlHandleStart.style.left = `${sPct}%`;
  tlHandleEnd.style.left   = `${ePct}%`;
  tlLabelStart.textContent = fmtTime(start);
  tlLabelEnd.textContent   = fmtTime(end);

  tlVeilStart.hidden = !hasTrim;
  tlVeilEnd.hidden = !hasTrim;
  if (hasTrim) {
    tlVeilStart.style.left  = '0';
    tlVeilStart.style.width = `${sPct}%`;
    tlVeilEnd.style.left    = `${ePct}%`;
    tlVeilEnd.style.width   = `${100 - ePct}%`;
  }

  btnResetTrim.hidden = !hasTrim;
}

function hideHandles() {
  tlHandleStart.hidden = true;
  tlHandleEnd.hidden = true;
  tlVeilStart.hidden = true;
  tlVeilEnd.hidden = true;
}

function bindTrimHandles() {
  const drag = (handleEl, isStart) => {
    handleEl.addEventListener('pointerdown', (e) => {
      if (!currentDuration) return;
      e.preventDefault();
      handleEl.setPointerCapture(e.pointerId);
      handleEl.classList.add('dragging');
      const startX = e.clientX;
      let moved = false;
      const hadTrim = !!currentTrim;
      // garante que existe um trim antes de arrastar (mas só persiste se o user moveu)
      if (!currentTrim) currentTrim = { start: 0, end: currentDuration, source: 'manual' };

      const onMove = (ev) => {
        if (!moved && Math.abs(ev.clientX - startX) > 3) moved = true;
        if (!moved) return;
        const rect = tlEl.getBoundingClientRect();
        const pct = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
        const t = pct * currentDuration;
        if (isStart) {
          currentTrim.start = Math.min(t, currentTrim.end - 0.5);
        } else {
          currentTrim.end = Math.max(t, currentTrim.start + 0.5);
        }
        renderTrimHandles();
        renderTimeline();
        renderTranscript(searchEl.value);
      };
      const onUp = async (ev) => {
        handleEl.releasePointerCapture(e.pointerId);
        handleEl.classList.remove('dragging');
        handleEl.removeEventListener('pointermove', onMove);
        handleEl.removeEventListener('pointerup', onUp);
        if (!moved) {
          // foi um click puro — navega pra esse boundary; restaura trim se não tinha
          if (!hadTrim) currentTrim = null;
          jumpToTrimBoundary(isStart);
          return;
        }
        currentTrim.source = 'manual';
        await persistTrim(currentTrim);
      };
      handleEl.addEventListener('pointermove', onMove);
      handleEl.addEventListener('pointerup', onUp);
    });
  };
  drag(tlHandleStart, true);
  drag(tlHandleEnd, false);

  btnDetectTrim.addEventListener('click', detectBoundaries);
  btnResetTrim.addEventListener('click', async () => {
    currentTrim = null;
    pendingTrim = null;
    hideTrimBanner();
    renderTrimHandles();
    renderTimeline();
    renderTranscript(searchEl.value);
    await persistTrim(null);
  });
  btnTrimApply.addEventListener('click', async () => {
    if (!pendingTrim) return;
    currentTrim = {
      start: pendingTrim.start_seconds,
      end:   pendingTrim.end_seconds,
      source: 'auto',
    };
    pendingTrim = null;
    hideTrimBanner();
    renderTrimHandles();
    renderTimeline();
    renderTranscript(searchEl.value);
    await persistTrim(currentTrim);
  });
  btnTrimDismiss.addEventListener('click', () => {
    pendingTrim = null;
    hideTrimBanner();
  });
}

function jumpToTrimBoundary(isStart) {
  if (!currentTrim) return;
  const t = isStart ? currentTrim.start : currentTrim.end;
  let idx = currentSegments.findIndex(s => s.start <= t && t < s.end);
  if (idx < 0) {
    idx = isStart
      ? currentSegments.findIndex(s => s.start >= t)
      : (() => {
          for (let i = currentSegments.length - 1; i >= 0; i--) {
            if (currentSegments[i].end <= t + 0.5) return i;
          }
          return currentSegments.length - 1;
        })();
  }
  if (idx >= 0 && idx < currentSegments.length) navigateToSegment(idx);
}

function navigateToSegment(idx) {
  const seg = currentSegments[idx];
  if (!seg) return;
  player.currentTime = seg.start;
  setActive(idx);
  const el = transcript.querySelector(`.segment[data-idx="${idx}"]`);
  if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' });
}

async function detectBoundaries() {
  if (!currentJob) return;
  const original = btnDetectTrim.innerHTML;
  btnDetectTrim.disabled = true;
  btnDetectTrim.innerHTML = 'detectando…';
  try {
    const r = await fetch(`/api/jobs/${currentJob.id}/detect-boundaries`, { method: 'POST' });
    if (!r.ok) throw new Error(`status ${r.status}`);
    const data = await r.json();
    if (!data.detected) {
      showTrimBanner('A IA não conseguiu identificar limites claros — ajuste manualmente nas alças da timeline.', false);
      return;
    }
    pendingTrim = data;
    const reason = data.reason ? ` — ${data.reason}` : '';
    showTrimBanner(
      `✨ Sugestão: começa em ${fmtTime(data.start_seconds)}, termina em ${fmtTime(data.end_seconds)}${reason}`,
      true,
    );
  } catch (err) {
    showTrimBanner(`Falha ao detectar: ${err.message}`, false);
  } finally {
    btnDetectTrim.disabled = false;
    btnDetectTrim.innerHTML = original;
  }
}

function showTrimBanner(text, showActions) {
  trimBannerText.textContent = text;
  trimBanner.hidden = false;
  btnTrimApply.hidden = !showActions;
  btnTrimDismiss.textContent = showActions ? 'dispensar' : 'ok';
}
function hideTrimBanner() {
  trimBanner.hidden = true;
}

async function persistTrim(trim) {
  if (!currentJob) return;
  try {
    const body = trim
      ? { start: trim.start, end: trim.end, source: trim.source || 'manual' }
      : { start: null, end: null };
    const r = await fetch(`/api/jobs/${currentJob.id}/trim`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (!r.ok) throw new Error(`status ${r.status}`);
  } catch (err) {
    console.warn('persistTrim', err);
  }
}

// ---------- toolbar ----------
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

// ---------- exports / clipboard ----------
function exportableSegments() {
  return currentSegments.filter(segmentInTrim);
}
function buildTxt() {
  return exportableSegments()
    .map(s => `[${fmtTime(s.start)}] ${s.speaker}\n${s.text}\n`)
    .join('\n');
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

function slugifyTitle(title, fallback) {
  const base = (title || fallback || 'transcricao').toLowerCase().normalize('NFD')
    .replace(/[̀-ͯ]/g, '')          // remove acentos
    .replace(/[^a-z0-9]+/g, '-')              // espaços/símbolos viram hífen
    .replace(/^-+|-+$/g, '')                  // tira hífens das pontas
    .slice(0, 80) || 'transcricao';
  return base;
}

function bindActions() {
  btnCopy.addEventListener('click', async () => {
    await navigator.clipboard.writeText(buildTxt());
    flashButton(btnCopy, 'copiado!');
  });
  btnTxt.addEventListener('click', () => {
    const name = slugifyTitle(currentJob && currentJob.title);
    downloadBlob(buildTxt(), `${name}.txt`, 'text/plain');
  });
  btnDocx.addEventListener('click', () => {
    const title = currentJob ? currentJob.title : 'Transcrição';
    const name = slugifyTitle(title);
    const html = `<html><body><h1>${escapeHtml(title)}</h1>` +
      exportableSegments().map(s =>
        `<p><strong>[${fmtTime(s.start)}] ${escapeHtml(s.speaker)}</strong><br/>${escapeHtml(s.text)}</p>`
      ).join('') + `</body></html>`;
    downloadBlob(html, `${name}.doc`, 'application/msword');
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

// ============================================================
//  BOOT
// ============================================================
bindUploadUI();
bindPlayerSync();
bindToolbar();
bindActions();
bindTrimHandles();
boot();
