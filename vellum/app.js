'use strict';

/* Vellum — paper catalogue front-end for Feet Detector.
   Uses the shared Atelier API (/api/studio-list, /api/studio-control,
   /api/studio-score, /api/resegment) and the shared live-page queue. */

const $ = (id) => document.getElementById(id);
const icon = (name) => `<svg class="icon" aria-hidden="true"><use href="#i-${name}"></use></svg>`;
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const ORDER = new Intl.Collator('zh', { numeric: true });
const NAVS = [
  { label: '全部图版', en: 'ALL PLATES', test: (i) => !i.hidden },
  { label: '我的珍藏', en: 'FAVOURITES', test: (i) => !!i.fav && !i.hidden },
  { label: '待确认', en: 'TO CONFIRM', test: (i) => !i.hidden && i.status === '待确认' },
  { label: '重复', en: 'DUPLICATES', test: (i) => !i.hidden && !!i.dup },
  { label: '已隐藏', en: 'HIDDEN', test: (i) => !!i.hidden },
];
const TERMS = {
  stage: { label: '处理阶段', options: ['待检测', '已粗检', '待评价', '已评价', '已检测'] },
  status: { label: '识别结果', options: ['已检出', '待确认', '未检出', '待分析'] },
  wear: { label: '穿着', options: ['裸足', '露脚鞋', '丝袜', '袜子', '其他鞋', '不确定'] },
  parts: { label: '可见部位', options: ['脚趾', '脚背', '脚底', '后脚跟', '足弓'] },
  view: { label: '观察方向', options: ['脚背', '脚底', '侧面', '后跟'] },
};
const MODEL_LABELS = {
  yolox: '人体检测 · YOLOX', 'rtmw-dw-x-l': '姿态关键点 · RTMW', footyolo: '脚部检测 · YOLOv8x',
  vision_encoder: '轮廓编码器 · SlimSAM', vision_encoder_sliced: '轮廓编码器 · SlimSAM 分块',
  vision_encoder_quantized: '轮廓编码器 · 量化', prompt_encoder_mask_decoder: '提示与蒙版解码',
  vision_model: '穿着与部位 · CLIP 视觉', text_model: '标签语义 · CLIP 文本',
  vision_model_quantized: '穿着与部位 · CLIP 视觉（量化）', text_model_quantized: '标签语义 · CLIP 文本（量化）',
};

const state = { items: [], shown: [], pageItems: [], current: null, view: 0, filters: {}, page: 1, pageSize: 24, layout: 'sheet', auto: true };
let positions = [];
let cursor = -1, serverInstance = '', serverRoot = '';
let isHost = true, job = {}, currentImport = {}, serverEngine = {};
let fileMap = new Map(), randomMap = new Map();
let pollTimer = 0, loadSeq = 0, toastTimer = 0, scrollFrame = 0;
let renderedPageKey = '', renderedDetailKey = '', lastFolderKey = null;
let viewerMode = 'none', scale = 1, dx = 0, dy = 0, drag = null;
let editingEngine = false, exportBusy = false, live = null;

const PREF_KEY = 'vellum-prefs-v1';
let prefs = {};
try { prefs = JSON.parse(localStorage.getItem(PREF_KEY) || '{}') || {}; } catch { prefs = {}; }
function savePrefs() { try { localStorage.setItem(PREF_KEY, JSON.stringify(prefs)); } catch { /* private mode */ } }

