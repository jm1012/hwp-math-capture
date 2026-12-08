// 화면: 모델 준비 → PDF 변환 → 결과 내려받기 → 문제 확인(원본과 결과 나란히, 다시 읽기, 영역 다시 잡기·나누기)
import { Engine } from './engine.js';

const $ = (id) => document.getElementById(id);
const eng = new Engine();
let jobs = [];        // PDF 마다 { id, file, state: wait|run|done|fail|stop, rep, hwpx: {name, bytes}, msg }
let nextJob = 1;
let reviewJob = null; // 문제 확인 중인 작업
let probs = [];       // 문제 목록
let cur = null;       // 지금 보는 문제 (problem 결과)
let cand = null;      // 다시 읽은 후보
let busy = false;
let rr = null;        // 다시 읽는 중: { k, t0, f, text, what, timer }
let showRegions = (() => { try { return localStorage.getItem('showRegions') === '1'; } catch { return false; } })(); // AI 영역 보기

function bar(el, frac) { el.hidden = false; el.firstElementChild.style.width = `${Math.round(Math.max(0, Math.min(1, frac)) * 100)}%`; }
function mb(n) { return n < 1048576 ? Math.max(1, Math.round(n / 1024)) + 'KB' : (n / 1048576).toFixed(0) + 'MB'; }
function say(el, text, cls = '') { el.textContent = text; el.className = (el.className.replace(/\b(err|ok)\b/g, '').trim() + ' ' + cls).trim(); }
function download(name, bytes) {
  const url = URL.createObjectURL(new Blob([bytes], { type: /\.zip$/i.test(name) ? 'application/zip' : 'application/hwp+zip' }));
  const a = document.createElement('a');
  a.href = url; a.download = name; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

// ---------------------------------------------------------------- 준비
async function boot() {
  const miss = Engine.check();
  if (miss.length) {
    say($('setup-msg'), `이 브라우저에서는 쓸 수 없습니다 (${miss.join(', ')} 없음). Chrome·Edge 최신판에서 열어 주세요. 처음 열 때는 페이지가 한 번 새로 고쳐질 수 있습니다.`, 'err');
    return;
  }
  const man = await eng.loadManifest();
  $('ver').textContent = man.version ? `v${man.version} 웹` : '웹';
  const saved = localStorageGet('ep');
  if (saved) $('opt-ep').value = saved;
  const miss2 = await eng.missingModels();
  if (miss2.length) {
    const total = miss2.reduce((s, f) => s + ((man.sizes || {})[f.key] || 0), 0);
    say($('setup-msg'), `처음 한 번 인식 모델${total ? `(${mb(total)})` : ''}을 받아 이 브라우저에 저장합니다. 받은 뒤에는 인터넷 없이도 변환할 수 있습니다.`);
    $('btn-download').hidden = false;
    $('btn-download').onclick = async () => {
      $('btn-download').disabled = true;
      try {
        await eng.download((got, tot, key) => {
          bar($('dl-bar'), tot ? got / tot : 0);
          say($('setup-msg'), `받는 중: ${key} (${mb(got)}${tot ? ' / ' + mb(tot) : ''})`);
        });
        $('btn-download').hidden = true;
        $('dl-bar').hidden = true;
        await startEngine();
      } catch (e) {
        say($('setup-msg'), `모델을 받지 못했습니다: ${e.message}`, 'err');
        $('btn-download').disabled = false;
      }
    };
  } else {
    await startEngine();
  }
}

function localStorageGet(k) { try { return localStorage.getItem('hwp-web-' + k); } catch (e) { return null; } }
function localStorageSet(k, v) { try { localStorage.setItem('hwp-web-' + k, v); } catch (e) { /* 무시 */ } }

async function startEngine() {
  say($('setup-msg'), '인식 엔진을 준비하는 중… (처음에는 1분쯤 걸릴 수 있음)');
  eng.onStatus = (t) => say($('setup-msg'), t + '…');
  try {
    const t0 = performance.now();
    const info = await eng.start({ ep: $('opt-ep').value });
    say($('setup-msg'), `준비 완료 (${((performance.now() - t0) / 1000).toFixed(0)}초)`, 'ok');
    $('env').textContent = `계산: ${info.webgpu ? 'WebGPU + CPU' : 'CPU (WASM)'}, CPU 스레드 ${info.threads}개` +
      (info.figures ? '' : ' · 그림 찾기 모델 없음');
    renderJobs();
  } catch (e) {
    say($('setup-msg'), `인식 엔진을 시작하지 못했습니다: ${e.message}`, 'err');
    console.error(e);
  }
}

// ---------------------------------------------------------------- 변환 (PDF 여러 개는 하나씩 차례로, 결과도 PDF 마다 따로)
const STATE = { wait: '대기', run: '변환 중', done: '완료', fail: '실패', stop: '멈춤' };

function addFiles(list) {
  const fs = [...(list || [])];
  const bad = fs.filter((f) => !/\.pdf$/i.test(f.name) && f.type !== 'application/pdf');
  for (const f of fs) if (!bad.includes(f)) jobs.push({ id: nextJob++, file: f, state: 'wait' });
  say($('cv-msg'), bad.length ? `PDF 가 아닌 파일 ${bad.length}개는 뺐습니다.` : '', bad.length ? 'err' : '');
  renderJobs();
}

function outName(job) {
  // 같은 이름 PDF 가 여럿이면 결과 이름이 겹치지 않게 (2), (3) …
  const base = job.file.name.replace(/\.pdf$/i, '');
  const same = jobs.filter((j) => j.file.name.replace(/\.pdf$/i, '') === base);
  const n = same.indexOf(job);
  return (n > 0 ? `${base} (${n + 1})` : base) + '.hwpx';
}

function renderJobs() {
  const waiting = jobs.filter((j) => j.state === 'wait').length;
  $('file-name').textContent = jobs.length ? `PDF ${jobs.length}개${waiting ? ` (변환할 것 ${waiting}개)` : ''} · 더 놓으면 뒤에 붙습니다` : '아직 고른 파일 없음 · 여러 개를 한꺼번에 놓아도 됩니다';
  const ul = $('jobs');
  ul.innerHTML = '';
  for (const j of jobs) {
    const li = document.createElement('li');
    li.className = 'job ' + j.state;
    const name = document.createElement('span');
    name.className = 'jname';
    name.textContent = `${j.file.name} (${mb(j.file.size)})`;
    const st = document.createElement('span');
    st.className = 'jstate';
    st.textContent = STATE[j.state] + (j.msg ? ' · ' + j.msg : '');
    li.append(name, st);
    const btns = document.createElement('span');
    btns.className = 'jbtns';
    const mk = (t, f, cls) => { const b = document.createElement('button'); b.textContent = t; b.onclick = f; if (cls) b.className = cls; btns.appendChild(b); return b; };
    if (j.state === 'done') {
      mk('문제 확인', () => openReview(j)).disabled = busy;
    }
    if (j.state !== 'run' && !busy) mk('빼기', () => { jobs = jobs.filter((x) => x !== j); if (reviewJob === j) { $('review').hidden = true; reviewJob = null; } renderJobs(); });
    li.appendChild(btns);
    if (j.rep && j.state === 'done') {
      const rp = document.createElement('pre');
      rp.className = 'jrep small muted';
      rp.textContent = j.rep.text;
      li.appendChild(rp);
    }
    ul.appendChild(li);
  }
  renderOuts();
  $('btn-convert').disabled = !eng.ready || busy || !waiting;
  $('btn-convert').textContent = waiting > 1 ? `PDF ${waiting}개 한글 파일로 변환` : '한글 파일로 변환';
}

// 한글 서식과 내려받기: 변환한 파일 그대로(한글 파일), 고친 내용 + 지금 서식으로 다시 만든 파일(수정 한글 파일)
function editName(name) { return name.replace(/\.hwpx$/i, '') + '_수정.hwpx'; }
function renderOuts() {
  const done = jobs.filter((j) => j.state === 'done');
  const ul = $('outs');
  ul.innerHTML = '';
  for (const j of done) {
    const li = document.createElement('li');
    li.className = 'job done';
    const name = document.createElement('span');
    name.className = 'jname';
    name.textContent = j.hwpx.name;
    const st = document.createElement('span');
    st.className = 'jstate';
    st.textContent = j.edited ? '고친 문제 있음' : '';
    const btns = document.createElement('span');
    btns.className = 'jbtns';
    const mk = (t, f, cls) => { const b = document.createElement('button'); b.textContent = t; b.onclick = f; if (cls) b.className = cls; btns.appendChild(b); return b; };
    mk('한글 파일 (.hwpx)', () => download(j.hwpx.name, j.hwpx.bytes), 'primary');
    mk('수정 한글 파일 (.hwpx)', () => rebuildJob(j)).disabled = busy;
    li.append(name, st, btns);
    ul.appendChild(li);
  }
  $('outs-empty').hidden = done.length > 0;
  $('btn-zip').hidden = done.length < 2;
}

async function rebuildJob(j) {
  if (busy) return;
  busy = true;
  renderJobs();
  try {
    const other = reviewJob && reviewJob !== j;
    if (other && cand) { eng.call('drop', { k: cand.k }); cand = null; renderMain(); } // 다른 PDF 를 다시 만들면 확인 중 후보는 버림
    if (reviewJob !== j) await eng.call('useJob', { job: j.id });
    say($('out-msg'), `${j.hwpx.name} 다시 만드는 중…`);
    const r = await eng.call('rebuild', { fmt, out: editName(j.hwpx.name) });
    if (other) await eng.call('useJob', { job: reviewJob.id });
    else if (reviewJob !== j) await eng.call('useJob', { job: j.id });
    download(editName(j.hwpx.name), r.hwpx);
    say($('out-msg'), `수정 한글 파일을 만들었습니다 (문단 ${r.counts.paragraphs || 0}개, 수식 ${r.counts.equations || 0}개). 내려받은 파일을 한글에서 여세요.`, 'ok');
  } catch (e) {
    say($('out-msg'), `만들지 못했습니다: ${e.message}`, 'err');
  } finally {
    busy = false;
    renderJobs();
  }
}

$('file').onchange = () => { addFiles($('file').files); $('file').value = ''; };
const drop = $('drop');
['dragenter', 'dragover'].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add('over'); }));
['dragleave', 'drop'].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.remove('over'); }));
// 창 아무 데나 놓아도 받음 (브라우저가 PDF 를 열어 버리지 않게)
window.addEventListener('dragover', (e) => e.preventDefault());
window.addEventListener('drop', (e) => { e.preventDefault(); if (e.dataTransfer?.files?.length) addFiles(e.dataTransfer.files); });

