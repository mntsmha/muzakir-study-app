/* مُذاكِر — slides tab UI (no build step, no framework).
 *
 *   <script src="/api/slides/assets/slides.js"></script>
 *   MuzakirSlides.mount(document.querySelector('#slides-slot'), {
 *     lessonId: 'lesson-42',      // required
 *     apiBase: '/api/slides'      // where the router is mounted
 *   });
 *
 * Renders a card inside the element you give it: a button to build the deck,
 * progress while it builds, a swipe-through preview of every slide, and a
 * download for the pptx. Arabic RTL, Cairo, indigo (the app's v1 palette),
 * mobile-first (390px, caps at 680px).
 */
(function () {
  'use strict';

  var CSS_ID = 'mzs-css';
  var POLL_MS = 1200;

  var CSS = [
    '.mzs-wrap{direction:rtl;font-family:Cairo,system-ui,-apple-system,"Segoe UI",sans-serif;color:#1b1b2f;max-width:680px;margin:0 auto;}',
    '.mzs-card{background:#fff;border:1px solid #eceafd;border-radius:18px;padding:16px;box-shadow:0 6px 22px rgba(79,70,229,.07);}',
    '.mzs-card h3{margin:0 0 6px;font-size:18px;font-weight:800;color:#312e81;}',
    '.mzs-note{margin:0 0 14px;font-size:14px;line-height:1.8;color:#5b5b73;}',
    '.mzs-btn{appearance:none;border:0;border-radius:14px;font:700 15px/1 Cairo,sans-serif;padding:14px 18px;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;gap:8px;min-height:48px;}',
    '.mzs-btn--primary{background:#4f46e5;color:#fff;}',
    '.mzs-btn--primary:active{background:#4338ca;}',
    '.mzs-btn--ghost{background:#f0effe;color:#4f46e5;}',
    '.mzs-btn[disabled]{opacity:.55;cursor:default;}',
    '.mzs-row{display:flex;flex-wrap:wrap;gap:10px;}',
    '.mzs-progress{height:8px;border-radius:999px;background:#e9e7fb;overflow:hidden;margin:14px 0 10px;}',
    '.mzs-progress>i{display:block;height:100%;width:0;background:linear-gradient(90deg,#4f46e5,#818cf8);transition:width .4s ease;}',
    '.mzs-status{font-size:13.5px;color:#5b5b73;line-height:1.7;margin:0;}',
    '.mzs-err{background:#fdf0ee;border:1px solid #f3c9c2;color:#9a2f22;border-radius:14px;padding:12px 14px;font-size:14px;line-height:1.7;margin:0 0 12px;}',
    '.mzs-spin{width:16px;height:16px;border:2.5px solid #dcd8fb;border-top-color:#4f46e5;border-radius:50%;display:inline-block;animation:mzsspin .9s linear infinite;vertical-align:-3px;}',
    '@keyframes mzsspin{to{transform:rotate(360deg)}}',
    '.mzs-deck{margin:4px 0 12px;}',
    '.mzs-slide{border:1px solid #e9e7fb;border-radius:16px;padding:14px 14px 12px;background:#faf9ff;min-height:150px;}',
    '.mzs-kicker{font-size:11.5px;font-weight:700;color:#818cf8;margin:0 0 6px;letter-spacing:.2px;}',
    '.mzs-h{margin:0 0 10px;font-size:16.5px;font-weight:800;color:#1b1b2f;line-height:1.5;}',
    '.mzs-ul{margin:0;padding:0;list-style:none;}',
    '.mzs-ul li{position:relative;padding-right:16px;margin:0 0 8px;font-size:13.5px;line-height:1.75;color:#33334a;}',
    '.mzs-ul li:before{content:"●";position:absolute;right:0;top:0;color:#818cf8;font-size:10px;}',
    '.mzs-term{display:flex;gap:8px;flex-wrap:wrap;font-size:13.5px;line-height:1.7;margin:0 0 8px;}',
    '.mzs-term b{color:#4f46e5;font-weight:700;}',
    '.mzs-opt{border:1px solid #e9e7fb;background:#fff;border-radius:12px;padding:9px 11px;font-size:13px;line-height:1.6;margin:0 0 7px;}',
    '.mzs-ans{font-size:12.5px;font-weight:700;color:#4f46e5;margin:6px 0 0;}',
    '.mzs-nav{display:flex;align-items:center;justify-content:space-between;gap:10px;margin:0 0 12px;}',
    '.mzs-count{font-size:13px;color:#5b5b73;font-weight:600;}',
    '.mzs-arrow{appearance:none;border:1px solid #e0dcfb;background:#fff;color:#4f46e5;width:38px;height:38px;border-radius:12px;font-size:17px;line-height:1;cursor:pointer;}',
    '.mzs-arrow[disabled]{opacity:.35;cursor:default;}',
    '@media (max-width:420px){.mzs-card{padding:14px;border-radius:16px}.mzs-btn{width:100%}}'
  ].join('');

  function inject() {
    if (!document.getElementById(CSS_ID)) {
      var s = document.createElement('style');
      s.id = CSS_ID;
      s.textContent = CSS;
      document.head.appendChild(s);
    }
    if (!document.getElementById('mzs-font')) {
      var l = document.createElement('link');
      l.id = 'mzs-font';
      l.rel = 'stylesheet';
      l.href = 'https://fonts.googleapis.com/css2?family=Cairo:wght@400;600;700;800&display=swap';
      document.head.appendChild(l);
    }
  }

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  function mount(host, opts) {
    if (!host) return;
    opts = opts || {};
    var base = (opts.apiBase || '/api/slides').replace(/\/$/, '');
    var lessonId = opts.lessonId;
    var jobId = null;
    var slides = [];
    var at = 0;
    var timer = null;

    inject();
    host.innerHTML = '';
    var wrap = el('div', 'mzs-wrap');
    var card = el('div', 'mzs-card');
    wrap.appendChild(card);
    host.appendChild(wrap);

    function stopPoll() { if (timer) { clearTimeout(timer); timer = null; } }

    function renderIdle(msg) {
      card.innerHTML = '';
      card.appendChild(el('h3', null, 'سلايدات الدرس'));
      card.appendChild(el('p', 'mzs-note', 'اعمل عرض تقديمي جاهز من الدرس: عنوان، نقاط، مصطلحات، كويز وخريطة. ينفع تذاكر منه أو تشرح بيه.'));
      if (msg) card.appendChild(el('p', 'mzs-status', msg));
      var row = el('div', 'mzs-row');
      var b = el('button', 'mzs-btn mzs-btn--primary', 'اعمل السلايدات');
      b.addEventListener('click', start);
      row.appendChild(b);
      card.appendChild(row);
    }

    function renderBusy(p, stage) {
      card.innerHTML = '';
      card.appendChild(el('h3', null, 'بنجهّز السلايدات…'));
      var bar = el('div', 'mzs-progress');
      var fill = el('i');
      fill.style.width = Math.max(6, Math.min(100, p || 0)) + '%';
      bar.appendChild(fill);
      card.appendChild(bar);
      card.appendChild(el('p', 'mzs-status', stage || 'استنى لحظة…'));
    }

    function renderError(msg) {
      card.innerHTML = '';
      card.appendChild(el('h3', null, 'سلايدات الدرس'));
      var e = el('p', 'mzs-err', msg);
      card.appendChild(e);
      var row = el('div', 'mzs-row');
      var b = el('button', 'mzs-btn mzs-btn--primary', 'جرّب تاني');
      b.addEventListener('click', start);
      row.appendChild(b);
      card.appendChild(row);
    }

    function slideBody(s, box) {
      var kind = s.kind || 'bullets';
      if (kind === 'title' || kind === 'end') {
        box.appendChild(el('p', 'mzs-h', s.title || ''));
        if (s.subtitle) box.appendChild(el('p', 'mzs-note', s.subtitle));
        return;
      }
      box.appendChild(el('p', 'mzs-h', s.title || ''));
      if (kind === 'terms') {
        (s.terms || []).forEach(function (t) {
          var row = el('div', 'mzs-term');
          var b = el('b', null, t[0]);
          row.appendChild(b);
          row.appendChild(el('span', null, t[1]));
          box.appendChild(row);
        });
        return;
      }
      if (kind === 'quiz') {
        box.appendChild(el('p', 'mzs-status', s.question || ''));
        (s.options || []).forEach(function (o) { box.appendChild(el('div', 'mzs-opt', o)); });
        if (s.answer) box.appendChild(el('p', 'mzs-ans', 'الإجابة: ' + s.answer));
        return;
      }
      var ul = el('ul', 'mzs-ul');
      (s.bullets || []).forEach(function (b) { ul.appendChild(el('li', null, b)); });
      box.appendChild(ul);
    }

    function renderDeck() {
      card.innerHTML = '';
      card.appendChild(el('h3', null, 'سلايدات الدرس'));

      var nav = el('div', 'mzs-nav');
      var prev = el('button', 'mzs-arrow', '›');
      var next = el('button', 'mzs-arrow', '‹');
      var count = el('span', 'mzs-count', (at + 1) + ' / ' + slides.length);
      prev.disabled = at <= 0;
      next.disabled = at >= slides.length - 1;
      prev.addEventListener('click', function () { if (at > 0) { at--; renderDeck(); } });
      next.addEventListener('click', function () { if (at < slides.length - 1) { at++; renderDeck(); } });
      nav.appendChild(prev); nav.appendChild(count); nav.appendChild(next);
      card.appendChild(nav);

      var deck = el('div', 'mzs-deck');
      var slide = el('div', 'mzs-slide');
      slide.appendChild(el('p', 'mzs-kicker', 'سلايد ' + (at + 1)));
      slideBody(slides[at] || {}, slide);
      deck.appendChild(slide);
      card.appendChild(deck);

      var row = el('div', 'mzs-row');
      var dl = el('a', 'mzs-btn mzs-btn--primary', 'حمّل العرض (PPTX)');
      dl.href = base + '/' + jobId + '/file.pptx?download=1';
      dl.setAttribute('download', '');
      row.appendChild(dl);
      var again = el('button', 'mzs-btn mzs-btn--ghost', 'اعملها تاني');
      again.addEventListener('click', start);
      row.appendChild(again);
      card.appendChild(row);
    }

    function poll() {
      fetch(base + '/' + jobId, { cache: 'no-store' })
        .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
        .then(function (res) {
          if (!res.ok) { renderError((res.j && res.j.detail) || 'حصلت مشكلة في السلايدات.'); return; }
          var j = res.j;
          if (j.status === 'done') {
            slides = j.slides || [];
            at = 0;
            renderDeck();
            return;
          }
          if (j.status === 'error') { renderError('مقدرتش أجهّز السلايدات: ' + (j.error || '')); return; }
          renderBusy(j.progress, j.stage);
          timer = setTimeout(poll, POLL_MS);
        })
        .catch(function () { timer = setTimeout(poll, POLL_MS * 2); });
    }

    function start() {
      stopPoll();
      if (!lessonId) { renderError('الدرس مش محمّل.'); return; }
      renderBusy(8, 'بنجهّز السلايدات…');
      fetch(base + '/' + lessonId, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })
        .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
        .then(function (res) {
          if (!res.ok || !res.j.job_id) {
            renderError((res.j && res.j.detail) || 'مقدرتش أبدأ السلايدات.');
            return;
          }
          jobId = res.j.job_id;
          poll();
        })
        .catch(function () { renderError('النت قطع، جرّب تاني.'); });
    }

    renderIdle();
    return { start: start, destroy: stopPoll };
  }

  window.MuzakirSlides = { mount: mount };
})();
