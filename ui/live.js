// Keep a single replaceable queue per visible page. Only its owner can replace it.
function livePage(getPage) {
  const owner = Math.random().toString(36).slice(2)+Date.now();
  let timer, scheduled='', sending=false, stopped=false, key='', submitted='', queued=false;
  function schedule() {
    const {root,number,items,pending}=getPage();
    const page=JSON.stringify([serverInstance,root,number]);
    if (page!==key) { key=page; stopped=false; }
    const signature=page+items.map(i=>i.id+':'+i.token).join(',');
    const ours=job.running && job.live_owner===owner;
    if (ours) queued=true;
    if (!job.running && queued && !sending) {
      queued=false;
      if (job.phase==='已停止') stopped=true;
    }
    // Startup model prewarming owns the GPU; wait for it instead of letting
    // auto detection start a lazy load of the same models on the first photo.
    const engineWarming=typeof serverEngine==='object' && !!serverEngine.warming;
    const importingBusy=typeof currentImport==='object' && !!currentImport.running;
    const blocked=stopped || !root || document.hidden || sending || engineWarming || importingBusy || (job.running && !ours);
    if(timer && scheduled===signature && !blocked)return;
    clearTimeout(timer);
    timer=null;
    if (job.running && !ours) submitted='';
    if (blocked) return;
    if (signature===submitted) return;
    const ids=items.filter(pending).map(i=>i.id);
    if (!ids.length && !ours) { submitted=signature; return; }
    scheduled=signature;
    timer=setTimeout(async()=>{
      timer=null;
      if (document.hidden || stopped || sending || key!==page) return;
      sending=true;
      try {
        const result=await send('/api/live-page',{root,ids,owner});
        if (result.status==='queued' || result.status==='empty') {
          submitted=signature;
          queued=result.status==='queued';
        }
      } catch(e) {
        stopped=true;
        toast(e.message);
      } finally {
        sending=false;
        await load();
      }
    },140);
  }
  async function quickAll(root) {
    return send('/api/live-page',{root,owner,scope:'all'});
  }
  let requested=null;
  function cancelView(){
    requested=null;
    document.querySelectorAll('[data-mode][data-caption]').forEach(b=>{
      b.textContent=b.dataset.caption;
      delete b.dataset.caption;
    });
  }
  function viewerModeClick(item,mode,current,display){
    cancelView();
    if (!item) return;
    const {root,pending}=getPage();
    const mask=mode==='mask'||mode==='both'||mode==='spot';
    if (mode==='none' || (mask ? item.pixels : item.feet?.length)) return display(mode);
    if (!pending(item) && !(mask && item.quick)) {
      toast(mask?'未生成蒙版，可尝试仅重新分割':'没有检出脚部');
      return;
    }
    const request=requested={id:item.id,token:item.token,root,mode,current,display,mask};
    const button=document.querySelector('[data-mode="'+mode+'"]');
    if(button){
      button.dataset.caption=button.textContent;
      button.textContent=mask?'分割中…':'检测中…';
    }
    toast(serverEngine.warming?'模型预热后优先处理本图':mask?'优先精检并分割本图':'已优先请求检测本图');
    syncViewer();
  }
  async function syncViewer(){
    const r=requested;
    if (!r) return;
    const item=r.current();
    const {root,pending}=getPage();
    if ($('viewer').hidden || root!==r.root || item?.id!==r.id || item.token!==r.token)
      return cancelView();
    if (!pending(item) && !(r.mask && item.quick)) {
      cancelView();
      if (r.mask ? item.pixels : item.feet?.length) r.display(r.mode);
      else toast(r.mask?'精检完成，未生成蒙版':'粗检完成，未检出脚部');
      return;
    }
    if (r.sending || serverEngine.warming) return;
    if (r.sent) {
      if (!job.running) {cancelView();toast('任务已结束，本图暂无结果，可再次点击')}
      return;
    }
    r.sending=true;
    try {
      const response=r.mask
        ? await send('/api/fine',{scope:'one',root,id:r.id,priority:true})
        : await send('/api/live-page',{root,ids:[r.id],owner,priority:true});
      if (requested!==r) return;
      const status=response.status;
      if(status==='warming') return;
      if(status==='busy' && !r.retried){r.retried=true;return}
      if(status==='busy'||status==='outside') throw Error('当前任务无法插队，请等它结束或先停止任务');
      if(status==='paused') throw Error('请先继续暂停的任务或等待停止完成');
      if(status==='refresh') throw Error('图库已切换，请重新选择');
      r.sent=true;
    } catch(e){
      if (requested===r){cancelView();toast(e.message)}
    } finally {
      r.sending=false;
      await load();
    }
  }
  function stop(){ clearTimeout(timer); timer=null; stopped=true; }
  document.addEventListener('visibilitychange',()=>{if(document.hidden){clearTimeout(timer);timer=null;}});
  return {schedule,stop,quickAll,viewerModeClick,syncViewer,cancelView,resume(){stopped=false;submitted='';schedule()}};
}