/* ── Basic helpers ────────────────────────────────────────── */
function asNum(v) {
  if (typeof v === 'number') return Number.isFinite(v) ? v : null;
  if (typeof v === 'string' && v.trim() !== '' && Number.isFinite(+v)) return +v;
  return null;
}
const fmtPercent = (n) => { const v = asNum(n); return v === null ? '—' : v.toFixed(2) + '%'; };
const fmtNum = (n) => { const v = asNum(n); return v === null ? '—' : Math.round(v).toLocaleString('zh-CN'); };
const focusLabel = (v) => { const n = asNum(v); return n === null ? '—' : n >= 65 ? '较清晰' : n >= 45 ? '一般' : '偏模糊'; };
const pad4 = (n) => String(n).padStart(4, '0');
const asset = (i, kind) => `/asset/${i.id}/${kind}?v=${encodeURIComponent(i.token || '')}`;
function duration(seconds) {
  if (!Number.isFinite(seconds) || seconds <= 0) return '';
  if (seconds < 60) return Math.ceil(seconds) + ' 秒';
  if (seconds < 3600) return Math.ceil(seconds / 60) + ' 分钟';
  return Math.floor(seconds / 3600) + ' 小时 ' + Math.ceil((seconds % 3600) / 60) + ' 分钟';
}
function toast(text) {
  const el = $('toast');
  el.textContent = text;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 2600);
}
async function http(url, options = {}) {
  const r = await fetch(url, { cache: 'no-store', ...options });
  if (r.status === 401) { location.reload(); throw Error('请重新配对'); }
  let result;
  try { result = await r.json(); } catch { throw Error('服务返回异常'); }
  if (!r.ok) throw Error(result.error || '请求失败');
  return result;
}
async function send(url, payload) {
  return http(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
}
async function copyText(text, label) {
  try { await navigator.clipboard.writeText(String(text)); toast(`${label || '内容'}已抄录`); }
  catch {
    const ta = document.createElement('textarea');
    ta.value = String(text); ta.style.cssText = 'position:fixed;left:-9999px;top:0;opacity:0';
    document.body.append(ta); ta.select();
    try { document.execCommand('copy'); toast(`${label || '内容'}已抄录`); } catch { toast('抄录失败，请手动选择文字'); }
    ta.remove();
  }
}

/* ── Metrics ──────────────────────────────────────────────── */
function maxFoot(item, key) {
  let best = null;
  for (const f of item.feet || []) {
    const v = asNum(f && f[key]);
    if (v !== null && (best === null || v > best)) best = v;
  }
  return best;
}
function metric(item, key) {
  switch (key) {
    case 'percent': return asNum(item.percent) ?? 0;
    case 'pixels': return asNum(item.pixels) ?? 0;
    case 'sharp': return maxFoot(item, 'sharp');
    case 'beauty': return asNum(item.beauty) ?? maxFoot(item, 'beauty');
    case 'white': return asNum(item.white) ?? maxFoot(item, 'white');
    case 'rosy': return asNum(item.rosy) ?? maxFoot(item, 'rosy');
    case 'gloss': return asNum(item.gloss) ?? maxFoot(item, 'gloss');
    case 'rating': return asNum(item.rating) ?? 0;
    case 'bytes': return asNum(item.bytes) ?? 0;
    default: return asNum(item[key]);
  }
}
function haystack(item) {
  if (item._hay !== undefined) return item._hay;
  const feet = item.feet || [];
  return item._hay = [
    item.name, item.folder, item.status, item.stage_label, item.vlm_wear, item.vlm_wear_detail,
    item.vlm_part, item.vlm_angle, item.focus_status, item.est_size, item.comment,
    (item.vlm_parts || []).join(' '), ...feet.flatMap((f) => [f.wear, f.view, f.source, (f.parts || []).join(' ')]),
  ].filter(Boolean).join(' ').toLowerCase();
}
function statusClass(s) { return s === '已检出' ? 'ok' : s === '待确认' ? 'warn' : s === '待分析' ? 'pending' : ''; }
function stageOf(item) {
  if (item.stage) return item.stage;
  return item.status && item.status !== '待分析' ? 'evaluated' : 'idle';
}
function stageLabel(item) {
  if (item.stage_label) return item.stage_label;
  const s = stageOf(item);
  return s === 'idle' ? '待检测' : s === 'detected' ? (item.needs_eval ? '待评价' : '已检测') : '已评价';
}

/* ── Index / terms UI ─────────────────────────────────────── */
const galleryIndex=incrementalGallery([...NAVS.map(n=>n.test),i=>!i.quick&&i.feet?.length,i=>i.needs_eval]);
function renderNav() {
  $('navList').innerHTML = NAVS.map((nav, idx) => {
    const count = galleryIndex.counts[idx];
    return `<button type="button" class="index-item ${idx === state.view ? 'active' : ''}" data-view="${idx}"><span class="index-no">${String(idx + 1).padStart(2, '0')}</span><span class="index-label">${esc(nav.label)}</span><span class="index-count">${count.toLocaleString('zh-CN')}</span></button>`;
  }).join('');
  $('heading').textContent = NAVS[state.view].label;
  $('headingKicker').textContent = `VOLUME I · ${NAVS[state.view].en}`;
}
function renderFilters() {
  $('filterList').innerHTML = Object.entries(TERMS).map(([key, def]) => {
    const active = state.filters[key] || [];
    return `<div class="term-group"><h4 class="term-title">${esc(def.label)}</h4><div class="term-chips">${def.options.map((opt) => `<button type="button" class="chip ${active.includes(opt) ? 'active' : ''}" data-term-k="${key}" data-term-v="${esc(opt)}">${esc(opt)}</button>`).join('')}</div></div>`;
  }).join('');
}
function syncOutputs() {
  const area = +$('areaRange').value;
  $('areaOut').textContent = area.toFixed(1).replace(/\.0$/, '') + '%';
  $('focusOut').textContent = String(+$('focusRange').value);
  const beauty = +$('beautyRange').value;
  $('beautyOut').textContent = beauty === 0 ? '不限' : '≥ ' + beauty.toFixed(1);
}
function resetFilters(resetSort = false) {
  state.filters = {};
  $('query').value = '';
  $('areaRange').value = 0;
  $('focusRange').value = 0;
  $('beautyRange').value = 0;
  $('starsSelect').value = '0';
  $('folderSelect').value = '';
  if (resetSort) $('sortSelect').value = 'name';
  syncOutputs();
  renderFilters();
}
function refreshFolders(force = false) {
  const folders = [...new Set(state.items.map((i) => i.folder).filter((f) => f != null))];
  folders.sort((a, b) => ORDER.compare(a, b));
  const key = folders.join('\u0001');
  if (!force && key === lastFolderKey) return;
  lastFolderKey = key;
  const sel = $('folderSelect');
  const keep = sel.value;
  sel.replaceChildren(new Option('全部文件夹', ''), ...folders.map((f) => new Option(f === '.' ? '根目录' : f, f)));
  sel.value = folders.includes(keep) ? keep : '';
}

/* ── Filter / sort / paginate ─────────────────────────────── */
function pageSignature() {
  return state.pageItems.map((i) => [i.id, i.rating, i.fav, i.hidden, i.dup, i.status, i.stage, i.stage_label, i.needs_eval, i.manual, i.percent, i.pixels, i.beauty, i.white, i.rosy, i.gloss, (i.feet || []).length, (i.feet || [])[0] && (i.feet || [])[0].wear].join(':')).join('|') + '|' + (state.current ? state.current.id : '');
}
function apply(top = false) {
  if (state.current) state.current = fileMap.get(state.current.id) || null;
  renderNav();
  const q = $('query').value.trim().toLowerCase();
  const stars = +$('starsSelect').value;
  const area = +$('areaRange').value;
  const focus = +$('focusRange').value;
  const beauty = +$('beautyRange').value;
  const wearAllowed = state.filters.wear || [];
  const partsAllowed = state.filters.parts || [];
  const viewAllowed = state.filters.view || [];
  const statusAllowed = state.filters.status || [];
  const stageAllowed = state.filters.stage || [];
  const folder = $('folderSelect').value;
  const footFilters = focus > 0 || wearAllowed.length || partsAllowed.length || viewAllowed.length;
  const matches = (allowed, value) => !allowed.length || (Array.isArray(value) ? allowed.some((v) => value.includes(v)) : allowed.includes(value));

  const accepts = i => {
    if (!NAVS[state.view].test(i)) return false;
    if (folder && i.folder !== folder) return false;
    if (stageAllowed.length && !stageAllowed.includes(i.stage_label || '')) return false;
    if (statusAllowed.length && !statusAllowed.includes(i.status)) return false;
    if (stars < 0 ? (i.rating || 0) > 0 : (i.rating || 0) < stars) return false;
    if (area > 0 && (asNum(i.percent) ?? 0) < area) return false;
    if (beauty > 0) { const b = metric(i, 'beauty'); if (b === null || b < beauty) return false; }
    if (footFilters && !(i.feet || []).some((f) => (asNum(f.sharp) ?? -1) >= focus && matches(wearAllowed, f.wear) && matches(partsAllowed, f.parts) && matches(viewAllowed, f.view))) return false;
    if (q && !haystack(i).includes(q)) return false;
    return true;
  };

  const sortKey = $('sortSelect').value;
  state.shown = galleryIndex.sort(state.items,accepts,(a, b) => {
    if (sortKey === 'name' || sortKey === 'desc') {
      const fc = a.folder === b.folder ? 0 : ORDER.compare(a.folder || '', b.folder || '');
      const c = fc || ORDER.compare(a.name || '', b.name || '');
      return c ? (sortKey === 'desc' ? -c : c) : (a.id - b.id);
    }
    if (sortKey === 'random') return (randomMap.get(a.id) ?? 0) - (randomMap.get(b.id) ?? 0);
    const av = metric(a, sortKey), bv = metric(b, sortKey);
    const an = av === null || Number.isNaN(av), bn = bv === null || Number.isNaN(bv);
    if (an && bn) return 0;
    if (an) return 1;
    if (bn) return -1;
    if (bv !== av) return bv - av;
    return a.id - b.id;
  });

  displayPage(top);
}
function displayPage(top=false,changes=null){
  const oldPage=state.pageItems, previousMask=state.current?.mask_version;
  $('matchCount').textContent = `${state.shown.length.toLocaleString('zh-CN')} 件`;
  if (top) state.page = 1;
  const pages = Math.max(1, Math.ceil(state.shown.length / state.pageSize));
  state.page = Math.min(Math.max(1, state.page), pages);
  const offset = (state.page - 1) * state.pageSize;
  state.pageItems = state.shown.slice(offset, offset + state.pageSize);
  $('pageSummary').textContent = state.shown.length ? `第 ${offset + 1}–${offset + state.pageItems.length} 件 · 共 ${state.shown.length.toLocaleString('zh-CN')} 件` : '0 件';
  $('prevPage').disabled = state.page <= 1;
  $('nextPage').disabled = state.page >= pages;
  $('totalPages').textContent = pages;
  $('pageInput').max = pages;
  if (document.activeElement !== $('pageInput')) $('pageInput').value = state.page;

  const prevId = state.current ? state.current.id : null;
  const keptInPage = state.pageItems.find((i) => i.id === prevId);
  const keptInViewer = !$('viewer').hidden && prevId !== null ? state.shown.find((i) => i.id === prevId) : null;
  state.current = keptInPage || keptInViewer || state.pageItems[0] || null;
  const empty = !state.shown.length;
  $('emptyState').hidden = !empty;
  if (empty) {
    const importing = !!currentImport.running;
    $('emptyTitle').textContent = importing ? '正在整理馆藏…' : state.items.length ? '此页尚无入册之作' : '馆藏里还没有可翻阅的图片';
    $('emptyHint').textContent = importing ? '请稍候，缩略图正在入册。' : state.items.length ? '放宽左侧筛选，或换一页翻阅。' : '从顶部选择馆藏目录开始。';
  }
  const pageKey = pageSignature();
  if(changes && oldPage.length===state.pageItems.length && oldPage.every((i,n)=>i.id===state.pageItems[n].id)){
    const changed=new Set(changes.map(i=>i.id));
    for(const el of [...$('galleryCanvas').children]) if(changed.has(+el.dataset.id))el.remove();
    paint();renderedPageKey=pageKey;
  }else if (top || pageKey !== renderedPageKey) { renderedPageKey = pageKey; layout(); }
  const detailKey = JSON.stringify(state.current);
  const detailChanged = detailKey !== renderedDetailKey;
  if (detailChanged) details();
  if (!state.current && !$('viewer').hidden) closeViewer();
  if (!$('viewer').hidden && state.current && state.current.id !== prevId) openViewer(viewerMode);
  else if (!$('viewer').hidden && (previousMask!==state.current?.mask_version || detailChanged)) setMode(viewerMode);
  updateChrome();
  scheduleLive();
}
function goPage(value, selected) {
  const last = Math.max(1, Math.ceil(state.shown.length / state.pageSize));
  state.page = Math.max(1, Math.min(last, Math.floor(Number(value)) || 1));
  $('pageInput').value = state.page;
  $('galleryView').scrollTop = 0;
  if (selected) state.current = selected;
  displayPage();
}

/* ── Virtualised plates ───────────────────────────────────── */
function layout() {
  const canvas = $('galleryCanvas');
  const width = canvas.clientWidth;
  if (width <= 0) { positions = []; return; }
  const target = +$('sizeRange').value;
  const gapX = width < 700 ? 14 : 24;
  const gapY = width < 700 ? 20 : 28;
  const cols = Math.max(1, Math.floor((width + gapX) / (target + gapX)));
  const cw = (width - gapX * (cols - 1)) / cols;
  const capH = 56;
  const colY = Array(cols).fill(0);
  positions = state.pageItems.map((item, n) => {
    let c;
    if (state.layout === 'salon') c = colY.indexOf(Math.min(...colY));
    else c = n % cols;
    const raw = (item.w && item.h) ? (item.h / item.w) : 1.28;
    const ratio = state.layout === 'salon' ? Math.max(0.55, Math.min(2.1, raw)) : 1.28;
    const imgH = Math.max(120, Math.round(cw * ratio));
    const h = imgH + capH;
    const y = colY[c];
    colY[c] += h + gapY;
    return { x: Math.round(c * (cw + gapX)), y: Math.round(y), w: Math.round(cw), h };
  });
  canvas.style.height = positions.length ? (Math.max(...colY) - gapY) + 'px' : '0px';
  paint(true);
}
function paint(force = false) {
  const canvas = $('galleryCanvas'), view = $('galleryView');
  if (force) canvas.replaceChildren();
  const viewTop = view.scrollTop, viewBottom = viewTop + view.clientHeight;
  const existing = new Map([...canvas.children].map((el) => [+el.dataset.id, el]));
  positions.forEach((pos, n) => {
    if (pos.y > viewBottom + 500 || pos.y + pos.h < viewTop - 500) return;
    const item = state.pageItems[n];
    if (!item) return;
    let el = existing.get(item.id);
    if (el) { existing.delete(item.id); return; }
    el = document.createElement('article');
    el.className = 'plate' + (item === state.current ? ' is-selected' : '');
    el.dataset.id = item.id;
    el.tabIndex = 0;
    el.setAttribute('role', 'button');
    el.setAttribute('aria-label', item.name || '');
    el.style.left = pos.x + 'px';
    el.style.top = pos.y + 'px';
    el.style.width = pos.w + 'px';
    el.style.height = pos.h + 'px';
    const feet = item.feet || [];
    const stage = stageOf(item);
    const plateNo = pad4((state.page - 1) * state.pageSize + n + 1);
    const tags = [];
    if (stage === 'idle') tags.push('<span class="plate-tag">待检测</span>');
    else if (stage === 'detected') tags.push(`<span class="plate-tag accent">${item.needs_eval ? '待评价' : '已检测'}</span>`);
    if (item.manual) tags.push('<span class="plate-tag accent">已微调</span>');
    if (item.dup) tags.push('<span class="plate-tag">重</span>');
    let meta;
    if (stage === 'quick') meta = '粗检 · ' + item.status;
    else if (stage === 'evaluated') meta = feet.length ? `${feet[0].wear || '不确定'} · ${fmtPercent(item.percent)}` : (item.status || '未检出');
    else if (stage === 'detected') meta = feet.length ? '已分割' : '未检出';
    else meta = '待检测';
    el.innerHTML = `<div class="plate-image"><img src="${asset(item, 'thumb')}" alt="${esc(item.name)}" loading="lazy" decoding="async" draggable="false">${quickFrame(item)}</div>`
      + `<div class="plate-caption"><span class="plate-no">No. ${plateNo}</span><span class="plate-meta">${esc(meta)}</span><span class="plate-name">${esc(item.name)}</span></div>`
      + `<div class="plate-tags">${tags.join('')}</div>`
      + `<button type="button" class="plate-fav ${item.fav ? 'liked' : ''}" title="珍藏" aria-label="珍藏">${icon('heart')}</button>`;
    el.addEventListener('click', () => selectItem(item));
    el.addEventListener('dblclick', () => { selectItem(item); openViewer(); });
    el.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); selectItem(item); openViewer(); } });
    el.querySelector('.plate-fav').addEventListener('click', (ev) => { ev.stopPropagation(); updateItem(item, { fav: item.fav ? 0 : 1 }); });
    if (!item.w || !item.h) {
      el.querySelector('img').addEventListener('load', function onThumbLoad() {
        if ((!item.w || !item.h) && this.naturalWidth && this.naturalHeight) {
          item.w = this.naturalWidth;
          item.h = this.naturalHeight;
          if (state.layout === 'salon' && !lazyLayoutFrame) lazyLayoutFrame = requestAnimationFrame(() => { lazyLayoutFrame = 0; layout(); });
          if (state.current === item) details();
        }
      }, { once: true });
    }
    canvas.append(el);
  });
  existing.forEach((el) => el.remove());
}
function selectItem(item) {
  if (!item) return;
  state.current = item;
  updateFine(state.pageItems,item,serverRoot);
  for (const el of $('galleryCanvas').children) el.classList.toggle('is-selected', +el.dataset.id === item.id);
  details();
  renderedPageKey = pageSignature();
}
function revealCurrent() {
  const item = state.current;
  if (!item) return;
  const idx = state.pageItems.findIndex((x) => x.id === item.id);
  const pos = positions[idx];
  const view = $('galleryView');
  if (!pos) return;
  if (pos.y < view.scrollTop || pos.y + pos.h > view.scrollTop + view.clientHeight) view.scrollTop = pos.y;
}

