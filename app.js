/* مُذاكِر — front-end */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];

const HEALTH = { vision: false, provider: '?', voice: '' };
let LESSON = null;
let CURRENT_FILE = null;

const views = { home: $('#view-home'), busy: $('#view-busy'), result: $('#view-result'), tools: $('#view-tools'), account: $('#view-account') };
function showView(name) {
  Object.entries(views).forEach(([k, el]) => el.classList.toggle('hidden', k !== name));
  window.scrollTo({ top: 0, behavior: 'instant' in window ? 'instant' : 'auto' });
}

let toastTimer = null;
function toast(msg, ms = 3200) {
  const t = $('#toast');
  t.textContent = msg;
  t.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove('show'), ms);
}

/* ---------- busy ---------- */
const STEPS = ['بنقرا الملف ونطلع النص', 'بنلخص وبنشرح الدرس', 'بنجهز الكويز والخريطة الذهنية', 'بنجهز الملخص الصوتي'];
let stepTimer = null;
function showBusy(sub = 'استنى شوية، مش هطول') {
  const ul = $('#busySteps');
  ul.innerHTML = STEPS.map((s, i) => `<li data-i="${i}"><span class="dot">${i + 1}</span><span>${s}</span></li>`).join('');
  $('#busyTitle').textContent = 'بشتغل على الدرس…';
  $('#busySub').textContent = sub;
  setStep(0);
  showView('busy');
  clearInterval(stepTimer);
  let i = 0;
  stepTimer = setInterval(() => {
    if (i < STEPS.length - 1) { i++; setStep(i); }
  }, 4200);
}
function setStep(i) {
  $$('#busySteps li').forEach((li, idx) => {
    li.classList.toggle('done', idx < i);
    li.classList.toggle('on', idx === i);
    li.querySelector('.dot').textContent = idx < i ? '✓' : idx + 1;
  });
}
function setBusySub(t) { $('#busySub').textContent = t; }
function stopBusy() { clearInterval(stepTimer); }

/* ---------- OCR (no server vision) ---------- */
async function loadTesseract() {
  if (window.Tesseract) return window.Tesseract;
  await new Promise((res, rej) => {
    const s = document.createElement('script');
    s.src = 'https://cdn.jsdelivr.net/npm/tesseract.js@5.1.1/dist/tesseract.min.js';
    s.onload = res; s.onerror = () => rej(new Error('ocr-load'));
    document.head.appendChild(s);
  });
  return window.Tesseract;
}
async function ocrImage(file) {
  const T = await loadTesseract();
  const out = await T.recognize(file, 'ara', {
    logger: (m) => {
      if (m.status === 'recognizing text') setBusySub('بقرا الصورة… ' + Math.round((m.progress || 0) * 100) + '%');
      else if (m.status) setBusySub('بجهز قراءة الصورة…');
    },
  });
  return (out?.data?.text || '').trim();
}

/* ---------- API ---------- */
async function api(path, opts) {
  const r = await fetch(path, opts);
  let body = null;
  try { body = await r.json(); } catch (_) {}
  if (!r.ok) {
    const msg = (body && (body.detail || body.message)) || 'حصلت مشكلة، جرّب تاني';
    const err = new Error(typeof msg === 'string' ? msg : 'حصلت مشكلة');
    err.body = body; err.status = r.status;
    throw err;
  }
  return body;
}

