'use strict';

/* ── Small helpers ─────────────────────────────────────────── */
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const asNum = (v) => {
  if (typeof v === 'number') return Number.isFinite(v) ? v : null;
  if (typeof v === 'string' && v.trim() !== '' && Number.isFinite(+v)) return +v;
  return null;
};
const fmtPercent = (n) => { const v = asNum(n); return v === null ? '—' : v.toFixed(2) + '%'; };
const fmtNum = (n) => { const v = asNum(n); return v === null ? '—' : Math.round(v).toLocaleString('zh-CN'); };
const fmt1 = (n) => { const v = asNum(n); return v === null ? '—' : v.toFixed(1); };
const focusLabel = (v) => { const n = asNum(v); return n === null ? '—' : n >= 65 ? '较清晰' : n >= 45 ? '一般' : '偏模糊'; };
const duration = (seconds) => {
  if (!Number.isFinite(seconds) || seconds <= 0) return '';
  if (seconds < 60) return Math.ceil(seconds) + ' 秒';
  if (seconds < 3600) return Math.ceil(seconds / 60) + ' 分钟';
  return Math.floor(seconds / 3600) + ' 小时 ' + Math.ceil((seconds % 3600) / 60) + ' 分钟';
};
const asset = (i, kind) => `/asset/${i.id}/${kind}?v=${encodeURIComponent(i.token || '')}${kind === 'mask' ? '&m=' + (i.mask_version || 0) : ''}`;
const ORDER = new Intl.Collator('zh', { numeric: true });