/* ── Dossier / inspector ──────────────────────────────────── */
let previewMode = 'box';
let lazyLayoutFrame = 0;
function overlay(item, mode) {
  return renderOverlay(item, mode, item?.pixels ? asset(item, 'mask') : '');
}
function row(label, value) { return `<div class="data-row"><span>${esc(label)}</span><b>${esc(value ?? '—')}</b></div>`; }
function footStat(label, value, full = false) { return `<div class="foot-stat ${full ? 'full' : ''}"><span>${esc(label)}</span><b>${esc(value ?? '—')}</b></div>`; }
function scoreCell(label, value) {
  const v = asNum(value);
  const p = v === null ? 0 : Math.max(0, Math.min(100, v * 10));
  return `<div class="score"><span class="score-label">${esc(label)}</span><span class="score-val">${v === null ? '—' : v.toFixed(1)}</span><span class="score-bar"><i style="width:${p}%"></i></span></div>`;
}
function manualSlider(key, label, value) {
  const v = value === null || value === undefined ? 5 : Math.max(0, Math.min(10, value));
  return `<label class="manual-field"><span class="manual-head">${esc(label)}<output>${v.toFixed(1)}</output></span><input class="manual-range" type="range" data-manual="${key}" min="0" max="10" step="0.1" value="${v.toFixed(1)}"></label>`;
}
function details() {
  const pane = $('inspector');
  const item = state.current;
  renderedDetailKey = JSON.stringify(item ?? null);
  if (!item) {
    pane.innerHTML = `<div class="dossier-empty"><span class="eyebrow">DOSSIER · 档案</span>请从中间选一件作品<br><span style="font-style:italic">单击翻看档案 · 双击进入暗房</span></div>`;
    return;
  }
  const feet = item.feet || [];
  const stage = stageOf(item);
  const evaluated = stage === 'evaluated';
  const label = stageLabel(item);
  const stageCls = stage === 'idle' ? 'pending' : item.needs_eval ? 'warn' : stage === 'evaluated' ? 'ok' : 'accent';
  const scores = { white: metric(item, 'white'), rosy: metric(item, 'rosy'), gloss: metric(item, 'gloss'), beauty: metric(item, 'beauty') };
  const hasScores = Object.values(scores).some((v) => v !== null);
  const idx = state.shown.findIndex((x) => x.id === item.id);
  const plateNo = pad4(idx >= 0 ? idx + 1 : 0);

  const feetHtml = feet.map((f, n) => {
    const b = Array.isArray(f.box) && f.box.length === 4 ? f.box : null;
    const boxSize = b ? `${b[2] - b[0]} × ${b[3] - b[1]}` : '—';
    const locate = b ? `<button class="locate-btn" type="button" data-zoom="${n}">${icon('search')}放大该区域</button>` : '';
    if (!evaluated) {
      return `<div class="foot-card">
        <div class="foot-head"><b>区域 ${String(n + 1).padStart(2, '0')} · 已分割</b><small>${f.uncertain ? '待确认' : '待评价'}</small></div>
        <div class="foot-grid">
          ${footStat('区域像素', f.pixels == null ? '分割失败' : fmtNum(f.pixels) + ' px')}
          ${footStat('局部清晰度', f.sharp == null ? '—' : `${f.sharp} / 100`)}
          ${footStat('方向角', f.angle == null ? '—' : f.angle + '°')}
          ${footStat('检测分值', typeof f.score === 'number' ? f.score.toFixed(2) : '—')}
          ${footStat('检测框', boxSize, true)}
          ${f.partial ? footStat('边界', '可能未完整入镜', true) : ''}
        </div>${locate}
      </div>`;
    }
    return `<div class="foot-card">
      <div class="foot-head"><b>区域 ${String(n + 1).padStart(2, '0')} · ${esc(f.wear || '不确定')}</b><small>${f.uncertain ? '待确认' : esc(f.source || '模型')}</small></div>
      <div class="foot-tags">${(f.parts || []).map((p) => `<span class="foot-tag">${esc(p)}</span>`).join('')}${f.view ? `<span class="foot-tag ghost">${esc(f.view)}</span>` : ''}</div>
      <div class="foot-grid">
        ${footStat('方向角', f.angle == null ? '—' : f.angle + '°')}
        ${footStat('局部清晰度', f.sharp == null ? '—' : `${f.sharp} / 100 · ${focusLabel(f.sharp)}`)}
        ${footStat('区域像素', f.pixels == null ? '分割失败' : fmtNum(f.pixels) + ' px')}
        ${footStat('检测分值', typeof f.score === 'number' ? f.score.toFixed(2) : '—')}
        ${footStat('检测框', boxSize, true)}
        ${f.partial ? footStat('边界', '可能未完整入镜', true) : ''}
      </div>${locate}
    </div>`;
  }).join('');

  const feetBlock = item.quick ? quickSummary(item) : feet.length
    ? (evaluated
      ? `<section class="dossier-section"><h3 class="section-title">脚部 · 量度 <small>${feet.length} 个区域</small></h3><div class="metric-hero"><span>脚部画面占比</span><b>${fmtPercent(item.percent)}</b></div>${row('分割并集', item.pixels ? fmtNum(item.pixels) + ' px' : '分割失败')}${feetHtml}</section>`
      : `<section class="dossier-section"><h3 class="section-title">脚部 · 分割 <small>${feet.length} 个区域</small></h3><div class="metric-hero"><span>脚部画面占比</span><b>${fmtPercent(item.percent)}</b></div>${row('分割并集', item.pixels ? fmtNum(item.pixels) + ' px' : '分割失败')}<p class="hint">识别与分割已完成；穿着、视角、部位分类与美学评价待进行。</p>${feetHtml}</section>`)
    : `<section class="dossier-section"><h3 class="section-title">脚部 · 识别</h3><p class="hint">${stage === 'idle' ? '还没有检测结果。让「自动粗检」自动完成，或点击「仅当前图片」先识别并分割。' : stage === 'evaluated' ? '没有定位到脚部；可换一张更清晰的图片，或查看原图。' : '没有定位到脚部。'}</p></section>`;

  const manualBox = evaluated && hasScores
    ? `<details class="manual-box"><summary>微调打分${item.manual ? ' · 当前为手动分数' : ''}</summary><div class="manual-grid">${manualSlider('white', '白皙度', scores.white)}${manualSlider('rosy', '红润度', scores.rosy)}${manualSlider('gloss', '表面光泽', scores.gloss)}${manualSlider('beauty', '综合质感', scores.beauty)}</div><div class="actions"><button class="mini-btn accent" type="button" data-action="save-manual">保存微调</button>${item.manual ? '<button class="mini-btn" type="button" data-action="reset-manual">恢复自动</button>' : ''}</div></details>`
    : '';
  const scoreBlock = evaluated && hasScores
    ? `<section class="dossier-section"><h3 class="section-title">美学 · 四则 ${item.manual ? '<small>已手动微调</small>' : ''}</h3><div class="score-grid">${scoreCell('白皙度', scores.white)}${scoreCell('红润度', scores.rosy)}${scoreCell('表面光泽', scores.gloss)}${scoreCell('综合质感', scores.beauty)}</div>${manualBox}</section>`
    : `<section class="dossier-section"><h3 class="section-title">美学 · 四则</h3><p class="hint">${stage === 'detected' ? '评价这张后会判定穿着、视角与部位，并生成白皙度、红润度、光泽度与综合质感分。' : stage === 'evaluated' ? '这张还没有美学分，可点击「重新评价」。' : '评价之后才会生成白皙度、红润度、光泽度与综合质感分。'}</p></section>`;

  const vlmRows = [];
  if (item.vlm_wear || item.vlm_wear_detail) vlmRows.push(row('深度穿着', [item.vlm_wear, item.vlm_wear_detail].filter(Boolean).join(' · ')));
  if (item.vlm_part || (item.vlm_parts && item.vlm_parts.length)) vlmRows.push(row('主部位 / 可见', [item.vlm_part, (item.vlm_parts || []).join('、')].filter(Boolean).join(' · ')));
  if (item.vlm_angle) vlmRows.push(row('深度视角', item.vlm_angle));
  if (item.focus_status) vlmRows.push(row('对焦状态', item.focus_status));
  if (item.est_size) vlmRows.push(row('预估尺码', item.est_size));
  const vlmBlock = vlmRows.length || item.comment
    ? `<section class="dossier-section"><h3 class="section-title">批注 · VLM <small>旧档</small></h3>${vlmRows.join('')}${item.comment ? `<p class="quote">${esc(item.comment)}</p>` : ''}</section>` : '';

  const exifRows = Object.entries(item.exif || {}).map(([k, v]) => row(k, v)).join('');
  const dimText = (item.w && item.h) ? `${item.w} × ${item.h}` : '按需读取中';
  const infoBlock = `<section class="dossier-section"><h3 class="section-title">著录 · 信息</h3>${row('分辨率', dimText)}${row('大小', (item.bytes / 1048576).toFixed(2) + ' MB')}${row('分册', item.folder === '.' ? '根目录' : item.folder)}${exifRows}<div class="actions"><button class="mini-btn accent" type="button" data-action="open">查看原图</button><button class="mini-btn" type="button" data-action="copy">复制路径</button><button class="mini-btn" type="button" data-action="hide">${item.hidden ? '恢复显示' : '隐藏'}</button></div></section>`;

  const stageActions = [];
  if (stage === 'detected' && item.needs_eval) {
    stageActions.push('<button class="btn btn-accent" type="button" data-action="evaluate-one">评价这张</button>');
  } else if (evaluated) {
    stageActions.push('<button class="btn btn-outline" type="button" data-action="evaluate-one">重新评价</button>');
  }
  if (!item.quick && feet.length) stageActions.push('<button class="btn btn-quiet" type="button" data-action="resegment-one">仅重分割</button>');
  const stageActionsBlock = stageActions.length ? `<div class="stage-actions">${stageActions.join('')}</div>` : '';

  const pills = [];
  if (stage !== 'idle') pills.push(`<span class="pill ${statusClass(item.status)}">${esc(item.status || '待分析')}</span>`);
  pills.push(`<span class="pill ${stageCls}">${esc(label)}${item.manual ? ' · 已微调' : ''}</span>`);
  pills.push(`<span class="folder-tail">${esc(item.folder === '.' ? '根目录' : item.folder)}</span>`);

  const pMode = effectiveOverlayMode(item, previewMode, true);
  pane.innerHTML = `<div class="dossier">
    <div class="dossier-top"><div><span class="eyebrow">PLATE ${plateNo} · 档案</span><h2>${esc(item.name)}</h2></div><button class="seal-btn ${item.fav ? 'liked' : ''}" type="button" id="inspFav" title="珍藏 / 取消珍藏" aria-label="珍藏">${icon('heart')}</button></div>
    <div class="pills">${pills.join('')}</div>
    <div class="rating-row" id="inspStars">${[1, 2, 3, 4, 5].map((n) => `<button type="button" data-star="${n}" class="${(item.rating || 0) >= n ? 'on' : ''}" title="${n} 星" aria-label="${n} 星">★</button>`).join('')}<span>${item.rating ? item.rating + ' 星' : '未评分'}</span></div>
    <div class="preview-mat"><div class="preview" id="inspPreview" title="点击进入暗房检视"><img src="${asset(item, 'thumb')}" alt="${esc(item.name)}" draggable="false"><div class="preview-overlay-host">${overlay(item, pMode)}</div>${previewModeBar(item, pMode)}</div></div>
    ${stageActionsBlock}
    ${feetBlock}
    ${scoreBlock}
    ${vlmBlock}
    ${infoBlock}
  </div>`;
}