/* ---------- flows ---------- */
async function handleFile(file) {
  if (!file) return;
  CURRENT_FILE = file;
  showBusy('بنقرا الملف…');
  const isPdf = file.type === 'application/pdf' || /\.pdf$/i.test(file.name);
  try {
    let text = '';
    if (isPdf || HEALTH.vision) {
      const fd = new FormData();
      fd.append('file', file);
      try {
        const j = await api('/api/lesson', { method: 'POST', body: fd });
        text = j.text || '';
      } catch (e) {
        if (e.status === 422 && e.body && e.body.code === 'need_client_ocr') {
          setStep(0); setBusySub('بقرا الصورة…');
          text = await ocrImage(file);
        } else if (e.status === 422 && e.body && e.body.code === 'scanned_pdf') {
          stopBusy(); showView('home');
          toast('الـ PDF ده صفحاته صور مش نص. صوّر الصفحة بالكاميرا أو خد سكرين شوت وأنا أقراها.', 6000);
          return;
        } else throw e;
      }
    } else {
      setStep(0);
      text = await ocrImage(file);
      if (text.length < 40) {
        stopBusy(); showView('home');
        toast('مقدرتش أقرا نص واضح من الصورة. جرّب صورة أوضح وأقرب للصفحة، أو الصق النص.', 6000);
        return;
      }
    }
    if (!text || text.length < 40) {
      stopBusy(); showView('home');
      toast('النص اللي طلع قليل أوي. جرّب صورة أوضح أو الصق النص بنفسك.', 6000);
      return;
    }
    setStep(1);
    await analyze(text);
  } catch (e) {
    stopBusy(); showView('home');
    toast(e.message || 'حصلت مشكلة، جرّب تاني', 5000);
  }
}

async function analyze(text) {
  setStep(1);
  const data = await api('/api/analyze', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text }),
  });
  setStep(3);
  LESSON = data;
  render(data);
  stopBusy();
  showView('result');
  setActiveTab('summary');
  saveRecent(data);
}

/* ---------- render ---------- */
function esc(s) { return String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])); }

function render(d) {
  $('#lessonTitle').textContent = d.title || 'درس';
  const n = (d.summary || []).length, q = (d.quiz || []).length;
  $('#lessonMeta').textContent = `${n} نقطة ملخص • ${q} سؤال • خريطة ذهنية • ملخص صوتي`;

  // summary (first 4 visible, rest on demand)
  const sumArr = d.summary || [];
  const li = (p, i) => `<li${i >= 4 ? ' class="more hidden"' : ''}><span class="n">${i + 1}</span><span>${esc(p)}</span></li>`;
  const moreBtn = sumArr.length > 4 ? `<button class="linkbtn" id="moreSum">عرض باقي النقاط (${sumArr.length - 4})</button>` : '';
  const termArr = d.key_terms || [];
  const terms = termArr.map(t => `<div class="term"><b>${esc(t.term)}</b><span>${esc(t.meaning)}</span></div>`).join('');
  $('[data-panel="summary"]').innerHTML =
    (sumArr.length ? `<ul class="sum-list">${sumArr.map(li).join('')}</ul>${moreBtn}` : '<p class="muted">مفيش ملخص.</p>') +
    (terms ? `<details class="fold"><summary>مصطلحات مهمة (${termArr.length})</summary><div class="terms">${terms}</div></details>` : '');
  const mb = $('#moreSum');
  if (mb) mb.addEventListener('click', () => { $$('.sum-list .more').forEach(e => e.classList.remove('hidden')); mb.remove(); });

  // explanation (accordion, first open)
  const exp = (d.explanation || []).map((e, i) => `<details class="fold exp"${i === 0 ? ' open' : ''}><summary>${esc(e.heading)}</summary><p>${esc(e.body)}</p></details>`).join('');
  $('[data-panel="explain"]').innerHTML = exp || '<p class="muted">مفيش شرح.</p>';

  renderQuiz(d.quiz || []);
  renderMap(d.mindmap || { title: d.title, children: [] });
  renderAudio(d);
  renderVideo(d);
  renderSlides(d);
  renderAsk();
}

