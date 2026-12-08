// 오인식 제보 받는 곳 (Cloudflare Worker + KV)
//
//   POST /report          제보 저장 (exe·웹). 비밀 키 없음 → 크기·형식 검사, IP(해시)별·하루 총량 제한
//   GET  /admin           J 확인 페이지 (관리 토큰을 넣어야 목록이 보임)
//   GET  /api/list        제보 목록 (최신 먼저)            ┐
//   GET  /api/get?id=     제보 한 건 (그림 포함)            │ Authorization: Bearer <ADMIN_TOKEN>
//   POST /api/status      {id, st, memo} 상태·메모 바꾸기   │
//   POST /api/delete      {id}                              ┘
//
// KV 무료: 하루 쓰기 1,000번, 저장 1GB. 제보 한 건 = 쓰기 2번 (제보 + 그날 횟수표).
import ADMIN_HTML from './admin.html';

const MAX_BODY = 4 * 1024 * 1024;  // 보내는 JSON 최대 (그림 base64 포함)
const MAX_NOTE = 1000;
const STATUSES = ['new', 'checking', 'fixed', 'wontfix'];

function json(data, status = 200, headers = {}) {
  return new Response(JSON.stringify(data), {
    status, headers: { 'Content-Type': 'application/json; charset=utf-8', ...headers },
  });
}

function cors(request, env) {
  const origin = request.headers.get('Origin');
  if (!origin) return {};
  const allowed = (env.ALLOWED_ORIGINS || '').split(',').map((s) => s.trim()).filter(Boolean);
  const local = /^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/.test(origin);
  if (!allowed.includes(origin) && !local) return null;
  return {
    'Access-Control-Allow-Origin': origin,
    'Access-Control-Allow-Methods': 'POST, OPTIONS',
    'Access-Control-Allow-Headers': 'Content-Type',
    'Access-Control-Max-Age': '86400',
    Vary: 'Origin',
  };
}

async function sha(text) {
  const d = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
  return [...new Uint8Array(d)].map((b) => b.toString(16).padStart(2, '0')).join('');
}

// 최신 제보가 KV 목록 앞에 오도록: 키 = r:<(10^13 - 시각) 13자리>-<무작위>
function newId(now) {
  const inv = String(1e13 - now).padStart(13, '0');
  const rnd = [...crypto.getRandomValues(new Uint8Array(4))].map((b) => b.toString(16).padStart(2, '0')).join('');
  return `r:${inv}-${rnd}`;
}

function bad(msg, h, status = 400) { return json({ ok: false, error: msg }, status, h); }

function validate(d) {
  if (!d || typeof d !== 'object' || d.v !== 1) return '형식이 맞지 않습니다.';
  if (typeof d.image !== 'string' || d.image.length < 100 || !/^[A-Za-z0-9+/=]+$/.test(d.image.slice(0, 2000))) return '문제 그림이 없습니다.';
  if (!d.image.startsWith('iVBORw0KGgo')) return '문제 그림이 PNG 가 아닙니다.';
  if (d.note != null && (typeof d.note !== 'string' || d.note.length > MAX_NOTE)) return '설명이 너무 깁니다.';
  if (typeof d.label !== 'string' || d.label.length > 50) return '문제 이름이 맞지 않습니다.';
  if (d.result != null && !Array.isArray(d.result)) return '인식 결과 형식이 맞지 않습니다.';
  if (d.regions != null && !Array.isArray(d.regions)) return '영역 형식이 맞지 않습니다.';
  return null;
}

