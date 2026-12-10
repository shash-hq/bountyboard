/* App screens: progressive enhancement only. With this file absent every link and form works:
   the post form is one page with three sections, the Me tabs are stacked sections, confirmations are
   <details>, and the Share button stays hidden. */
(function () {
  'use strict';
  var doc = document;
  function $(s, c) { return (c || doc).querySelector(s); }
  function $$(s, c) { return Array.prototype.slice.call((c || doc).querySelectorAll(s)); }

  /* ---- Share (task page): the native share sheet, else copy the link ------------------------- */
  var share = $('[data-share]');
  if (share && (navigator.share || (navigator.clipboard && navigator.clipboard.writeText))) {
    share.hidden = false;
    share.addEventListener('click', function () {
      var data = { title: doc.title, url: window.location.href.split('#')[0] };
      if (navigator.share) { navigator.share(data).catch(function () {}); return; }
      navigator.clipboard.writeText(data.url).then(function () { share.setAttribute('aria-label', 'Link copied'); share.title = 'Link copied'; });
    });
  }

  /* ---- Task page: the sticky Pitch bar. Without JS it is a plain #pitch link ----------------- */
  var focusPitch = $('[data-focus-pitch]'), message = $('#id_message');
  if (focusPitch && message) {
    focusPitch.addEventListener('click', function (e) {
      e.preventDefault();
      message.focus({ preventScroll: true });   // inside the tap, so iOS opens the keyboard
      message.scrollIntoView({ block: 'center' });
    });
  }
  // The form has its own submit button, so the bar leaves while any of the form is on screen.
  var bar = $('[data-pitch-bar]'), pitchForm = $('[data-pitch-form]');
  if (bar && pitchForm && window.IntersectionObserver) {
    new IntersectionObserver(function (entries) { bar.hidden = entries[entries.length - 1].isIntersecting; }).observe(pitchForm);
  }

  /* ---- Task page: the flag opens the report --------------------------------------------------- */
  function openByHash() {
    var id = window.location.hash.slice(1);
    var el = id ? doc.getElementById(id) : null;
    if (el && el.tagName === 'DETAILS') { el.open = true; }
  }
  window.addEventListener('hashchange', openByHash);
  openByHash();

  /* ---- Sort menu: close on outside click and Escape ---------------------------------------- */
  var sort = $('.sort');
  if (sort) {
    doc.addEventListener('click', function (e) { if (!sort.contains(e.target)) sort.open = false; });
    doc.addEventListener('keydown', function (e) { if (e.key === 'Escape' && sort.open) { sort.open = false; var s = $('summary', sort); if (s) s.focus(); } });
  }

  /* ---- Confirmations: only one open at a time --------------------------------------------- */
  var confirms = $$('details.confirm');
  confirms.forEach(function (d) {
    d.addEventListener('toggle', function () { if (d.open) confirms.forEach(function (o) { if (o !== d) o.open = false; }); });
  });

  /* ---- Me: tabs -------------------------------------------------------------------------- */
  var tabsWrap = $('[data-tabs]');
  if (tabsWrap) {
    var panels = $$('.tabpanel', tabsWrap), tabs = [], cur = 0;
    var list = doc.createElement('div');
    list.className = 'tabs-list'; list.setAttribute('role', 'tablist'); list.setAttribute('aria-label', 'History');
    panels.forEach(function (p, i) {
      var h = $('.side-h', p), b = doc.createElement('button');
      b.type = 'button'; b.id = 'tab-' + p.getAttribute('data-tab'); b.setAttribute('role', 'tab');
      b.setAttribute('aria-controls', p.id); b.textContent = h.textContent;
      p.setAttribute('role', 'tabpanel'); p.setAttribute('aria-labelledby', b.id);
      list.appendChild(b); tabs.push(b);
    });
    tabsWrap.insertBefore(list, tabsWrap.firstChild);
    tabsWrap.classList.add('live');
    var paint = function () {
      panels.forEach(function (p, i) { p.classList.toggle('act', i === cur); });
      tabs.forEach(function (b, i) { b.setAttribute('aria-selected', i === cur ? 'true' : 'false'); b.tabIndex = i === cur ? 0 : -1; });
    };
    var pick = function (i, focus) { cur = i; paint(); if (focus) tabs[i].focus(); };
    tabs.forEach(function (b, i) {
      b.addEventListener('click', function () { pick(i); });
      b.addEventListener('keydown', function (e) {
        var n = null;
        if (e.key === 'ArrowRight') n = (i + 1) % tabs.length;
        else if (e.key === 'ArrowLeft') n = (i + tabs.length - 1) % tabs.length;
        if (n === null) return;
        e.preventDefault(); pick(n, true);
      });
    });
    // "My tasks" in the tab bar links to #tasks; a link to #pitches opens that tab
    var fromHash = function () {
      var id = window.location.hash.slice(1), i = panels.findIndex(function (p) { return p.id === id; });
      if (i >= 0) { pick(i); var t = doc.getElementById(id); if (t && t.scrollIntoView) t.scrollIntoView(); }
    };
    window.addEventListener('hashchange', fromHash);
    pick(0); fromHash();
  }

  /* ---- Post form: three steps, one form, one POST -------------------------------------------- */
  var root = $('[data-postform]');
  if (root) {
    var form = $('[data-form]', root);
    var steps = $$('.step', root), last = steps.length - 1;
    var bars = $$('.step-bars i', root), count = $('[data-step-count]', root);
    var back = $('[data-back]', root), next = $('[data-next]', root), submit = $('[data-submit]', root);
    var title = $('#id_title'), category = $('#id_category'), reward = $('#id_reward'), deadline = $('#id_deadline'), desc = $('#id_description');
    var edit = /Save changes/.test(submit.textContent);
    var hints = {};
    try { hints = JSON.parse(doc.getElementById('price-hints').textContent); } catch (e) { /* no hints */ }
    var rupee = function (n) { return '₹' + Number(n).toLocaleString('en-IN'); };

    function fieldOf(el) { return el.closest('.form-group'); }
    function clearError(el) { var g = fieldOf(el); if (!g) return; $$('.field-error[data-js]', g).forEach(function (n) { n.remove(); }); el.removeAttribute('aria-invalid'); }
    function setError(el, msg) {
      clearError(el);
      var g = fieldOf(el), d = doc.createElement('div');
      d.className = 'field-error'; d.setAttribute('role', 'alert'); d.setAttribute('data-js', '');
      d.innerHTML = '<span class="sr">Error: </span>';
      d.appendChild(doc.createTextNode(msg));
      g.appendChild(d); el.setAttribute('aria-invalid', 'true');
    }
    function toLocalValue(d) {
      function p(n) { return (n < 10 ? '0' : '') + n; }
      return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) + 'T' + p(d.getHours()) + ':' + p(d.getMinutes());
    }
    // The browser's own checks first, then the same limits the server enforces. The server stays the authority.
    function problem(el) {
      if (el.disabled) return '';
      var v = (el.value || '').trim();
      if (el === title) { if (v.length < 8) return 'Title must be at least 8 characters long.'; if (v.length > 80) return 'Title cannot exceed 80 characters.'; }
      if (el === desc) { if (v.length < 20) return 'Description must be at least 20 characters long.'; if (v.length > 1000) return 'Description cannot exceed 1,000 characters.'; }
      if (el === reward) {
        var n = parseInt(v, 10);
        if (isNaN(n) || n < 10 || n > 10000) return 'Reward must be between ₹10 and ₹10,000.';
      }
      if (el === deadline) {
        if (!v) return 'Pick a deadline.';
        if (new Date(v).getTime() <= Date.now()) return 'Deadline must be in the future.';
      }
      return '';
    }
    function validateStep(i) {
      var first = null;
      $$('input, select, textarea', steps[i]).forEach(function (el) {
        if (el.type === 'hidden' || el.type === 'button') return;
        var msg = problem(el);
        if (msg) { setError(el, msg); if (!first) first = el; } else { clearError(el); }
      });
      if (first) first.focus();
      return !first;
    }

    var cur = 0;
    function showStep(i, focus) {
      cur = i;
      steps.forEach(function (s, j) { s.classList.toggle('cur', j === i); });
      bars.forEach(function (b, j) { b.classList.toggle('on', j <= i); });
      if (count) count.textContent = (i + 1) + ' of ' + steps.length;
      back.hidden = i === 0; next.hidden = i === last; submit.hidden = i !== last;
      if (i === last) updateSubmit();
      if (focus) { var h = $('.step-h', steps[i]); if (h) { h.setAttribute('tabindex', '-1'); h.focus({ preventScroll: false }); } }
    }
    function updateSubmit() {
      if (edit) return;
      var n = parseInt(reward.value, 10);
      submit.textContent = (!isNaN(n) && n >= 10 && n <= 10000) ? 'Post for ' + rupee(n) : 'Post this task';
    }

    root.classList.add('live');
    // If the server sent errors back, open the step that holds the first one
    var start = 0, firstErr = $('.step .field-error', root);
    if (firstErr) start = steps.indexOf(firstErr.closest('.step'));
    else if ($('[data-form] > .field-error', root)) start = last;
    showStep(Math.max(start, 0));

    next.addEventListener('click', function () { if (validateStep(cur)) showStep(cur + 1, true); });
    back.addEventListener('click', function () { if (cur > 0) showStep(cur - 1, true); });
    form.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' && e.target.tagName === 'INPUT' && cur < last) { e.preventDefault(); next.click(); }
    });
    form.addEventListener('submit', function (e) {
      for (var i = 0; i <= last; i++) {
        if (!validateStep(i)) { e.preventDefault(); showStep(i, false); validateStep(i); return; }
      }
    });
    $$('input, select, textarea', form).forEach(function (el) { el.addEventListener('input', function () { clearError(el); }); });

    /* Quick amounts */
    var amountBtns = $$('[data-amount]', root);
    function markAmounts() { amountBtns.forEach(function (b) { b.setAttribute('aria-pressed', b.getAttribute('data-amount') === String(parseInt(reward.value, 10)) ? 'true' : 'false'); }); }
    amountBtns.forEach(function (b) {
      b.addEventListener('click', function () { reward.value = b.getAttribute('data-amount'); clearError(reward); markAmounts(); paint(); updateSubmit(); });
    });

    /* Due chips */
    var dueBtns = $$('[data-due]', root), field = $('[data-deadline-field]', root);
    function pressDue(kind) { dueBtns.forEach(function (b) { b.setAttribute('aria-pressed', b.getAttribute('data-due') === kind ? 'true' : 'false'); }); }
    function at(daysAhead, hour) { var d = new Date(); d.setDate(d.getDate() + daysAhead); d.setHours(hour, 0, 0, 0); return d; }
    function preset(kind) {
      var d, now = new Date();
      if (kind === 'tonight') { d = at(0, 21); if (d.getTime() < now.getTime() + 3600000) d = new Date(now.getTime() + 2 * 3600000); }
      else if (kind === 'tomorrow') d = at(1, 18);
      else { var toSun = (7 - now.getDay()) % 7; d = at(toSun === 0 ? 7 : toSun, 18); }
      d.setMinutes(0, 0, 0);
      return d;
    }
    dueBtns.forEach(function (b) {
      b.addEventListener('click', function () {
        var kind = b.getAttribute('data-due');
        pressDue(kind); clearError(deadline);
        if (kind === 'date') { field.classList.remove('hide'); deadline.focus(); }
        else { deadline.value = toLocalValue(preset(kind)); field.classList.add('hide'); }
        paint();
      });
    });
    if (deadline.value) { pressDue('date'); }
    else if (!deadline.disabled) { deadline.value = toLocalValue(preset('tomorrow')); pressDue('tomorrow'); field.classList.add('hide'); }
    deadline.addEventListener('input', function () { pressDue('date'); paint(); });

    /* Price hint and the preview card */
    var hintEl = $('[data-hint]', root);
    function updateHint() {
      var span = hints[category.value];
      hintEl.textContent = span ? category.value + ' tasks like this usually get ' + rupee(span[0]) + '–' + rupee(span[1]) + '.' : '';
    }
    // The same words as the server's `when` filter (apps/bounties/ui.py), for a deadline ahead of now
    var months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    var weekdays = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
    function clock(d) { var m = d.getMinutes(); return (d.getHours() % 12 || 12) + (m ? ':' + (m < 10 ? '0' : '') + m : '') + (d.getHours() < 12 ? ' am' : ' pm'); }
    function dueLabel(v) {
      if (!v) return 'No deadline';
      var d = new Date(v), now = new Date();
      if (d <= now) return 'In the past';
      var mins = Math.floor((d - now) / 60000), hrs = Math.floor(mins / 60);
      if (mins < 60) return Math.max(1, mins) + ' min left';
      if (hrs < 12) return hrs + (hrs > 1 ? ' hours left' : ' hour left');
      var days = Math.round((new Date(d.getFullYear(), d.getMonth(), d.getDate()) - new Date(now.getFullYear(), now.getMonth(), now.getDate())) / 86400000);
      if (days <= 0) return (d.getHours() >= 17 ? 'Tonight ' : 'Today ') + clock(d);
      if (days === 1) return 'Tomorrow ' + clock(d);
      if (days < 7) return weekdays[d.getDay()] + ', ' + clock(d);
      return d.getDate() + ' ' + months[d.getMonth()] + (d.getFullYear() === now.getFullYear() ? '' : ' ' + d.getFullYear());
    }
    function paint() {
      var tab = $('[data-preview-cat]', root), n = parseInt(reward.value, 10);
      tab.textContent = category.value; tab.setAttribute('data-cat', category.value);
      $('[data-preview-price]', root).textContent = isNaN(n) ? '₹0' : rupee(n);
      $('[data-preview-due]', root).textContent = dueLabel(deadline.value);
      var left = new Date(deadline.value) - new Date();
      $('[data-preview-due]', root).classList.toggle('urgent', left > 0 && left < 12 * 3600000);
      $('[data-preview-title]', root).textContent = title.value.trim() || 'Your title appears here';
    }
    category.addEventListener('change', function () { updateHint(); paint(); });
    [title, reward].forEach(function (el) { el.addEventListener('input', function () { paint(); markAmounts(); updateSubmit(); }); });
    updateHint(); markAmounts(); paint();
  }
})();