function renderQuiz(quiz) {
  const panel = $('[data-panel="quiz"]');
  if (!quiz.length) { panel.innerHTML = '<p class="muted">مفيش أسئلة.</p>'; return; }
  panel.innerHTML = `<div class="score" id="score"></div>` +
    quiz.map((q, qi) => `
      <div class="q${qi === 0 ? '' : ' hidden'}" data-q="${qi}">
        <h3>${qi + 1}. ${esc(q.question)}</h3>
        ${q.options.map((o, oi) => `<button class="opt" data-q="${qi}" data-o="${oi}">${esc(o)}</button>`).join('')}
        <div class="why" id="why-${qi}">${esc(q.explanation || '')}</div>
      </div>`).join('') +
    `<div class="qnav"><button class="btn ghost" id="qPrev">السابق</button><button class="btn primary" id="qNext">التالي</button></div>`;

  const answered = new Array(quiz.length).fill(null);
  let cur = 0;
  const show = (i) => {
    cur = Math.max(0, Math.min(quiz.length - 1, i));
    $$('.q', panel).forEach(c => c.classList.toggle('hidden', +c.dataset.q !== cur));
    $('#qPrev').style.visibility = cur === 0 ? 'hidden' : 'visible';
    $('#qNext').style.visibility = cur === quiz.length - 1 ? 'hidden' : 'visible';
    updateScore();
  };
  const updateScore = () => {
    const done = answered.filter(a => a !== null).length;
    const right = answered.filter((a, i) => a === quiz[i].correct_index).length;
    $('#score').textContent = done === quiz.length
      ? `خلصت! ${right} من ${quiz.length} صح ${right === quiz.length ? '🎉' : '💪'}`
      : `سؤال ${cur + 1} من ${quiz.length} • ${right} صح`;
  };
  $('#qPrev').addEventListener('click', () => show(cur - 1));
  $('#qNext').addEventListener('click', () => show(cur + 1));

  panel.addEventListener('click', (ev) => {
    const b = ev.target.closest('.opt');
    if (!b) return;
    const qi = +b.dataset.q, oi = +b.dataset.o;
    if (answered[qi] !== null) return;
    answered[qi] = oi;
    const card = $(`.q[data-q="${qi}"]`);
    $$('.opt', card).forEach((el, i) => {
      el.disabled = true;
      if (i === quiz[qi].correct_index) el.classList.add('correct');
      else if (i === oi) el.classList.add('wrong');
    });
    const why = $(`#why-${qi}`);
    if (why.textContent.trim()) why.classList.add('show');
    updateScore();
  });
  show(0);
}

/* mind map (vertical tree, mobile friendly) */
function renderMap(root) {
  const panel = $('[data-panel="map"]');
  if (!root || !root.children?.length) { panel.innerHTML = '<p class="muted">مفيش خريطة.</p>'; return; }
  const colors = ['#0f766e', '#f59e0b', '#8b5cf6', '#0ea5e9', '#e11d48', '#16a34a', '#d97706'];
  const leaf = (n, c) => `<li><span class="mm-dot" style="background:${c}"></span><span>${esc(n.title)}</span>${
    (n.children && n.children.length) ? `<ul>${n.children.map(k => leaf(k, c)).join('')}</ul>` : ''}</li>`;
  const branches = root.children.map((b, i) => {
    const c = colors[i % colors.length];
    return `<details class="mm-branch" style="--c:${c}"${i === 0 ? ' open' : ''}>
      <summary class="mm-head"><span class="mm-num">${i + 1}</span>${esc(b.title)}</summary>
      ${(b.children && b.children.length) ? `<ul class="mm-list">${b.children.map(k => leaf(k, c)).join('')}</ul>` : ''}
    </details>`;
  }).join('');
  panel.innerHTML = `<div class="mm"><div class="mm-root">${esc(root.title)}</div><div class="mm-trunk"></div>${branches}</div>`;
}