let stopAll = false;
$('btn-convert').onclick = async () => {
  if (busy) return;
  const todo = jobs.filter((j) => j.state === 'wait');
  if (!todo.length) return;
  busy = true;
  stopAll = false;
  $('btn-cancel').hidden = false;
  const opts = { pages: $('opt-pages').value.trim(), figures: $('opt-figures').checked, letters_unify: $('opt-letters').checked,
    handwriting: $('opt-hw').checked };
  if (!fmtIsDefault(fmt)) opts.fmt = fmt;
  const tAll = performance.now();
  for (const [n, j] of todo.entries()) {
    if (stopAll) break;
    j.state = 'run'; j.msg = '';
    renderJobs();
    const head = todo.length > 1 ? `(${n + 1}/${todo.length}) ${j.file.name} · ` : '';
    const t0 = performance.now();
    eng.onProgress = (p) => {
      bar($('cv-bar'), p.total ? p.done / p.total : 0);
      const el = (performance.now() - t0) / 1000;
      const left = p.done > 0 ? el * (p.total - p.done) / p.done : 0;
      say($('cv-msg'), `${head}${p.text} · ${el.toFixed(0)}초${left > 5 && p.done > p.total * 0.3 ? ` (남은 시간 약 ${Math.ceil(left / 60)}분)` : ''}`);
    };
    try {
      const bytes = await j.file.arrayBuffer();
      const rep = await eng.call('convert', { job: j.id, name: j.file.name, out: outName(j), bytes, opts }, [bytes]);
      j.rep = rep;
      j.hwpx = { name: outName(j), bytes: rep.hwpx };
      j.state = 'done';
      j.msg = `${((performance.now() - t0) / 1000).toFixed(0)}초`;
    } catch (e) {
      const m = String(e.message || e);
      if (/Cancelled/.test(m)) { j.state = 'stop'; j.msg = ''; stopAll = true; } else {
        j.state = 'fail';
        j.msg = m.split('\n').filter(Boolean).slice(-1)[0];
        console.error(m);
      }
    }
    renderJobs();
  }
  for (const j of jobs) if (j.state === 'stop') j.state = 'wait';
  busy = false;
  $('btn-cancel').hidden = true;
  bar($('cv-bar'), 1);
  const ok = todo.filter((j) => j.state === 'done').length;
  say($('cv-msg'), stopAll ? `멈췄습니다 (${ok}개 완료). 남은 PDF 는 [변환]을 다시 누르면 이어서 합니다.`
    : `${ok}/${todo.length}개 완료 (${((performance.now() - tAll) / 1000).toFixed(0)}초)`, stopAll ? '' : (ok === todo.length ? 'ok' : 'err'));
  renderJobs();
};
$('btn-cancel').onclick = () => { stopAll = true; eng.cancel(); say($('cv-msg'), '멈추는 중… (지금 문제를 마치면 멈춤)'); };
$('btn-zip').onclick = async () => {
  const done = jobs.filter((j) => j.state === 'done');
  const r = await eng.call('zip', { files: done.map((j) => ({ job: j.id, name: j.hwpx.name })) });
  download('한글변환_' + done.length + '개.zip', r);
};

