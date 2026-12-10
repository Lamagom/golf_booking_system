(function () {
  var deck = document.getElementById('deck');
  var slides = Array.prototype.slice.call(document.querySelectorAll('.slide'));
  var notes = document.getElementById('notes-pane');
  var overview = document.getElementById('overview');
  var cur = 0;

  function fit() {
    var s = Math.min(window.innerWidth / 1600, window.innerHeight / 900);
    deck.style.transform = 'scale(' + s + ')';
  }

  function show(i) {
    cur = Math.max(0, Math.min(slides.length - 1, i));
    slides.forEach(function (el, k) {
      el.classList.toggle('active', k === cur);
      el.classList.toggle('past', k < cur);
    });
    countUp(slides[cur]);
    document.dispatchEvent(new CustomEvent('slidechange', { detail: slides[cur] }));
    slides.forEach(function (el, k) {
      if (k !== cur) el.querySelectorAll('video').forEach(function (v) { v.pause(); });
    });
    document.getElementById('pageno').textContent = (cur + 1) + ' / ' + slides.length;
    document.querySelector('#progress i').style.width = ((cur + 1) / slides.length * 100) + '%';
    var n = slides[cur].querySelector('.notes');
    notes.textContent = n ? n.textContent : '(메모 없음)';
    if (location.hash !== '#' + (cur + 1)) history.replaceState(null, '', '#' + (cur + 1));
    overview.querySelectorAll('button').forEach(function (b, k) { b.classList.toggle('cur', k === cur); });
  }

  // Staggered entrance order per slide.
  var SEL = '.cover-body > *, h2, .pain li, .goal, .shots figure, .arch, .caption, .pipe, .flow span,' +
    ' .video-wrap, .scenes li, .cols > figure, .stack figure, .svc .g, .svc p, .kpis div, ul.plain li, .sum p,' +
    ' .cols > div > h3, .qa p, .grid4 figure, .li-grid > div, .live-status, .lv-left, .say';
  slides.forEach(function (sl) {
    var t = 0.15;
    sl.querySelectorAll(SEL).forEach(function (el) {
      if (el.classList.contains('a')) return;
      el.classList.add('a');
      var step = el.matches('.flow span') ? 0.12 : el.matches('.svc p') ? 0.05 : 0.11;
      el.style.setProperty('--d', t.toFixed(2) + 's');
      t += step;
    });
  });

  // KPI numbers count up when their slide appears.
  function countUp(sl) {
    sl.querySelectorAll('.kpis b').forEach(function (b) {
      if (!b.dataset.final) b.dataset.final = b.textContent;
      var f = b.dataset.final, m = f.match(/[0-9]+(\.[0-9]+)?/);
      if (!m) return;
      var target = parseFloat(m[0]), dec = (m[1] || '').length - 1, t0 = null;
      dec = dec > 0 ? dec : 0;
      function tick(ts) {
        if (!t0) t0 = ts;
        var p = Math.min(1, (ts - t0) / 1100), e = 1 - Math.pow(1 - p, 3);
        b.textContent = f.replace(m[0], (target * e).toFixed(dec));
        if (p < 1) requestAnimationFrame(tick);
      }
      b.textContent = f.replace(m[0], (0).toFixed(dec));
      setTimeout(function () { requestAnimationFrame(tick); }, 400);
    });
  }

  // Missing images -> dashed placeholder showing the file name to drop in.
  document.querySelectorAll('img').forEach(function (img) {
    function swap() {
      var ph = document.createElement('div');
      ph.className = 'img-ph';
      ph.innerHTML = (img.dataset.ph || '이미지 자리') + '<small>' + img.getAttribute('src') + '</small>';
      img.replaceWith(ph);
    }
    if (img.complete && img.naturalWidth === 0) swap(); else img.addEventListener('error', swap);
  });

  // Missing video -> placeholder box.
  document.querySelectorAll('.video-wrap video').forEach(function (v) {
    var ph = v.parentNode.querySelector('.ph-box');
    function miss() { v.style.display = 'none'; ph.classList.remove('hidden'); }
    v.addEventListener('error', miss);
    var src = v.querySelector('source') || v;
    if (src.addEventListener) src.addEventListener('error', miss);
    fetch(v.getAttribute('src'), { method: 'HEAD' }).then(function (r) { if (!r.ok) miss(); }).catch(function () {});
  });

  slides.forEach(function (el, k) {
    var b = document.createElement('button');
    b.textContent = (k + 1) + '. ' + (el.dataset.title || '');
    b.onclick = function () { overview.hidden = true; show(k); };
    overview.appendChild(b);
  });

  document.addEventListener('keydown', function (e) {
    if (/^(BUTTON|INPUT|SELECT|TEXTAREA|A)$/.test(e.target.tagName) && (e.key === ' ' || e.key === 'Enter')) return;
    if (e.target.tagName === 'VIDEO' && (e.key === ' ' || e.key === 'ArrowLeft' || e.key === 'ArrowRight')) return;
    var k = e.key;
    if (k === 'ArrowRight' || k === 'PageDown' || k === ' ' || k === 'Enter') { show(cur + 1); e.preventDefault(); }
    else if (k === 'ArrowLeft' || k === 'PageUp' || k === 'Backspace') { show(cur - 1); e.preventDefault(); }
    else if (k === 'Home') show(0);
    else if (k === 'End') show(slides.length - 1);
    else if (k === 'f' || k === 'F') {
      if (!document.fullscreenElement) document.documentElement.requestFullscreen(); else document.exitFullscreen();
    }
    else if (k === 'n' || k === 'N') notes.hidden = !notes.hidden;
    else if (k === 'o' || k === 'O' || k === 'Escape') overview.hidden = k === 'Escape' ? true : !overview.hidden;
    else if (/^[0-9]$/.test(k)) show(k === '0' ? 9 : parseInt(k, 10) - 1);
  });

  var tx = null;
  document.addEventListener('touchstart', function (e) { tx = e.touches[0].clientX; });
  document.addEventListener('touchend', function (e) {
    if (tx === null) return;
    var dx = e.changedTouches[0].clientX - tx;
    if (Math.abs(dx) > 50) show(cur + (dx < 0 ? 1 : -1));
    tx = null;
  });

  window.addEventListener('resize', fit);
  fit();
  show((parseInt(location.hash.slice(1), 10) || 1) - 1);
})();