/* ── Item updates / jobs ──────────────────────────────────── */
async function updateItem(item, fields) {
  if (!item) return;
  try {
    await send('/api/rate/' + item.id, fields);
    await load();
    heart();
    syncLbStars();
  } catch (e) { toast(e.message); }
}
async function controlAction(action) {
  if (action === 'stop' && live) live.stop();
  const payload = { action, root: serverRoot };
  if (action === 'detect' || action === 'evaluate' || action === 'resegment') {
    const scope = $('taskScope').value;
    payload.scope = scope;
    if (scope === 'page') payload.ids = state.pageItems.map((i) => i.id);
  }
  try {
    await send(action === 'resegment' ? '/api/resegment' : '/api/studio-control', payload);
    await load();
  } catch (e) { toast(e.message); }
}
async function singleAction(stage, imageId) {
  try {
    await send(stage === 'resegment' ? '/api/resegment' : '/api/studio-control', { action: stage, scope: 'one', id: imageId, root: serverRoot });
    await load();
  } catch (e) { toast(e.message); }
}
async function saveManualScores(item, values) {
  if (!item) return;
  try {
    await send('/api/studio-score/' + item.id, values ? values : { reset: true });
    toast(values ? '微调已收入档案' : '已恢复自动分数');
    await load();
  } catch (e) { toast(e.message); }
}
function taskCounts() {
  const scope = $('taskScope').value;
  if(scope==='all')return {scope,resegment:galleryIndex.counts[NAVS.length],evaluate:galleryIndex.counts[NAVS.length+1]};
  const list = state.pageItems;
  return {
    scope,
    detect: list.filter((i) => stageOf(i) === 'idle').length,
    evaluate: list.filter((i) => !!i.needs_eval).length,
    resegment: list.filter((i) => !i.quick && (i.feet || []).length).length,
  };
}

