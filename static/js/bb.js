/* Shared behaviour: sound, motion and the visibility helpers. Progressive enhancement only:
   every link and form works with this file absent.

   Sound is made in the browser with the Web Audio API (no audio files). The tick, note and thud
   voices are copied from the design reference (landing.dc.html).

   Public surface, used by landing.js and the app screens:
     BB.tick(pitch, vol)  BB.note(freq)  BB.thud()  BB.unlock()
     BB.soundOn()  BB.motionOn()  BB.reduced
     BB.every(ms, fn, el)  runs fn on an interval, but only while motion is on, the tab is visible
                           and (when el is given) el is in view. Returns a stop function.
   Events on document: "bb:sound" and "bb:motion" (detail: boolean).

   Data attributes:
     data-sound-toggle   a button that switches sound (aria-pressed, title)
     data-motion-toggle  a button that pauses everything that moves on its own
     data-own            the element plays its own sounds, so the global hover/press ticks skip it
     data-own-sound="N"  the same, and the global handlers play pitch N instead of the defaults
*/
(function () {
  'use strict';

  var doc = document;
  var root = doc.documentElement;
  root.classList.add('js');

  function read(key) { try { return window.localStorage.getItem(key); } catch (e) { return null; } }
  function write(key, value) { try { window.localStorage.setItem(key, value); } catch (e) { /* private mode */ } }

  var reduced = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  var state = {
    sound: read('bb.sound') !== 'off',   // no saved value: sound is on
    motion: read('bb.motion') !== 'off'
  };

  /* ---- Audio ------------------------------------------------------------ */
  var ac = null, buf = null;

  function ensure() {
    var C = window.AudioContext || window.webkitAudioContext;
    if (!C) return null;
    if (!ac) { try { ac = new C(); } catch (e) { return null; } }
    return ac;
  }

  function unlock() {
    var a = ensure();
    if (a && a.state === 'suspended' && a.resume) {
      var p = a.resume();
      if (p && p.catch) p.catch(function () {});
    }
  }

  function whenRunning(a, play) {
    if (a.state === 'running') play();
    else if (a.resume) {
      var p = a.resume();
      if (p && p.then) p.then(function () { if (a.state === 'running') play(); }, function () {});
    }
  }

  function tick(pitch, vol) {
    if (!state.sound) return;
    var a = ensure();
    if (!a) return;
    whenRunning(a, function () {
      if (!buf) {
        var n = Math.floor(a.sampleRate * 0.014);
        buf = a.createBuffer(1, n, a.sampleRate);
        var d = buf.getChannelData(0);
        for (var i = 0; i < n; i++) d[i] = (Math.random() * 2 - 1) * Math.pow(1 - i / n, 5);
      }
      var t = a.currentTime;
      var src = a.createBufferSource();
      src.buffer = buf;
      var bp = a.createBiquadFilter();
      bp.type = 'bandpass'; bp.frequency.value = pitch; bp.Q.value = 1.4;
      var g = a.createGain();
      g.gain.setValueAtTime(vol || 0.5, t);
      src.connect(bp); bp.connect(g); g.connect(a.destination);
      src.start(t);
    });
  }

  function note(f) {
    if (!state.sound) return;
    var a = ensure();
    if (!a) return;
    whenRunning(a, function () {
      var t = a.currentTime, o = a.createOscillator(), g = a.createGain();
      o.type = 'triangle';
      o.frequency.setValueAtTime(f, t);
      g.gain.setValueAtTime(0.0001, t);
      g.gain.exponentialRampToValueAtTime(0.2, t + 0.004);
      g.gain.exponentialRampToValueAtTime(0.0001, t + 0.2);
      o.connect(g); g.connect(a.destination);
      o.start(t); o.stop(t + 0.22);
    });
    tick(Math.min(f * 2.2, 5200), 0.26);
  }

  function thud() {
    if (!state.sound) return;
    var a = ensure();
    if (!a) return;
    whenRunning(a, function () {
      var t = a.currentTime, o = a.createOscillator(), g = a.createGain();
      o.type = 'sine';
      o.frequency.setValueAtTime(170, t);
      o.frequency.exponentialRampToValueAtTime(58, t + 0.14);
      g.gain.setValueAtTime(0.0001, t);
      g.gain.exponentialRampToValueAtTime(0.55, t + 0.005);
      g.gain.exponentialRampToValueAtTime(0.0001, t + 0.2);
      o.connect(g); g.connect(a.destination);
      o.start(t); o.stop(t + 0.22);
    });
    tick(760, 0.8);
  }

  /* ---- Hover and press ticks on links and buttons ----------------------- */
  var lastEl = null;
  function control(e) { return e.target && e.target.closest ? e.target.closest('a,button,summary') : null; }
  function own(el) { return el.closest('[data-own],[data-own-sound]'); }
  function ownPitch(el) {
    var o = el.closest('[data-own-sound]');
    var n = o ? parseFloat(o.getAttribute('data-own-sound')) : NaN;
    return isNaN(n) ? null : n;
  }

  doc.addEventListener('pointerover', function (e) {
    if (e.pointerType && e.pointerType !== 'mouse') return;
    var el = control(e);
    if (!el) { lastEl = null; return; }
    if (el === lastEl) return;      // once per element, not again while the pointer moves inside it
    lastEl = el;
    var pitch = ownPitch(el);
    if (own(el) && pitch === null) return;
    tick(pitch === null ? 3600 : pitch, 0.32);
  });

  doc.addEventListener('pointerdown', function (e) {
    unlock();                        // browsers keep audio locked until the first gesture
    var el = control(e);
    if (!el) return;
    var pitch = ownPitch(el);
    if (own(el) && pitch === null) return;
    tick(pitch === null ? 1500 : pitch, 0.6);
  });

  /* ---- Sound toggle ----------------------------------------------------- */
  function paintSound() {
    var els = doc.querySelectorAll('[data-sound-toggle]');
    for (var i = 0; i < els.length; i++) {
      els[i].setAttribute('aria-pressed', state.sound ? 'true' : 'false');
      els[i].setAttribute('title', state.sound ? 'Sound on. Click to mute' : 'Sound off. Click to turn it on');
    }
  }

  function setSound(on) {
    state.sound = on;
    write('bb.sound', on ? 'on' : 'off');
    paintSound();
    if (on) tick(2600, 0.5);
    doc.dispatchEvent(new CustomEvent('bb:sound', { detail: on }));
  }

  /* ---- Motion toggle ---------------------------------------------------- */
  function motionOn() { return !reduced && state.motion; }

  function paintMotion() {
    if (state.motion) root.removeAttribute('data-motion'); else root.setAttribute('data-motion', 'off');
    var els = doc.querySelectorAll('[data-motion-toggle]');
    for (var i = 0; i < els.length; i++) {
      els[i].setAttribute('aria-pressed', state.motion ? 'true' : 'false');
      els[i].setAttribute('title', state.motion ? 'Motion on. Click to pause' : 'Motion paused. Click to play');
    }
  }

  function setMotion(on) {
    state.motion = on;
    write('bb.motion', on ? 'on' : 'off');
    paintMotion();
    doc.dispatchEvent(new CustomEvent('bb:motion', { detail: on }));
  }

  doc.addEventListener('click', function (e) {
    var t = e.target && e.target.closest ? e.target.closest('[data-sound-toggle],[data-motion-toggle]') : null;
    if (!t) return;
    unlock();
    if (t.hasAttribute('data-sound-toggle')) setSound(!state.sound);
    else setMotion(!state.motion);
  });

  /* ---- Slow forms: say so, and send once --------------------------------- */
  // <form data-pending="Logging in…">: after the first submit the button is disabled and says that.
  // Without this script the form posts as usual.
  doc.addEventListener('submit', function (e) {
    var form = e.target;
    if (!form.hasAttribute('data-pending') || e.defaultPrevented) return;
    if (form.hasAttribute('data-sent')) { e.preventDefault(); return; }
    var button = form.querySelector('button[type=submit]');
    form.setAttribute('data-sent', '');
    if (!button) return;
    button.setAttribute('data-label', button.innerHTML);
    button.disabled = true;
    button.textContent = form.getAttribute('data-pending');
  });
  // Coming back with the Back button restores the page as it was left: give the form back
  window.addEventListener('pageshow', function (e) {
    if (!e.persisted) return;
    var sent = doc.querySelectorAll('form[data-sent]');
    for (var i = 0; i < sent.length; i++) {
      var button = sent[i].querySelector('button[type=submit]');
      sent[i].removeAttribute('data-sent');
      if (button && button.hasAttribute('data-label')) { button.innerHTML = button.getAttribute('data-label'); button.disabled = false; }
    }
  });

  /* ---- Run only while it can be seen ------------------------------------ */
  // Calls fn every `ms`, but only while motion is on, the tab is visible and, if given, el is in view.
  // Otherwise there is no timer at all: nothing wakes the page while nobody is looking.
  function every(ms, fn, el) {
    if (reduced) return function () {};   // fixed for the page's life: don't even start a timer
    var inView = !el || !('IntersectionObserver' in window);
    var id = null, io = null;
    function sync() {
      var wanted = motionOn() && doc.visibilityState === 'visible' && inView;
      if (wanted && id === null) id = setInterval(fn, ms);
      else if (!wanted && id !== null) { clearInterval(id); id = null; }
    }
    if (el && 'IntersectionObserver' in window) {
      io = new IntersectionObserver(function (entries) {
        inView = entries[entries.length - 1].isIntersecting;
        sync();
      });
      io.observe(el);
    }
    doc.addEventListener('visibilitychange', sync);
    doc.addEventListener('bb:motion', sync);
    sync();
    return function stop() {
      inView = false; sync();
      doc.removeEventListener('visibilitychange', sync);
      doc.removeEventListener('bb:motion', sync);
      if (io) io.disconnect();
    };
  }

  window.BB = {
    tick: tick, note: note, thud: thud, unlock: unlock, every: every,
    soundOn: function () { return state.sound; },
    motionOn: motionOn,
    reduced: reduced
  };

  paintSound();
  paintMotion();
})();