// Shared by the three device panels. Honest acceleration status, per-model breakdown & progress.
const ENGINE_MODEL_LABELS = {
  footyolo: '核心检测 (FootYOLO)',
  foot: '核心检测 (FootYOLO)',
  yolox: '人体检测 (YOLOX)',
  'rtmw-dw-x-l': '姿态关键点 (RTMW)',
  vision_encoder: '精细分割编码 (SlimSAM GPU)',
  vision_encoder_sliced: '精细分割编码 (SlimSAM 省显存GPU)',
  vision_encoder_quantized: '精细分割编码 (SlimSAM CPU量化)',
  prompt_encoder_mask_decoder: '精细分割解码 (SlimSAM)',
  vision_model: '智能评分 (CLIP GPU)',
  vision_model_quantized: '智能评分 (CLIP 轻量CPU)',
  text_model: '文本编码 (CLIP GPU)',
  text_model_quantized: '文本编码 (CLIP CPU)',
};

const ENGINE_MODEL_ORDER = [
  'footyolo', 'foot', 'yolox', 'rtmw-dw-x-l',
  'vision_encoder', 'vision_encoder_sliced', 'vision_encoder_quantized',
  'prompt_encoder_mask_decoder', 'vision_model', 'vision_model_quantized',
];

const CORE_ENGINE_MODELS = new Set([
  'footyolo', 'foot', 'yolox', 'rtmw-dw-x-l',
  'vision_encoder', 'vision_encoder_sliced', 'vision_encoder_quantized',
  'prompt_encoder_mask_decoder',
]);