async function report(request, env, h) {
  const len = Number(request.headers.get('Content-Length') || 0);
  if (len > MAX_BODY) return bad('보낼 내용이 너무 큽니다.', h, 413);
  const text = await request.text();
  if (text.length > MAX_BODY) return bad('보낼 내용이 너무 큽니다.', h, 413);
  let d;
  try { d = JSON.parse(text); } catch (e) { return bad('형식이 맞지 않습니다.', h); }
  const err = validate(d);
  if (err) return bad(err, h);

  // 횟수 제한: 그날 횟수표 하나 (KV 쓰기를 아끼려고 IP 별 횟수도 같은 키에). IP 는 해시 앞 16자만 저장
  const now = Date.now();
  const day = new Date(now).toISOString().slice(0, 10);
  const ip = request.headers.get('CF-Connecting-IP') || 'unknown';
  const who = (await sha(`${day}|${ip}|${env.ADMIN_TOKEN || ''}`)).slice(0, 16);
  const ckey = `c:${day}`;
  const cnt = (await env.REPORTS.get(ckey, 'json')) || { total: 0, ip: {} };
  if (cnt.total >= Number(env.TOTAL_PER_DAY || 400)) return bad('오늘은 제보를 더 받을 수 없습니다. 내일 다시 보내 주세요.', h, 429);
  if ((cnt.ip[who] || 0) >= Number(env.PER_IP_PER_DAY || 30)) return bad('오늘 보낼 수 있는 제보 수를 넘었습니다. 내일 다시 보내 주세요.', h, 429);

  const id = newId(now);
  const meta = {
    t: now, label: String(d.label).slice(0, 50), app: String(d.app || '').slice(0, 20),
    src: d.source === 'web' ? 'web' : 'exe', note: String(d.note || '').slice(0, 200), st: 'new', memo: '',
  };
  const rec = { ...d, id, received: new Date(now).toISOString(), who, st: 'new', memo: '' };
  await env.REPORTS.put(id, JSON.stringify(rec), { metadata: meta });
  cnt.total += 1;
  cnt.ip[who] = (cnt.ip[who] || 0) + 1;
  try {
    await env.REPORTS.put(ckey, JSON.stringify(cnt), { expirationTtl: 3 * 86400 });
  } catch (e) { /* 같은 키 1초 1번 제한에 걸려도 제보는 저장됨 */ }
  return json({ ok: true, id }, 200, h);
}

function authed(request, env) {
  const tok = env.ADMIN_TOKEN;
  const got = (request.headers.get('Authorization') || '').replace(/^Bearer\s+/i, '');
  if (!tok || got.length !== tok.length) return false;
  let diff = 0;
  for (let i = 0; i < tok.length; i++) diff |= tok.charCodeAt(i) ^ got.charCodeAt(i);
  return diff === 0;
}

async function admin(request, env, url) {
  if (!authed(request, env)) return json({ ok: false, error: '관리 토큰이 맞지 않습니다.' }, 401);
  const p = url.pathname;
  if (p === '/api/list' && request.method === 'GET') {
    const r = await env.REPORTS.list({ prefix: 'r:', limit: 200, cursor: url.searchParams.get('cursor') || undefined });
    return json({ ok: true, items: r.keys.map((k) => ({ id: k.name, ...k.metadata })), cursor: r.list_complete ? null : r.cursor });
  }
  if (p === '/api/get' && request.method === 'GET') {
    const id = url.searchParams.get('id') || '';
    const v = id.startsWith('r:') ? await env.REPORTS.get(id) : null;
    if (!v) return json({ ok: false, error: '없는 제보입니다.' }, 404);
    return new Response(v, { headers: { 'Content-Type': 'application/json; charset=utf-8' } });
  }
  if (request.method === 'POST' && (p === '/api/status' || p === '/api/delete')) {
    let b;
    try { b = await request.json(); } catch (e) { return json({ ok: false, error: '형식' }, 400); }
    const id = String(b.id || '');
    if (!id.startsWith('r:')) return json({ ok: false, error: '없는 제보입니다.' }, 404);
    if (p === '/api/delete') { await env.REPORTS.delete(id); return json({ ok: true }); }
    const got = await env.REPORTS.getWithMetadata(id);
    if (!got.value) return json({ ok: false, error: '없는 제보입니다.' }, 404);
    const rec = JSON.parse(got.value);
    const meta = got.metadata || {};
    if (b.st != null) { if (!STATUSES.includes(b.st)) return json({ ok: false, error: '상태' }, 400); rec.st = meta.st = b.st; }
    if (b.memo != null) { rec.memo = String(b.memo).slice(0, 2000); meta.memo = rec.memo.slice(0, 300); }
    await env.REPORTS.put(id, JSON.stringify(rec), { metadata: meta });
    return json({ ok: true, item: { id, ...meta } });
  }
  return json({ ok: false, error: '없는 주소' }, 404);
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === '/report') {
      const h = cors(request, env);
      if (h === null) return bad('허용되지 않은 곳입니다.', {}, 403);
      if (request.method === 'OPTIONS') return new Response(null, { status: 204, headers: h });
      if (request.method !== 'POST') return bad('POST 로 보내 주세요.', h, 405);
      return report(request, env, h);
    }
    if (url.pathname === '/admin' || url.pathname === '/') {
      return new Response(ADMIN_HTML, {
        headers: {
          'Content-Type': 'text/html; charset=utf-8',
          'Content-Security-Policy': "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'",
          'X-Frame-Options': 'DENY',
        },
      });
    }
    if (url.pathname.startsWith('/api/')) return admin(request, env, url);
    return new Response('not found', { status: 404 });
  },
};