// ---------------------------------------------------------------- 문제 확인
async function openReview(j) {
  if (busy) return;
  if (cand) { eng.call('drop', { k: cand.k }); cand = null; }
  await eng.call('useJob', { job: j.id });
  reviewJob = j;
  cur = null;
  $('rv-file').textContent = j.file.name;
  $('review').hidden = false;
  probs = await eng.call('problems');
  fillList();
  $('review').scrollIntoView({ behavior: 'smooth' });
  const first = probs.find((p) => p.flags.length) || probs[0];
  if (first) select(first.k);
}
$('only-flag').onchange = fillList;

function fillList() {
  const ul = $('rv-list');
  ul.innerHTML = '';
  const only = $('only-flag').checked;
  for (const p of probs) {
    if (only && !p.flags.length && !(cur && cur.k === p.k)) continue;
    const li = document.createElement('li');
    li.dataset.k = p.k;
    li.setAttribute('role', 'option');
    li.innerHTML = `${p.flags.length ? '<span class="flag">⚠</span> ' : ''}${p.label}${p.edited ? ' <span class="ed">✓ 고침</span>' : ''}`;
    if (cur && cur.k === p.k) li.classList.add('sel');
    li.onclick = () => select(p.k);
    ul.appendChild(li);
  }
  const nf = probs.filter((p) => p.flags.length).length;
  $('rv-summary').textContent = `문제 ${probs.length}개 중 확인할 문제 ${nf}개. ⚠ 는 결과 모양만 보고 찾은 것이라, 표시가 없어도 틀린 곳이 있을 수 있습니다.`;
  updateNav();
}

function visibleKs() { return [...$('rv-list').children].map((li) => Number(li.dataset.k)); }
function step(d) {
  if (!cur) return;
  const ks = visibleKs();
  const i = ks.indexOf(cur.k);
  const k = ks[i + d];
  if (k !== undefined) select(k);
}
function updateNav() {
  const ks = visibleKs();
  const i = cur ? ks.indexOf(cur.k) : -1;
  $('rv-prev').disabled = busy || i <= 0;
  $('rv-next').disabled = busy || i < 0 || i >= ks.length - 1;
  $('rv-pos').textContent = i >= 0 ? `${i + 1} / ${ks.length}` : '';
}
document.addEventListener('keydown', (e) => {
  if ($('review').hidden || $('dlg').open || $('rep').open || /INPUT|SELECT|TEXTAREA/.test(e.target.tagName)) return;
  if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') { e.preventDefault(); step(-1); }
  if (e.key === 'ArrowRight' || e.key === 'ArrowDown') { e.preventDefault(); step(1); }
});
$('rv-prev').onclick = () => step(-1);
$('rv-next').onclick = () => step(1);

async function select(k) {
  if (busy) return;
  if (cand) { eng.call('drop', { k: cand.k }); cand = null; }
  try {
    cur = await eng.call('problem', { k });
  } catch (e) {
    say($('rv-msg'), `이 문제를 열지 못했습니다: ${e.message.split('\n').filter(Boolean).pop()}`, 'err');
    return;
  }
  fillList();
  renderMain();
  $('rv-list').querySelector('li.sel')?.scrollIntoView({ block: 'nearest' });
}

// 인자 하나를 받는 명령 뒤에 중괄호 없이 또 다른 명령이 오면 ('\overrightarrow \mathbf{DP}') KaTeX 가 못 읽으므로 묶어 줌.
// 한글 수식으로 바꿀 때(latex2hwp)는 이 꼴도 읽으므로 화면 표시에만 씀.
const ARG1_NAMES = 'overrightarrow|overleftarrow|overline|underline|widehat|widetilde|vec|hat|bar|tilde|dot|ddot|check|breve|acute|grave|mathring|sqrt|boldsymbol|bm|mathbf|mathrm|mathit|mathsf|mathtt|mathcal|mathbb|mathfrak|textrm|textbf|operatorname';
const ARG1 = new RegExp(`\\\\(${ARG1_NAMES})\\s+(?=\\\\(?:${ARG1_NAMES})\\s*\\{)`, 'g');
function groupEnd(s, i) { // s[i] === '{' 일 때 짝 '}' 다음 자리
  for (let d = 0; i < s.length; i++) {
    if (s[i] === '\\') { i++; continue; }
    if (s[i] === '{') d++;
    else if (s[i] === '}' && --d === 0) return i + 1;
  }
  return -1;
}
function katexFix(latex) {
  let out = latex;
  for (let guard = 0; guard < 20; guard++) {
    ARG1.lastIndex = 0;
    const m = ARG1.exec(out);
    if (!m) break;
    const a = m.index + m[0].length; // 안쪽 명령 시작
    const cmd = /^\\[A-Za-z]+\s*/.exec(out.slice(a))[0];
    const e = groupEnd(out, a + cmd.length);
    if (e < 0) break;
    out = out.slice(0, m.index) + `\\${m[1]}{${out.slice(a, e)}}` + out.slice(e);
  }
  return out;
}

function mathHtml(latex, hwp) {
  const span = document.createElement('span');
  span.className = 'm' + (hwp == null ? ' bad' : '');
  span.title = hwp == null ? '한글 수식으로 못 바꿈: ' + latex : '한글 수식: ' + hwp;
  try { window.katex.render(katexFix(latex), span, { throwOnError: false, strict: 'ignore' }); } catch (e) { span.textContent = latex; }
  return span;
}

