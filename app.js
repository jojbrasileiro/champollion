/* ============================================================
   ATALIA — frontend
   Modo MOCK quando aberto via file:// (sem backend).
   Modo REAL quando servido por http(s):// e /api/health responde ok.
   ============================================================ */

const BACKEND_MODE_PROMISE = detectBackendMode();

async function detectBackendMode() {
  if (location.protocol === 'file:') return false;
  try {
    const r = await fetch('/api/health', { cache: 'no-store' });
    if (!r.ok) return false;
    const j = await r.json();
    return Boolean(j && j.ok);
  } catch { return false; }
}

// ---------- elementos ----------
const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => document.querySelectorAll(sel);

const screenUpload = $('#screen-upload');
const screenProc   = $('#screen-processing');
const screenResult = $('#screen-result');

const dropzone   = $('#dropzone');
const fileInput  = $('#file-input');
const btnPick    = $('#btn-pick');
const btnDemo    = $('#btn-demo');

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
let activeIdx = -1;
let autoScroll = true;
let showTimestamps = true;

// ---------- amostra para "Carregar exemplo" ----------
// vídeo público de teste; substitua livremente
const SAMPLE_VIDEO_URL = 'https://commondatastorage.googleapis.com/gtv-videos-bucket/sample/BigBuckBunny.mp4';
const SAMPLE_NAME = 'reuniao-kickoff-cliente-x.mp4';

// ---------- transcrição mock (consultoria) ----------
const MOCK_LINES = [
  ["Consultor sênior", "Pessoal, bem-vindos ao kickoff do projeto de transformação. Hoje o objetivo é alinhar escopo, marcos críticos e responsabilidades entre os times."],
  ["Cliente — Diretora",  "Perfeito. Antes de irmos pro cronograma, eu queria entender como vocês enxergam nossa maturidade atual de processos. A última avaliação interna apontou gaps em governança de dados."],
  ["Consultor sênior", "Boa colocação. Nossa leitura preliminar é que vocês estão no estágio dois de quatro: existe documentação, mas a execução depende de pessoas-chave. A boa notícia é que isso é endereçável em dois ciclos."],
  ["Consultor pleno",  "Complementando — fizemos um mapeamento de dependências na semana passada e identificamos três processos críticos sem dono formal. Isso vira o nosso primeiro entregável."],
  ["Cliente — Diretora",  "Concordo. Quem seriam os sponsors do lado de vocês?"],
  ["Consultor sênior", "Eu como sponsor executivo, a Marina puxa a frente de dados, e o Rafael cuida da camada de produto. Do lado de vocês precisaríamos confirmar o ponto focal de TI."],
  ["Cliente — TI",     "Eu assumo. Já estou alinhado com o time de infraestrutura para liberar os ambientes de homologação na quarta-feira."],
  ["Consultor pleno",  "Ótimo. Vou registrar a quarta como marco zero. A partir daí temos quatro semanas para o diagnóstico estruturado, seguido de duas semanas de validação com stakeholders."],
  ["Cliente — Diretora",  "E sobre KPIs? Como medimos sucesso desse diagnóstico?"],
  ["Consultor sênior", "Três indicadores: cobertura de processos mapeados, tempo médio de ciclo dos processos críticos, e taxa de retrabalho. Esses três batem direto na meta de eficiência operacional do board."],
  ["Cliente — Diretora",  "Faz sentido. Quero pedir que tudo isso entre no relatório semanal — não preciso de slides, prefiro um documento estruturado."],
  ["Consultor pleno",  "Anotado. Toda sexta às dezesseis horas você recebe um documento de uma página com semáforo de status e os bloqueios da semana."],
  ["Consultor sênior", "Para fechar: alguém tem algum risco que ainda não tenha sido endereçado?"],
  ["Cliente — TI",     "Só a janela de manutenção do ERP no final do mês. Pode impactar os testes de integração."],
  ["Consultor pleno",  "Bom ponto. Vou bloquear essa semana no nosso planning e antecipar os testes que dependem do ERP."],
  ["Cliente — Diretora",  "Perfeito. Vamos seguir assim então. Obrigada pelo alinhamento."],
  ["Consultor sênior", "Obrigado a vocês. Mando o documento de marcos formalizado ainda hoje."],
];

// gera segmentos com timestamps proporcionais à duração real do vídeo
function generateMockSegments(durationSeconds) {
  const lines = MOCK_LINES;
  const slotSize = durationSeconds / lines.length;
  const segs = [];

  // mapa de speakers únicos
  const speakerMap = new Map();
  const palette = ['var(--sp-1)', 'var(--sp-2)', 'var(--sp-3)', 'var(--sp-4)', 'var(--sp-5)'];

  lines.forEach(([speaker, text], i) => {
    if (!speakerMap.has(speaker)) {
      speakerMap.set(speaker, {
        name: speaker,
        color: palette[speakerMap.size % palette.length],
        seconds: 0,
      });
    }
    const start = i * slotSize;
    // variação leve para parecer natural
    const end = Math.min(durationSeconds, start + slotSize * (0.7 + Math.random() * 0.25));
    segs.push({
      idx: i,
      start,
      end,
      speaker,
      text,
    });
    speakerMap.get(speaker).seconds += end - start;
  });

  const speakers = Array.from(speakerMap.values()).map(s => ({
    ...s,
    pct: Math.round((s.seconds / durationSeconds) * 100),
  }));

  return { segs, speakers };
}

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

  btnDemo.addEventListener('click', () => loadDemo());
}