/* video (module 2b) */
let videoJsLoaded = null;
function renderVideo(d) {
  const slot = $('#video-slot');
  slot.innerHTML = '';
  if (!videoJsLoaded) {
    videoJsLoaded = new Promise((res, rej) => {
      const s = document.createElement('script');
      s.src = '/api/video/assets/video.js'; s.onload = res; s.onerror = rej;
      document.head.appendChild(s);
    });
  }
  videoJsLoaded.then(() => { window.MuzakirVideo.mount(slot, { lessonId: d.id, apiBase: '/api/video', autoStart: false }); })
    .catch(() => { slot.innerHTML = '<p class="muted">الفيديو مش متاح دلوقتي.</p>'; });
}

/* slides (module 2a) */
let slidesJsLoaded = null;
function renderSlides(d) {
  const slot = $('#slides-slot');
  slot.innerHTML = '';
  if (!slidesJsLoaded) {
    slidesJsLoaded = new Promise((res, rej) => {
      const s = document.createElement('script');
      s.src = '/api/slides/assets/slides.js'; s.onload = res; s.onerror = rej;
      document.head.appendChild(s);
    });
  }
  slidesJsLoaded.then(() => { window.MuzakirSlides.mount(slot, { lessonId: d.id, apiBase: '/api/slides' }); })
    .catch(() => { slot.innerHTML = '<p class="muted">السلايدات مش متاحة دلوقتي.</p>'; });
}

/* audio */
function renderAudio(d) {
  const panel = $('[data-panel="audio"]');
  panel.innerHTML = `
    <div class="audio-card">
      <h3>🎧 اسمع الدرس</h3>
      <p class="muted">ملخص صوتي بالعربي، تقدر تسمعه في أي وقت.</p>
      <button class="btn" id="audioLoad">شغّل الملخص الصوتي</button>
      <p class="muted" id="audioStatus" style="margin:8px 0 0;font-size:.8rem"></p>
      <audio id="audioEl" controls preload="none" class="hidden" style="width:100%;margin-top:10px"></audio>
      <div style="margin-top:12px" class="hidden" id="audioDlWrap"><a class="btn secondary" id="audioDl" style="display:inline-block;text-decoration:none" download>حمّل الملف الصوتي</a></div>
      <div class="script" id="scriptBox"></div>
    </div>`;
  let blobUrl = null;
  const btn = $('#audioLoad');
  btn.addEventListener('click', async () => {
    const st = $('#audioStatus');
    if (blobUrl) { $('#audioEl').play().catch(() => {}); return; }
    btn.disabled = true;
    st.textContent = 'بنجهز الصوت… أول مرة بياخد نص دقيقة';
    try {
      const r = await fetch('/api/audio/' + d.id);
      if (!r.ok) throw new Error('الصوت مش متاح دلوقتي، جرّب تاني');
      const blob = await r.blob();
      blobUrl = URL.createObjectURL(blob);
      const el = $('#audioEl');
      el.src = blobUrl;
      el.classList.remove('hidden');
      const dl = $('#audioDl');
      dl.href = blobUrl;
      dl.download = 'muzakir-' + d.id + '.mp3';
      $('#audioDlWrap').classList.remove('hidden');
      st.textContent = '';
      el.play().catch(() => {});
      btn.textContent = 'شغّل تاني';
    } catch (e) {
      st.textContent = e.message || 'حصلت مشكلة';
    } finally { btn.disabled = false; }
  });
  fetch(`/api/audio/${d.id}/script`).then(r => r.json()).then(j => {
    if (j.script) $('#scriptBox').textContent = j.script;
  }).catch(() => {});
}