function resultNode(result) {
  const div = document.createElement('div');
  div.className = 'res';
  if (result == null) { div.textContent = '(시험 안내 상자 — 그대로 넣음)'; return div; }
  if (cur && cur.kind === 'notice') { const n = document.createElement('p'); n.className = 'muted small'; n.textContent = '시험 안내 상자 (인식하지 않고 글 그대로 넣음)'; div.appendChild(n); }
  let into = div;  // 조건 상자 안 문단은 테두리 상자(.condbox) 안에
  for (const para of result) {
    if (para.length === 1 && para[0][0] === 'box') {
      if (para[0][1] === 'begin') { into = document.createElement('div'); into.className = 'condbox'; into.title = '조건 상자 (한글 파일에 네모 테두리로 들어감)'; div.appendChild(into); }
      else into = div;
      continue;
    }
    const p = document.createElement('p');
    for (const seg of para) {
      if (seg[0] === 'text') p.appendChild(document.createTextNode(seg[1]));
      else if (seg[0] === 'math') p.appendChild(mathHtml(seg[1], seg[2]));
      else if (seg[0] === 'image') { const im = new Image(); im.src = 'data:image/png;base64,' + seg[1]; im.alt = '그림'; p.appendChild(im); }
    }
    into.appendChild(p);
  }
  return div;
}

function reasonNode(flags, showNone) {
  const p = document.createElement('p');
  p.className = 'reason' + (flags.length ? '' : ' none');
  p.textContent = flags.length ? '확인할 점: ' + flags.join(', ') : (showNone ? '의심되는 곳 없음' : '');
  if (flags.some((f) => f.startsWith('읽지 않은 곳'))) {
    p.textContent += ' — 원본 그림의 빨간 상자. [수식·글·그림 영역 나누기]에서 그 상자를 눌러 종류를 정하면 다시 읽습니다.';
  }
  return p;
}

// 원본 문제 그림 + 읽지 않은 곳(빨간 상자). AI 영역 보기를 켜면 수식·글·그림 영역도 겹쳐 보임
const REG_CLASS = { math: 'reg-math', words: 'reg-text', text: 'reg-text', image: 'reg-image' };
function cropNode(png, regions) {
  const box = document.createElement('div');
  box.className = 'cropbox';
  const img = new Image();
  img.className = 'crop'; img.alt = '원본 문제 그림';
  img.onload = () => {
    const W = img.naturalWidth, H = img.naturalHeight;
    const put = (r, cls, pad, title) => {
      const d = document.createElement('div');
      d.className = cls;
      if (title) d.title = title;
      const [x0, y0, x1, y1] = r.box;
      Object.assign(d.style, { left: `calc(${(x0 / W) * 100}% - ${pad}px)`, top: `calc(${(y0 / H) * 100}% - ${pad}px)`,
        width: `calc(${((x1 - x0) / W) * 100}% + ${2 * pad}px)`, height: `calc(${((y1 - y0) / H) * 100}% + ${2 * pad}px)` });
      box.appendChild(d);
    };
    if (showRegions) {
      const order = { words: 0, text: 0, image: 1, math: 2 };
      for (const r of (regions || []).filter((r) => r.kind in order).sort((a, b) => order[a.kind] - order[b.kind])) {
        put(r, 'reg ' + REG_CLASS[r.kind], 0, '');
      }
    }
    for (const r of regions || []) if (r.kind === 'unread') put(r, 'unread', 3, '읽지 않은 곳');
  };
  img.src = 'data:image/png;base64,' + png;
  box.appendChild(img);
  return box;
}

// 원본 제목 줄: [AI 영역 보기] 켜기/끄기 + 색 설명
function regionToggle() {
  const wrap = document.createElement('span');
  wrap.className = 'regtoggle';
  const lab = document.createElement('label');
  const cb = document.createElement('input');
  cb.type = 'checkbox'; cb.checked = showRegions;
  cb.onchange = () => {
    showRegions = cb.checked;
    try { localStorage.setItem('showRegions', showRegions ? '1' : '0'); } catch { /* 저장 못 해도 이번엔 적용 */ }
    renderMain();
  };
  lab.append(cb, ' AI 영역 보기');
  wrap.appendChild(lab);
  if (showRegions) {
    const lg = document.createElement('span');
    lg.className = 'legend';
    lg.innerHTML = '<i class="reg-math"></i>수식 <i class="reg-text"></i>글 <i class="reg-image"></i>그림 <i class="unread-key"></i>읽지 않은 곳';
    wrap.appendChild(lg);
  }
  return wrap;
}

// 필기 지우기를 켜고 변환한 경우: 지우기 전 그림과 바꿔 보기
let showOrig = false;
function origToggle() {
  const lab = document.createElement('label');
  lab.className = 'regtoggle';
  const cb = document.createElement('input');
  cb.type = 'checkbox'; cb.checked = showOrig;
  cb.onchange = async () => {
    showOrig = cb.checked;
    const c = cur;
    if (showOrig && c && !c.orig) {
      try { c.orig = await eng.call('original', { k: c.k }); } catch { c.orig = null; }
    }
    renderMain();
  };
  lab.append(cb, ' 필기 지우기 전 보기');
  return lab;
}

// 다시 읽는 중 표시
function rrNode() {
  const c = document.createElement('div');
  c.className = 'pane rr';
  c.setAttribute('role', 'status');
  c.innerHTML = '<div class="rr-head"><span class="spin" aria-hidden="true"></span><b>다시 읽는 중…</b> <span class="rr-text"></span></div><div class="bar"><div></div></div>';
  updateRR(c);
  return c;
}
function updateRR(el = document.querySelector('.pane.rr')) {
  if (!el || !rr) return;
  const sec = Math.floor((performance.now() - rr.t0) / 1000);
  el.querySelector('.rr-text').textContent = `${rr.what ? `(${rr.what}) ` : ''}${rr.text} · ${Math.round(rr.f * 100)}% · ${sec}초`;
  el.querySelector('.bar > div').style.width = `${Math.max(2, Math.round(rr.f * 100))}%`;
}