/* ── Chrome / desk status ─────────────────────────────────── */
function updateChrome() {
  const providers = Object.values(serverEngine.providers || {});
  const actual = providers.includes('TensorRT') ? 'TensorRT' : providers.includes('CUDA') ? 'CUDA' : providers.length ? 'CPU' : '';
  let label;
  if (actual === 'TensorRT' || actual === 'CUDA') label = `${actual} 加速`;
  else if (actual === 'CPU') label = 'CPU 推理';
  else label = serverEngine.status || '引擎等待';
  label = engineCaption(serverEngine,label);
  if (serverEngine.fallback && serverEngine.fallback.length) label += ' · 降级';
  $('engineLabel').textContent = label;
  $('engineBtn').classList.toggle('gpu', actual === 'TensorRT' || actual === 'CUDA');
  $('engineBtn').title = engineDetails(serverEngine);

  $('networkBtn').title = isHost ? '局域网配对' : '退出局域网配对';
  $('syncMeta').textContent = currentImport.running ? `整理中 · 已发现 ${(currentImport.done || 0).toLocaleString('zh-CN')} 张` : `已编目 ${state.items.length.toLocaleString('zh-CN')} 件`;
  $('warnBar').hidden = true;
  if (!editingEngine && serverEngine.mode) {
    if ($('engineMode').value !== serverEngine.mode) $('engineMode').value = serverEngine.mode;
  }
  $('engineStatus').style.whiteSpace='pre-line';
  $('engineStatus').textContent=engineDetails(serverEngine);
  const rows = Object.entries(serverEngine.providers || {}).map(([name, provider]) => `<div class="provider-row"><span>${esc(MODEL_LABELS[name] || name)}</span><span>${esc(provider)}</span></div>`).join('');
  $('providerList').innerHTML = rows || `<div class="provider-row"><span>模型状态</span><span>${esc(serverEngine.status || '等待加载')}</span></div>`;
  const modalBusy = !isHost || !!job.running || !!serverEngine.warming || !!serverEngine.upgrading;
  $('engineMode').disabled = modalBusy;
  $('engineApply').disabled = modalBusy;
  updateJobUI();
}
function updateJobUI() {
  const running = !!job.running;
  updateFine(state.pageItems,state.current,serverRoot);
  const importing = !!currentImport.running;
  const warming = !!serverEngine.warming;
  const counts = taskCounts();
  let text;
  if (running) {
    text = (job.paused ? '已暂停 · ' : '') + (job.phase || (job.stage === 'evaluate' ? '评价中' : '处理中'));
    text += ` · ${job.done || 0} / ${job.expected || 0}`;
    if (job.seconds > 0) {
      text += ` · ${job.seconds} 秒/件`;
      const remain = Math.max(0, (job.expected || 0) - (job.done || 0));
      if (remain > 0) text += ` · 约剩 ${duration(job.seconds * remain)}`;
    }
  } else if (importing) {
    text = `正在整理馆藏 · 已发现 ${currentImport.done || 0} 张`;
  } else if (warming) {
    text = `模型预热中 · ${serverEngine.status || '加载模型'}`;
  } else {
    text = job.phase || currentImport.phase || '就绪';
    if (text === '就绪') text = state.auto ? '自动粗检已开启 · 可随时开始评价' : '等待检测或评价';
    if ((job.errors && job.errors.length) || (currentImport.errors && currentImport.errors.length)) text = '部分任务失败';
  }
  $('jobStatusText').textContent = text;
  const orb = $('jobOrb');
  orb.classList.toggle('working', running && !job.paused);
  orb.classList.toggle('paused', running && !!job.paused);
  orb.classList.toggle('idle', !running);
  $('idleControls').hidden = running;
  $('busyControls').hidden = !running;
  $('pauseBtn').textContent = job.paused ? '继续' : '暂停';
  $('progressTrack').hidden = !running;
  if (running) {
    const total = Math.max(job.expected || 0, job.done || 0, 1);
    $('progressFill').style.width = Math.max(0, Math.min(100, ((job.done || 0) / total) * 100)) + '%';
  } else {
    $('progressFill').style.width = '0%';
  }
  $('evalBtn').disabled = running || warming || counts.evaluate === 0;
  $('evalLabel').textContent = `评价 · ${counts.evaluate} 件`;
  $('resegmentBtn').disabled = running || warming || counts.resegment === 0;
  $('resegmentBtn').title = `${counts.scope === 'page' ? '本页' : '全库'}已有 ${counts.resegment} 件带检测框，重分割会保留分类与手动评分`;
  $('taskScope').disabled = running || warming;
  $('taskScope').title = counts.scope === 'page' ? '当前范围：本页' : '当前范围：全部待处理图片';
  $('rescanBtn').disabled = running || importing;
  $('forceBtn').disabled = running || warming;
  const errors = [...(currentImport.errors || []), ...(job.errors || [])];
  $('warnBar').hidden = errors.length === 0;
  $('warnBar').textContent = errors.length ? `${errors.length} 项失败 · ${errors[0]}` : '';
  updateTimings();
}
function updateTimings() {
  const el = $('timingText');
  const t = job.timings || {};
  const labels = { load: '加载', detect: '定位', decode: '解码', segment: '分割', classify: '评价', write: '写入' };
  const parts = Object.entries(labels)
    .filter(([k]) => t[k] != null && (t[k] > 0 || !['load', 'decode', 'classify'].includes(k)))
    .map(([k, l]) => `${l} ${Math.round(t[k])}ms`);
  el.textContent = parts.join(' · ');
  el.hidden = !parts.length;
}

/* ── Live automatic detection queue ───────────────────────── */
function scheduleLive() {
  if (!state.auto || !live || !serverRoot || serverEngine.warming) return;
  live.schedule();
}

/* ── Loading ──────────────────────────────────────────────── */
async function load() {
  const seq = ++loadSeq;
  clearTimeout(pollTimer);
  try {
    const res = await http(`/api/studio-list?since=${cursor}&instance=${encodeURIComponent(serverInstance)}`);
    if (seq !== loadSeq) return;
    const rootChanged = serverRoot !== res.root;
    if (rootChanged && !$('viewer').hidden) closeViewer();
    serverRoot = res.root;
    $('folderPath').textContent = res.root;
    $('folderBtn').title = '切换馆藏目录 · ' + res.root;
    serverInstance = res.instance;
    cursor = res.revision;
    isHost = !!res.local;
    job = res.state || {};
    currentImport = res.importing || {};
    serverEngine = res.engine || {};
    if (rootChanged) {
      state.view = 0;
      state.current = null;
      resetFilters(true);
      randomMap.clear();
      lastFolderKey = null;
    }
    if (res.full || rootChanged) fileMap.clear();
    for (const item of res.items || []) {
      fileMap.set(item.id, item);
      if (!randomMap.has(item.id)) randomMap.set(item.id, Math.random());
    }
    if (!res.full && !rootChanged && res.items.length && galleryIndex.patch(state.items,state.shown,res.items)){
      renderNav();
      displayPage(false,res.items);
    } else if (res.full || rootChanged || res.items.length) {
    state.items = Array.from(fileMap.values());
    const counts = new Map();
    for (const item of state.items) counts.set(item.token, (counts.get(item.token) || 0) + 1);
    for (const item of state.items) item.dup = (counts.get(item.token) || 0) > 1;
    galleryIndex.index(state.items);
    refreshFolders(res.full || rootChanged);
    apply(rootChanged);
    } else { updateChrome(); scheduleLive(); }
    pollTimer = nextRefresh(load);
  } catch (e) {
    if (seq !== loadSeq) return;
    console.error(e);
    if (!/重新配对/.test(String(e && e.message))) toast('连接中断，正在重试…');
    pollTimer = setTimeout(load, 4500);
  }
}