function _escEngine(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

function engineHealth(e) {
  if (!e) return 'cpu';
  if (e.health) return e.health;
  if (e.warming || e.upgrading || e.downloading) return 'busy';
  const mode = e.mode || 'cpu';
  if (mode === 'cpu') return 'cpu';
  const provs = e.providers || {};
  const degraded = Object.entries(provs).filter(([k, v]) => CORE_ENGINE_MODELS.has(k) && (v === 'CPU' || k === 'vision_encoder_quantized'));
  if (degraded.length || e.upgrade_error || (e.warm_errors && e.warm_errors.length) || (e.missing_gpu_models && e.missing_gpu_models.length)) return 'degraded';
  if (mode === 'trt' && provs.footyolo === 'TensorRT') return 'trt';
  if (Object.entries(provs).some(([k, v]) => CORE_ENGINE_MODELS.has(k) && (v === 'CUDA' || v === 'TensorRT'))) return 'cuda';
  return 'idle';
}

function engineWarningSummary(e) {
  if (!e || engineHealth(e) !== 'degraded') return '';
  if (e.download_error) return 'GPU 模型下载失败：' + e.download_error;
  if (e.missing_gpu_models && e.missing_gpu_models.length) {
    return '缺少 GPU 模型 ' + e.missing_gpu_models.map(m => m.file).join('、') + '，精细分割将降级为 CPU（点击顶部引擎按钮可下载）';
  }
  const reasons = e.reasons || {};
  const degraded = e.degraded_models || [];
  if (degraded.length) {
    const first = degraded[0];
    const label = ENGINE_MODEL_LABELS[first] || first;
    const why = reasons[first] ? ' · ' + reasons[first] : '';
    return `加速已降级：${label} 当前运行在 CPU${why}`;
  }
  if (e.upgrade_error) return 'TensorRT 切换未完成：' + e.upgrade_error;
  if (e.warm_errors && e.warm_errors.length) return '模型加载异常：' + e.warm_errors[0];
  const firstReason = Object.entries(reasons).find(([k]) => CORE_ENGINE_MODELS.has(k));
  if (firstReason) return `${ENGINE_MODEL_LABELS[firstReason[0]] || firstReason[0]}：${firstReason[1]}`;
  return '部分核心模型未运行在 GPU，请点击引擎按钮查看明细';
}

function engineCaption(e, label) {
  if (!e) return '⚡ 尝试显卡加速';
  if (e.downloading) return e.download_status || '正在下载 GPU 模型…';
  if (e.upgrading) return e.upgrade_phase || '正在编译极速引擎…';
  if (e.warming) return e.status && e.status !== '等待加载' ? e.status + '…' : '正在准备加速…';
  const health = engineHealth(e);
  if (health === 'degraded') return '⚠ 部分 CPU（点击查看）';
  if (health === 'trt') return '⚡ 极速引擎 (TRT)';
  if (health === 'cuda') return '⚡ 显卡加速 (CUDA)';
  if (e.mode === 'cpu' || label === 'CPU' || label === 'CPU 推理') return '⚡ 尝试显卡加速';
  if (e.status && !['等待加载','就绪'].includes(e.status)) return e.status;
  return e.mode === 'trt' ? '⚡ 极速引擎 (待加载)' : e.mode === 'cuda' ? '⚡ 显卡加速 (待加载)' : '⚡ 尝试显卡加速';
}

function engineDetails(e) {
  if (!e) return '';
  if (e.downloading) return e.download_status || '正在下载缺失的 GPU 模型，请稍候…';
  if (e.warming) return (e.status || '正在准备识别引擎') + '，请稍候…';
  if (e.upgrading) return (e.upgrade_phase || '正在后台编译极速引擎') + '（期间由 CPU 临时接管，编完后姿态与分割会一并切至 GPU）';
  const health = engineHealth(e);
  if (health === 'degraded') {
    const lines = ['检测到加速降级（以下问题已如实列出）：'];
    if (e.missing_gpu_models && e.missing_gpu_models.length) {
      lines.push('• 缺少 GPU 模型文件：' + e.missing_gpu_models.map(m => 'models/' + m.file).join('、'));
    }
    if (e.upgrade_error) lines.push('• 极速引擎：' + e.upgrade_error);
    if (e.warm_errors && e.warm_errors.length) lines.push('• 启动加载：' + e.warm_errors[0]);
    const degraded = e.degraded_models || [];
    const reasons = e.reasons || {};
    if (degraded.length) {
      lines.push('• 运行在 CPU 的核心模型：' + degraded.map(k => (ENGINE_MODEL_LABELS[k] || k) + (reasons[k] ? `（${reasons[k]}）` : '')).join('；'));
    }
    return lines.join('\n');
  }
  if (health === 'trt') return '极速引擎（TensorRT + CUDA）已全部就绪，所有已加载的核心识别与分割模型均运行在显卡上。';
  if (health === 'cuda') return '显卡加速（CUDA）已全部就绪，所有已加载的核心识别与分割模型均运行在显卡上。';
  if (e.mode === 'cpu') return '当前为标准模式（CPU），全电脑通用。如有 NVIDIA 显卡，可点击下方一键开启加速。';
  return '识别引擎已就绪（模型将在首次识别时按需加载），下方可查看各模型真实运行设备。';
}

const ENGINE_CARDS = [
  { mode: 'cpu',  badge: '默认 · 零依赖', title: '标准模式（CPU）', desc: '任何电脑都能直接流畅运行，不占用显卡资源。' },
  { mode: 'cuda', badge: '推荐 · 提速 5–10×', title: '显卡加速（CUDA）', desc: '所有核心检测、姿态与精细分割均在 NVIDIA 显卡上运行。' },
  { mode: 'trt',  badge: '极致速度', title: '极速引擎（TensorRT）', desc: '后台编译核心检测 TensorRT（约 1–2 分钟），期间由 CPU 临时接管，编完后姿态与分割自动切回显卡。' },
];

function renderEngineCards(container, e, busy, onSelect) {
  if (!container) return;
  const currentMode = e.mode || 'cpu';
  const activeBusy = !!(e.warming || e.upgrading || e.downloading);
  container.innerHTML = ENGINE_CARDS.map((card) => {
    const isCurrent = currentMode === card.mode;
    const stateText = isCurrent
      ? (activeBusy ? '正在准备…' : '当前使用中')
      : (card.mode === 'cuda' ? '尝试开启' : card.mode === 'trt' ? '编译并启用' : '切换');
    return '<button type="button" class="engine-card' + (isCurrent ? ' is-active' : '') + '" data-pick-engine="' + card.mode + '"' + (busy ? ' disabled' : '') + '>'
      + '<div class="engine-card-top"><strong>' + card.title + '</strong><span class="engine-card-badge">' + card.badge + '</span></div>'
      + '<p>' + card.desc + '</p>'
      + '<span class="engine-card-cta">' + (isCurrent && activeBusy ? '<i class="engine-spin"></i>' : '') + stateText + '</span>'
      + '</button>';
  }).join('');
  container.querySelectorAll('[data-pick-engine]').forEach((btn) => {
    btn.onclick = () => onSelect(btn.dataset.pickEngine);
  });
}

function renderEngineModels(container, e, opts = {}) {
  if (!container || !e) return;
  const provs = e.providers || {};
  const reasons = e.reasons || {};
  const mode = e.mode || 'cpu';
  const missing = (mode !== 'cpu' && Array.isArray(e.missing_gpu_models)) ? e.missing_gpu_models : [];
  const keys = Object.keys(provs);
  keys.sort((a, b) => {
    const ia = ENGINE_MODEL_ORDER.indexOf(a), ib = ENGINE_MODEL_ORDER.indexOf(b);
    return (ia === -1 ? 999 : ia) - (ib === -1 ? 999 : ib) || a.localeCompare(b);
  });

  let html = '<div class="engine-models-head"><span>各模型真实运行设备</span><small>' + (keys.length ? `已加载 ${keys.length} 个` : '尚未加载模型') + '</small></div>';
  if (keys.length) {
    html += '<div class="engine-model-list">' + keys.map((k) => {
      const p = provs[k];
      const isCore = CORE_ENGINE_MODELS.has(k);
      const isUnexpectedCpu = mode !== 'cpu' && isCore && (p === 'CPU' || k === 'vision_encoder_quantized');
      const badgeClass = isUnexpectedCpu ? 'is-warn' : p === 'TensorRT' ? 'is-trt' : p === 'CUDA' ? 'is-cuda' : 'is-cpu';
      const label = ENGINE_MODEL_LABELS[k] || k;
      const reason = reasons[k] || (isUnexpectedCpu && !e.upgrading ? '未在 GPU 上运行' : '');
      return '<div class="engine-model-row">'
        + '<div class="engine-model-main"><span class="engine-model-name">' + _escEngine(label) + '</span>'
        + '<span class="engine-model-badge ' + badgeClass + '">' + _escEngine(p) + '</span></div>'
        + (reason ? '<div class="engine-model-reason">' + _escEngine(reason) + '</div>' : '')
        + '</div>';
    }).join('') + '</div>';
  } else {
    html += '<div class="engine-model-empty">开始识别或预热后，此处会如实列出每个模型的实际设备（TensorRT / CUDA / CPU）。</div>';
  }

  if (missing.length) {
    const canDownload = !!opts.isHost && !opts.busy;
    html += '<div class="engine-missing-box">'
      + '<div class="engine-missing-title">⚠ 缺少 GPU 模型文件（精细分割将退回 CPU）</div>'
      + '<div class="engine-missing-files">' + missing.map(m => 'models/' + _escEngine(m.file) + '（' + _escEngine(m.label) + '）').join('、') + '</div>'
      + (e.download_error ? '<div class="engine-model-reason">' + _escEngine(e.download_error) + '</div>' : '')
      + (opts.onDownload ? '<button type="button" class="engine-dl-btn" data-download-gpu' + (canDownload ? '' : ' disabled') + '>'
        + (e.downloading ? '<i class="engine-spin"></i>正在下载…' : '一键下载缺失的 GPU 模型') + '</button>' : '')
      + '</div>';
  } else if (e.download_error) {
    html += '<div class="engine-model-reason">' + _escEngine(e.download_error) + '</div>';
  }

  container.innerHTML = html;
  const dlBtn = container.querySelector('[data-download-gpu]');
  if (dlBtn && opts.onDownload) dlBtn.onclick = () => opts.onDownload();
}

function updateEngineProgress(wrap, labelEl, e) {
  if (!wrap) return;
  const active = !!(e.warming || e.upgrading || e.downloading);
  wrap.hidden = !active;
  if (active && labelEl) {
    labelEl.textContent = e.downloading
      ? (e.download_status || '正在下载缺失的 GPU 模型…')
      : e.upgrading
      ? (e.upgrade_phase || '正在编译极速引擎（期间可正常浏览图片）…')
      : ((e.status || '正在预热识别引擎') + '…');
  }
}

// Stream only revision notifications. Coalesce bursts while a delta request is in flight.
let resultStream=null, retryStreamAt=0, reading=false, dirty=false;
function disconnectStream(){
  if(resultStream) resultStream.close();
  resultStream=null;
}
document.addEventListener('visibilitychange',()=>{if(document.hidden)disconnectStream()});
window.addEventListener('pagehide',disconnectStream);
function nextRefresh(refresh) {
  live.syncViewer();
  if (!job.running || document.hidden) {
    disconnectStream();
    return setTimeout(refresh,document.hidden?6000:(serverEngine.warming||serverEngine.downloading)?350:serverEngine.upgrading?800:currentImport.running?550:5000);
  }
  if (!window.EventSource || Date.now()<retryStreamAt) return setTimeout(refresh,600);
  if (!resultStream) {
    const stream=resultStream=new EventSource('/api/live-result?since='+cursor);
    const read=async()=>{
      if(reading){dirty=true;return}
      reading=true;
      try {
        do {dirty=false;await refresh()} while(dirty && !document.hidden);
      } finally {reading=false}
    };
    stream.onmessage=ev=>{
      const [rev,running,phase,done]=JSON.parse(ev.data);
      if(rev!==cursor || running!==job.running || phase!==job.phase || done!==job.done) read();
    };
    stream.addEventListener('renew',()=>{if(stream===resultStream){disconnectStream();read()}});
    stream.onerror=()=>{
      if(stream!==resultStream)return;
      disconnectStream();
      retryStreamAt=Date.now()+15000;
      setTimeout(read,500);
    };
  }
  return setTimeout(refresh,serverEngine.upgrading?800:4000);
}

function showTimings(targetId = 'inferenceTimes') {
  const out=document.getElementById(targetId);
  if (!out) return;
  const t=job.timings || {};
  const entries = [
    ['load', '模型加载'],
    ['decode', '解码'],
    ['detect', '定位'],
    t.seg_infer != null ? ['seg_infer', '分割(SAM)'] : ['segment', '分割'],
    ['measure', '指标计算(CPU)'],
    ['png', '蒙版打包'],
    ['classify', '评价'],
    ['write', '写入'],
  ];
  const parts = entries
    .filter(([key])=>t[key]!=null && (t[key]>0 || ['detect','seg_infer','segment','write'].includes(key)))
    .map(([key,label])=>`${label} ${Math.round(t[key])} ms`);
  out.textContent=parts.join(' · ');
  out.title=parts.join(' · ');
  out.hidden=!parts.length;
}

// Index changed records by id. Keep the active predicate and ordering until the user changes filters.
function incrementalGallery(tests) {
  const offsets=new Map(), tokens=new Set(), folders=new Set(), counts=tests.map(()=>0);
  let accepts,compare;
  function index(items) {
    offsets.clear();tokens.clear();folders.clear();counts.fill(0);
    items.forEach((item,n)=>{
      offsets.set(item.id,n);tokens.add(item.token);folders.add(item.folder);
      tests.forEach((test,k)=>{if(test(item))counts[k]++});
    });
  }
  function sort(items,filter,order) {
    accepts=filter;
    compare=(a,b)=>order(a,b)||a.id-b.id;
    return items.filter(filter).sort(compare);
  }
  function patch(items,shown,changes) {
    if(!compare || changes.length>400)return false;
    const lower=item=>{
      let l=0,r=shown.length;
      while(l<r){const m=(l+r)>>>1;if(compare(shown[m],item)<0)l=m+1;else r=m}
      return l;
    };
    for(const fresh of changes){
      const n=offsets.get(fresh.id), old=items[n];
      if(!old){
        // New folders and duplicate groups need the full index so counts stay consistent.
        if(!folders.has(fresh.folder)||tokens.has(fresh.token)||fresh.dup)return false;
        offsets.set(fresh.id,items.length);
        tokens.add(fresh.token);
        items.push(fresh);
        tests.forEach((test,k)=>{if(test(fresh))counts[k]++});
        if(accepts(fresh))shown.splice(lower(fresh),0,fresh);
        continue;
      }
      if(old.token!==fresh.token || old.folder!==fresh.folder)return false;
      fresh.dup=old.dup;
      tests.forEach((test,k)=>{counts[k]+=Number(!!test(fresh))-Number(!!test(old))});
      const pos=lower(old), present=shown[pos]?.id===fresh.id, keep=accepts(fresh);
      if(present && keep && !compare(old,fresh)) shown[pos]=fresh;
      else {
        if(present)shown.splice(pos,1);
        if(keep)shown.splice(lower(fresh),0,fresh);
      }
      items[n]=fresh;
    }
    return true;
  }
  return {counts,index,sort,patch};
}


function quickFrame(item) {
  if (!item || !Array.isArray(item.feet) || !item.feet.length || !item.w || !item.h) return '';
  const rects=item.feet.map(f=>{
    if (!Array.isArray(f.box) || f.box.length!==4) return '';
    const [x,y,X,Y]=f.box.map(Number);
    const w=Math.max(1,X-x), h=Math.max(1,Y-y);
    const stroke=f.uncertain?'#ffcb71':'#4af2c8';
    const dash=f.uncertain?' stroke-dasharray="6 4"':'';
    return '<rect x="'+x+'" y="'+y+'" width="'+w+'" height="'+h+'" fill="none" stroke="rgba(4,10,16,0.58)" stroke-width="3.6" vector-effect="non-scaling-stroke"/>'+
      '<rect x="'+x+'" y="'+y+'" width="'+w+'" height="'+h+'" fill="none" stroke="'+stroke+'"'+dash+' stroke-width="2" vector-effect="non-scaling-stroke"/>';
  }).join('');
  if (!rects) return '';
  return '<div class="quick-frame" aria-hidden="true"><svg style="display:block;width:100%;height:100%" viewBox="0 0 '+
    Number(item.w)+' '+Number(item.h)+'" preserveAspectRatio="xMidYMid slice">'+rects+'</svg></div>';
}

let spotSeq=0;
function effectiveOverlayMode(item,mode,fallbackBox=false) {
  if (!item || mode==='none') return 'none';
  const hasBox=Array.isArray(item.feet) && item.feet.length>0;
  const hasMask=!!item.pixels;
  if (mode==='both') return hasMask && hasBox ? 'both' : hasMask ? 'mask' : (fallbackBox && hasBox ? 'box' : 'none');
  if (mode==='mask' || mode==='spot') return hasMask ? mode : (fallbackBox && hasBox ? 'box' : 'none');
  if (mode==='box') return hasBox ? 'box' : 'none';
  return 'none';
}
function nextMaskMode(mode) {
  return mode==='mask' ? 'both' : mode==='both' ? 'spot' : mode==='spot' ? 'none' : 'mask';
}
function renderOverlay(item,mode,maskUrl) {
  if (!item || mode==='none') return '';
  const boxes=()=>(!item.w||!item.h)?'':(item.feet||[]).map((f,idx)=>{
    const b=f.box;
    if(!Array.isArray(b)||b.length!==4)return '';
    const topPct=b[1]/item.h*100;
    const cls='overlay-box'+(f.uncertain?' partial':'')+(topPct<6?' inside-label':'');
    return '<div class="'+cls+'" style="left:'+(b[0]/item.w*100)+'%;top:'+topPct+'%;width:'+((b[2]-b[0])/item.w*100)+'%;height:'+((b[3]-b[1])/item.h*100)+'%"><b>'+(idx+1)+'</b></div>';
  }).join('');
  const aurora=()=>'<div class="overlay-mask-wrap"><div class="overlay-mask" style="mask-image:url(\''+maskUrl+'\');-webkit-mask-image:url(\''+maskUrl+'\')"></div></div>';
  const spot=()=>{
    const id='sp'+(++spotSeq);
    return '<svg class="overlay-spot" style="position:absolute;inset:0;width:100%;height:100%;display:block;pointer-events:none" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">'+
      '<defs><filter id="'+id+'f" color-interpolation-filters="sRGB"><feColorMatrix type="matrix" values="-1 0 0 0 1 0 -1 0 0 1 0 0 -1 0 1 0 0 0 1 0"/></filter>'+
      '<mask id="'+id+'m" maskUnits="userSpaceOnUse" maskContentUnits="userSpaceOnUse" x="0" y="0" width="100" height="100">'+
      '<image href="'+maskUrl+'" x="0" y="0" width="100" height="100" preserveAspectRatio="none" filter="url(#'+id+'f)"/></mask></defs>'+
      '<rect x="0" y="0" width="100" height="100" fill="rgba(5,8,15,0.78)" mask="url(#'+id+'m)"/></svg>';
  };
  if (mode==='box') return boxes();
  if (mode==='mask') return item.pixels && maskUrl ? aurora() : '';
  if (mode==='both') return (item.pixels && maskUrl ? aurora() : '') + boxes();
  if (mode==='spot') return item.pixels && maskUrl ? spot() : '';
  return '';
}
function previewModeBar(item,activeMode) {
  const hasBox=Array.isArray(item?.feet) && item.feet.length>0;
  const hasMask=!!item?.pixels;
  if (!hasBox && !hasMask) return '';
  const modes=[];
  if (hasBox) modes.push(['box','框']);
  if (hasMask) {
    modes.push(['mask','极光']);
    if (hasBox) modes.push(['both','框+极光']);
    modes.push(['spot','聚光']);
  }
  modes.push(['none','原图']);
  return '<div class="preview-modes" role="group" aria-label="预览图层切换">'+
    modes.map(([m,label])=>'<button type="button" data-pview="'+m+'" class="'+(activeMode===m?'active':'')+'">'+label+'</button>').join('')+
    '</div>';
}

function quickSummary(item) {
  const boxes=item.feet||[];
  const title=boxes.length?'已定位 · '+boxes.length+' 处目标':'暂未发现目标';
  return '<div class="quick-summary"><strong>'+title+'</strong>'+
    boxes.map((f,n)=>'<div>目标 '+(n+1)+' · '+Math.round(f.score*100)+'% · '+(f.box[2]-f.box[0])+' × '+(f.box[3]-f.box[1])+'</div>').join('')+
    '<small>'+(boxes.length?'点击上方「精修此图」可查看精确轮廓与清晰度。':'可点击「精修此图」进一步复查。')+'</small></div>';
}

let fineSubmitting=false,quickSubmitting=false;
function updateFine(items,current,root) {
  const pending=i=>i && (i.quick||i.status==='待分析');
  const count=items.filter(pending).length;
  const blocked=!root?'请先选择图库目录':serverEngine.warming?'正在准备加速引擎…':
    quickSubmitting?'正在启动快速扫描…':fineSubmitting?'正在提交精修任务…':
    job.running && job.stage!=='quick' ? (job.paused?'任务已暂停':'正在处理 · '+(job.phase||'进行中')):'';
  const hint=$('fineReason');
  hint.textContent=blocked || (!count?'本页已全部精修完成':'');
  hint.hidden=!hint.textContent;
  $('fineCount').textContent=count?'待精修 '+count+' 张':'已完成';
  const quick=$('quickAll');
  quick.disabled=!!blocked || !!(job.running && job.paused);
  quick.textContent=job.running && job.stage==='quick_all' ? (job.paused?'全库扫描已暂停':'正在扫描全库…') : '快速扫描全库';
  quick.title=blocked || '快速为整个图库标记目标位置';
  quick.onclick=async()=>{
    if(quickSubmitting || quick.disabled)return;
    if(!confirm('开始快速扫描当前图库中的所有未识别图片？'))return;
    quickSubmitting=true;
    updateFine(items,current,root);
    try{
      const {status}=await live.quickAll(root);
      toast(({queued:'已开始快速扫描全库',empty:'当前图库已全部扫描完成',busy:'当前有任务运行中，请稍候',
        paused:'请先继续或停止暂停的任务',warming:'引擎正在准备中，请稍候',refresh:'图库已切换，请刷新'})[status] || '状态已更新');
    }catch(e){toast(e.message)}
    finally{quickSubmitting=false;updateFine(items,current,root);await load()}
  };
  async function submit(scope){
    if (fineSubmitting) return;
    if(scope==='all'&&!confirm('开始对整个图库执行精修识别与轮廓提取？随时可暂停或停止。'))return;
    fineSubmitting=true;
    updateFine(items,current,root);
    const payload={root,scope};
    if(scope==='page')payload.ids=items.map(i=>i.id);
    if(scope==='one')payload.id=current.id;
    try{
      await send('/api/fine',payload);
    } catch(e) {toast(e.message)}
    finally {fineSubmitting=false;updateFine(items,current,root);await load()}
  }
  for(const [id,scope,available] of [['fineOne','one',pending(current)],['finePage','page',count],['fineAll','all',true]]){
    const button=$(id);
    button.disabled=!!blocked || !available;
    button.title=blocked || (!available?hint.textContent:'');
    button.onclick=()=>submit(scope);
  }
}