function renderMain() {
  updateNav();
  const m = $('rv-main');
  m.innerHTML = '';
  if (!cur) return;
  const cols = document.createElement('div');
  cols.className = 'cols';
  const a = document.createElement('div');
  a.className = 'pane';
  a.innerHTML = `<h3>원본 · ${cur.label}</h3>`;
  a.querySelector('h3').appendChild(regionToggle());
  if (cur.hw) a.querySelector('h3').appendChild(origToggle());
  const png = cur.hw && showOrig && cur.orig ? cur.orig : cur.crop;
  if (png) a.appendChild(cropNode(png, cur.regions));
  const b = document.createElement('div');
  b.className = 'pane';
  b.innerHTML = '<h3>인식 결과 <span class="hwpscript">(수식에 마우스를 올리면 한글 수식)</span></h3>';
  b.appendChild(reasonNode(cur.flags, false));
  b.appendChild(resultNode(cur.result));
  cols.append(a, b);
  m.appendChild(cols);
  if (cur.kind === 'notice') return;
  const tools = document.createElement('div');
  tools.className = 'tools';
  const mk = (t, f) => { const x = document.createElement('button'); x.textContent = t; x.onclick = f; x.disabled = busy; tools.appendChild(x); return x; };
  mk('문제 영역 다시 잡기…', pickBox);
  mk('수식·글·그림 영역 나누기…', editRegions);
  mk('오인식 제보하기…', openReport).classList.add('report');
  m.appendChild(tools);
  if (rr && rr.k === cur.k) m.appendChild(rrNode());
  if (cand && cand.k === cur.k) {
    const c = document.createElement('div');
    c.className = 'pane cand';
    c.innerHTML = `<h3>${cand.what}</h3>`;
    c.appendChild(reasonNode(cand.flags, true));
    c.appendChild(resultNode(cand.result));
    const row = document.createElement('div');
    row.className = 'tools';
    const ok = document.createElement('button'); ok.className = 'primary'; ok.textContent = '이 결과로 바꾸기';
    ok.onclick = accept;
    const no = document.createElement('button'); no.textContent = '버리기';
    no.onclick = () => { eng.call('drop', { k: cand.k }); cand = null; renderMain(); };
    row.append(ok, no);
    c.appendChild(row);
    m.appendChild(c);
  }
}

async function reread(opts, what) {
  if (!cur || busy) return;
  busy = true;
  const k = cur.k;
  rr = { k, t0: performance.now(), f: 0, text: '준비하는 중', what: opts.box ? '새 문제 영역' : opts.regions ? '정한 영역대로' : '' };
  eng.onProgress = (p) => { if (rr && p.what === 'reread') { rr.f = p.total ? p.done / p.total : 0; rr.text = p.text; updateRR(); } };
  rr.timer = setInterval(() => updateRR(), 250);
  if (cand) { eng.call('drop', { k: cand.k }); cand = null; }
  renderMain();
  document.querySelector('.pane.rr')?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  say($('rv-msg'), `${cur.label} 다시 읽는 중…`);
  try {
    const r = await eng.call('reread', { k, opts });
    r.what = what;
    if (cur && cur.k === k) { cand = r; say($('rv-msg'), '새 결과가 나왔습니다. 원본과 비교해 보세요.'); } else eng.call('drop', { k });
  } catch (e) {
    say($('rv-msg'), `다시 읽지 못했습니다: ${String(e.message).split('\n').filter(Boolean).slice(-1)[0]}`, 'err');
  } finally {
    clearInterval(rr.timer);
    rr = null;
    busy = false;
    renderMain();
  }
}

async function accept() {
  if (!cand) return;
  const k = cand.k;
  cur = await eng.call('accept', { k });
  cand = null;
  const p = probs.find((x) => x.k === k);
  if (p) { p.flags = cur.flags; p.edited = true; }
  if (reviewJob) { reviewJob.edited = true; renderOuts(); }
  fillList();
  renderMain();
  say($('rv-msg'), `${cur.label} 결과를 바꿨습니다. 다 고친 뒤 아래 [한글 서식과 내려받기]에서 [수정 한글 파일]을 누르세요.`, 'ok');
}

// ---------------------------------------------------------------- 오인식 제보
// 문제 그림 + AI 영역 + 인식 결과를 개발자 서버로 보냄 (보낼 내용은 app/report.py 가 만듦)
function openReport() {
  if (!cur) return;
  const k = cur.k, label = cur.label, dlg = $('rep');
  $('rep-title').textContent = `오인식 제보 — ${cur.label}`;
  $('rep-note').value = '';
  $('rep-agree').checked = false;
  $('rep-ok').disabled = true;
  say($('rep-msg'), '');
  $('rep-notice').textContent = '이 문제의 그림, AI 가 나눈 영역(수식·글·그림), 인식 결과, 프로그램 버전이 개발자에게 전송됩니다.';
  $('rep-agree').onchange = () => { $('rep-ok').disabled = !$('rep-agree').checked; };
  $('rep-cancel').onclick = () => dlg.close();
  $('rep-ok').onclick = async () => {
    $('rep-ok').disabled = true;
    say($('rep-msg'), '보내는 중…');
    try {
      const r = await eng.call('report', { k, note: $('rep-note').value });
      if (!r.url) throw new Error('제보 받는 곳이 아직 준비되지 않았습니다.');
      let res;
      try {
        res = await fetch(r.url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: r.body });
      } catch (e) { throw new Error('서버에 연결하지 못했습니다. 인터넷 연결을 확인해 주세요.'); }
      const j = await res.json().catch(() => ({}));
      if (!res.ok || !j.ok) throw new Error(j.error || `서버 오류 (${res.status})`);
      dlg.close();
      say($('rv-msg'), `${label} 오인식 제보를 보냈습니다. 고맙습니다! (제보 번호 ${String(j.id).slice(-6)})`, 'ok');
    } catch (e) {
      say($('rep-msg'), e.message.split('\n').filter(Boolean).pop(), 'err');
      $('rep-ok').disabled = !$('rep-agree').checked;
    }
  };
  dlg.showModal();
  // 안내 글은 app/report.py NOTICE 와 같게 (엔진이 준비돼 있으면 거기서 받음)
  eng.call('reportNotice').then((t) => { if (t) $('rep-notice').textContent = t; }).catch(() => {});
}

// ---------------------------------------------------------------- 영역 고르기 창
const KIND = { math: ['수식', 'var(--math)'], text: ['글', 'var(--text)'], image: ['그림', 'var(--image)'] };
const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v.slice(4, -1)).trim() || '#888';