function renderAsk() {
  const panel = $('[data-panel="ask"]');
  panel.innerHTML = `
    <div class="chat" id="chat">
      <div class="msg ai">اسألني أي حاجة في الدرس ده وأنا أجاوبك من نصه 👇</div>
    </div>
    <div class="ask-row">
      <input id="askInput" type="text" placeholder="مثال: إيه الفرق بين…؟" enterkeyhint="send">
      <button class="btn primary" id="askSend">اسأل</button>
    </div>`;
  const send = async () => {
    const inp = $('#askInput');
    const q = inp.value.trim();
    if (q.length < 3 || !LESSON) return;
    inp.value = '';
    const chat = $('#chat');
    chat.insertAdjacentHTML('beforeend', `<div class="msg me">${esc(q)}</div>`);
    const thinking = document.createElement('div');
    thinking.className = 'msg ai thinking';
    thinking.textContent = 'بفكر في سؤالك…';
    chat.appendChild(thinking);
    chat.scrollTop = chat.scrollHeight;
    const sendBtn = $('#askSend');
    if (sendBtn) sendBtn.disabled = true;
    const slow = setTimeout(() => { if (thinking.classList.contains('thinking')) thinking.textContent = 'بفكر في سؤالك… السؤال ده واخد وقت، استنى شوية'; }, 25000);
    try {
      const j = await api('/api/ask', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: LESSON.id, question: q }),
      });
      thinking.classList.remove('thinking');
      thinking.textContent = j.answer || 'مفيش إجابة.';
    } catch (e) {
      thinking.classList.remove('thinking');
      thinking.textContent = e.message || 'حصلت مشكلة، جرّب تبعت السؤال تاني.';
    } finally {
      clearTimeout(slow);
      if (sendBtn) sendBtn.disabled = false;
    }
    thinking.scrollIntoView({ block: 'nearest' });
  };
  $('#askSend').addEventListener('click', send);
  $('#askInput').addEventListener('keydown', e => { if (e.key === 'Enter') send(); });
}