/* ── Folder / export / engine / LAN ───────────────────────── */
async function chooseFolder() {
  if (!isHost) { await openDirsModal(); return; }
  const btn = $('folderBtn');
  if (btn.disabled) return;
  const old = serverRoot;
  btn.disabled = true;
  $('folderPath').textContent = '正在换册…';
  clearTimeout(pollTimer);
  if (typeof disconnectStream === 'function') disconnectStream();
  try {
    const res = await send('/api/choose-folder', {});
    if (res.cancelled) $('folderPath').textContent = old;
    else toast('已换到新的馆藏');
  } catch (e) {
    $('folderPath').textContent = old;
    toast(e.message);
  } finally {
    btn.disabled = false;
    await load();
  }
}
async function openDirsModal() {
  try {
    const res = await http('/api/directories');
    const list = $('dirList');
    list.replaceChildren();
    const paths = res.paths || [];
    if (!paths.length) {
      const p = document.createElement('p');
      p.className = 'dialog-note';
      p.textContent = '主人还没有开放任何目录。';
      list.append(p);
    }
    for (const path of paths) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'dir-item';
      b.textContent = path;
      b.disabled = path === serverRoot;
      b.addEventListener('click', async () => {
        try { await send('/api/directory', { path }); $('dirsDialog').close(); toast('已换册'); await load(); }
        catch (e) { toast(e.message); }
      });
      list.append(b);
    }
    $('dirsDialog').showModal();
  } catch (e) { toast(e.message); }
}
function csvCell(v) { return '"' + String(v ?? '').replaceAll('"', '""') + '"'; }
function exportCSV() {
  if (!state.shown.length) { toast('当前没有可导出的图版'); return; }
  const header = ['文件', '分册', '状态', '阶段', '占比%', '总像素', '星级', '珍藏', '区域', '穿着', '视角', '部位', '方向角', '清晰度', '区域像素', '框坐标', '定位模型', '检测分值', '待确认', '白皙度', '红润度', '光泽度', '综合质感', '手动微调', '预估尺码', '批注'];
  const rows = [];
  for (const item of state.shown) {
    const feet = item.feet && item.feet.length ? item.feet : [null];
    for (let n = 0; n < feet.length; n++) {
      const f = feet[n] || {};
      rows.push([item.path, item.folder, item.status, item.stage_label, item.percent, item.pixels, item.rating, item.fav,
        f.wear ? n + 1 : '', f.wear, f.view, (f.parts || []).join(' '), f.angle, f.sharp, f.pixels,
        f.box ? f.box.join(' ') : '', f.source, f.score, f.uncertain,
        metric(item, 'white'), metric(item, 'rosy'), metric(item, 'gloss'), metric(item, 'beauty'), item.manual ? 1 : 0,
        item.est_size, item.comment]);
    }
  }
  const csv = [header, ...rows].map((r) => r.map(csvCell).join(',')).join('\r\n');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob(['\ufeff', csv], { type: 'text/csv;charset=utf-8' }));
  a.download = 'Vellum-Feet-Detector.csv';
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 4000);
  toast(`已导出 ${state.shown.length} 件图版的目录`);
}
async function exportCopies() {
  if (!isHost) { toast('只有主机可以复制原图'); return; }
  if (exportBusy) return;
  if (!state.shown.length) { toast('当前没有可导出的图版'); return; }
  if (state.shown.length > 5000) { toast('单次最多复制 5000 件，请先筛选'); return; }
  exportBusy = true;
  $('copyExportBtn').disabled = true;
  if (typeof disconnectStream === 'function') disconnectStream();
  try {
    const res = await send('/api/export-copy', { ids: state.shown.map((i) => i.id) });
    if (res.cancelled) toast('已取消复制');
    else toast(`已复制 ${res.copied || 0} 件到 ${res.destination || ''}`);
  } catch (e) { toast(e.message); }
  finally { exportBusy = false; $('copyExportBtn').disabled = false; }
}

/* ── Theme / layout / panes ───────────────────────────────── */
function setTheme(theme, save = true) {
  const value = theme === 'night' ? 'night' : 'paper';
  document.documentElement.dataset.theme = value;
  $('themeIcon').setAttribute('href', value === 'night' ? '#i-sun' : '#i-moon');
  $('themeBtn').title = value === 'night' ? '切换到纸本' : '切换到夜读';
  if (save) { prefs.theme = value; savePrefs(); toast(value === 'night' ? '夜读模式' : '纸本模式'); }
}
function setLayout(value, save = true) {
  state.layout = value === 'salon' ? 'salon' : 'sheet';
  $('sheetBtn').classList.toggle('active', state.layout === 'sheet');
  $('salonBtn').classList.toggle('active', state.layout === 'salon');
  if (save) { prefs.layout = state.layout; savePrefs(); }
  layout();
}
function setPanes() {
  const defaultRight = window.innerWidth >= 1180;
  const defaultLeft = window.innerWidth >= 900;
  const leftOpen = prefs.left === undefined ? defaultLeft : !!prefs.left;
  const rightOpen = prefs.right === undefined ? defaultRight : !!prefs.right;
  $('shell').classList.toggle('left-closed', !leftOpen);
  $('shell').classList.toggle('right-closed', !rightOpen);
}