function openDialog({ title, help, png, kinds, init, onOk, okText }) {
  const dlg = $('dlg'), cv = $('dlg-canvas'), ctx = cv.getContext('2d');
  $('dlg-title').textContent = title;
  $('dlg-help').textContent = help;
  $('dlg-ok').textContent = okText;
  const kb = $('dlg-kinds');
  kb.innerHTML = '';
  let mode = kinds ? 'image' : null;
  const st = init();
  if (kinds) {
    for (const [key, label] of [['math', '수식'], ['text', '글'], ['image', '그림'], ['erase', '지우기']]) {
      const b = document.createElement('button');
      b.textContent = label;
      b.style.color = key === 'erase' ? css('var(--warn)') : css(KIND[key][1]);
      b.onclick = () => { mode = key; [...kb.children].forEach((x) => x.classList.toggle('on', x === b)); };
      if (key === mode) b.classList.add('on');
      kb.appendChild(b);
    }
  }
  $('dlg-clear').hidden = !kinds;
  const img = new Image();
  img.onload = () => {
    const maxW = Math.min(window.innerWidth * 0.92, 1160), maxH = window.innerHeight * 0.7;
    const s = Math.min(2, maxW / img.width, kinds ? maxH / img.height : 99);
    cv.width = Math.round(img.width * s); cv.height = Math.round(img.height * s);
    st.s = s;
    draw();
  };
  img.src = 'data:image/png;base64,' + png;
  let drag = null;
  function draw(tmp) {
    ctx.clearRect(0, 0, cv.width, cv.height);
    ctx.drawImage(img, 0, 0, cv.width, cv.height);
    st.draw(ctx, st.s);
    if (tmp) {
      ctx.strokeStyle = kinds ? css(KIND[mode]?.[1] || 'var(--warn)') : '#d1242f';
      ctx.lineWidth = 2; ctx.setLineDash([]);
      ctx.strokeRect(tmp[0], tmp[1], tmp[2] - tmp[0], tmp[3] - tmp[1]);
    }
    $('dlg-info').textContent = st.info ? st.info() : '';
  }
  const pos = (e) => { const r = cv.getBoundingClientRect(); return [(e.clientX - r.left) * cv.width / r.width, (e.clientY - r.top) * cv.height / r.height]; };
  cv.onpointerdown = (e) => { drag = pos(e); cv.setPointerCapture(e.pointerId); };
  cv.onpointermove = (e) => { if (!drag || mode === 'erase') return; const p = pos(e); draw([Math.min(drag[0], p[0]), Math.min(drag[1], p[1]), Math.max(drag[0], p[0]), Math.max(drag[1], p[1])]); };
  cv.onpointerup = (e) => {
    if (!drag) return;
    const p = pos(e), d = drag; drag = null;
    st.up(d, p, mode);
    draw();
  };
  $('dlg-clear').onclick = () => { st.clear?.(); draw(); };
  $('dlg-cancel').onclick = () => dlg.close();
  $('dlg-ok').onclick = () => { const v = st.value(); if (v === undefined) return; dlg.close(); onOk(v); };
  dlg.showModal();
}

async function pickBox() {
  if (!cur || busy) return;
  const png = await eng.call('pageImage', { page: cur.page });
  const old = cur.box;
  openDialog({
    title: `문제 영역 다시 잡기 — ${cur.label}`,
    help: '쪽 그림에서 문제 영역을 마우스로 끌어서 잡으세요. 번호와 선지까지 넉넉하게 잡는 것이 좋습니다. 파란 상자가 지금 영역입니다.',
    png, okText: '이 영역으로 다시 읽기',
    init: () => ({
      box: null,
      draw(ctx, s) {
        ctx.setLineDash([6, 4]); ctx.lineWidth = 2; ctx.strokeStyle = '#1f6feb';
        ctx.strokeRect(old[0] * s, old[1] * s, (old[2] - old[0]) * s, (old[3] - old[1]) * s);
        if (this.box) { const b = this.box; ctx.setLineDash([]); ctx.strokeStyle = '#d1242f'; ctx.strokeRect(b[0] * s, b[1] * s, (b[2] - b[0]) * s, (b[3] - b[1]) * s); }
      },
      up(d, p) {
        const b = [Math.min(d[0], p[0]), Math.min(d[1], p[1]), Math.max(d[0], p[0]), Math.max(d[1], p[1])].map((v) => Math.round(v / this.s));
        if (b[2] - b[0] >= 10 && b[3] - b[1] >= 10) this.box = b;
      },
      info() { return this.box ? '새 영역을 잡았습니다.' : ''; },
      value() { return this.box || undefined; },
    }),
    onOk: (box) => reread({ box }, '새 영역으로 다시 읽은 결과'),
  });
}

function area(b) { return Math.max(0, b[2] - b[0]) * Math.max(0, b[3] - b[1]); }
function iou(a, b) {
  const i = Math.max(0, Math.min(a[2], b[2]) - Math.max(a[0], b[0])) * Math.max(0, Math.min(a[3], b[3]) - Math.max(a[1], b[1]));
  return i / Math.max(1e-6, area(a) + area(b) - i);
}