// ---------- pipeline ----------
async function handleFile(file) {
  const ext = (file.name.split('.').pop() || 'mp4').toUpperCase();
  const sizeMB = (file.size / 1024 / 1024).toFixed(1);
  procExt.textContent = ext.length <= 4 ? ext : 'VID';
  procName.textContent = file.name;
  procMeta.textContent = `${sizeMB} MB · aguardando metadados`;

  const useBackend = await BACKEND_MODE_PROMISE;
  if (useBackend) {
    await runRealPipeline(file);
  } else {
    const url = URL.createObjectURL(file);
    await runMockPipeline(url, file.name);
  }
}

async function loadDemo() {
  procExt.textContent = 'MP4';
  procName.textContent = SAMPLE_NAME;
  procMeta.textContent = 'exemplo público · streaming HTTP';
  // demo é sempre mock — não consome créditos de API
  await runMockPipeline(SAMPLE_VIDEO_URL, SAMPLE_NAME);
}

async function runMockPipeline(videoSrc, displayName) {
  show(screenProc);
  // pré-carrega para descobrir duração
  const probe = document.createElement('video');
  probe.preload = 'metadata';
  probe.src = videoSrc;

  const duration = await new Promise((resolve) => {
    let resolved = false;
    probe.addEventListener('loadedmetadata', () => {
      if (resolved) return;
      resolved = true;
      resolve(probe.duration || 180);
    });
    // fallback caso o evento demore
    setTimeout(() => { if (!resolved) { resolved = true; resolve(180); } }, 4000);
  });

  // simula 4 etapas
  const steps = ['upload', 'audio', 'stt', 'llm'];
  const durations = [600, 1100, 1700, 1400]; // ms por etapa (apenas UI)
  const start = performance.now();

  const tick = setInterval(() => {
    const elapsed = (performance.now() - start) / 1000;
    procEl.textContent = fmtTime(elapsed);
  }, 250);

  let acc = 0;
  const total = durations.reduce((a,b) => a+b, 0);
  for (let i = 0; i < steps.length; i++) {
    setStepState(steps[i], 'active');
    const stepDur = durations[i];
    const stepStart = performance.now();
    await animateProgress(acc, acc + stepDur, total, stepStart, stepDur);
    acc += stepDur;
    setStepState(steps[i], 'done');
  }

  clearInterval(tick);

  // monta resultado
  const { segs, speakers } = generateMockSegments(duration);
  currentSegments = segs;
  currentSpeakers = speakers;
  currentDuration = duration;

  resTitle.textContent = displayName.replace(/\.[^.]+$/, '').replace(/[-_]/g, ' ');
  resDuration.textContent = fmtDurationLabel(duration);
  resSpeakers.textContent = `${speakers.length} interlocutor${speakers.length > 1 ? 'es' : ''}`;
  resSegments.textContent = `${segs.length} blocos`;

  player.src = videoSrc;
  renderSpeakerLegend();
  renderTimeline();
  renderTranscript();

  show(screenResult);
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

  player.src = `/api/jobs/${jobId}/video`;
  renderSpeakerLegend();
  renderTimeline();
  renderTranscript();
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

function animateProgress(fromAcc, toAcc, total, t0, durMs) {
  return new Promise((resolve) => {
    const step = () => {
      const dt = performance.now() - t0;
      const k = Math.min(1, dt / durMs);
      const value = fromAcc + (toAcc - fromAcc) * easeOut(k);
      const pct = (value / total) * 100;
      progress.style.width = `${pct}%`;
      procPct.textContent = `${Math.round(pct)}%`;
      if (k < 1) requestAnimationFrame(step);
      else resolve();
    };
    requestAnimationFrame(step);
  });
}
function easeOut(t) { return 1 - Math.pow(1 - t, 3); }

// ---------- render: legenda de speakers ----------
function renderSpeakerLegend() {
  legendEl.innerHTML = '';
  currentSpeakers.forEach(s => {
    const pill = document.createElement('div');
    pill.className = 'legend-pill';
    pill.innerHTML = `
      <span class="legend-dot" style="background:${s.color}"></span>
      <span>${s.name}</span>
      <span class="legend-pct">${s.pct}%</span>
    `;
    legendEl.appendChild(pill);
  });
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
    // mock: gera um .doc HTML-Word — bom o suficiente para protótipo
    const html = `<html><body><h1>${resTitle.textContent}</h1>` +
      currentSegments.map(s =>
        `<p><strong>[${fmtTime(s.start)}] ${escapeHtml(s.speaker)}</strong><br/>${escapeHtml(s.text)}</p>`
      ).join('') + `</body></html>`;
    downloadBlob(html, 'ata.doc', 'application/msword');
  });
  btnNew.addEventListener('click', () => {
    player.pause();
    player.removeAttribute('src');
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