/* ---------- wiring ---------- */
$('#btnCamera').addEventListener('click', () => $('#inpCamera').click());
$('#btnFile').addEventListener('click', () => $('#inpFile').click());
$('#inpCamera').addEventListener('change', e => { const f = e.target.files[0]; e.target.value = ''; handleFile(f); });
$('#inpFile').addEventListener('change', e => { const f = e.target.files[0]; e.target.value = ''; handleFile(f); });
$('#btnPaste').addEventListener('click', async () => {
  const t = $('#pasteText').value.trim();
  if (t.length < 40) { toast('الصق نص الدرس كامل (٤٠ حرف على الأقل)'); return; }
  showBusy();
  try { await analyze(t); } catch (e) { stopBusy(); showView('home'); toast(e.message || 'حصلت مشكلة', 5000); }
});
$('#newLesson').addEventListener('click', () => { LESSON = null; goHome(); });
$('#btnFile').addEventListener('click', () => $('#inpFile').click());
$('#tileFile').addEventListener('click', () => $('#inpFile').click());
$('#tilePaste').addEventListener('click', () => { $('#pasteBox').classList.toggle('hidden'); $('#pasteText').focus(); });
function setActiveTab(name) {
  $$('.tab').forEach(t => t.classList.toggle('active', t.dataset.tab === name));
  $$('.panel').forEach(p => p.classList.toggle('active', p.dataset.panel === name));
}
function goHome() { $('#pasteText').value = ''; showView('home'); renderRecent(); setNav('home'); }
function setNav(n) { $$('.nav button').forEach(b => b.classList.toggle('on', b.dataset.nav === n)); }
function getRecent() { try { return JSON.parse(localStorage.getItem('mz_recent') || '[]'); } catch (_) { return []; } }
function saveRecent(d) {
  try {
    const list = getRecent().filter(x => x.id !== d.id);
    list.unshift({ id: d.id, title: d.title, data: d, at: Date.now() });
    localStorage.setItem('mz_recent', JSON.stringify(list.slice(0, 20)));
  } catch (_) {}
}
function renderRecent() {
  const list = getRecent();
  $('#recentH').classList.toggle('hidden', !list.length);
  $('#recent').innerHTML = list.slice(0, 5).map((x, i) => `<button class="row" data-i="${i}"><div class="th"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M5 4h14v16H5z"/><path d="M8 9h8M8 13h8M8 17h5"/></svg></div><div><b>${esc(x.title || 'درس')}</b><span>${(x.data.quiz || []).length} أسئلة • خريطة • ملخص صوتي</span></div></button>`).join('');
}
$('#recent').addEventListener('click', e => {
  const b = e.target.closest('.row'); if (!b) return;
  const x = getRecent()[+b.dataset.i]; if (!x) return;
  LESSON = x.data; render(x.data); showView('result'); setActiveTab('summary');
});
/* ---------- tools ---------- */
const TOOLS = [
  { k: 'summary', n: 'الملخص', d: 'أهم النقاط في نظرة واحدة', c: '#4f46e5', ready: true },
  { k: 'explain', n: 'الشرح المبسط', d: 'الدرس بكلام سهل', c: '#059669', ready: true },
  { k: 'quiz', n: 'كويز', d: 'أسئلة تتأكد بيها إنك فهمت', c: '#e11d48', ready: true },
  { k: 'map', n: 'الخريطة الذهنية', d: 'الدرس كفروع مترابطة', c: '#7c3aed', ready: true },
  { k: 'audio', n: 'الملخص الصوتي', d: 'اسمع الدرس وإنت ماشي', c: '#0891b2', ready: true },
  { k: 'video', n: 'فيديو الشرح', d: 'فيديو قصير بشرح الدرس', c: '#d97706', ready: true },
  { k: 'slides', n: 'سلايدات', d: 'عرض تقديمي جاهز للتحميل', c: '#0d9488', ready: true },
  { k: 'ask', n: 'اسأل في الدرس', d: 'أي سؤال وجوابه من الدرس', c: '#4f46e5', ready: true },
  { k: 'record', n: 'تسجيل المحاضرة', d: 'سجّل ونحوّل الكلام لنص', c: '#64748b', ready: false },
  { k: 'exams', n: 'امتحانات وألعاب', d: 'أسئلة على أكتر من درس', c: '#64748b', ready: false },
  { k: 'community', n: 'مجتمع المذاكرة', d: 'شارك ملخصاتك مع أصحابك', c: '#64748b', ready: false }
];
const ICON_PATHS = {
  summary: '<path d="M5 4h14v16H5z"/><path d="M8 9h8M8 13h8M8 17h5"/>',
  explain: '<path d="M9 18h6M10 21h4M12 3a6 6 0 0 0-4 10c1 1 1 2 1 3h6c0-1 0-2 1-3a6 6 0 0 0-4-10z"/>',
  quiz: '<circle cx="12" cy="12" r="9"/><path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.7.4-1 1-1 1.7M12 17h.01"/>',
  map: '<circle cx="12" cy="12" r="2.5"/><circle cx="5" cy="6" r="2"/><circle cx="19" cy="6" r="2"/><circle cx="5" cy="18" r="2"/><circle cx="19" cy="18" r="2"/><path d="M7 7l3.5 3.5M17 7l-3.5 3.5M7 17l3.5-3.5M17 17l-3.5-3.5"/>',
  audio: '<path d="M4 15v-3a8 8 0 0 1 16 0v3"/><rect x="3" y="14" width="4" height="6" rx="1.5"/><rect x="17" y="14" width="4" height="6" rx="1.5"/>',
  video: '<rect x="3" y="6" width="18" height="14" rx="2"/><path d="M3 10h18M7 6l-2 4M12 6l-2 4M17 6l-2 4"/>',
  slides: '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M12 16v4M8 20h8M8 9h8M8 12h5"/>',
  ask: '<path d="M4 5h16v11H9l-5 4z"/>',
  record: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>',
  exams: '<path d="M6 3h12v18H6z"/><path d="M9 8h6M9 12h6M9 16h4"/>',
  community: '<circle cx="9" cy="9" r="3"/><path d="M3 20a6 6 0 0 1 12 0"/><circle cx="17" cy="10" r="2.5"/><path d="M15 20a5 5 0 0 1 6-4"/>'
};
function toolIcon(k) {
  return '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">' + (ICON_PATHS[k] || ICON_PATHS.summary) + '</svg>';
}
function renderTools() {
  const box = $('#toolsList');
  box.innerHTML = TOOLS.map(t => `
    <button class="tool" data-k="${t.k}" data-ready="${t.ready ? 1 : 0}" style="--c:${t.c}">
      <i>${toolIcon(t.k)}</i>
      <div class="tool-txt"><b>${t.n}</b><span>${t.d}</span></div>
      ${t.ready ? '' : '<em class="soon">قريباً</em>'}
    </button>`).join('');
}
$('#toolsList').addEventListener('click', e => {
  const b = e.target.closest('.tool'); if (!b) return;
  const t = TOOLS.find(x => x.k === b.dataset.k); if (!t) return;
  if (!t.ready) { toast(t.n + ' لسه بيتبني، هتلاقيه قريب'); return; }
  if (!LESSON) { toast('ارفع درس الأول عشان تفتح ' + t.n); goHome(); return; }
  showView('result'); setActiveTab(t.k); setNav('home');
});

