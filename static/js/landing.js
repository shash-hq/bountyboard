/* Landing page behaviour. Progressive enhancement only: with this file absent every link works, the
   FAQ is native <details>, and every scene already shows its final state (see landing.css).

   Timings, pitches and values come from design-reference/landing.dc.html. Timers go through
   BB.every(), which runs them only while motion is on (never under prefers-reduced-motion), the tab is
   visible and the section is in view. Interaction (hover, tap, drag) still works under reduced motion.
*/
(function () {
  'use strict';
  var BB = window.BB;
  var root = document.querySelector('[data-landing]');
  if (!BB || !root) return;

  var reduced = BB.reduced;
  function $(sel, ctx) { return (ctx || document).querySelector(sel); }
  function $$(sel, ctx) { return Array.prototype.slice.call((ctx || document).querySelectorAll(sel)); }
  function isMouse(e) { return !e.pointerType || e.pointerType === 'mouse'; }
  function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }

  var data = { tasks: [], notices: [] };
  try { data = JSON.parse(document.getElementById('landing-data').textContent); } catch (e) { /* no live data */ }

  /* ---- 1. Background: spotlight, pulses, notices -------------------------- */
  var spot = $('[data-spot]');
  var busy = 'p,h1,h2,h3,a,button,li,ol,ul,summary,details,label,input,svg,span,[data-own]';
  root.addEventListener('pointermove', function (e) {
    if (!isMouse(e) || !spot) return;
    var r = root.getBoundingClientRect(), k = root.offsetWidth / r.width;
    var L = (e.clientX - r.left) * k - 90, T = (e.clientY - r.top) * k - 90;
    function m(v) { return ((-v % 16) + 16) % 16; }
    spot.style.transform = 'translate(' + L + 'px,' + T + 'px)';
    spot.style.backgroundPosition = m(L) + 'px ' + m(T) + 'px';
    var t = e.target;
    spot.style.opacity = (t && t.closest && t.closest(busy)) ? '0' : '1';
  });
  root.addEventListener('pointerleave', function () { if (spot) spot.style.opacity = '0'; });

  var pulses = $$('.ld-pulse'), pi = 0, pgen = 0;
  BB.every(1100, function () {
    var p = pulses[pi]; pi = (pi + 1) % pulses.length; pgen++;
    p.style.left = (2 + Math.random() * 96).toFixed(2) + '%';
    p.style.top = (1 + Math.random() * 98).toFixed(2) + '%';
    p.classList.remove('go-a', 'go-b');
    p.classList.add(pgen % 2 ? 'go-a' : 'go-b');
  });

  var heroEl = $('[data-hero]');
  var notes = $$('.note'), ni = 0, nk = 0, ngen = [0, 0, 0, 0, 0, 0];
  if (data.notices && data.notices.length >= 3 && notes.length) {
    BB.every(1300, function () {
      var d = data.notices[nk++ % data.notices.length], n = notes[ni], i = ni;
      ni = (ni + 1) % notes.length; ngen[i]++;
      n.querySelector('.note-bar').setAttribute('data-cat', d.c);
      n.querySelector('.note-price').textContent = '₹' + d.r.toLocaleString('en-IN');
      n.querySelector('.note-label').textContent = d.c;
      n.style.left = ((Math.random() < 0.5 ? 1 + Math.random() * 11 : 74 + Math.random() * 8)).toFixed(1) + '%';
      n.classList.remove('go-a', 'go-b');
      n.classList.add(ngen[i] % 2 ? 'go-a' : 'go-b');
    }, heroEl);
  }

  /* ---- 3. Hero ------------------------------------------------------------ */
  var hp = $('[data-post]'), hc = $('[data-claim]');
  var heroT = [], heroHover = false, heroLast = Date.now() - 10000;
  function setHero(el, on) { el.classList.toggle('on', on); }
  function clearHeroT() { heroT.forEach(clearTimeout); heroT = []; }
  function heroPlay() {
    heroLast = Date.now(); clearHeroT();
    heroT = [
      setTimeout(function () { if (!heroHover) setHero(hp, true); }, 500),
      setTimeout(function () { if (!heroHover) setHero(hc, true); }, 1300),
      setTimeout(function () { if (!heroHover) { setHero(hp, false); setHero(hc, false); } }, 3300)
    ];
  }
  // Plays silently on load, then about every 11 seconds while in view and nobody is interacting
  BB.every(1000, function () {
    if (heroHover || Date.now() - heroLast < 11000) return;
    heroPlay();
  }, heroEl);

  function heroOn(el, e, sound) {
    var touch = e && e.pointerType && e.pointerType !== 'mouse';
    clearHeroT(); heroLast = Date.now();
    if (!touch) heroHover = true;
    if (!el.classList.contains('on')) { setHero(el, true); sound(); }
    if (touch) heroT.push(setTimeout(function () { setHero(el, false); }, 1800));
  }
  function heroOff(el, e) {
    if (e && e.pointerType && e.pointerType !== 'mouse') return;
    heroHover = false; heroLast = Date.now(); setHero(el, false);
  }
  // The headline rests plain. Nothing may leave the card or the stamp stuck on: every way out clears both.
  function heroReset() {
    clearHeroT(); heroHover = false; heroLast = Date.now();
    if (hp) setHero(hp, false);
    if (hc) setHero(hc, false);
  }
  document.addEventListener('bb:motion', function (e) { if (!e.detail) heroReset(); });   // paused mid-sequence
  document.addEventListener('visibilitychange', function () { if (document.visibilityState !== 'visible') heroReset(); });
  window.addEventListener('blur', heroReset);
  var postSound = function () { BB.tick(2100, 0.4); setTimeout(function () { BB.tick(4300, 0.55); }, 290); };
  var claimSound = function () { setTimeout(function () { BB.thud(); }, 90); };
  if (hp) {
    hp.addEventListener('pointerenter', function (e) { heroOn(hp, e, postSound); });
    hp.addEventListener('pointerleave', function (e) { heroOff(hp, e); });
    hp.addEventListener('pointercancel', heroReset);
  }
  if (hc) {
    hc.addEventListener('pointerenter', function (e) { heroOn(hc, e, claimSound); });
    hc.addEventListener('pointerleave', function (e) { heroOff(hc, e); });
    hc.addEventListener('pointercancel', heroReset);
  }
  // Keyboard: focusing a hero button shows its beat ("Post a task" posts, "Find work" claims), blur clears it.
  var heroBtns = $$('.hero-btns a');
  [[heroBtns[0], hp, postSound], [heroBtns[1], hc, claimSound]].forEach(function (pair) {
    var btn = pair[0], el = pair[1], sound = pair[2];
    if (!btn || !el) return;
    btn.addEventListener('focus', function () {
      if (!btn.matches(':focus-visible')) return;
      clearHeroT(); heroHover = true; heroLast = Date.now();
      if (!el.classList.contains('on')) { setHero(el, true); sound(); }
    });
    btn.addEventListener('blur', function () { heroHover = false; heroLast = Date.now(); setHero(el, false); });
  });
  $$('[data-swing]').forEach(function (s) {
    s.addEventListener('pointerenter', function () {
      var q = s.querySelector('.hq');
      heroLast = Date.now();
      if (q && q.animate && !reduced) {
        q.animate([{ transform: 'none' }, { transform: 'rotate(20deg)', offset: 0.22 }, { transform: 'rotate(-13deg)', offset: 0.48 },
          { transform: 'rotate(6deg)', offset: 0.72 }, { transform: 'none' }], { duration: 950, easing: 'ease-out' });
      }
      BB.tick(2700, 0.3);
    });
  });

  /* ---- Drag/turn helper shared by the drawer and the board ----------------- */
  function spin(el, target, zVar, xVar, xMax, zScale) {
    var st = { z: 0, x: 0 }, drag = null;
    function paint() {
      target.style.setProperty(zVar, st.z.toFixed(2) + 'deg');
      target.style.setProperty(xVar, st.x.toFixed(2) + 'deg');
    }
    el.addEventListener('pointerdown', function (e) { BB.unlock(); drag = { x: e.clientX, z: st.z }; });
    el.addEventListener('pointerup', function () { drag = null; });
    el.addEventListener('pointercancel', function () { drag = null; });
    el.addEventListener('pointerleave', function (e) {
      drag = null;
      if (isMouse(e)) { st.z = 0; st.x = 0; paint(); }
    });
    el.addEventListener('pointermove', function (e) {
      var r = el.getBoundingClientRect();
      var px = (e.clientX - r.left) / r.width - 0.5, py = (e.clientY - r.top) / r.height - 0.5;
      if (isMouse(e)) { st.z = px * zScale; st.x = py * xMax; }
      else if (drag) { st.z = clamp(drag.z + (e.clientX - drag.x) * 0.6, -90, 90); }
      else return;
      paint();
    });
  }

  /* ---- Drawer -------------------------------------------------------------- */
  var drawer = $('[data-drawer]'), tray = $('[data-tray]');
  if (drawer && tray) {
    spin(drawer, tray, '--rz', '--rx', 12, 180);
    var cards = $$('[data-card]', tray), up = cards.findIndex(function (c) { return c.classList.contains('lift'); });
    var lift = function (i) {
      if (up === i) return;
      if (cards[up]) cards[up].classList.remove('lift');
      up = i; cards[i].classList.add('lift'); BB.tick(2300 + i * 260);
    };
    cards.forEach(function (c, i) {
      c.addEventListener('pointerenter', function (e) { if (isMouse(e)) lift(i); });
      c.addEventListener('focus', function () { lift(i); });
      c.addEventListener('click', function () { BB.unlock(); lift(i); });
    });
  }

  /* ---- 4. How it works ------------------------------------------------------ */
  var howEl = $('[data-how]');
  if (howEl) {
    var steps = $$('[data-step]', howEl), track = $('[data-track]', howEl), nodes = $$('.trk-n', howEl);
    var chip = $('[data-chip]', howEl), pill = $('[data-pill]', howEl);
    var hs = 0, hn = 0, howHold = 0, labels = ['Open', '3 pitches', 'Claimed', 'Done'];
    var setHow = function (i) {
      hs = i; hn++;
      steps.forEach(function (li, j) { li.classList.toggle('on', j === i); li.classList.toggle('done', j <= i); });
      if (track) track.style.setProperty('--hs', String(i));
      nodes.forEach(function (n, j) { n.classList.toggle('pass', j <= i); });
      if (pill) { pill.textContent = labels[i]; pill.classList.toggle('paid', i === 3); pill.classList.toggle('count', i === 1); }
      if (chip) { chip.classList.remove('ca', 'cb'); chip.classList.add(hn % 2 ? 'ca' : 'cb'); }
    };
    var pickHow = function (i) {
      howHold = Date.now() + 6000;
      if (hs === i) return;
      setHow(i); BB.tick(2000 + i * 300);
    };
    steps.forEach(function (li, i) {
      li.addEventListener('pointerenter', function (e) { if (isMouse(e)) pickHow(i); });
      li.addEventListener('click', function () { BB.unlock(); pickHow(i); });
    });
    BB.every(3000, function () { if (Date.now() < howHold) return; setHow((hs + 1) % 4); }, howEl);
  }

  /* ---- 5. Live board of blocks ---------------------------------------------- */
  var city = $('[data-city]'), plane = $('[data-plane]'), selEl = $('[data-sel]');
  if (city && plane && data.tasks && data.tasks.length) {
    spin(city, plane, '--bz', '--bx', 10, 180);
    var T = data.tasks, byCell = {};
    T.forEach(function (t, i) { byCell[(i * 7) % 60] = i; });
    var tops = {}, sel = T.length > 1 ? 1 : 0;
    var face = function (cls) { var d = document.createElement('div'); d.className = 'cf ' + cls; return d; };
    var paintSel = function () {
      var t = T[sel];
      $('[data-sel-dot]').setAttribute('data-cat', t.c);
      $('[data-sel-cat]').textContent = t.c;
      $('[data-sel-due]').textContent = t.d;
      $('[data-sel-reward]').textContent = '₹' + t.r.toLocaleString('en-IN');
      Object.keys(tops).forEach(function (k) { tops[k].classList.toggle('on', +k === sel); });
    };
    var pickBlock = function (i) { if (sel !== i) { sel = i; paintSel(); BB.tick(2100 + (i % 8) * 190); } };
    for (var k = 0; k < 60; k++) {
      var cell = document.createElement('div');
      cell.className = 'cell';
      cell.style.setProperty('--c', String(k % 10));
      cell.style.setProperty('--r', String(Math.floor(k / 10)));
      var ti = byCell[k];
      if (ti === undefined) { cell.classList.add('empty'); plane.appendChild(cell); continue; }
      var t = T[ti], h = Math.round(12 + Math.sqrt(t.r) * 2.4);
      cell.style.setProperty('--h', h + 'px');
      cell.appendChild(face('cf-back')); cell.appendChild(face('cf-right')); cell.appendChild(face('cf-front')); cell.appendChild(face('cf-left'));
      var b = document.createElement('button');
      b.type = 'button'; b.className = 'cf cf-top'; b.setAttribute('data-own', ''); b.setAttribute('data-cat', t.c);
      b.setAttribute('aria-label', t.c + ' task, ₹' + t.r + ', ' + t.d);
      (function (idx) {
        b.addEventListener('pointerenter', function (e) { if (isMouse(e)) pickBlock(idx); });
        b.addEventListener('focus', function () { pickBlock(idx); });
        b.addEventListener('click', function () { BB.unlock(); pickBlock(idx); });
      })(ti);
      tops[ti] = b; cell.appendChild(b); plane.appendChild(cell);
    }
    paintSel();
  }

  /* ---- 6. What people post -------------------------------------------------- */
  var catsEl = $('[data-cats]');
  if (catsEl) {
    var arts = $$('.cat', catsEl), tabs = [], cur = 4;
    var tl = document.createElement('div');
    tl.className = 'cat-tabs'; tl.setAttribute('role', 'tablist'); tl.setAttribute('aria-label', 'Categories');
    arts.forEach(function (a, i) {
      var name = a.querySelector('.cat-h').textContent;
      a.id = 'catp-' + i; a.setAttribute('role', 'tabpanel'); a.setAttribute('aria-labelledby', 'catt-' + i);
      var b = document.createElement('button');
      b.type = 'button'; b.id = 'catt-' + i; b.className = 'cat-tab'; b.setAttribute('role', 'tab');
      b.setAttribute('data-own', ''); b.setAttribute('data-cat', a.getAttribute('data-cat'));
      b.setAttribute('aria-controls', 'catp-' + i); b.textContent = name;
      tl.appendChild(b); tabs.push(b);
    });
    catsEl.insertBefore(tl, catsEl.firstChild);
    catsEl.classList.add('live');
    var paintCat = function () {
      arts.forEach(function (a, i) { a.classList.toggle('act', i === cur); });
      tabs.forEach(function (b, i) { b.setAttribute('aria-selected', i === cur ? 'true' : 'false'); b.tabIndex = i === cur ? 0 : -1; });
    };
    var pickCat = function (i, sound) {
      if (cur === i) return;
      cur = i; paintCat(); if (sound) BB.tick(1900 + i * 240);
    };
    tabs.forEach(function (b, i) {
      b.addEventListener('pointerenter', function (e) { if (isMouse(e)) pickCat(i, true); });
      b.addEventListener('focus', function () { pickCat(i, true); });
      b.addEventListener('click', function () { BB.unlock(); pickCat(i, true); });
      b.addEventListener('keydown', function (e) {
        var n = null;
        if (e.key === 'ArrowRight') n = (i + 1) % tabs.length;
        else if (e.key === 'ArrowLeft') n = (i + tabs.length - 1) % tabs.length;
        else if (e.key === 'Home') n = 0;
        else if (e.key === 'End') n = tabs.length - 1;
        if (n === null) return;
        e.preventDefault(); tabs[n].focus();
      });
    });
    paintCat();
  }

  /* ---- 7. Who's on the other end --------------------------------------------- */
  var trustEl = $('[data-trust]'), pf = $('[data-pf]');
  if (trustEl && pf) {
    var pts = $$('[data-pt]', pf), ts = 0, trustHold = 0;
    var paintTrust = function () {
      pts.forEach(function (p, i) { p.classList.toggle('on', i === ts); p.classList.toggle('past', i < ts); });
    };
    var pickTrust = function (i) {
      trustHold = Date.now() + 6000;
      if (ts === i) return;
      ts = i; paintTrust(); BB.tick(2400 + i * 260);
    };
    if (!reduced) {
      pf.classList.add('live'); paintTrust();
      pts.forEach(function (p, i) {
        p.addEventListener('pointerenter', function (e) { if (isMouse(e)) pickTrust(i); });
        p.addEventListener('click', function () { BB.unlock(); pickTrust(i); });
      });
      BB.every(3400, function () { if (Date.now() < trustHold) return; ts = (ts + 1) % 4; paintTrust(); }, trustEl);
    }
  }

  /* ---- 8. Posting and looking for work ---------------------------------------- */
  var duo = $('[data-duo]');
  if (duo) {
    var rows = $$('.drow', duo), left = $('[data-dleft]', duo), sum = $('[data-sum]', duo), gaps = $$('.tt-g', duo);
    var dp = 4;
    var paintDuo = function () {
      rows.forEach(function (r, i) { r.classList.toggle('tk', i < dp); });
      left.textContent = dp >= 4 ? 'All handed off' : (4 - dp) + ' left';
      left.classList.toggle('all', dp >= 4);
      var filled = Math.min(dp, 3);
      sum.textContent = '₹' + [0, 150, 450, 750][filled];
      sum.classList.remove('bump-a', 'bump-b'); sum.classList.add(filled % 2 ? 'bump-a' : 'bump-b');
      gaps.forEach(function (g, i) { g.classList.toggle('f', i < filled); });
    };
    if (BB.motionOn()) { dp = 0; paintDuo(); }
    BB.every(1500, function () { dp = (dp + 1) % 6; paintDuo(); }, duo);
  }

  /* ---- 9. Questions ------------------------------------------------------------ */
  var faq = $('[data-faq]');
  if (faq) {
    var items = $$('.fq', faq);
    faq.classList.add('enh');
    // Every <details> stays open so the height can animate, so a closed answer is hidden with CSS only.
    // inert and aria-hidden keep its links out of the tab order and away from screen readers meanwhile.
    var setOpen = function (d, on) {
      var panel = d.querySelector('.fqp');
      d.classList.toggle('on', on);
      d.querySelector('summary').setAttribute('aria-expanded', on ? 'true' : 'false');
      if (on) { panel.removeAttribute('inert'); panel.removeAttribute('aria-hidden'); }
      else { panel.setAttribute('inert', ''); panel.setAttribute('aria-hidden', 'true'); }
    };
    items.forEach(function (d) {
      var on = d.hasAttribute('open');
      d.open = true;                       // keep the content rendered so the height can animate
      setOpen(d, on);
    });
    items.forEach(function (d) {
      d.querySelector('summary').addEventListener('click', function (e) {
        e.preventDefault();
        var open = !d.classList.contains('on');
        items.forEach(function (o) { setOpen(o, o === d ? open : false); });   // one answer open at a time
      });
    });
  }

  /* ---- 10. Radar and drawer: pause CSS loops while out of view --------------------- */
  if ('IntersectionObserver' in window) {
    var watch = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) { en.target.setAttribute('data-inview', en.isIntersecting ? 'true' : 'false'); });
    });
    $$('.rdr, .drawer').forEach(function (el) { watch.observe(el); });
  }

  /* ---- 11. Footer: the playable name ------------------------------------------------ */
  var foot = $('[data-foot]'), wm = $('[data-wm]');
  if (foot && wm) {
    var scale = [659, 784, 880, 1047, 1175, 1319, 1568, 1760, 2093, 2349, 2637];
    var wmLast = 0, waveAt = 0, wmCur = null;
    var hit = function (e) {
      var t = e.target;
      if (e.pointerType && e.pointerType !== 'mouse' && document.elementFromPoint) t = document.elementFromPoint(e.clientX, e.clientY);
      return t && t.closest ? t.closest('.wl') : null;
    };
    var playLetter = function (el, strong) {
      var i = +el.getAttribute('data-i') || 0;
      wmLast = Date.now();
      if (!reduced && el.animate) {
        var clear = 'rgba(198,244,50,0)';
        el.animate(strong ? [
          { transform: 'none', backgroundColor: clear },
          { transform: 'translateY(-0.3em) rotate(-10deg)', backgroundColor: '#C6F432', offset: 0.3 },
          { transform: 'translateY(0.03em) rotate(3deg) scaleY(0.9)', backgroundColor: '#C6F432', offset: 0.62 },
          { transform: 'none', backgroundColor: clear }
        ] : [
          { transform: 'none' },
          { transform: 'translateY(-0.16em) rotate(-5deg)', offset: 0.32 },
          { transform: 'translateY(0.02em) scaleY(0.94)', offset: 0.66 },
          { transform: 'none' }
        ], { duration: strong ? 680 : 520, easing: 'cubic-bezier(.2,.8,.2,1)' });
      }
      BB.note(scale[i] || 1047);
    };
    wm.addEventListener('pointermove', function (e) { var el = hit(e); if (!el || el === wmCur) return; wmCur = el; playLetter(el, false); });
    wm.addEventListener('pointerdown', function (e) { BB.unlock(); var el = hit(e); if (!el) return; wmCur = el; playLetter(el, true); });
    wm.addEventListener('pointerleave', function () { wmCur = null; });
    // A silent wave through the letters every 7 seconds while the footer is in view and nobody is playing
    BB.every(1000, function () {
      var now = Date.now();
      if (now - wmLast < 7000 || now - waveAt < 7000) return;
      waveAt = now;
      $$('.wl', foot).forEach(function (l, i) {
        if (l.animate) l.animate([{ transform: 'none' }, { transform: 'translateY(-0.1em)', offset: 0.4 }, { transform: 'none' }],
          { duration: 560, delay: i * 55, easing: 'cubic-bezier(.2,.8,.2,1)' });
      });
    }, foot);
  }
})();
