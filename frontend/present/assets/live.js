(function () {
  var CFG = window.LIVE_CONFIG || {};
  var deck = document.getElementById('deck');
  var LIVE = false, TOKEN = null, HEALTH = null, cloud = null;
  var $all = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };
  var esc = function (s) { return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); };
  var sleep = function (ms) { return new Promise(function (r) { setTimeout(r, ms); }); };
  function localDate(off) { var d = new Date(); d.setDate(d.getDate() + off); return d.toLocaleDateString('sv-SE'); }

  async function api(path, opt) {
    opt = opt || {};
    var h = { 'Content-Type': 'application/json' };
    if (TOKEN) h.Authorization = 'Bearer ' + TOKEN;
    if (opt.customer) h['X-Customer-Token'] = opt.customer;     // customer token (booking PIN login)
    var t0 = performance.now();
    var r = await fetch(path, { method: opt.method || 'GET', headers: h, body: opt.body ? JSON.stringify(opt.body) : undefined, cache: 'no-store' });
    var ms = performance.now() - t0, data = null;
    try { data = await r.json(); } catch (e) { data = null; }
    return { status: r.status, ok: r.ok, data: data, ms: ms, h: r.headers };
  }

  // ---------- mode detection ----------
  async function detect() {
    try {
      var r = await api('/api/health');
      if (r.ok && r.data && r.data.adapters) { HEALTH = r.data; return true; }
    } catch (e) {}
    return false;
  }

  async function login() {
    var r = await api('/api/admin/login', { method: 'POST', body: CFG.LOGIN });
    if (!r.ok) throw new Error('데모 계정 로그인 실패 (' + r.status + ')');
    TOKEN = r.data.token;
    sessionStorage.setItem('staff_token', r.data.token);          // shared with cloud.html in the iframe
    sessionStorage.setItem('staff', JSON.stringify(r.data.staff));
  }

  // ---------- cloud flow panel: one iframe overlaid on every live slide ----------
  function placeCloud(slide) {
    var pane = slide && slide.querySelector('[data-cloud]');
    if (!cloud) return;
    if (!pane) { cloud.classList.remove('on'); return; }
    var x = 0, y = 0, el = pane;
    while (el && el !== slide) { x += el.offsetLeft; y += el.offsetTop; el = el.offsetParent; }
    cloud.style.left = x + 'px'; cloud.style.top = y + 'px';
    var k = 0.82;   // show the flow panel slightly zoomed out so more of it fits
    cloud.style.width = (pane.offsetWidth / k) + 'px'; cloud.style.height = (pane.offsetHeight / k) + 'px';
    cloud.style.transform = 'scale(' + k + ')';
    cloud.classList.add('on');
  }

  function onSlide(slide) {
    if (LIVE) {
      placeCloud(slide);
      $all('[data-app]', slide).forEach(function (box) {
        if (!box.querySelector('iframe')) {
          var f = document.createElement('iframe'); f.src = box.dataset.app; box.appendChild(f);
        }
      });
    }
  }

  // ---------- fallback (GitHub Pages / https): explain + open windows ----------
  function fallback() {
    var url = (CFG.APP || '').replace(/\/$/, '');
    $all('.slide.live').forEach(function (sl) {
      var idx = Array.prototype.indexOf.call(deck.querySelectorAll('.slide'), sl) + 1;
      var out = sl.querySelector('.lv-out');
      out.innerHTML = '<div class="pg-note"><b>이 화면은 GitHub Pages 보기 모드입니다.</b><br>' +
        '라이브 버튼은 앱 서버에서 연 발표 화면에서 동작합니다 (https 페이지는 http 앱을 불러올 수 없음).' +
        '<div class="pg-btns"><a class="btn" href="' + url + '/present/#' + idx + '">라이브 발표 화면 열기</a>' +
        '<button class="btn ghost" data-open-pair>앱 + 흐름 창 새 창으로</button></div></div>';
      var pane = sl.querySelector('[data-cloud]');
      pane.innerHTML = '<img class="cloud-fallback" src="assets/img/09-cloud-flow-booking.png" alt="클라우드 흐름 창 캡처"><span class="cap">모의 AWS 캡처 (라이브 모드에서는 실제 흐름 창)</span>';
      $all('[data-app]', sl).forEach(function (b) { b.remove(); });
      $all('[data-act]', sl).forEach(function (b) { b.disabled = true; b.title = '라이브 발표 화면에서 실행'; });
    });
    document.addEventListener('click', function (e) {
      if (!e.target.matches('[data-open-pair]')) return;
      var w = Math.floor(screen.availWidth / 2), h = screen.availHeight;
      window.open(url + '/booking.html', 'golf_app', 'left=0,top=0,width=' + w + ',height=' + h);
      window.open(url + '/cloud.html', 'golf_cloud', 'left=' + w + ',top=0,width=' + w + ',height=' + h);
    });
    $all('[data-live-status]').forEach(function (el) {
      el.innerHTML = '<span class="dot off"></span> 보기 모드 · 라이브 실행은 <a href="' + url + '/present/">' + esc(url) + '/present/</a>';
    });
  }

  // ---------- scenes ----------
  async function pickTee(skip) {
    for (var off = 1; off < 12; off++) {
      var r = await api('/api/tee-times?play_date=' + localDate(off));
      var free = (r.data || []).filter(function (t) { return t.bookable && (!skip || t.id !== skip); });
      if (free.length) return free[Math.floor(free.length / 2)];
    }
    throw new Error('예약 가능한 티타임이 없습니다.');
  }

  var cacheOffset = 0;
  async function sceneCache(out) {
    cacheOffset = (cacheOffset % 8) + 3;   // skip tomorrow (the booking iframe already cached it)
    var d = localDate(cacheOffset), rows = [];
    for (var i = 0; i < 2; i++) {
      var r = await api('/api/tee-times?play_date=' + d);
      rows.push({ n: i + 1, cache: r.h.get('X-Cache') || '-', ms: r.ms, srv: r.h.get('X-Response-Time-ms'), by: r.h.get('X-Served-By') || '-', count: (r.data || []).length });
      await sleep(250);
    }
    var max = Math.max(rows[0].ms, rows[1].ms);
    out.innerHTML = '<div class="kv">조회 날짜 ' + d + ' · 티타임 ' + rows[0].count + '개</div>' + rows.map(function (x) {
      var hit = x.cache === 'HIT';
      return '<div class="row ' + (hit ? 'ok' : 'warn') + '"><b>' + x.n + '번째</b><span class="pill">' + (hit ? 'Redis HIT' : 'Redis MISS → RDS') + '</span>' +
        '<span class="bar"><i style="width:' + Math.max(4, x.ms / max * 100) + '%"></i></span><b class="ms">' + x.ms.toFixed(0) + ' ms</b>' +
        '<span class="by">서버 ' + esc(x.by) + (x.srv ? ' · 처리 ' + esc(x.srv) + 'ms' : '') + '</span></div>';
    }).join('');
  }

  var REASON = { LOCK_CONFLICT: 'DynamoDB 조건부 쓰기 거절 (이미 선점됨)', ALREADY_BOOKED: 'RDS: 이미 예약됨', DB_CONFLICT: 'RDS 조건부 UPDATE 실패', BUSY: '처리 중', LIMIT_DAY: '1인 하루 1팀 한도', WAITLIST_OFFERED: '대기자 우선 예약 중' };
  async function sceneRace(out) {
    var tt = await pickTee();
    out.innerHTML = '<div class="kv">대상 티타임 #' + tt.id + ' · ' + esc(tt.play_date) + ' ' + esc(tt.part_name || '') + ' ' + esc(tt.route || tt.course_code || '') + ' <b>' + esc(tt.tee_off) + '</b></div>' +
      '<table class="race"><thead><tr><th>고객</th><th>HTTP</th><th>결과</th><th>ms</th><th>서버</th></tr></thead><tbody></tbody></table><div class="timeline"></div>';
    var tbody = out.querySelector('tbody'), tl = out.querySelector('.timeline');
    var stamp = Date.now() % 10000, t0 = performance.now();
    var jobs = [];
    for (var i = 0; i < 10; i++) (function (i) {
      var body = { tee_time_id: tt.id, customer_name: '고객' + String(i + 1).padStart(2, '0'), phone: '010-7' + String(stamp).padStart(3, '0').slice(-3) + '-' + String(i + 1).padStart(4, '0'), pin: '1234', players: 4 };
      jobs.push(api('/api/reservations', { method: 'POST', body: body }).then(function (r) { r.body = body; return r; }));
    })(i);
    var winner = null, ok = 0, no = 0;
    jobs.forEach(function (p) {
      p.then(function (r) {
        var good = r.status === 202, d = r.data || {};
        if (good) { winner = { id: d.id, token: d.customer_token, at: performance.now() }; ok++; } else no++;
        var tr = document.createElement('tr'); tr.className = good ? 'ok' : 'warn';
        tr.innerHTML = '<td>' + esc(r.body.customer_name) + '</td><td>' + r.status + '</td><td>' +
          (good ? '✅ 선점 성공 → 예약 #' + d.id + ' ' + esc(d.status) : '⛔ ' + esc(REASON[d.code] || d.detail || d.code || '거절')) +
          '</td><td>' + r.ms.toFixed(0) + '</td><td>' + esc(r.h.get('X-Served-By') || '-') + '</td>';
        tbody.appendChild(tr);
      });
    });
    await Promise.all(jobs);
    tl.innerHTML = '<div class="lvsum ' + (ok === 1 ? 'ok' : 'bad') + '">성공 ' + ok + '건 · 거절 ' + no + '건 · 중복 예약 ' + (ok > 1 ? ok - 1 : 0) + '건</div>';
    if (!winner) return;
    var last = null, start = performance.now();
    while (performance.now() - start < 30000) {
      var r = await api('/api/reservations/' + winner.id, { customer: winner.token });
      var st = (r.data || {}).status;
      if (st !== last) {
        var sec = ((performance.now() - t0) / 1000).toFixed(2);
        var label = st === 'LOCKED' ? '🔒 LOCKED · DynamoDB 선점 + RDS 임시 확보, SQS 대기' : st === 'CONFIRMED' ? '✅ CONFIRMED · Lambda booking_worker가 확정, SNS 문자 발행' : st;
        tl.insertAdjacentHTML('beforeend', '<div class="step ' + (st === 'CONFIRMED' ? 'ok' : 'warn') + '"><b>+' + sec + 's</b> ' + esc(label) + '</div>');
        last = st;
      }
      if (st === 'CONFIRMED' || st === 'CANCELLED') break;
      await sleep(200);
    }
  }

  async function sceneOcr(out) {
    var lg = await api('/api/customer/login', { method: 'POST', body: { phone: CFG.PHONE, pin: CFG.PIN || '1234' } });
    if (!lg.ok) throw new Error('시연 고객 로그인 실패: ' + ((lg.data || {}).detail || lg.status));
    var ctok = lg.data.token;
    var labels = ['업로드 허가 URL 발급 (API 서버 → S3 Presigned POST)', '브라우저 → Amazon S3 직접 업로드', 'S3 이벤트 → λ score_ocr_worker → Rekognition', '점수 RDS 저장 + SNS 문자'];
    var st = ['run', 'wait', 'wait', 'wait'];
    var render = function (extra) {
      out.innerHTML = '<ol class="steps">' + labels.map(function (l, i) { return '<li class="' + st[i] + '">' + esc(l) + '</li>'; }).join('') + '</ol>' + (extra || '');
    };
    render();
    var t0 = performance.now();
    var blob = await (await fetch('assets/img/sample_scorecard.png')).blob();
    var res = await api('/api/scorecards/upload-url', { method: 'POST', customer: ctok, body: { reservation_id: null, filename: 'sample_scorecard.png', content_type: 'image/png', size: blob.size } });
    if (!res.ok) throw new Error('업로드 URL 발급 실패: ' + ((res.data || {}).detail || res.status));
    st = ['done', 'run', 'wait', 'wait']; render();
    var fd = new FormData();
    Object.keys(res.data.upload.fields || {}).forEach(function (k) { fd.append(k, res.data.upload.fields[k]); });
    fd.append('file', blob, 'sample_scorecard.png');
    var u = res.data.upload.url, up = await fetch(u, { method: 'POST', body: fd });
    if (!up.ok) throw new Error('S3 업로드 실패 (HTTP ' + up.status + ')');
    st = ['done', 'done', 'run', 'wait']; render('<p class="muted">S3: ' + esc(u.replace(/^https?:\/\//, '').split('/')[0]) + '</p>');
    var id = res.data.scorecard.id;
    for (var i = 0; i < 90; i++) {
      await sleep(1000);
      var s = (await api('/api/scorecards/' + id, { customer: ctok })).data || {};
      if (['UPLOADING', 'PROCESSING'].indexOf(s.ocr_status) < 0) {
        var p = s.parsed || {}, holes = p.holes || [], failed = s.ocr_status === 'FAILED';
        st = ['done', 'done', failed ? 'fail' : 'done', failed ? 'wait' : 'done'];
        var grid = holes.length ? '<div class="holes">' + holes.map(function (h) { return '<div><small>' + h.hole + '</small>' + h.score + '</div>'; }).join('') + '</div>' : '';
        render('<div class="lvsum ' + (failed ? 'bad' : 'ok') + '">' + (failed ? '인식 실패' : '총 <b>' + s.total_score + '</b>타') +
          ' · 엔진 ' + esc(p.engine || '-') + ' · ' + ((performance.now() - t0) / 1000).toFixed(1) + '초</div>' + grid);
        return;
      }
    }
    throw new Error('OCR 대기 시간 초과');
  }

  async function sceneDlq(out) {
    var tt = await pickTee();
    var phone = '010-7999-' + String(Date.now() % 10000).padStart(4, '0');
    var r = await api('/api/reservations', { method: 'POST', body: { tee_time_id: tt.id, customer_name: 'DLQ-TEST', phone: phone, pin: '1234', players: 4 } });
    if (r.status !== 202) throw new Error('예약 요청 실패: ' + ((r.data || {}).detail || r.status));
    var id = r.data.id, t0 = performance.now();
    var sys0 = await api('/api/admin/system'), dlq0 = dlqCount(sys0.data);
    out.innerHTML = '<div class="kv">예약 #' + id + ' (예약자 DLQ-TEST) · 티타임 ' + esc(tt.tee_off) + '</div><div class="timeline"></div>';
    var tl = out.querySelector('.timeline');
    tl.innerHTML = '<div class="step warn"><b>+0.0s</b> 🔒 LOCKED · SQS에 확정 요청 발행</div>';
    var marks = [[3, '1번째 시도: λ booking_worker 실패 (장애 주입)'], [23, '20초 뒤 SQS가 다시 전달 → 2번째 실패'], [43, '3번째 실패 → 최대 수신 횟수 초과']];
    var shown = 0;
    while (performance.now() - t0 < 120000) {
      var sec = (performance.now() - t0) / 1000;
      while (shown < marks.length && sec >= marks[shown][0]) {
        tl.insertAdjacentHTML('beforeend', '<div class="step bad"><b>+' + marks[shown][0] + 's 무렵</b> ' + marks[shown][1] + '</div>'); shown++;
      }
      var s = await api('/api/admin/system'), n = dlqCount(s.data);
      if (n !== null && dlq0 !== null && n > dlq0) {
        tl.insertAdjacentHTML('beforeend', '<div class="step bad"><b>+' + sec.toFixed(0) + 's</b> 🟥 DLQ 격리 확인 (DLQ ' + dlq0 + ' → ' + n + '건) · 티타임은 5분 뒤 배치가 반환</div>');
        return;
      }
      await sleep(3000);
    }
    tl.insertAdjacentHTML('beforeend', '<div class="step warn">2분 안에 DLQ 증가를 못 봤습니다. 흐름 창의 빨간 줄을 확인하세요.</div>');
  }
  function dlqCount(sys) {
    var q = (sys || {}).queue || {};
    return typeof q.dlq === 'number' ? q.dlq : (q.dlq && typeof q.dlq.messages === 'number' ? q.dlq.messages : null);
  }

  async function sceneBatch(out) {
    var r = await api('/api/admin/batch/all', { method: 'POST', body: {} });
    if (!r.ok) throw new Error('배치 실행 실패: ' + ((r.data || {}).detail || r.status));
    var names = { open_tee_times: '정기 티타임 오픈', remind_tomorrow: '전날 리마인드 문자 (SNS)', auto_no_show: '자동 노쇼 처리', release_holds: '만료 선점 반환' };
    var keys = { created: '새 티타임', sent: '문자', no_show: '노쇼', released: '반환' };
    out.innerHTML = '<div class="lvsum ok">배치 4종 완료 · ' + r.ms.toFixed(0) + ' ms</div>' + ((r.data || {}).results || []).map(function (x) {
      var vals = Object.keys(keys).filter(function (k) { return k in x; }).map(function (k) { return keys[k] + ' <b>' + x[k] + '</b>건'; }).join(' · ');
      return '<div class="row ok"><b>' + esc(names[x.task] || x.task) + '</b><span class="by">' + (vals || '완료') + '</span></div>';
    }).join('');
  }

  var SCENES = { cache: sceneCache, race: sceneRace, ocr: sceneOcr, dlq: sceneDlq, batch: sceneBatch };

  document.addEventListener('click', async function (e) {
    var b = e.target.closest('[data-act]');
    if (!b || !LIVE) return;
    var sl = b.closest('.slide'), out = sl.querySelector('[data-out="' + b.dataset.act + '"]') || sl.querySelector('.lv-out');
    b.disabled = true; b.classList.add('running');
    try {
      if (!TOKEN) await login();
      await SCENES[b.dataset.act](out);
    } catch (err) {
      out.insertAdjacentHTML('beforeend', '<div class="step bad">⚠ ' + esc(err.message) + '</div>');
    } finally { b.disabled = false; b.classList.remove('running'); b.blur(); }
  });

  document.addEventListener('click', async function (e) {
    if (!e.target.matches('[data-act-reset]') || !LIVE) return;
    try { if (!TOKEN) await login(); await api('/api/admin/cloud-events', { method: 'DELETE' }); e.target.textContent = '✓ 흐름 기록 비움'; } catch (err) { e.target.textContent = '실패: ' + err.message; }
  });

  document.addEventListener('slidechange', function (e) { onSlide(e.detail); });
  window.addEventListener('resize', function () { onSlide(document.querySelector('.slide.active')); });

  (async function init() {
    LIVE = await detect();
    document.body.classList.toggle('is-live', LIVE);
    if (!LIVE) { fallback(); return; }
    try { await login(); } catch (e) { console.warn(e); }
    cloud = document.createElement('iframe');
    cloud.id = 'live-cloud'; cloud.src = '/cloud.html'; cloud.title = '클라우드 흐름 창';
    deck.appendChild(cloud);
    var a = HEALTH.adapters || {};
    $all('[data-live-status]').forEach(function (el) {
      el.innerHTML = '<span class="dot"></span> 라이브 연결됨 · 서버 ' + esc((HEALTH.served_by || {}).label || HEALTH.instance || '-') +
        ' · 잠금 ' + esc(a.lock) + ' · 큐 ' + esc(a.queue) + ' · 캐시 ' + esc(a.cache) + ' · OCR ' + esc(a.ocr) +
        ' <button class="btn ghost" data-act-reset>흐름 기록 비우기</button>';
    });
    onSlide(document.querySelector('.slide.active'));
  })();
})();