function editRegions() {
  if (!cur || busy) return;
  const ai = (cur.regions || []).filter((r) => r.kind !== 'words').map((r) => ({ ...r })); // 글 낱말 자리는 보기용
  openDialog({
    title: `수식·글·그림 영역 나누기 — ${cur.label}`,
    help: '종류를 고르고 드래그하면 새 영역. 점선(자동으로 나눈 영역)을 누르면 그 자리를 고른 종류로 정함. [지우기]를 고르고 실선을 누르면 지움. 정하지 않은 곳은 자동으로 읽습니다.',
    png: cur.crop, kinds: true, okText: '정한 영역대로 다시 읽기',
    init: () => ({
      user: (cur.user_regions || []).map((r) => ({ ...r })),
      draw(ctx, s) {
        ctx.lineWidth = 1; ctx.setLineDash([4, 3]);
        for (const r of ai) {
          if (this.user.some((u) => iou(r.box, u.box) > 0.5)) continue;
          if (r.kind === 'unread') { // 읽지 않은 곳: 빨간 상자 (누르면 고른 종류로 정함)
            ctx.save(); ctx.setLineDash([]); ctx.lineWidth = 2; ctx.strokeStyle = css('var(--warn)');
            ctx.strokeRect(r.box[0] * s - 3, r.box[1] * s - 3, (r.box[2] - r.box[0]) * s + 6, (r.box[3] - r.box[1]) * s + 6);
            ctx.restore();
            continue;
          }
          ctx.strokeStyle = css((KIND[r.kind] || ['', 'var(--muted)'])[1]);
          ctx.strokeRect(r.box[0] * s, r.box[1] * s, (r.box[2] - r.box[0]) * s, (r.box[3] - r.box[1]) * s);
        }
        ctx.setLineDash([]); ctx.lineWidth = 3; ctx.font = 'bold 13px sans-serif';
        for (const r of this.user) {
          const col = css(KIND[r.kind][1]);
          ctx.strokeStyle = col; ctx.fillStyle = col;
          ctx.strokeRect(r.box[0] * s, r.box[1] * s, (r.box[2] - r.box[0]) * s, (r.box[3] - r.box[1]) * s);
          ctx.fillText(KIND[r.kind][0], r.box[0] * s + 4, r.box[1] * s > 16 ? r.box[1] * s - 4 : r.box[3] * s + 14);
        }
      },
      up(d, p, mode) {
        const s = this.s, px = p[0] / s, py = p[1] / s;
        if (Math.abs(p[0] - d[0]) < 6 && Math.abs(p[1] - d[1]) < 6) { // 클릭
          const hit = (r) => r.box[0] <= px && px <= r.box[2] && r.box[1] <= py && py <= r.box[3];
          if (mode === 'erase') this.user = this.user.filter((r) => !hit(r));
          else {
            const c = [...this.user, ...ai].filter(hit).sort((a, b) => area(a.box) - area(b.box));
            if (c.length) { const b = [...c[0].box]; this.user = this.user.filter((r) => iou(r.box, b) <= 0.5).concat([{ box: b, kind: mode }]); }
          }
          return;
        }
        if (mode === 'erase') return;
        const b = [Math.min(d[0], p[0]), Math.min(d[1], p[1]), Math.max(d[0], p[0]), Math.max(d[1], p[1])].map((v) => Math.round(v / s * 10) / 10);
        this.user.push({ box: b, kind: mode });
      },
      clear() { this.user = []; },
      info() {
        if (!this.user.length) return '내가 정한 영역 없음 (정하지 않은 곳은 자동)';
        return '내가 정한 영역: ' + Object.keys(KIND).map((k) => [KIND[k][0], this.user.filter((r) => r.kind === k).length]).filter((x) => x[1]).map((x) => `${x[0]} ${x[1]}개`).join(', ');
      },
      value() { return this.user; },
    }),
    onOk: (regions) => reread({ regions }, '정한 영역대로 다시 읽은 결과'),
  });
}

// ---------------------------------------------------------------- 한글 서식 (app/hwp_format.py 와 같은 규칙)
const MM = 72 / 25.4;
const PAPERS = { A4: [210, 297], B4: [257, 364], A3: [297, 420] };
const LINE = 1.6; // 한 줄 높이 = 글자 크기 × 1.6
const FMT_DEFAULT = { paper: 'orig', cols: 'orig', col_line: true, left_only: false,
  margins_mm: { top: 15, bottom: 15, left: 15, right: 15 }, col_gap_mm: 8, body_pt: 10, eq_pt: 11, break_each: 'none', problem_gap_lines: 3 };