/* ---------- account ---------- */
function renderAccount() {
  const list = getRecent();
  $('#statLessons').textContent = list.length;
  $('#statTools').textContent = TOOLS.filter(t => t.ready).length;
  const box = $('#accLessons');
  if (!list.length) {
    box.innerHTML = '<div class="acc-empty"><b>لسه مفيش دروس</b><span>ارفع أول درس وهيتحفظ هنا على تليفونك</span><button class="btn" id="accUpload">ارفع درس</button></div>';
    const u = $('#accUpload'); if (u) u.addEventListener('click', () => goHome());
    return;
  }
  box.innerHTML = list.map((x, i) => {
    const d = x.at ? new Date(x.at) : null;
    const when = d ? d.toLocaleDateString('ar-EG', { day: 'numeric', month: 'long' }) : '';
    const n = (x.data && (x.data.summary || []).length) || 0;
    return `<button class="acc-row" data-i="${i}"><div><b>${esc(x.title || 'درس')}</b><span>${when}${when ? ' • ' : ''}${n} نقطة</span></div><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M15 5l-7 7 7 7"/></svg></button>`;
  }).join('');
}
$('#accLessons').addEventListener('click', e => {
  const b = e.target.closest('.acc-row'); if (!b) return;
  const x = getRecent()[+b.dataset.i]; if (!x) return;
  LESSON = x.data; render(x.data); showView('result'); setActiveTab('summary'); setNav('home');
});
$('#clearHistory').addEventListener('click', () => {
  if (!getRecent().length) { toast('مفيش دروس محفوظة'); return; }
  if (!confirm('تمسح كل الدروس المحفوظة على التليفون؟')) return;
  try { localStorage.removeItem('mz_recent'); } catch (_) {}
  renderAccount(); renderRecent(); toast('اتمسح السجل');
});

$$('.nav button').forEach(b => b.addEventListener('click', () => {
  const n = b.dataset.nav;
  if (n === 'home') goHome();
  else if (n === 'lessons') { goHome(); document.getElementById('recentH').scrollIntoView({ behavior: 'smooth' }); setNav('lessons'); }
  else if (n === 'tools') { renderTools(); showView('tools'); setNav('tools'); }
  else if (n === 'me') { renderAccount(); showView('account'); setNav('me'); }
}));
$('#tabs').addEventListener('click', e => {
  const b = e.target.closest('.tab');
  if (!b) return;
  setActiveTab(b.dataset.tab);
});
$('.askbar').addEventListener('click', () => setActiveTab('ask'));

renderRecent();
(async function init() {
  try { Object.assign(HEALTH, await api('/api/health')); } catch (_) {}
  if (!HEALTH.vision) setBusySub('بجهز قراءة الصورة…');
})();