/* ── Lightbox ─────────────────────────────────────────────── */
function heart() {
  const on = !!(state.current && state.current.fav);
  $('lbFav').innerHTML = icon('heart');
  $('lbFav').classList.toggle('liked', on);
}
function syncLbStars() {
  const rating = (state.current && state.current.rating) || 0;
  for (const b of $('lbStars').children) b.classList.toggle('on', +b.dataset.star <= rating);
}
function requestMode(mode) {
  live.viewerModeClick(state.current,mode,()=>state.current,setMode);
}
function setMode(mode) {
  const item = state.current;
  if (!item) return;
  viewerMode = effectiveOverlayMode(item, mode);
  $('viewerOverlay').innerHTML = overlay(item, viewerMode);
  for (const b of $('viewerDock').querySelectorAll('[data-mode]')) {
    b.classList.toggle('active', b.dataset.mode === viewerMode);
    b.disabled = false;
  }
}
function fitScale() {
  const item = state.current;
  if (!item) return 1;
  const iw = item.w || $('viewerImg').naturalWidth || 1200;
  const ih = item.h || $('viewerImg').naturalHeight || 900;
  return Math.min(window.innerWidth / Math.max(1, iw), Math.max(100, window.innerHeight - 150) / Math.max(1, ih));
}
function drawTransform() {
  const item = state.current;
  if (!item) return;
  const iw = item.w || $('viewerImg').naturalWidth || 1200;
  const ih = item.h || $('viewerImg').naturalHeight || 900;
  const w = scale * iw, h = scale * ih;
  dx = Math.max(32 - w, Math.min(dx, window.innerWidth - 32));
  dy = Math.max(32 - h, Math.min(dy, window.innerHeight - 32));
  const canvas = $('viewerCanvas');
  canvas.style.left = dx + 'px';
  canvas.style.top = dy + 'px';
  canvas.style.width = w + 'px';
  canvas.style.height = h + 'px';
  $('zoomReadout').textContent = Math.round(scale * 100) + '%';
}
function fit() {
  const item = state.current;
  if (!item) return;
  const iw = item.w || $('viewerImg').naturalWidth || 1200;
  const ih = item.h || $('viewerImg').naturalHeight || 900;
  scale = fitScale();
  dx = (window.innerWidth - scale * iw) / 2;
  dy = (window.innerHeight - scale * ih) / 2;
  drawTransform();
}
function zoomTo(z, x, y) {
  const item = state.current;
  if (!item) return;
  const cx = x ?? window.innerWidth / 2, cy = y ?? window.innerHeight / 2;
  const min = fitScale() * 0.35, max = Math.max(6, fitScale() * 3);
  z = Math.max(min, Math.min(max, z));
  dx = cx - (cx - dx) * z / scale;
  dy = cy - (cy - dy) * z / scale;
  scale = z;
  drawTransform();
}
function openViewer(mode = 'none') {
  const item = state.current;
  if (!item) return;
  const idx = state.shown.findIndex((x) => x.id === item.id);
  $('viewer').hidden = false;
  $('lbPlate').textContent = 'PLATE ' + pad4(idx >= 0 ? idx + 1 : 0);
  $('lbTitle').textContent = item.name;
  $('lbCounter').textContent = idx >= 0 ? `第 ${idx + 1} / ${state.shown.length.toLocaleString('zh-CN')} 件` : '';
  $('viewerImg').onload = () => {
    if (state.current === item && $('viewerImg').naturalWidth && $('viewerImg').naturalHeight) {
      const hadDims = !!(item.w && item.h);
      item.w = $('viewerImg').naturalWidth;
      item.h = $('viewerImg').naturalHeight;
      if (!hadDims) { fit(); setMode(viewerMode); details(); }
    }
  };
  $('viewerImg').src = asset(item, 'original');
  $('viewerImg').alt = item.name;
  setMode(mode || 'none');
  heart();
  syncLbStars();
  fit();
}
function closeViewer() {
  live.cancelView();
  $('viewer').hidden = true;
  $('viewerImg').removeAttribute('src');
  $('viewerOverlay').innerHTML = '';
  if (document.fullscreenElement && document.exitFullscreen) document.exitFullscreen().catch(() => {});
  revealCurrent();
}
function move(step) {
  if (!state.shown.length || !state.current) return;
  const idx = state.shown.findIndex((x) => x.id === state.current.id);
  if (idx < 0) return;
  const next = state.shown[(idx + step + state.shown.length) % state.shown.length];
  const pageIdx = Math.floor(state.shown.indexOf(next) / state.pageSize) + 1;
  if (!state.pageItems.some((x) => x.id === next.id)) goPage(pageIdx, next);
  else { state.current = next; apply(false); }
  revealCurrent();
  if (!$('viewer').hidden) openViewer(viewerMode);
}
function toggleFullscreen() {
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
  else $('viewer').requestFullscreen().catch(() => toast('当前浏览器不支持全屏'));
}
function zoomToFoot(item, idx) {
  const f = (item.feet || [])[idx];
  if (!f || !Array.isArray(f.box) || f.box.length !== 4) return;
  openViewer('box');
  const [x, y, X, Y] = f.box;
  scale = Math.min(3, window.innerWidth * 0.78 / Math.max(1, X - x), window.innerHeight * 0.68 / Math.max(1, Y - y));
  dx = (window.innerWidth - (x + X) * scale) / 2;
  dy = (window.innerHeight - (y + Y) * scale) / 2;
  drawTransform();
}

/* ── Event bindings ───────────────────────────────────────── */
$('navList').addEventListener('click', (e) => {
  const b = e.target.closest('[data-view]');
  if (!b) return;
  state.view = +b.dataset.view;
  resetFilters(true);
  apply(true);
});
$('filterList').addEventListener('click', (e) => {
  const b = e.target.closest('[data-term-k]');
  if (!b) return;
  const k = b.dataset.termK, v = b.dataset.termV;
  const arr = state.filters[k] || [];
  state.filters[k] = arr.includes(v) ? arr.filter((x) => x !== v) : [...arr, v];
  if (!state.filters[k].length) delete state.filters[k];
  renderFilters();
  apply(true);
});
$('resetFilters').addEventListener('click', () => { resetFilters(false); apply(true); });
['areaRange', 'focusRange', 'beautyRange'].forEach((id) => $(id).addEventListener('input', () => { syncOutputs(); apply(true); }));
['starsSelect', 'folderSelect'].forEach((id) => $(id).addEventListener('change', () => apply(true)));
$('query').addEventListener('input', () => apply(true));
$('sortSelect').addEventListener('change', () => apply(true));
$('pageSizeSelect').addEventListener('change', () => {
  state.pageSize = +$('pageSizeSelect').value;
  prefs.pageSize = state.pageSize;
  savePrefs();
  apply(true);
});
$('sizeRange').addEventListener('input', () => { prefs.size = +$('sizeRange').value; savePrefs(); layout(); });
$('sheetBtn').addEventListener('click', () => setLayout('sheet'));
$('salonBtn').addEventListener('click', () => setLayout('salon'));
$('toggleLeft').addEventListener('click', () => { const closed = $('shell').classList.toggle('left-closed'); prefs.left = !closed; savePrefs(); });
$('toggleRight').addEventListener('click', () => { const closed = $('shell').classList.toggle('right-closed'); prefs.right = !closed; savePrefs(); });
$('prevPage').addEventListener('click', () => goPage(state.page - 1));
$('nextPage').addEventListener('click', () => goPage(state.page + 1));
$('pageInput').addEventListener('change', (e) => goPage(e.target.value));
$('pageInput').addEventListener('keydown', (e) => { if (e.key === 'Enter') e.target.blur(); });
$('taskScope').addEventListener('change', () => {
  prefs.taskScope = $('taskScope').value;
  savePrefs();
  updateChrome();
});
$('autoToggle').addEventListener('change', () => {
  state.auto = $('autoToggle').checked;
  prefs.auto = state.auto;
  savePrefs();
  if (!state.auto && live) live.stop();
  else if (live) live.resume();
  updateChrome();
});
$('folderBtn').addEventListener('click', chooseFolder);
$('rescanBtn').addEventListener('click', () => controlAction('scan'));
$('evalBtn').addEventListener('click', () => controlAction('evaluate'));
$('resegmentBtn').addEventListener('click', () => controlAction('resegment'));
$('pauseBtn').addEventListener('click', () => controlAction(job.paused ? 'resume' : 'pause'));
$('stopBtn').addEventListener('click', () => controlAction('stop'));
$('themeBtn').addEventListener('click', () => setTheme(document.documentElement.dataset.theme === 'night' ? 'paper' : 'night'));
$('moreBtn').addEventListener('click', (e) => { e.stopPropagation(); $('moreMenu').hidden = !$('moreMenu').hidden; });
document.addEventListener('click', (e) => { if (!e.target.closest('.anchor')) $('moreMenu').hidden = true; });
$('helpBtn').addEventListener('click', () => { $('moreMenu').hidden = true; $('guideDialog').showModal(); });
$('forceBtn').addEventListener('click', () => {
  $('moreMenu').hidden = true;
  if (!confirm('重新检测全部图版会覆盖现有检测框并重置所有评价，继续吗？')) return;
  controlAction('force');
});
$('copyExportBtn').addEventListener('click', () => { $('moreMenu').hidden = true; exportCopies(); });
$('csvBtn').addEventListener('click', () => { $('moreMenu').hidden = true; exportCSV(); });

$('networkBtn').addEventListener('click', async () => {
  if (!isHost) {
    try { await send('/api/logout', {}); location.reload(); } catch (e) { toast(e.message); }
    return;
  }
  try {
    const info = await http('/api/network');
    $('lanUrl').textContent = info.url || info.message || '暂时不可用';
    $('lanCode').textContent = info.code || '—';
    $('lanFp').textContent = info.fingerprint || '—';
    $('lanDialog').showModal();
  } catch (e) { toast(e.message); }
});
$('copyUrl').addEventListener('click', () => {
  const t = $('lanUrl').textContent.trim();
  if (!t || t === '正在获取…' || t === '暂时不可用') { toast('还没有可复制的地址'); return; }
  copyText(t, '局域网地址');
});
$('copyCode').addEventListener('click', () => {
  const t = $('lanCode').textContent.trim();
  if (!t || t === '—') { toast('还没有可复制的配对码'); return; }
  copyText(t, '配对码');
});
$('engineBtn').addEventListener('click', () => {
  editingEngine = false;
  if (serverEngine.mode) $('engineMode').value = serverEngine.mode;
  updateChrome();
  $('engineDialog').showModal();
});
$('engineMode').addEventListener('change', () => { editingEngine = true; });
$('engineDialog').addEventListener('close', () => { editingEngine = false; });
$('engineApply').addEventListener('click', async () => {
  if (!isHost) return;
  const btn = $('engineApply');
  btn.disabled = true;
  try {
    await send('/api/engine', { mode: $('engineMode').value, warm: true, reload: true });
    $('engineDialog').close();
    toast('推理后端已切换，模型正在预热');
    await load();
  } catch (e) {
    $('engineStatus').textContent = e.message;
    btn.disabled = false;
  }
});
document.querySelectorAll('[data-close]').forEach((btn) => btn.addEventListener('click', () => $(btn.dataset.close).close()));
document.querySelectorAll('dialog.paper-dialog').forEach((dlg) => dlg.addEventListener('click', (e) => { if (e.target === dlg) dlg.close(); }));