// 원본 크기를 모를 때 미리보기 기준: A4 2단
const FMT_AUTO = { page_w_pt: 210 * MM, page_h_pt: 297 * MM, cols: 2 };
const clampNum = (v, lo, hi, d) => { if (v === '' || v === null || v === undefined) return d; const x = Number(v); return Number.isFinite(x) ? Math.min(hi, Math.max(lo, x)) : d; };
function fmtNormalize(f) {
  f = f || {};
  const o = { ...FMT_DEFAULT, ...f };
  if (!['orig', ...Object.keys(PAPERS)].includes(o.paper)) o.paper = 'orig';
  o.cols = [1, 2].includes(Number(o.cols)) ? Number(o.cols) : 'orig';
  if (!['none', 'column', 'page'].includes(o.break_each)) o.break_each = 'none';
  o.col_line = !!o.col_line; o.left_only = !!o.left_only;
  const m = f.margins_mm && typeof f.margins_mm === 'object' ? f.margins_mm : {};
  o.margins_mm = {}; for (const k of ['top', 'bottom', 'left', 'right']) o.margins_mm[k] = clampNum(m[k], 0, 80, FMT_DEFAULT.margins_mm[k]);
  o.col_gap_mm = clampNum(o.col_gap_mm, 0, 60, FMT_DEFAULT.col_gap_mm); o.body_pt = clampNum(o.body_pt, 6, 20, FMT_DEFAULT.body_pt);
  o.eq_pt = clampNum(o.eq_pt, 6, 24, FMT_DEFAULT.eq_pt);
  o.problem_gap_lines = clampNum(o.problem_gap_lines, 0, 30, FMT_DEFAULT.problem_gap_lines);
  const out = {}; for (const k of Object.keys(FMT_DEFAULT)) out[k] = o[k]; // 차례 고정 (기본값 비교용)
  return out;
}
const fmtIsDefault = (f) => JSON.stringify(fmtNormalize(f)) === JSON.stringify(FMT_DEFAULT);
function fmtSummary(f) {
  f = fmtNormalize(f);
  const m = f.margins_mm;
  const out = [f.paper === 'orig' ? '용지 원본' : f.paper, f.cols === 'orig' ? '단 원본' : `${f.cols}단`];
  if (f.left_only) out.push('왼쪽 단만');
  if (!f.col_line) out.push('중앙선 없음');
  out.push('여백 ' + ['top', 'bottom', 'left', 'right'].map((k) => m[k]).join('/') + 'mm', `단 간격 ${f.col_gap_mm}mm`, `글자 ${f.body_pt}pt`, `수식 ${f.eq_pt}pt`);
  if (f.break_each === 'column') out.push('문제마다 새 단'); else if (f.break_each === 'page') out.push('문제마다 새 쪽');
  out.push(`문제 간격 ${f.problem_gap_lines}줄`);
  return out.join(', ');
}
function fmtResolve(f, a) {
  f = fmtNormalize(f);
  let w = a.page_w_pt, h = a.page_h_pt;
  if (PAPERS[f.paper]) { let [pw, ph] = PAPERS[f.paper]; if (w > h) [pw, ph] = [ph, pw]; w = pw * MM; h = ph * MM; }
  const m = f.margins_mm;
  let [l, r, t, b] = [m.left, m.right, m.top, m.bottom].map((v) => v * MM);
  const cols = f.cols === 'orig' ? a.cols : f.cols;
  const minText = 40 * MM;
  if (w - l - r < minText) { const k = Math.max(0, (w - minText) / Math.max(1e-6, l + r)); l *= k; r *= k; }
  return { w, h, l, r, t, b, cols, left_only: f.left_only && cols === 2, col_line: f.col_line,
    gap: f.col_gap_mm * MM, body: f.body_pt, brk: f.break_each, pgap: f.problem_gap_lines * LINE * f.body_pt };
}
function fmtPreview(f) {
  const R = fmtResolve(f, FMT_AUTO);
  const n = R.left_only ? 2 : Math.max(1, R.cols);
  const cw = (R.w - R.l - R.r - (n - 1) * R.gap) / n;
  const boxes = [...Array(n).keys()].map((i) => [R.l + i * (cw + R.gap), R.t, R.l + i * (cw + R.gap) + cw, R.h - R.b]);
  const text = R.left_only ? boxes.slice(0, 1) : boxes, empty = R.left_only ? boxes.slice(1) : [];
  const parts = [`<rect x="4" y="4" width="${R.w}" height="${R.h}" fill="#d0d7de"/>`, `<rect x="0" y="0" width="${R.w}" height="${R.h}" fill="#fff" stroke="#8c959f" stroke-width="${R.w / 300}"/>`];
  for (const [x0, y0, x1, y1] of empty) {
    parts.push(`<rect x="${x0}" y="${y0}" width="${x1 - x0}" height="${y1 - y0}" fill="none" stroke="#d0d7de" stroke-dasharray="6 6" stroke-width="${R.w / 300}"/>`);
    parts.push(`<text x="${(x0 + x1) / 2}" y="${(y0 + y1) / 2}" text-anchor="middle" font-size="${R.w / 25}" fill="#8c959f">풀이 공간</text>`);
  }
  const lh = Math.max(4, R.body * LINE), gap = R.pgap;
  let num = 1;
  for (const [x0, y0, x1, y1] of text) {
    let yy = y0;
    for (let k = 0; yy + 4 * lh <= y1 && k < 8; k++) { // 문제 하나 = 번호 + 글 네 줄
      parts.push(`<text x="${x0}" y="${yy + R.body}" font-size="${R.body * 1.2}" fill="#1f6feb">${num}.</text>`);
      for (let q = 0; q < 4; q++) parts.push(`<rect x="${x0 + R.body * 2}" y="${yy + 2 + q * lh}" width="${Math.max(1, (x1 - x0 - R.body * 2) * (q === 3 ? 0.6 : 1))}" height="${lh * 0.45}" fill="#c9d1d9"/>`);
      yy += 4 * lh + gap; num++;
      if (R.brk !== 'none') break; // 문제마다 새 단/쪽: 단에 한 문제
    }
    if (R.brk === 'page') break;
  }
  if (n > 1 && R.col_line) for (let i = 0; i < n - 1; i++) { const x = R.l + (i + 1) * cw + (i + 0.5) * R.gap; parts.push(`<line x1="${x}" y1="${R.t}" x2="${x}" y2="${R.h - R.b}" stroke="#57606a" stroke-width="${R.w / 400}"/>`); }
  const svg = $('fmt-svg');
  svg.setAttribute('viewBox', `-6 -6 ${R.w + 16} ${R.h + 16}`);
  svg.innerHTML = parts.join('');
  const mm = (v) => Math.round(v / MM);
  $('fmt-info').textContent = `종이 ${mm(R.w)}×${mm(R.h)}mm · 여백 위 ${mm(R.t)} 아래 ${mm(R.b)} 왼쪽 ${mm(R.l)} 오른쪽 ${mm(R.r)}mm · 글자 ${R.body}pt (원본 크기를 모를 때는 A4 2단 기준으로 그림)`;
}
let fmt = (() => { try { return fmtNormalize(JSON.parse(localStorageGet('fmt') || 'null')); } catch { return fmtNormalize(null); } })();
const FMT_IN = { mt: 'top', mb: 'bottom', ml: 'left', mr: 'right' };
function fmtToForm() {
  $('fmt-paper').value = fmt.paper; $('fmt-cols').value = String(fmt.cols); $('fmt-line').checked = fmt.col_line; $('fmt-left').checked = fmt.left_only;
  for (const [id, k] of Object.entries(FMT_IN)) $('fmt-' + id).value = fmt.margins_mm[k];
  $('fmt-gap').value = fmt.col_gap_mm; $('fmt-body').value = fmt.body_pt; $('fmt-eq').value = fmt.eq_pt; $('fmt-break').value = fmt.break_each; $('fmt-pgap').value = fmt.problem_gap_lines;
}
function fmtFromForm() {
  const m = {}; for (const [id, k] of Object.entries(FMT_IN)) m[k] = $('fmt-' + id).value;
  fmt = fmtNormalize({ paper: $('fmt-paper').value, cols: $('fmt-cols').value, col_line: $('fmt-line').checked, left_only: $('fmt-left').checked,
    margins_mm: m, col_gap_mm: $('fmt-gap').value, body_pt: $('fmt-body').value, eq_pt: $('fmt-eq').value, break_each: $('fmt-break').value, problem_gap_lines: $('fmt-pgap').value });
  localStorageSet('fmt', JSON.stringify(fmt));
  fmtShow();
}
function fmtShow() { $('fmt-sum').textContent = fmtSummary(fmt); fmtPreview(fmt); }
$('fmt').addEventListener('input', fmtFromForm);
$('fmt').addEventListener('change', fmtFromForm);
$('fmt-reset').onclick = () => { fmt = fmtNormalize(null); localStorageSet('fmt', JSON.stringify(fmt)); fmtToForm(); fmtShow(); };
fmtToForm();
fmtShow();

// ---------------------------------------------------------------- 설정
$('opt-ep').onchange = () => { localStorageSet('ep', $('opt-ep').value); say($('setup-msg'), '계산 장치는 페이지를 새로 고치면 바뀝니다.'); };
$('btn-clear').onclick = async () => {
  if (!confirm('저장된 인식 모델을 지울까요? 다음에 쓸 때 다시 받아야 합니다.')) return;
  await Engine.clearModels();
  location.reload();
};

boot().catch((e) => {
  say($('setup-msg'), `준비하지 못했습니다: ${e.message}. Ctrl+F5 로 새로 고쳐 보세요.`, 'err');
  console.error(e);
});

// 학생 필기 지우기: 기본 꺼짐, 마지막 선택은 이 브라우저에 기억
$('opt-hw').checked = localStorageGet('hw') === '1';
$('opt-hw').onchange = () => localStorageSet('hw', $('opt-hw').checked ? '1' : '0');
