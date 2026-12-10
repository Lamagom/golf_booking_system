// 공통 유틸: API 호출, 토스트, 포맷, 상태 배지
const STATUS_LABEL = {
  AVAILABLE: "예약 가능", LOCKED: "처리 중", CONFIRMED: "예약 확정", CHECKED_IN: "내장(체크인)",
  COMPLETED: "라운드 완료", NO_SHOW: "노쇼", CANCELLED: "취소",
};

// 직원 로그인 토큰 (운영시스템·태블릿 POS). 탭을 닫으면 로그아웃
const AUTH = {
  get token() { return sessionStorage.getItem("staff_token"); },
  get staff() { try { return JSON.parse(sessionStorage.getItem("staff") || "null"); } catch { return null; } },
  save(r) { sessionStorage.setItem("staff_token", r.token); sessionStorage.setItem("staff", JSON.stringify(r.staff)); },
  clear() { sessionStorage.removeItem("staff_token"); sessionStorage.removeItem("staff"); },
  onExpired: null,   // 401 처리 콜백 (화면에서 로그인 창 표시)
};

// 고객 로그인 토큰 (휴대폰 번호 + 예약 비밀번호 → 60분). 예약 조회·취소·대기·스코어카드에 사용
const CUSTOMER = {
  get token() { return sessionStorage.getItem("customer_token"); },
  get info() { try { return JSON.parse(sessionStorage.getItem("customer") || "null"); } catch { return null; } },
  save(token, info) { sessionStorage.setItem("customer_token", token); if (info) sessionStorage.setItem("customer", JSON.stringify(info)); },
  clear() { sessionStorage.removeItem("customer_token"); sessionStorage.removeItem("customer"); },
  onExpired: null,
};
const CUSTOMER_PATHS = ["/api/reservations", "/api/waitlist", "/api/scorecards"];

async function api(path, options = {}) {
  const opts = { ...options, headers: { ...(options.headers || {}) } };
  if (path.startsWith("/api/admin/") && AUTH.token) opts.headers.Authorization = `Bearer ${AUTH.token}`;
  if (CUSTOMER_PATHS.some(p => path.startsWith(p)) && CUSTOMER.token && !opts.noCustomer) opts.headers["X-Customer-Token"] = CUSTOMER.token;
  if (opts.body && !(opts.body instanceof FormData) && typeof opts.body !== "string") {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(opts.body);
  }
  const res = await fetch((window.API_BASE || "") + path, opts);
  const served = res.headers.get("X-Served-By");
  if (served) {   // ALB 뒤 여러 서버(AZ 2개) 중 어느 서버가 처리했는지 표시
    window.LAST_SERVED = served;
    const el = document.getElementById("served-by");
    if (el) el.textContent = `서버 ${served}`;
  }
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    if (data && data.detail) {
      msg = typeof data.detail === "string" ? data.detail
        : Array.isArray(data.detail) ? data.detail.map(d => `${(d.loc || []).slice(-1)[0]}: ${d.msg}`).join(", ")
        : JSON.stringify(data.detail);
    }
    const err = new Error(msg);
    err.status = res.status;
    err.code = data && data.code;
    if (err.code === "CUSTOMER_AUTH" && CUSTOMER.onExpired) CUSTOMER.onExpired(msg);
    if (res.status === 401 && path.startsWith("/api/admin/") && !path.endsWith("/login") && AUTH.onExpired) AUTH.onExpired(msg);
    throw err;
  }
  return data;
}

function toast(msg, type = "info") {
  let box = document.getElementById("toast-box");
  if (!box) {
    box = document.createElement("div");
    box.id = "toast-box";
    document.body.appendChild(box);
  }
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), 4000);
}

const won = n => Number(n || 0).toLocaleString("ko-KR") + "원";
const manwon = n => (Number(n || 0) / 10000).toLocaleString("ko-KR", { maximumFractionDigits: 1 }) + "만원";

function localDate(offsetDays = 0) {
  const d = new Date();
  d.setDate(d.getDate() + offsetDays);
  const p = x => String(x).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

const badge = status => `<span class="badge s-${status}">${STATUS_LABEL[status] || status}</span>`;
const dayLabel = iso => {
  const d = new Date(iso + "T00:00:00");
  return `${iso} (${"일월화수목금토"[d.getDay()]})`;
};

// 응답 헤더까지 필요할 때 (캐시 HIT/MISS, 응답 시간 표시)
async function apiWithMeta(path) {
  const started = performance.now();
  const res = await fetch((window.API_BASE || "") + path);
  const data = await res.json();
  if (!res.ok) throw new Error(data && data.detail ? data.detail : `HTTP ${res.status}`);
  return { data, cache: res.headers.get("X-Cache"), serverMs: res.headers.get("X-Response-Time-ms"),
           totalMs: Math.round(performance.now() - started) };
}

// 절대 URL(S3 Presigned)과 상대 URL(로컬)을 모두 처리
const absUrl = u => !u ? "" : (/^https?:\/\//.test(u) ? u : (window.API_BASE || "") + u);
const sleep = ms => new Promise(r => setTimeout(r, ms));

// 파이프라인 단계 표시: steps = [[라벨, 상태(done|run|wait|fail)], ...]
function pipelineHtml(steps) {
  const icon = { done: "✅", run: "⏳", wait: "▫️", fail: "❌" };
  return `<ol class="pipeline">${steps.map(([l, s]) => `<li class="p-${s}">${icon[s]} ${l}</li>`).join("")}</ol>`;
}
