/* مُذاكِر — video tab UI (no build step, no framework).
 *
 *   <script src="/api/video/assets/video.js"></script>
 *   MuzakirVideo.mount(document.querySelector('#video-slot'), {
 *     lessonId: 'lesson-42',      // required
 *     apiBase: '/api/video',      // where the router is mounted
 *     autoStart: false            // true = start rendering on mount
 *   });
 *
 * Renders its own pill tab + panel inside the element you give it. Arabic RTL,
 * Cairo font, teal brand, mobile-first (390px, caps at 680px).
 */
(function () {
  'use strict';

  var CSS_ID = 'mz-video-css';
  var FONT_ID = 'mz-video-font';
  var POLL_MS = 1500;
  var POLL_LIMIT_MS = 25 * 60 * 1000;

  var CSS = [
    '.mz-wrap{direction:rtl;font-family:Cairo,system-ui,-apple-system,"Segoe UI",sans-serif;color:#12312e;max-width:680px;margin:0 auto;}',
    '.mz-tabs{display:flex;gap:8px;padding:4px;background:#e9e7df;border-radius:999px;margin:0 0 14px;width:max-content;max-width:100%;overflow:auto;}',
    '.mz-tab{appearance:none;border:0;background:transparent;color:#4a5f5c;font:600 15px/1 Cairo,sans-serif;padding:10px 18px;border-radius:999px;cursor:pointer;white-space:nowrap;}',
    '.mz-tab[aria-selected="true"]{background:#0f766e;color:#fff;box-shadow:0 2px 10px rgba(15,118,110,.25);}',
    '.mz-card{background:#fffdf8;border:1px solid #e3e0d6;border-radius:18px;padding:18px;box-shadow:0 6px 24px rgba(16,64,60,.06);}',
    '.mz-card h3{margin:0 0 6px;font-size:19px;font-weight:700;color:#0f766e;}',
    '.mz-note{margin:0 0 16px;font-size:14.5px;line-height:1.8;color:#5b6f6c;}',
    '.mz-btn{appearance:none;border:0;border-radius:14px;font:700 15.5px/1 Cairo,sans-serif;padding:14px 20px;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;gap:8px;min-height:48px;}',
    '.mz-btn--primary{background:#0f766e;color:#fff;}',
    '.mz-btn--primary:active{background:#0b5d57;}',
    '.mz-btn--ghost{background:#f0efea;color:#0f766e;}',
    '.mz-btn[disabled]{opacity:.55;cursor:default;}',
    '.mz-row{display:flex;flex-wrap:wrap;gap:10px;}',
    '.mz-video{width:100%;border-radius:16px;background:#0b1f1e;display:block;aspect-ratio:16/9;}',
    '.mz-progress{height:8px;border-radius:999px;background:#e6e4dc;overflow:hidden;margin:14px 0 10px;}',
    '.mz-progress>i{display:block;height:100%;width:0;background:linear-gradient(90deg,#0f766e,#14b8a6);transition:width .5s ease;}',
    '.mz-status{font-size:14px;color:#5b6f6c;line-height:1.7;margin:0;}',
    '.mz-err{background:#fdf0ee;border:1px solid #f3c9c2;color:#9a2f22;border-radius:14px;padding:12px 14px;font-size:14px;line-height:1.7;margin:0 0 12px;}',
    '.mz-spin{width:18px;height:18px;border:2.5px solid #cfe6e3;border-top-color:#0f766e;border-radius:50%;display:inline-block;animation:mzspin .9s linear infinite;vertical-align:-3px;}',
    '@keyframes mzspin{to{transform:rotate(360deg)}}',
    '@media (max-width:420px){.mz-card{padding:14px;border-radius:16px}.mz-btn{width:100%}}'
  ].join('');

  function injectStyles() {
    if (!document.getElementById(CSS_ID)) {
      var s = document.createElement('style');
      s.id = CSS_ID;
      s.textContent = CSS;
      document.head.appendChild(s);
    }
    if (!document.getElementById(FONT_ID)) {
      var l = document.createElement('link');
      l.id = FONT_ID;
      l.rel = 'stylesheet';
      l.href = 'https://fonts.googleapis.com/css2?family=Cairo:wght@400;600;700&display=swap';
      document.head.appendChild(l);
    }
  }

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  function cacheKey(lessonId) { return 'mz-video:' + lessonId; }
  function readCache(lessonId) {
    try { return JSON.parse(localStorage.getItem(cacheKey(lessonId)) || 'null'); }
    catch (e) { return null; }
  }
  function writeCache(lessonId, value) {
    try { localStorage.setItem(cacheKey(lessonId), JSON.stringify(value)); } catch (e) {}
  }

  function mount(root, opts) {
    opts = opts || {};
    var lessonId = opts.lessonId;
    if (!root || !lessonId) throw new Error('MuzakirVideo.mount needs a container and lessonId');
    var apiBase = (opts.apiBase || '/api/video').replace(/\/$/, '');
    injectStyles();

    var jobId = null;
    var timer = null;
    var startedAt = 0;
    var stopped = false;

    root.innerHTML = '';
    var wrap = el('div', 'mz-wrap');
    var tabs = el('div', 'mz-tabs');
    tabs.setAttribute('role', 'tablist');
    var tab = el('button', 'mz-tab', '🎬 فيديو الشرح');
    tab.type = 'button';
    tab.setAttribute('role', 'tab');
    tab.setAttribute('aria-selected', 'true');
    tabs.appendChild(tab);
    var panel = el('div', 'mz-card');
    panel.setAttribute('role', 'tabpanel');
    wrap.appendChild(tabs);
    wrap.appendChild(panel);
    root.appendChild(wrap);

    function clearTimer() { if (timer) { clearTimeout(timer); timer = null; } }

    function idle(message) {
      panel.innerHTML = '';
      panel.appendChild(el('h3', null, 'فيديو شرح سريع'));
      panel.appendChild(el('p', 'mz-note',
        message || 'نعمل فيديو قصير للدرس: عنوان، أهم النقاط، المصطلحات، وسؤال مراجعة — بصوت عربي.'));
      var row = el('div', 'mz-row');
      var b = el('button', 'mz-btn mz-btn--primary', 'اعمل فيديو الشرح');
      b.type = 'button';
      b.onclick = start;
      row.appendChild(b);
      panel.appendChild(row);
    }

    function busy(progress, stage) {
      panel.innerHTML = '';
      panel.appendChild(el('h3', null, 'بيتجهز…'));
      var p = el('div', 'mz-progress');
      var bar = el('i');
      bar.style.width = Math.max(6, Math.min(100, progress || 0)) + '%';
      p.appendChild(bar);
      panel.appendChild(p);
      var s = el('p', 'mz-status');
      s.setAttribute('aria-live', 'polite');
      s.innerHTML = '<span class="mz-spin"></span> ' + (stage || 'بنحضّر الفيديو') +
        ' — سيب الصفحة مفتوحة، الفيديو بيطلع في الخلفية.';
      panel.appendChild(s);
    }

    function failed(msg) {
      panel.innerHTML = '';
      panel.appendChild(el('h3', null, 'الفيديو ما اشتغلش'));
      panel.appendChild(el('p', 'mz-err', msg || 'حصل خطأ غير متوقع. جرّب تاني.'));
      var row = el('div', 'mz-row');
      var b = el('button', 'mz-btn mz-btn--primary', 'جرّب تاني');
      b.type = 'button';
      b.onclick = start;
      row.appendChild(b);
      panel.appendChild(row);
    }

    function ready(url, meta) {
      panel.innerHTML = '';
      panel.appendChild(el('h3', null, 'فيديو الشرح جاهز'));
      var v = document.createElement('video');
      v.className = 'mz-video';
      v.controls = true;
      v.playsInline = true;
      v.preload = 'metadata';
      v.dir = 'ltr';
      v.src = url;
      panel.appendChild(v);
      if (meta && meta.duration) {
        panel.appendChild(el('p', 'mz-status',
          'مدة الفيديو ' + Math.round(meta.duration) + ' ثانية.'));
      }
      var row = el('div', 'mz-row');
      row.style.marginTop = '12px';
      var dl = el('button', 'mz-btn mz-btn--ghost', 'حمّل الفيديو');
      dl.type = 'button';
      dl.onclick = function () {
        var a = document.createElement('a');
        a.href = url + (url.indexOf('?') > -1 ? '&' : '?') + 'download=1';
        a.download = 'شرح-' + lessonId + '.mp4';
        document.body.appendChild(a);
        a.click();
        a.remove();
      };
      var again = el('button', 'mz-btn mz-btn--ghost', 'اعمله تاني');
      again.type = 'button';
      again.onclick = start;
      row.appendChild(dl);
      row.appendChild(again);
      panel.appendChild(row);
    }

    function poll() {
      if (stopped || !jobId) return;
      clearTimer();
      fetch(apiBase + '/' + encodeURIComponent(jobId), { credentials: 'same-origin' })
        .then(function (r) {
          if (r.status === 404) throw new Error('lost');
          return r.json();
        })
        .then(function (j) {
          if (j.status === 'done' && j.url) {
            writeCache(lessonId, { jobId: jobId, url: j.url });
            ready(j.url, j);
            return;
          }
          if (j.status === 'error') { failed(j.error || 'الفيديو ما اتولّدش.'); return; }
          busy(j.progress || 0, j.stage);
          if (Date.now() - startedAt > POLL_LIMIT_MS) {
            failed('خد وقت أطول من المتوقع. جرّب تاني بعد شوية.');
            return;
          }
          timer = setTimeout(poll, POLL_MS);
        })
        .catch(function (e) {
          if (e && e.message === 'lost') {
            failed('الجلسة اتقفلت في السيرفر (إعادة تشغيل). اعمله من جديد.');
          } else {
            timer = setTimeout(poll, 4000);
          }
        });
    }

    function start() {
      clearTimer();
      startedAt = Date.now();
      busy(4, 'بنبعت الدرس');
      fetch(apiBase + '/' + encodeURIComponent(lessonId), {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' }
      })
        .then(function (r) {
          if (r.status === 404) throw new Error('مفيش بيانات للدرس ده عند مولّد الفيديو.');
          if (!r.ok) throw new Error('السيرفر رفض الطلب (' + r.status + ').');
          return r.json();
        })
        .then(function (j) {
          jobId = j.job_id;
          writeCache(lessonId, { jobId: jobId, url: null });
          poll();
        })
        .catch(function (e) { failed(e.message || 'الطلب فشل.'); });
    }

    idle();
    var cached = readCache(lessonId);
    if (cached && cached.url) {
      ready(cached.url, null);
    } else if (cached && cached.jobId) {
      jobId = cached.jobId;
      startedAt = Date.now();
      busy(6, 'بنكمّل من مكانه');
      poll();
    } else if (opts.autoStart) {
      start();
    }

    return {
      start: start,
      destroy: function () { stopped = true; clearTimer(); root.innerHTML = ''; }
    };
  }

  window.MuzakirVideo = { mount: mount };
})();