const ICON_PARTS = {
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>',
  search: '<circle cx="11" cy="11" r="6.5"/><path d="m16 16 4.5 4.5"/>',
  refresh: '<path d="M20 5v5h-5"/><path d="M4 19v-5h5"/><path d="M6.3 8.5A7 7 0 0 1 19 10"/><path d="M17.7 15.5A7 7 0 0 1 5 14"/>',
  wifi: '<path d="M4 9a12 12 0 0 1 16 0"/><path d="M7 12.5a7.5 7.5 0 0 1 10 0"/><path d="M10 16a3 3 0 0 1 4 0"/><circle cx="12" cy="19" r=".9" fill="currentColor" stroke="none"/>',
  more: '<circle cx="5" cy="12" r="1.5" fill="currentColor" stroke="none"/><circle cx="12" cy="12" r="1.5" fill="currentColor" stroke="none"/><circle cx="19" cy="12" r="1.5" fill="currentColor" stroke="none"/>',
  export: '<path d="M12 15V4"/><path d="m8 8 4-4 4 4"/><path d="M5 14v4a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-4"/>',
  table: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18M9 4v16"/>',
  sparkle: '<path d="M12 3.5 13.7 8.3 18.5 10 13.7 11.7 12 16.5 10.3 11.7 5.5 10 10.3 8.3Z"/><path d="M18.5 15.5 19.4 18 22 18.9 19.4 19.8 18.5 22.3 17.6 19.8 15 18.9 17.6 18Z"/>',
  help: '<circle cx="12" cy="12" r="9"/><path d="M9.3 9a2.8 2.8 0 1 1 4.2 2.4c-.9.5-1.5 1.1-1.5 2.1"/><circle cx="12" cy="17" r=".8" fill="currentColor" stroke="none"/>',
  shield: '<path d="M12 3 5 6v5c0 4.5 2.9 8.2 7 10 4.1-1.8 7-5.5 7-10V6Z"/><path d="m9 12 2 2 4-4"/>',
  panelLeft: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/>',
  panelRight: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M15 4v16"/>',
  gridSize: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
  grid: '<rect x="3" y="3" width="8" height="8" rx="1.5"/><rect x="13" y="3" width="8" height="8" rx="1.5"/><rect x="3" y="13" width="8" height="8" rx="1.5"/><rect x="13" y="13" width="8" height="8" rx="1.5"/>',
  masonry: '<rect x="3" y="3" width="8" height="11" rx="1.5"/><rect x="14" y="3" width="7" height="6" rx="1.5"/><rect x="3" y="17" width="8" height="4" rx="1.5"/><rect x="14" y="12" width="7" height="9" rx="1.5"/>',
  image: '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="8.5" cy="9.5" r="1.5"/><path d="m4 17 5-5 4 4 3-3 4 4"/>',
  close: '<path d="M6 6l12 12M18 6 6 18"/>',
  maximize: '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
  heart: '<path d="M12 20.3 4.7 13.2C1.2 9.5 6.1 3.7 12 8.2c5.9-4.5 10.8 1.3 7.3 5Z"/>',
  duplicate: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M5 16H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1"/>',
  hidden: '<path d="M3 3l18 18"/><path d="M10.6 6.2A11.5 11.5 0 0 1 21 12a17 17 0 0 1-3.2 3.9M6.5 7.6A17 17 0 0 0 3 12a17 17 0 0 0 13.5 6.9"/><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2"/>',
};
function icon(name) {
  return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICON_PARTS[name] || ICON_PARTS.image}</svg>`;
}
document.querySelectorAll('[data-icon]').forEach((el) => { el.outerHTML = icon(el.dataset.icon); });

/* ── Static configuration ──────────────────────────────────── */
const PAGE_SIZES = [12, 24, 48, 96];
const NAVS = [
  { label: '全部图片', icon: 'image', test: (i) => !i.hidden },
  { label: '我的收藏', icon: 'heart', test: (i) => !!i.fav && !i.hidden },
  { label: '待确认', icon: 'search', test: (i) => !i.hidden && i.status === '待确认' },
  { label: '重复图片', icon: 'duplicate', test: (i) => !i.hidden && !!i.dup },
  { label: '已隐藏', icon: 'hidden', test: (i) => !!i.hidden },
];
const FILTER_GROUPS = {
  stage: { label: '处理阶段', options: ['待检测', '已粗检', '待评价', '已评价', '已检测'] },
  status: { label: '识别结果', options: ['已检出', '待确认', '未检出', '待分析'] },
  wear: { label: '穿着状态', options: ['裸足', '露脚鞋', '丝袜', '袜子', '其他鞋', '不确定'] },
  parts: { label: '可见部位', options: ['脚趾', '脚背', '脚底', '后脚跟', '足弓'] },
  view: { label: '观察方向', options: ['脚背', '脚底', '侧面', '后跟'] },
};
const MODEL_LABELS = {
  yolox: '人体检测 · YOLOX',
  'rtmw-dw-x-l': '姿态关键点 · RTMW',
  footyolo: '脚部检测 · YOLOv8x',
  vision_encoder: '轮廓编码器',
  vision_encoder_quantized: '轮廓编码器（量化）',
  prompt_encoder_mask_decoder: '轮廓提示 / 掩码解码',
  vision_model_quantized: '穿着与部位 · CLIP 视觉',
  text_model_quantized: '标签语义 · CLIP 文本',
  vision_model: '穿着与部位 · CLIP 视觉',
  text_model: '标签语义 · CLIP 文本',
};

/* ── Application state ────────────────────────────────────── */
const workspace = document.querySelector('.workspace');
const state = {
  items: [], shown: [], pageItems: [], current: null,
  view: 0, filters: {}, page: 1, pageSize: 24, flow: true,
};
let positions = [];
let cursor = -1, serverInstance = '', serverRoot = '';
let isHost = true, job = {}, currentImport = {}, serverEngine = {};
let fileMap = new Map(), randomMap = new Map();
let pollTimer = 0, loadSeq = 0, toastTimer = 0, scrollFrame = 0;
let renderedPageKey = '', renderedDetailKey = '', lastFolderKey = null;
let viewerMode = 'none', scale = 1, dx = 0, dy = 0, drag = null;
let editingEngine = false, exportBusy = false;

const PREF_KEY = 'feet-atelier-prefs';
let prefs = {};
try { prefs = JSON.parse(localStorage.getItem(PREF_KEY) || '{}') || {}; } catch { prefs = {}; }
function savePrefs() { try { localStorage.setItem(PREF_KEY, JSON.stringify(prefs)); } catch { /* storage may be disabled */ } }

/* ── Toasts, HTTP ─────────────────────────────────────────── */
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
const send = (url, payload) => http(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
async function copyText(text, label) {
  try {
    await navigator.clipboard.writeText(String(text));
    toast(`${label || '内容'}已复制`);
  } catch {
    const ta = document.createElement('textarea');
    ta.value = String(text);
    ta.style.cssText = 'position:fixed;left:-9999px;top:0;opacity:0';
    document.body.append(ta);
    ta.select();
    try { document.execCommand('copy'); toast(`${label || '内容'}已复制`); } catch { toast('复制失败，请手动选择文本'); }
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
    item.name, item.folder, item.status, item.stage_label, item.vlm_wear, item.vlm_wear_detail, item.vlm_part,
    item.vlm_angle, item.focus_status, item.est_size, item.comment, (item.vlm_parts || []).join(' '),
    ...feet.flatMap((f) => [f.wear, f.view, f.source, (f.parts || []).join(' ')]),
  ].filter(Boolean).join(' ').toLowerCase();
}
function statusClass(s) { return s === '已检出' ? 'ok' : s === '待确认' ? 'warn' : s === '待分析' ? 'pending' : ''; }
function row(label, value) { return `<div class="data-row"><span>${esc(label)}</span><b>${esc(value ?? '—')}</b></div>`; }

/* ── Navigation / filters UI ──────────────────────────────── */
const galleryIndex=incrementalGallery([...NAVS.map(n=>n.test),i=>!i.quick&&i.feet?.length,i=>i.needs_eval]);
function renderNav() {
  $('navViews').innerHTML = NAVS.map((nav, idx) => {
    const count = galleryIndex.counts[idx];
    return `<button type="button" class="nav-btn ${idx === state.view ? 'active' : ''}" data-nav="${idx}">${icon(nav.icon)}<span>${esc(nav.label)}</span><span class="nav-count">${count}</span></button>`;
  }).join('');
  $('viewHeading').textContent = NAVS[state.view].label;
}
function renderFilters() {
  $('filterGroups').innerHTML = Object.entries(FILTER_GROUPS).map(([key, def]) => {
    const active = state.filters[key] || [];
    return `<div class="filter-block"><h4>${esc(def.label)}</h4><div class="chip-wrap">${def.options.map((opt) => `<button type="button" class="chip ${active.includes(opt) ? 'active' : ''}" data-filter-k="${key}" data-filter-v="${esc(opt)}">${esc(opt)}</button>`).join('')}</div></div>`;
  }).join('');
}
function syncRangeOutputs() {
  const area = +$('areaSlider').value;
  $('areaVal').textContent = area.toFixed(1).replace(/\.0$/, '') + '%';
  $('focusVal').textContent = String(+$('focusSlider').value);
  const beauty = +$('beautySlider').value;
  $('beautyVal').textContent = beauty === 0 ? '不限' : '≥ ' + beauty.toFixed(1);
}
function resetFilters(resetSort = false) {
  state.filters = {};
  $('query').value = '';
  $('areaSlider').value = 0;
  $('focusSlider').value = 0;
  $('beautySlider').value = 0;
  $('starsSelect').value = '0';
  if ($('folderSelect')) $('folderSelect').value = '';
  if (resetSort) $('sortSelect').value = 'name';
  syncRangeOutputs();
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

/* ── Apply filters / sort / pagination ────────────────────── */
function pageSignature() {
  return state.pageItems.map((i) => [i.id, i.rating, i.fav, i.hidden, i.dup, i.status, i.stage, i.stage_label, i.needs_eval, i.manual, i.percent, i.pixels, i.beauty, i.white, i.rosy, i.gloss, (i.feet || []).length, (i.feet || [])[0] && (i.feet || [])[0].wear].join(':')).join('|') + '|' + (state.current ? state.current.id : '');
}
const live = livePage(()=>({root:serverRoot,number:state.page,items:state.pageItems,pending:i=>stageOf(i)==='idle'}));
function stageOf(item) {
  if (item.stage) return item.stage;
  return item.status && item.status !== '待分析' ? 'evaluated' : 'idle';
}
function apply(top = false) {
  if (state.current) state.current = fileMap.get(state.current.id) || null;
  renderNav();
  const q = $('query').value.trim().toLowerCase();
  const stars = +$('starsSelect').value;
  const area = +$('areaSlider').value;
  const focus = +$('focusSlider').value;
  const beauty = +$('beautySlider').value;
  const wearAllowed = state.filters.wear || [];
  const partsAllowed = state.filters.parts || [];
  const viewAllowed = state.filters.view || [];
  const statusAllowed = state.filters.status || [];
  const stageAllowed = state.filters.stage || [];
  const folder = $('folderSelect').value;
  const footFilters = focus > 0 || wearAllowed.length || partsAllowed.length || viewAllowed.length;
  const matches = (allowed, value) => !allowed.length || (Array.isArray(value) ? allowed.some((v) => value.includes(v)) : allowed.includes(value));

  const accepts = (i) => {
    if (!NAVS[state.view].test(i)) return false;
    if (folder && i.folder !== folder) return false;
    if (stageAllowed.length && !stageAllowed.includes(i.stage_label || '')) return false;
    if (statusAllowed.length && !statusAllowed.includes(i.status)) return false;
    if (stars < 0 ? (i.rating || 0) > 0 : (i.rating || 0) < stars) return false;
    if (area > 0 && (asNum(i.percent) ?? 0) < area) return false;
    if (beauty > 0) {
      const b = metric(i, 'beauty');
      if (b === null || b < beauty) return false;
    }
    if (footFilters && !(i.feet || []).some((f) => (asNum(f.sharp) ?? -1) >= focus
      && matches(wearAllowed, f.wear) && matches(partsAllowed, f.parts) && matches(viewAllowed, f.view))) return false;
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
function displayPage(top=false,changes=null) {
  const oldPage=state.pageItems;
  $('matchCount').textContent = state.shown.length + ' 张';
  if (top) state.page = 1;
  const pages = Math.max(1, Math.ceil(state.shown.length / state.pageSize));
  state.page = Math.min(Math.max(1, state.page), pages);
  const offset = (state.page - 1) * state.pageSize;
  state.pageItems = state.shown.slice(offset, offset + state.pageSize);
  $('pageSummary').textContent = state.shown.length ? `${offset + 1}–${offset + state.pageItems.length} / ${state.shown.length} 张` : '0 张';
  $('prevPageBtn').disabled = state.page <= 1;
  $('nextPageBtn').disabled = state.page >= pages;
  $('totalPages').textContent = pages;
  $('pageInput').max = pages;
  if (document.activeElement !== $('pageInput')) $('pageInput').value = state.page;

  const previousMask = state.current?.mask_version;
  const prevId = state.current ? state.current.id : null;
  const keptInPage = state.pageItems.find((i) => i.id === prevId);
  const keptInViewer = !$('viewer').hidden && prevId !== null ? state.shown.find((i) => i.id === prevId) : null;
  state.current = keptInPage || keptInViewer || state.pageItems[0] || null;

  const empty = !state.shown.length;
  $('emptyState').hidden = !empty;
  $('emptyTitle').textContent = currentImport.running ? '正在导入图片…' : state.items.length ? '没有匹配当前筛选条件的图片' : '目录中没有 JPG 或 PNG 图片';

  const pageKey = pageSignature();
  if (changes && oldPage.length===state.pageItems.length && oldPage.every((i,n)=>i.id===state.pageItems[n].id)) {
    const changed=new Set(changes.map(i=>i.id));
    for(const el of [...$('galleryGrid').children]) if(changed.has(+el.dataset.id))el.remove();
    paint();
    renderedPageKey=pageKey;
  } else if (top || pageKey !== renderedPageKey) { renderedPageKey = pageKey; layout(); }
  const detailKey = JSON.stringify(state.current);
  const detailChanged = detailKey !== renderedDetailKey;
  if (detailChanged) { renderedDetailKey = detailKey; details(); }
  if (!state.current && !$('viewer').hidden) closeViewer();
  if (!$('viewer').hidden && state.current && state.current.id !== prevId) openViewer(viewerMode);
  else if (!$('viewer').hidden && (state.current?.mask_version !== previousMask || detailChanged)) setMode(viewerMode);
  updateChrome();
}

function goPage(value, selected) {
  const last = Math.max(1, Math.ceil(state.shown.length / state.pageSize));
  state.page = Math.max(1, Math.min(last, Math.floor(Number(value)) || 1));
  $('pageInput').value = state.page;
  $('scrollViewport').scrollTop = 0;
  if (selected) state.current = selected;
  displayPage();
}

/* ── Virtualized grid / masonry ───────────────────────────── */
function layout() {
  const grid = $('galleryGrid');
  const width = grid.clientWidth;
  if (width <= 0) { positions = []; return; }
  const gap = 12;
  const target = +$('cardSize').value;
  const cols = Math.max(1, Math.floor((width + gap) / (target + gap)));
  const cw = (width - gap * (cols - 1)) / cols;
  const colY = Array(cols).fill(0);
  positions = state.pageItems.map((item, n) => {
    let c;
    if (state.flow) c = colY.indexOf(Math.min(...colY));
    else c = n % cols;
    const rawRatio = (item.w && item.h) ? (item.h / item.w) : (item._thumbRatio || 1.27);
    const ratio = state.flow ? Math.max(0.28, Math.min(3.2, rawRatio)) : 1.27;
    const h = Math.max(110, Math.round(cw * ratio));
    const y = colY[c];
    colY[c] += h + gap;
    return { x: Math.round(c * (cw + gap)), y: Math.round(y), w: Math.round(cw), h };
  });
  grid.style.height = positions.length ? (Math.max(...colY) - gap) + 'px' : '0px';
  paint(true);
}
function paint(force = false) {
  const grid = $('galleryGrid'), vp = $('scrollViewport');
  if (force) grid.replaceChildren();
  const viewTop = vp.scrollTop, viewBottom = viewTop + vp.clientHeight;
  const existing = new Map([...grid.children].map((el) => [+el.dataset.id, el]));
  positions.forEach((pos, n) => {
    if (pos.y > viewBottom + 500 || pos.y + pos.h < viewTop - 500) return;
    const item = state.pageItems[n];
    if (!item) return;
    let el = existing.get(item.id);
    if (el) { existing.delete(item.id); return; }
    el = document.createElement('article');
    el.className = 'card' + (item === state.current ? ' selected' : '');
    el.dataset.id = item.id;
    el.tabIndex = 0;
    el.setAttribute('role', 'button');
    el.setAttribute('aria-label', item.name || '');
    el.style.left = pos.x + 'px';
    el.style.top = pos.y + 'px';
    el.style.width = pos.w + 'px';
    el.style.height = pos.h + 'px';
    const feet = item.feet || [];
    const tags = [];
    const stage = stageOf(item);
    if (stage === 'evaluated' && feet.length && feet[0].wear) tags.push(`<span class="tag-badge">${esc(feet[0].wear)}</span>`);
    if (stage === 'detected' && item.needs_eval) tags.push('<span class="tag-badge accent">待评价</span>');
    if (item.dup) tags.push('<span class="tag-badge">重复</span>');
    const beauty = metric(item, 'beauty');
    if (stage === 'evaluated' && beauty !== null) tags.push(`<span class="tag-badge accent">质感 ${beauty.toFixed(1)}</span>`);
    if (item.manual) tags.push('<span class="tag-badge accent">已微调</span>');
    let meta;
    if (stage === 'quick') meta = '粗检 · ' + item.status;
    else if (stage === 'idle') meta = '待检测';
    else if (stage === 'detected') meta = item.needs_eval ? '待评价' : esc(item.status || '未检出');
    else meta = (item.status === '已检出' || item.status === '待确认') && feet.length ? `脚部 ${fmtPercent(item.percent)}` : esc(item.status || '待分析');
    el.innerHTML = `<img src="${asset(item, 'thumb')}" alt="${esc(item.name)}" loading="lazy" decoding="async" draggable="false">`
      + quickFrame(item) + '<div class="card-shade"></div>'
      + `<div class="card-top"><div class="card-tags">${tags.join('')}</div><button type="button" class="fav-btn ${item.fav ? 'liked' : ''}" title="收藏" aria-label="收藏">${icon('heart')}</button></div>`
      + `<div class="card-bottom"><span class="card-name">${esc(item.name)}</span><span class="card-meta">${meta}</span></div>`;
    el.addEventListener('click', () => selectItem(item));
    el.addEventListener('dblclick', () => { selectItem(item); openViewer(); });
    el.querySelector('.fav-btn').addEventListener('click', (ev) => { ev.stopPropagation(); updateItem(item, { fav: item.fav ? 0 : 1 }); });
    if (!item.w || !item.h) {
      el.querySelector('img').addEventListener('load', function onThumbLoad() {
        if (this.naturalWidth && this.naturalHeight) {
          item._thumbRatio = this.naturalHeight / this.naturalWidth;
          if (state.flow && !lazyLayoutFrame) lazyLayoutFrame = requestAnimationFrame(() => { lazyLayoutFrame = 0; layout(); });
        }
      }, { once: true });
    }
    grid.append(el);
  });
  existing.forEach((el) => el.remove());
}
function selectItem(item) {
  if (!item) return;
  state.current = item;
  updateFine(state.pageItems,item,serverRoot);
  for (const el of $('galleryGrid').children) el.classList.toggle('selected', +el.dataset.id === item.id);
  details();
}
function revealCurrent() {
  const item = state.current;
  if (!item) return;
  const idx = state.pageItems.findIndex((x) => x.id === item.id);
  const pos = positions[idx];
  const vp = $('scrollViewport');
  if (!pos) return;
  if (pos.y < vp.scrollTop || pos.y + pos.h > vp.scrollTop + vp.clientHeight) vp.scrollTop = pos.y;
}

/* ── Inspector (right pane) ───────────────────────────────── */
let previewMode = 'box';
let lazyLayoutFrame = 0;
function overlay(item, mode) {
  return renderOverlay(item, mode, item?.pixels ? asset(item, 'mask') : '');
}
function scoreCard(label, value) {
  const v = asNum(value);
  const width = v === null ? 0 : Math.max(0, Math.min(100, (v / 10) * 100));
  return `<div class="score-card"><span>${esc(label)}</span><div class="score-value">${v === null ? '—' : v.toFixed(1)}</div><div class="score-track"><i style="width:${width}%"></i></div></div>`;
}
function details() {
  const pane = $('inspector');
  const item = state.current;
  renderedDetailKey = JSON.stringify(item ?? null);
  if (!item) {
    pane.innerHTML = `<div class="inspector-empty">${icon('image')}<br>选择一张图片查看检测详情<span class="inspect-hint">单击选中 · 双击进入暗房</span></div>`;
    return;
  }
  const feet = item.feet || [];
  const stage = stageOf(item);
  const evaluated = stage === 'evaluated';
  const stageLabel = item.stage_label || (stage === 'detected' ? (item.needs_eval ? '待评价' : '已检测') : stage === 'idle' ? '待检测' : '已评价');
  const stageCls = stage === 'idle' ? 'pending' : item.needs_eval ? 'warn' : 'ok';
  const scores = {
    white: metric(item, 'white'), rosy: metric(item, 'rosy'),
    gloss: metric(item, 'gloss'), beauty: metric(item, 'beauty'),
  };
  const hasScores = Object.values(scores).some((v) => v !== null);

  const feetHtml = feet.map((f, idx) => {
    const box = Array.isArray(f.box) && f.box.length === 4 ? f.box : null;
    if (!evaluated) {
      return `<div class="foot-card">
        <div class="foot-head"><b>区域 ${idx + 1} · 已分割</b><small>${f.uncertain ? '待确认' : '待评价'}</small></div>
        ${row('区域像素', f.pixels == null ? '分割失败' : fmtNum(f.pixels) + ' px')}
        ${row('分割质量', f.seg_quality==null?'—':f.seg_quality+' / 100'+(f.seg_quality<40?' · 不可靠':f.seg_quality<65?' · 待复核':'')+(f.seg_retried?' · 已重试':''))}
        ${row('局部清晰度', f.sharp == null ? '—' : `${f.sharp} / 100 · ${focusLabel(f.sharp)}`)}
        ${row('方向角', f.angle == null ? '—' : f.angle + '°')}
        ${box ? row('检测框', `${box[2] - box[0]} × ${box[3] - box[1]}`) : ''}
        ${typeof f.score === 'number' ? row('检测分值', f.score.toFixed(2)) : ''}
        ${f.partial ? row('边界', '可能未完整入镜') : ''}
        ${box ? `<button class="locate-btn" type="button" data-zoom="${idx}">${icon('search')}放大该区域</button>` : ''}
      </div>`;
    }
    return `<div class="foot-card">
      <div class="foot-head"><b>区域 ${idx + 1} · ${esc(f.wear || '不确定')}</b><small>${f.uncertain ? '待确认' : esc(f.source || '模型')}</small></div>
      <div class="chips">${(f.parts || []).map((p) => `<span class="tag">${esc(p)}</span>`).join('')}${f.view ? `<span class="tag ghost">${esc(f.view)}</span>` : ''}</div>
      ${f.view ? row('观察方向', f.view) : ''}
      ${row('方向角', f.angle == null ? '—' : f.angle + '°')}
      ${row('区域像素', fmtNum(f.pixels))}
      ${row('分割质量', f.seg_quality==null?'—':f.seg_quality+' / 100'+(f.seg_quality<40?' · 不可靠':f.seg_quality<65?' · 待复核':'')+(f.seg_retried?' · 已重试':''))}
        ${row('局部清晰度', f.sharp == null ? '—' : `${f.sharp} / 100 · ${focusLabel(f.sharp)}`)}
      ${box ? row('检测框', `${box[2] - box[0]} × ${box[3] - box[1]}`) : ''}
      ${typeof f.score === 'number' ? row('检测分值', f.score.toFixed(2)) : ''}
      ${f.partial ? row('边界', '可能未完整入镜') : ''}
      ${box && idx >= 0 ? `<button class="locate-btn" type="button" data-zoom="${idx}">${icon('search')}放大该区域</button>` : ''}
    </div>`;
  }).join('');

  const feetBlock = item.quick ? quickSummary(item) : feet.length
    ? (evaluated
      ? `<div class="block"><div class="metric-hero"><span>脚部画面占比</span><b>${fmtPercent(item.percent)}</b></div>${row('分割并集', item.pixels ? fmtNum(item.pixels) + ' px' : '分割失败')}${row('检测区域', feet.length + ' 个')}${feetHtml}</div>`
      : `<div class="block"><div class="metric-hero"><span>脚部画面占比</span><b>${fmtPercent(item.percent)}</b></div>${row('分割并集', item.pixels ? fmtNum(item.pixels) + ' px' : '分割失败')}${row('检测区域', feet.length + ' 个')}<p class="block-hint">识别与分割已完成；穿着/部位分类和美学评分待评价。</p>${feetHtml}</div>`)
    : `<div class="block"><h3 class="block-title">脚部识别</h3><p class="block-hint">${stage === 'idle'
      ? '等待自动粗检，也可以直接精检当前图片。'
      : stage === 'evaluated' ? '未定位到脚部；可以尝试换一张更清晰的图片，或查看原图。' : '未定位到脚部。'}</p></div>`;

  const sliderHtml = (key, label, value) => {
    const v = value === null || value === undefined ? 5 : Math.max(0, Math.min(10, value));
    return `<label class="manual-field"><span class="manual-head">${label}<output>${v.toFixed(1)}</output></span><input type="range" class="manual-range" data-manual="${key}" min="0" max="10" step="0.1" value="${v.toFixed(1)}"></label>`;
  };
  const manualBox = evaluated && hasScores
    ? `<details class="manual-box"><summary>微调打分${item.manual ? ' · 当前为手动覆盖' : ''}</summary><div class="manual-grid">${sliderHtml('white', '白皙度', scores.white)}${sliderHtml('rosy', '红润度', scores.rosy)}${sliderHtml('gloss', '表面光泽', scores.gloss)}${sliderHtml('beauty', '综合质感', scores.beauty)}</div><div class="action-row"><button class="action-btn accent" type="button" data-action="save-manual">保存微调</button>${item.manual ? '<button class="action-btn" type="button" data-action="reset-manual">恢复自动</button>' : ''}</div></details>`
    : '';
  const scoreBlock = evaluated && hasScores
    ? `<div class="block"><h3 class="block-title">美学量化${item.manual ? ' · 已手动微调' : ''}</h3><div class="score-grid">${scoreCard('白皙度', scores.white)}${scoreCard('红润度', scores.rosy)}${scoreCard('表面光泽', scores.gloss)}${scoreCard('综合质感', scores.beauty)}</div>${manualBox}</div>`
    : `<div class="block"><h3 class="block-title">美学量化</h3><p class="block-hint">${stage === 'detected' ? '识别与分割已完成；对这张图执行「评价」后会分类穿着/部位并生成白皙度、红润度、光泽度与综合质感分。' : '评价后生成 CIE-Lab 白皙度、红润度、光泽度与综合质感分；已有的深度分析结果也会自动载入。'}</p></div>`;

  const vlmRows = [];
  if (item.vlm_wear || item.vlm_wear_detail) vlmRows.push(row('深度穿着', [item.vlm_wear, item.vlm_wear_detail].filter(Boolean).join(' · ')));
  if (item.vlm_part || (item.vlm_parts && item.vlm_parts.length)) vlmRows.push(row('主部位 / 可见', [item.vlm_part, (item.vlm_parts || []).join('、')].filter(Boolean).join(' · ')));
  if (item.vlm_angle) vlmRows.push(row('深度视角', item.vlm_angle));
  if (item.focus_status) vlmRows.push(row('对焦状态', item.focus_status));
  if (item.est_size) vlmRows.push(row('预估尺码', item.est_size));
  const vlmBlock = vlmRows.length || item.comment
    ? `<div class="block"><h3 class="block-title">深度解析（VLM）</h3>${vlmRows.join('')}${item.comment ? `<div class="comment-box">${esc(item.comment)}</div>` : ''}</div>`
    : '';

  const exifRows = Object.entries(item.exif || {}).map(([k, v]) => row(k, v)).join('');
  const dimText = (item.w && item.h) ? `${item.w} × ${item.h}` : '按需读取中';
  const infoBlock = `<div class="block"><h3 class="block-title">图片信息</h3>${row('分辨率', dimText)}${row('大小', (item.bytes / 1048576).toFixed(2) + ' MB')}${row('子文件夹', item.folder === '.' ? '根目录' : item.folder)}${exifRows}
    <div class="action-row">
      <button class="action-btn accent" type="button" data-action="open">查看原图</button>
      <button class="action-btn" type="button" data-action="copy">复制路径</button>
      <button class="action-btn" type="button" data-action="hide">${item.hidden ? '恢复显示' : '隐藏图片'}</button>
    </div></div>`;

  const stageActions = [];
  if (stage === 'detected' && item.needs_eval) {
    stageActions.push('<button class="action-btn accent" type="button" data-action="evaluate-one">评价这张</button>');
  } else if (evaluated) {
    stageActions.push('<button class="action-btn" type="button" data-action="evaluate-one">重新评价</button>');
  }
  if (!item.quick && item.feet?.length) stageActions.push('<button class="action-btn" type="button" data-action="resegment-one">仅重新分割</button>');
  const stageActionsBlock = stageActions.length ? `<div class="action-row stage-actions">${stageActions.join('')}</div>` : '';

  const statusPills = [];
  if (stage !== 'idle') statusPills.push(`<span class="inspector-status ${statusClass(item.status)}">${esc(item.status || '待分析')}</span>`);
  statusPills.push(`<span class="inspector-status ${stageCls}">${esc(stageLabel)}${item.manual ? ' · 已微调' : ''}</span>`);
  statusPills.push(`<span class="inspector-folder">${esc(item.folder === '.' ? '根目录' : item.folder)}</span>`);

  const pMode = effectiveOverlayMode(item, previewMode, true);
  pane.innerHTML = `<div class="inspector-head">
      <div><span class="inspector-eyebrow">当前检视</span><h2>${esc(item.name)}</h2></div>
      <button class="inspector-heart ${item.fav ? 'liked' : ''}" type="button" id="inspFav" title="收藏 / 取消收藏" aria-label="收藏">${icon('heart')}</button>
    </div>
    <div class="inspector-sub">${statusPills.join('')}</div>
    <div class="stars-row" id="inspStars">${[1, 2, 3, 4, 5].map((n) => `<button type="button" data-star="${n}" class="${(item.rating || 0) >= n ? 'on' : ''}" title="${n} 星" aria-label="${n} 星">★</button>`).join('')}<span>${item.rating ? item.rating + ' 星' : '未评分'}</span></div>
    <div class="preview" id="inspPreview" title="点击进入暗房检视"><img src="${asset(item, 'thumb')}" alt="${esc(item.name)}" draggable="false"><div class="preview-overlay-host">${overlay(item, pMode)}</div>${previewModeBar(item, pMode)}</div>
    ${stageActionsBlock}
    ${feetBlock}
    ${scoreBlock}
    ${vlmBlock}
    ${infoBlock}`;
}

/* ── Updating items ───────────────────────────────────────── */
async function updateItem(item, fields) {
  if (!item) return;
  try {
    const data = await send('/api/rate/' + item.id, fields);
    await load();
    heart();
    syncLbStars();
  } catch (e) { toast(e.message); }
}
async function controlAction(action) {
  if (action === 'stop') live.stop();
  const payload = { action, root: serverRoot };
  if (action === 'detect' || action === 'evaluate' || action === 'resegment') {
    const scope = $('taskScopeSelect').value;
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
    toast(values ? '打分微调已保存' : '已恢复自动打分');
    await load();
  } catch (e) { toast(e.message); }
}
function taskCounts() {
  const scope = $('taskScopeSelect').value;
  if (scope==='all') return {scope,resegment:galleryIndex.counts[NAVS.length],evaluate:galleryIndex.counts[NAVS.length+1]};
  const list = state.pageItems;
  return {
    scope,
    resegment: list.filter(i => !i.quick && i.feet?.length).length,
    detect: list.filter((i) => stageOf(i) === 'idle').length,
    evaluate: list.filter((i) => !!i.needs_eval).length,
  };
}

/* ── Header / job capsule / modals state ──────────────────── */
function updateChrome() {
  const health = engineHealth(serverEngine);
  const busyEngine = !!(serverEngine.warming || serverEngine.upgrading || serverEngine.downloading);
  const label = engineCaption(serverEngine);
  $('engineLabel').textContent = label;
  $('engineBtn').classList.toggle('gpu', !busyEngine && (health === 'trt' || health === 'cuda'));
  $('engineBtn').classList.toggle('warn', !busyEngine && health === 'degraded');
  $('engineBtn').classList.toggle('busy', busyEngine);
  $('engineBtn').title = engineDetails(serverEngine);

  $('networkLabel').textContent = isHost ? '局域网' : '退出配对';
  $('networkBtn').title = isHost ? '局域网加密配对访问' : '退出当前局域网配对';
  $('importMeta').textContent = currentImport.running ? `正在整理 · ${currentImport.done || 0} 张` : `共 ${state.items.length} 张`;

  $('deviceStatus').style.whiteSpace='pre-line';
  $('deviceStatus').textContent=engineDetails(serverEngine);
  updateEngineProgress($('engineProgressWrap'), $('engineProgressText'), serverEngine);
  const modalBusy = !isHost || !!job.running || busyEngine;
  renderEngineCards($('engineCards'), serverEngine, modalBusy, applyEngineMode);
  renderEngineModels($('engineModels'), serverEngine, { isHost, busy: modalBusy, onDownload: downloadGpuModels });

  updateJobUI();
}
function updateJobUI() {
  const running = !!job.running;
  updateFine(state.pageItems,state.current,serverRoot);
  const importing = !!currentImport.running;
  const warming = !!serverEngine.warming;
  showTimings();
  const counts = taskCounts();
  let text;
  if (running) {
    text = (job.paused ? '已暂停 · ' : '') + (job.phase || (job.stage === 'evaluate' ? '评价中' : '检测中'));
    text += ` · ${job.done || 0} / ${job.expected || 0}`;
    if (job.seconds > 0) {
      text += ` · ${job.seconds} 秒/张`;
      const remain = Math.max(0, (job.expected || 0) - (job.done || 0));
      if (remain > 0) text += ` · 约剩 ${duration(job.seconds * remain)}`;
    }
  } else if (importing) {
    text = `正在导入 · 已发现 ${currentImport.done || 0} 张`;
  } else if (warming) {
    text = `模型预热中 · ${serverEngine.status || '加载模型'}`;
  } else {
    text = job.phase || currentImport.phase || '就绪';
    if (text === '就绪' || text === '导入完成') text = '准备就绪';
    if ((job.errors && job.errors.length) || (currentImport.errors && currentImport.errors.length)) text = '部分图片处理失败';
  }
  $('jobStatusText').textContent = text;
  const orb = $('jobOrb');
  orb.classList.toggle('working', running && !job.paused);
  orb.classList.toggle('paused', running && !!job.paused);
  orb.classList.toggle('idle', !running);

  $('idleControls').hidden = running;
  $('busyControls').hidden = !running;
  $('pauseJobBtn').textContent = job.paused ? '继续' : '暂停';
  $('jobProgressWrap').hidden = !running;
  if (running) {
    const total = Math.max(job.expected || 0, job.done || 0, 1);
    $('jobProgressFill').style.width = Math.max(0, Math.min(100, ((job.done || 0) / total) * 100)) + '%';
  } else {
    $('jobProgressFill').style.width = '0%';
  }
  live.schedule();
  $('autoPage').textContent = '自动识别 · ' + state.pageItems.filter(i=>stageOf(i)!=='idle').length + '/' + state.pageItems.length;
  $('resegmentBtn').disabled = running || warming || !counts.resegment;
  $('resegmentBtn').title = '重新提取脚部轮廓';
  $('evaluateBtn').disabled = running || warming || counts.evaluate === 0;
  $('evaluateLabel').textContent = counts.evaluate ? `智能评分 · ${counts.evaluate}` : '智能评分';
  $('taskScopeSelect').disabled = running || warming;
  $('taskScopeSelect').title = counts.scope === 'page' ? '当前范围：当前页' : '当前范围：全库，重新分割覆盖所有已定位图片';
  $('rescanBtn').disabled = running || importing;
  $('forceBtn').disabled = running || warming;
  const errors = [...(currentImport.errors || []), ...(job.errors || [])];
  const engWarn = engineWarningSummary(serverEngine);
  const warnText = errors.length ? `${errors.length} 项失败 · ${errors[0]}` : engWarn;
  $('warnBanner').hidden = !warnText;
  $('warnBanner').textContent = warnText;
}

/* ── Loading & polling ─────────────────────────────────────── */
async function load() {
  const seq = ++loadSeq;
  clearTimeout(pollTimer);
  try {
    const res = await http(`/api/studio-list?since=${cursor}&instance=${encodeURIComponent(serverInstance)}`);
    if (seq !== loadSeq) return;
    const rootChanged = serverRoot !== res.root;
    if (rootChanged && !$('viewer').hidden) closeViewer();
    serverRoot = res.root;
    $('rootPath').textContent = res.root;
    $('chooseFolder').title = '选择图库目录 · ' + res.root;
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
    for (const item of (res.items || [])) {
      fileMap.set(item.id, item);
      if (!randomMap.has(item.id)) randomMap.set(item.id, Math.random());
    }
    if (!res.full && !rootChanged && !res.items.length) {
      updateChrome();
    } else if (!res.full && !rootChanged && galleryIndex.patch(state.items,state.shown,res.items)) {
      renderNav();
      displayPage(false,res.items);
    } else {
      state.items = Array.from(fileMap.values());
      const duplicates=new Map();
      for(const i of state.items)duplicates.set(i.token,(duplicates.get(i.token)||0)+1);
      for(const i of state.items)i.dup=duplicates.get(i.token)>1;
      galleryIndex.index(state.items);
      refreshFolders(res.full || rootChanged);
      apply(rootChanged);
    }
    pollTimer=nextRefresh(load);
  } catch (e) {
    if (seq !== loadSeq) return;
    console.error(e);
    if (!/重新配对/.test(String(e && e.message))) toast('连接中断，正在重试…');
    pollTimer = setTimeout(load, 4500);
  }
}

/* ── Folder switching / export / engine / LAN ─────────────── */
async function chooseFolder() {
  if (!isHost) { await openDirsModal(); return; }
  const btn = $('chooseFolder');
  if (btn.disabled) return;
  const old = $('rootPath').textContent;
  btn.disabled = true;
  $('rootPath').textContent = '正在选择目录…';
  clearTimeout(pollTimer);
  if (typeof disconnectStream === 'function') disconnectStream();
  try {
    const res = await send('/api/choose-folder', {});
    if (res.cancelled) $('rootPath').textContent = old;
    else toast('已切换图库目录');
  } catch (e) {
    $('rootPath').textContent = old;
    toast(e.message);
  } finally {
    btn.disabled = false;
    await load();
  }
}
async function openDirsModal() {
  try {
    const res = await http('/api/directories');
    const list = $('knownPaths');
    list.replaceChildren();
    const paths = res.paths || [];
    if (!paths.length) {
      const p = document.createElement('p');
      p.textContent = '主机还没有开放任何目录';
      list.append(p);
    }
    for (const path of paths) {
      const b = document.createElement('button');
      b.type = 'button';
      b.textContent = path;
      b.disabled = path === serverRoot;
      b.addEventListener('click', async () => {
        try { await send('/api/directory', { path }); $('dirsModal').close(); toast('已切换图库'); await load(); }
        catch (e) { toast(e.message); }
      });
      list.append(b);
    }
    $('dirsModal').showModal();
  } catch (e) { toast(e.message); }
}
function csvCell(v) { return '"' + String(v ?? '').replaceAll('"', '""') + '"'; }
function exportCSV() {
  if (!state.shown.length) { toast('当前没有可导出的图片'); return; }
  const header = ['文件', '子文件夹', '状态', '总占比%', '总像素', '评分', '收藏', '区域', '穿着', '视角', '部位', '方向角', '清晰度', '区域像素', '框坐标', '定位模型', '检测分值', '待确认', '白皙度', '红润度', '光泽度', '综合质感分', '预估尺码', '深度评语'];
  const rows = [];
  for (const item of state.shown) {
    const feet = item.feet && item.feet.length ? item.feet : [null];
    for (let n = 0; n < feet.length; n++) {
      const f = feet[n] || {};
      rows.push([item.path, item.folder, item.status, item.percent, item.pixels, item.rating, item.fav,
        f.wear ? n + 1 : '', f.wear, f.view, (f.parts || []).join(' '), f.angle, f.sharp, f.pixels,
        f.box ? f.box.join(' ') : '', f.source, f.score, f.uncertain,
        metric(item, 'white'), metric(item, 'rosy'), metric(item, 'gloss'), metric(item, 'beauty'),
        item.est_size, item.comment]);
    }
  }
  const csv = [header, ...rows].map((r) => r.map(csvCell).join(',')).join('\r\n');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob(['\ufeff', csv], { type: 'text/csv;charset=utf-8' }));
  a.download = 'Feet-Detector-Atelier.csv';
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 4000);
  toast(`已导出 ${state.shown.length} 张的 CSV`);
}
async function exportCopies() {
  if (!isHost) { toast('只有主机可以导出原图'); return; }
  if (exportBusy) return;
  if (!state.shown.length) { toast('当前没有可导出的图片'); return; }
  if (state.shown.length > 5000) { toast('单次最多导出 5000 张，请先筛选'); return; }
  exportBusy = true;
  $('copyExportBtn').disabled = true;
  if (typeof disconnectStream === 'function') disconnectStream();
  try {
    const res = await send('/api/export-copy', { ids: state.shown.map((i) => i.id) });
    if (res.cancelled) toast('已取消导出');
    else toast(`已复制 ${res.copied || 0} 张到 ${res.destination || ''}`);
  } catch (e) { toast(e.message); }
  finally { exportBusy = false; $('copyExportBtn').disabled = false; }
}

/* ── Lightbox ─────────────────────────────────────────────── */
function heart() {
  const on = !!(state.current && state.current.fav);
  $('lbHeart').innerHTML = icon('heart');
  $('lbHeart').classList.toggle('liked', on);
}
function syncLbStars() {
  const rating = (state.current && state.current.rating) || 0;
  for (const b of $('lbStars').children) b.classList.toggle('on', +b.dataset.lbStar <= rating);
}
function requestMode(mode) {
  live.viewerModeClick(state.current,mode,()=>state.current,setMode);
}
function setMode(mode) {
  const item = state.current;
  if (!item) return;
  viewerMode = effectiveOverlayMode(item, mode);
  $('overlays').innerHTML = overlay(item, viewerMode);
  for (const b of $('lbTools').querySelectorAll('[data-mode]')) {
    b.classList.toggle('active', b.dataset.mode === viewerMode);
    b.disabled = false;
  }
}
function fitScale() {
  const item = state.current;
  if (!item) return 1;
  const img = $('fullImg');
  const loaded = img.complete && img.dataset.id === String(item.id) && img.naturalWidth && img.naturalHeight;
  const iw = (loaded ? img.naturalWidth : item.w) || 1200;
  const ih = (loaded ? img.naturalHeight : item.h) || (item._thumbRatio ? Math.round(iw * item._thumbRatio) : 900);
  return Math.min(window.innerWidth / Math.max(1, iw), Math.max(100, window.innerHeight - 150) / Math.max(1, ih));
}
function drawTransform() {
  const item = state.current;
  if (!item) return;
  const img = $('fullImg');
  const loaded = img.complete && img.dataset.id === String(item.id) && img.naturalWidth && img.naturalHeight;
  const iw = (loaded ? img.naturalWidth : item.w) || 1200;
  const ih = (loaded ? img.naturalHeight : item.h) || (item._thumbRatio ? Math.round(iw * item._thumbRatio) : 900);
  const w = scale * iw, h = scale * ih;
  dx = Math.max(32 - w, Math.min(dx, window.innerWidth - 32));
  dy = Math.max(32 - h, Math.min(dy, window.innerHeight - 32));
  const canvas = $('canvas');
  canvas.style.left = dx + 'px';
  canvas.style.top = dy + 'px';
  canvas.style.width = w + 'px';
  canvas.style.height = h + 'px';
  $('zoomResetBtn').textContent = Math.round(scale * 100) + '%';
}
function fit() {
  const item = state.current;
  if (!item) return;
  const img = $('fullImg');
  const loaded = img.complete && img.dataset.id === String(item.id) && img.naturalWidth && img.naturalHeight;
  const iw = (loaded ? img.naturalWidth : item.w) || 1200;
  const ih = (loaded ? img.naturalHeight : item.h) || (item._thumbRatio ? Math.round(iw * item._thumbRatio) : 900);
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
  $('viewer').hidden = false;
  document.body.classList.add('viewer-open');
  $('lbTitle').textContent = item.name;
  const idx = state.shown.findIndex((x) => x.id === item.id);
  $('lbPos').textContent = `${idx >= 0 ? idx + 1 : '—'} / ${state.shown.length}`;
  const img = $('fullImg');
  const nextSrc = asset(item, 'original');
  img.onload = () => {
    if (state.current === item && img.naturalWidth && img.naturalHeight) {
      const changed = item.w !== img.naturalWidth || item.h !== img.naturalHeight;
      item.w = img.naturalWidth;
      item.h = img.naturalHeight;
      fit();
      setMode(viewerMode);
      if (changed) details();
    }
  };
  if (img.dataset.id !== String(item.id)) {
    img.removeAttribute('src');
    img.dataset.id = String(item.id);
  }
  img.src = nextSrc;
  img.alt = item.name;
  setMode(mode || 'none');
  heart();
  syncLbStars();
  fit();
}
function closeViewer() {
  live.cancelView();
  $('viewer').hidden = true;
  $('fullImg').removeAttribute('src');
  $('overlays').innerHTML = '';
  document.body.classList.remove('viewer-open');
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
  else { state.current = next; displayPage(); }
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

/* ── Preferences / pane visibility ───────────────────────── */
function applyPaneVisibility() {
  const defaultRight = window.innerWidth >= 1180;
  const defaultLeft = window.innerWidth >= 900;
  const leftOpen = prefs.left === undefined ? defaultLeft : !!prefs.left;
  const rightOpen = prefs.right === undefined ? defaultRight : !!prefs.right;
  workspace.classList.toggle('left-collapsed', !leftOpen);
  workspace.classList.toggle('right-collapsed', !rightOpen);
}
function setFlow(value) {
  state.flow = !!value;
  $('gridModeBtn').classList.toggle('active', !state.flow);
  $('flowModeBtn').classList.toggle('active', state.flow);
  prefs.flow = state.flow;
  savePrefs();
  layout();
}

/* ── Event bindings ───────────────────────────────────────── */
$('navViews').addEventListener('click', (e) => {
  const b = e.target.closest('[data-nav]');
  if (!b) return;
  state.view = +b.dataset.nav;
  resetFilters(true);
  apply(true);
});
$('filterGroups').addEventListener('click', (e) => {
  const b = e.target.closest('[data-filter-k]');
  if (!b) return;
  const k = b.dataset.filterK, v = b.dataset.filterV;
  const arr = state.filters[k] || [];
  state.filters[k] = arr.includes(v) ? arr.filter((x) => x !== v) : [...arr, v];
  if (!state.filters[k].length) delete state.filters[k];
  renderFilters();
  apply(true);
});
$('resetFilters').addEventListener('click', () => { resetFilters(false); apply(true); });
['areaSlider', 'focusSlider', 'beautySlider'].forEach((id) => $(id).addEventListener('input', () => { syncRangeOutputs(); apply(true); }));
['starsSelect', 'folderSelect'].forEach((id) => $(id).addEventListener('input', () => apply(true)));
$('query').addEventListener('input', () => apply(true));
$('sortSelect').addEventListener('input', () => apply(true));
$('pageSizeSelect').addEventListener('change', () => {
  state.pageSize = +$('pageSizeSelect').value;
  prefs.pageSize = state.pageSize;
  savePrefs();
  apply(true);
});
$('cardSize').addEventListener('input', () => { prefs.cardSize = +$('cardSize').value; savePrefs(); layout(); });
$('gridModeBtn').addEventListener('click', () => setFlow(false));
$('flowModeBtn').addEventListener('click', () => setFlow(true));
$('toggleLeft').addEventListener('click', () => { const collapsed = workspace.classList.toggle('left-collapsed'); prefs.left = !collapsed; savePrefs(); });
$('toggleRight').addEventListener('click', () => { const collapsed = workspace.classList.toggle('right-collapsed'); prefs.right = !collapsed; savePrefs(); });
$('prevPageBtn').addEventListener('click', () => goPage(state.page - 1));
$('nextPageBtn').addEventListener('click', () => goPage(state.page + 1));
$('pageInput').addEventListener('change', (e) => goPage(e.target.value));
$('pageInput').addEventListener('keydown', (e) => { if (e.key === 'Enter') e.target.blur(); });
$('taskScopeSelect').addEventListener('change', () => {
  prefs.taskScope = $('taskScopeSelect').value;
  savePrefs();
  updateChrome();
});

$('chooseFolder').addEventListener('click', chooseFolder);
$('rescanBtn').addEventListener('click', () => controlAction('scan'));
$('resegmentBtn').addEventListener('click', () => controlAction('resegment'));
$('evaluateBtn').addEventListener('click', () => controlAction('evaluate'));
$('pauseJobBtn').addEventListener('click', () => controlAction(job.paused ? 'resume' : 'pause'));
$('stopJobBtn').addEventListener('click', () => controlAction('stop'));
$('moreBtn').addEventListener('click', (e) => { e.stopPropagation(); $('moreMenu').hidden = !$('moreMenu').hidden; });
document.addEventListener('click', (e) => { if (!e.target.closest('.dropdown-anchor')) $('moreMenu').hidden = true; });
$('helpBtn').addEventListener('click', () => { $('moreMenu').hidden = true; $('guideModal').showModal(); });
$('forceBtn').addEventListener('click', () => {
  $('moreMenu').hidden = true;
  if (!confirm('重新检测全部图片会覆盖现有检测框并重置所有评价结果，继续吗？')) return;
  controlAction('force');
});
$('copyExportBtn').addEventListener('click', () => { $('moreMenu').hidden = true; exportCopies(); });
$('csvExportBtn').addEventListener('click', () => { $('moreMenu').hidden = true; exportCSV(); });

$('networkBtn').addEventListener('click', async () => {
  if (!isHost) {
    try { await send('/api/logout', {}); location.reload(); } catch (e) { toast(e.message); }
    return;
  }
  try {
    const info = await http('/api/network');
    $('lanAddress').textContent = info.url || info.message || '暂时不可用';
    $('pairCode').textContent = info.code || '—';
    $('fingerprint').textContent = info.fingerprint || '—';
    $('lanModal').showModal();
  } catch (e) { toast(e.message); }
});
$('copyLanUrl').addEventListener('click', () => {
  const t = $('lanAddress').textContent.trim();
  if (!t || t === '正在获取…' || t === '暂时不可用') { toast('还没有可复制的地址'); return; }
  copyText(t, '局域网地址');
});
$('copyPairCode').addEventListener('click', () => {
  const t = $('pairCode').textContent.trim();
  if (!t || t === '—') { toast('还没有可复制的配对码'); return; }
  copyText(t, '配对码');
});
async function applyEngineMode(mode) {
  if (!isHost) return;
  try {
    await send('/api/engine', { mode, warm: true, reload: true });
    toast(mode === 'trt' ? '正在编译极速引擎，期间可正常浏览图片' : mode === 'cuda' ? '正在开启显卡加速…' : '已切换为标准模式');
    await load();
  } catch (e) {
    $('deviceStatus').textContent = e.message;
  }
}
async function downloadGpuModels() {
  if (!isHost) return;
  try {
    await send('/api/download-gpu-models', {});
    toast('已开始下载缺失的 GPU 模型…');
    await load();
  } catch (e) {
    $('deviceStatus').textContent = e.message;
  }
}
$('engineBtn').addEventListener('click', () => {
  updateChrome();
  $('deviceModal').showModal();
});
document.querySelectorAll('[data-close]').forEach((btn) => btn.addEventListener('click', () => $(btn.dataset.close).close()));
document.querySelectorAll('dialog.studio-modal').forEach((dlg) => dlg.addEventListener('click', (e) => { if (e.target === dlg) dlg.close(); }));

/* Inspector delegated actions */
$('rightPane').addEventListener('click', (e) => {
  const item = state.current;
  if (!item) return;
  const manual = e.target.closest('[data-action]');
  if (manual && manual.dataset.action === 'resegment-one') { singleAction('resegment', item.id); return; }
  if (manual && manual.dataset.action === 'evaluate-one') { singleAction('evaluate', item.id); return; }
  if (manual && manual.dataset.action === 'save-manual') {
    const box = manual.closest('.manual-box');
    const values = {};
    box.querySelectorAll('input[data-manual]').forEach((input) => { values[input.dataset.manual] = +input.value; });
    saveManualScores(item, values);
    return;
  }
  if (manual && manual.dataset.action === 'reset-manual') { saveManualScores(item, null); return; }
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
  if (act.dataset.action === 'open') openViewer();
  else if (act.dataset.action === 'copy') copyText(item.path, '路径');
  else if (act.dataset.action === 'hide') updateItem(item, { hidden: item.hidden ? 0 : 1 });
});
$('rightPane').addEventListener('input', (e) => {
  const range = e.target.closest('input[data-manual]');
  if (!range) return;
  const out = range.closest('.manual-field')?.querySelector('output');
  if (out) out.textContent = (+range.value).toFixed(1);
});

/* Lightbox interactions */
$('lbStars').innerHTML = [1, 2, 3, 4, 5].map((n) => `<button type="button" data-lb-star="${n}" title="${n} 星">★</button>`).join('');
$('lbStars').addEventListener('click', (e) => {
  const b = e.target.closest('[data-lb-star]');
  if (!b || !state.current) return;
  const n = +b.dataset.lbStar;
  updateItem(state.current, { rating: state.current.rating === n ? 0 : n });
});
$('lbClose').addEventListener('click', closeViewer);
$('lbPrev').addEventListener('click', () => move(-1));
$('lbNext').addEventListener('click', () => move(1));
$('lbHeart').addEventListener('click', () => { if (state.current) updateItem(state.current, { fav: state.current.fav ? 0 : 1 }); });
$('lbTools').addEventListener('click', (e) => {
  const b = e.target.closest('button');
  if (!b) return;
  if (b.dataset.mode) requestMode(b.dataset.mode);
});
$('zoomOutBtn').addEventListener('click', () => zoomTo(scale / 1.3));
$('zoomInBtn').addEventListener('click', () => zoomTo(scale * 1.3));
$('zoomFitBtn').addEventListener('click', fit);
$('zoomResetBtn').addEventListener('click', () => { if (Math.abs(scale - 1) < 0.01) fit(); else zoomTo(1); });
$('fullscreenBtn').addEventListener('click', toggleFullscreen);
$('stage').addEventListener('wheel', (e) => {
  if ($('viewer').hidden) return;
  e.preventDefault();
  zoomTo(scale * (e.deltaY < 0 ? 1.2 : 1 / 1.2), e.clientX, e.clientY);
}, { passive: false });
$('stage').addEventListener('dblclick', (e) => { if (Math.abs(scale - 1) < 0.01) fit(); else zoomTo(1, e.clientX, e.clientY); });
$('stage').addEventListener('pointerdown', (e) => {
  if (e.button !== 0) return;
  drag = [e.clientX - dx, e.clientY - dy];
  try { $('stage').setPointerCapture(e.pointerId); } catch { /* ignore */ }
});
$('stage').addEventListener('pointermove', (e) => {
  if (!drag) return;
  dx = e.clientX - drag[0];
  dy = e.clientY - drag[1];
  drawTransform();
});
const endDrag = (e) => {
  drag = null;
  try { $('stage').releasePointerCapture(e.pointerId); } catch { /* ignore */ }
};
$('stage').addEventListener('pointerup', endDrag);
$('stage').addEventListener('pointercancel', endDrag);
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
if (typeof prefs.cardSize === 'number' && Number.isFinite(prefs.cardSize)) {
  $('cardSize').value = Math.max(150, Math.min(420, prefs.cardSize));
}
if (prefs.taskScope === 'all' || prefs.taskScope === 'page') {
  $('taskScopeSelect').value = prefs.taskScope;
}
syncRangeOutputs();
renderFilters();
setFlow(typeof prefs.flow === 'boolean' ? prefs.flow : true);
applyPaneVisibility();
new ResizeObserver(() => layout()).observe($('scrollViewport'));
$('scrollViewport').addEventListener('scroll', () => {
  if (scrollFrame) return;
  scrollFrame = requestAnimationFrame(() => { scrollFrame = 0; paint(); });
}, { passive: true });
document.addEventListener('visibilitychange', () => { if (!document.hidden) load(); });
load();