/* Inspector events */
$('inspector').addEventListener('click', (e) => {
  const item = state.current;
  if (!item) return;
  if (e.target.closest('#inspFav')) { updateItem(item, { fav: item.fav ? 0 : 1 }); return; }
  const star = e.target.closest('[data-star]');
  if (star) {
    const n = +star.dataset.star;
    updateItem(item, { rating: item.rating === n ? 0 : n });
    return;
  }
  const pview = e.target.closest('[data-pview]');
  if (pview) {
    previewMode = pview.dataset.pview;
    const m = effectiveOverlayMode(item, previewMode, true);
    const host = $('inspPreview')?.querySelector('.preview-overlay-host');
    if (host) host.innerHTML = overlay(item, m);
    $('inspPreview')?.querySelectorAll('[data-pview]').forEach((b) => b.classList.toggle('active', b.dataset.pview === m));
    return;
  }
  if (e.target.closest('#inspPreview')) { openViewer(effectiveOverlayMode(item, previewMode, true)); return; }
  const zoom = e.target.closest('[data-zoom]');
  if (zoom) { zoomToFoot(item, +zoom.dataset.zoom); return; }
  const act = e.target.closest('[data-action]');
  if (!act) return;
  const action = act.dataset.action;
  if (action === 'evaluate-one') { singleAction('evaluate', item.id); return; }
  if (action === 'resegment-one') { singleAction('resegment', item.id); return; }
  if (action === 'save-manual') {
    const box = act.closest('.manual-box');
    const values = {};
    box.querySelectorAll('input[data-manual]').forEach((input) => { values[input.dataset.manual] = +input.value; });
    saveManualScores(item, values);
    return;
  }
  if (action === 'reset-manual') { saveManualScores(item, null); return; }
  if (action === 'open') openViewer();
  else if (action === 'copy') copyText(item.path, '路径');
  else if (action === 'hide') updateItem(item, { hidden: item.hidden ? 0 : 1 });
});
$('inspector').addEventListener('input', (e) => {
  const range = e.target.closest('input[data-manual]');
  if (!range) return;
  const out = range.closest('.manual-field')?.querySelector('output');
  if (out) out.textContent = (+range.value).toFixed(1);
});

/* Lightbox events */
$('lbStars').innerHTML = [1, 2, 3, 4, 5].map((n) => `<button type="button" data-star="${n}" title="${n} 星">★</button>`).join('');
$('lbStars').addEventListener('click', (e) => {
  const b = e.target.closest('[data-star]');
  if (!b || !state.current) return;
  const n = +b.dataset.star;
  updateItem(state.current, { rating: state.current.rating === n ? 0 : n });
});
$('lbClose').addEventListener('click', closeViewer);
$('lbPrev').addEventListener('click', () => move(-1));
$('lbNext').addEventListener('click', () => move(1));
$('lbFav').addEventListener('click', () => { if (state.current) updateItem(state.current, { fav: state.current.fav ? 0 : 1 }); });
$('viewerDock').addEventListener('click', (e) => {
  const b = e.target.closest('button');
  if (!b) return;
  if (b.dataset.mode) requestMode(b.dataset.mode);
});
$('zoomOut').addEventListener('click', () => zoomTo(scale / 1.3));
$('zoomIn').addEventListener('click', () => zoomTo(scale * 1.3));
$('zoomFit').addEventListener('click', fit);
$('zoomReadout').addEventListener('click', () => { if (Math.abs(scale - 1) < 0.01) fit(); else zoomTo(1); });
$('fullscreenBtn').addEventListener('click', toggleFullscreen);
$('viewerStage').addEventListener('wheel', (e) => {
  if ($('viewer').hidden) return;
  e.preventDefault();
  zoomTo(scale * (e.deltaY < 0 ? 1.2 : 1 / 1.2), e.clientX, e.clientY);
}, { passive: false });
$('viewerStage').addEventListener('dblclick', (e) => { if (Math.abs(scale - 1) < 0.01) fit(); else zoomTo(1, e.clientX, e.clientY); });
$('viewerStage').addEventListener('pointerdown', (e) => {
  if (e.button !== 0) return;
  drag = [e.clientX - dx, e.clientY - dy];
  try { $('viewerStage').setPointerCapture(e.pointerId); } catch { /* ignore */ }
});
$('viewerStage').addEventListener('pointermove', (e) => {
  if (!drag) return;
  dx = e.clientX - drag[0];
  dy = e.clientY - drag[1];
  drawTransform();
});
const endDrag = (e) => {
  drag = null;
  try { $('viewerStage').releasePointerCapture(e.pointerId); } catch { /* ignore */ }
};
$('viewerStage').addEventListener('pointerup', endDrag);
$('viewerStage').addEventListener('pointercancel', endDrag);
window.addEventListener('resize', () => { if (!$('viewer').hidden) fit(); });

/* Keyboard shortcuts */
window.addEventListener('keydown', (e) => {
  if (document.querySelector('dialog[open]')) return;
  const target = e.target instanceof Element ? e.target : document.body;
  const typing = !!target.closest('input, textarea, select, [contenteditable="true"]');
  if (typing) return;
  if (e.key === '/' && $('viewer').hidden) {
    e.preventDefault();
    $('query').focus();
    $('query').select();
    return;
  }
  if (!$('viewer').hidden) {
    const k = e.key;
    if (k === 'Escape') { e.preventDefault(); closeViewer(); }
    else if (k === 'ArrowLeft' || k === 'ArrowRight') { e.preventDefault(); move(k === 'ArrowRight' ? 1 : -1); }
    else if (k === ' ') { e.preventDefault(); if (state.current) updateItem(state.current, { fav: state.current.fav ? 0 : 1 }); }
    else if (/^[0-5]$/.test(k)) { e.preventDefault(); if (state.current) updateItem(state.current, { rating: +k }); }
    else if (k.toLowerCase() === 'b') { e.preventDefault(); requestMode(viewerMode === 'box' ? 'none' : 'box'); }
    else if (k.toLowerCase() === 'm') { e.preventDefault(); requestMode(state.current?.pixels ? nextMaskMode(viewerMode) : 'mask'); }
    else if (k.toLowerCase() === 'f') { e.preventDefault(); toggleFullscreen(); }
    return;
  }
  const onButton = !!target.closest('button, a, select');
  if ((e.key === ' ' || e.key === 'Enter') && onButton) return;
  if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') { e.preventDefault(); move(e.key === 'ArrowRight' ? 1 : -1); }
  else if (e.key === ' ') { e.preventDefault(); if (state.current) updateItem(state.current, { fav: state.current.fav ? 0 : 1 }); }
  else if (/^[0-5]$/.test(e.key)) { e.preventDefault(); if (state.current) updateItem(state.current, { rating: +e.key }); }
  else if (e.key === 'Enter') { e.preventDefault(); if (state.current) openViewer(); }
  else if (e.key.toLowerCase() === 'f') { e.preventDefault(); if (state.current) { openViewer(); toggleFullscreen(); } }
});

/* ── Boot ─────────────────────────────────────────────────── */
if ([12, 24, 48, 96].includes(prefs.pageSize)) {
  state.pageSize = prefs.pageSize;
  $('pageSizeSelect').value = String(state.pageSize);
}
if (typeof prefs.size === 'number' && Number.isFinite(prefs.size)) {
  $('sizeRange').value = Math.max(180, Math.min(420, prefs.size));
}
if (prefs.taskScope === 'all' || prefs.taskScope === 'page') $('taskScope').value = prefs.taskScope;
state.auto = prefs.auto !== false;
$('autoToggle').checked = state.auto;
setTheme(prefs.theme === 'night' ? 'night' : 'paper', false);
setLayout(prefs.layout === 'salon' ? 'salon' : 'sheet', false);
setPanes();
syncOutputs();
renderFilters();
live = livePage(() => ({ root: serverRoot, number: state.page, items: state.pageItems, pending: (i) => stageOf(i) === 'idle' }));
new ResizeObserver(() => layout()).observe($('galleryView'));
$('galleryView').addEventListener('scroll', () => {
  if (scrollFrame) return;
  scrollFrame = requestAnimationFrame(() => { scrollFrame = 0; paint(); });
}, { passive: true });
document.addEventListener('visibilitychange', () => { if (!document.hidden) load(); });
load();
