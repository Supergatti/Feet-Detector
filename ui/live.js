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

// Shared by the three device panels. Background work can overlap live detection.
function engineCaption(e, label) {
  if (e.upgrading) return e.upgrade_phase || '切换推理引擎';
  if (e.warming || (e.status && !['等待加载','就绪'].includes(e.status))) return e.status;
  if (e.upgrade_error) return label+' · TRT 已跳过';
  return label;
}

function engineDetails(e) {
  const parts=[e.status || '等待加载'];
  const yolo=e.providers?.footyolo;
  if(yolo) parts.push('脚部 YOLO · '+yolo);
  if(e.upgrading && e.upgrade_phase) parts.push(e.upgrade_phase);
  if(e.cache_status) parts.push(e.cache_status);
  if(e.upgrade_error) parts.push('TRT 切换已跳过 · '+e.upgrade_error);
  if(e.warm_errors?.length) parts.push(e.warm_errors.join('、'));
  if(e.fallback?.length) parts.push('已降级 · '+e.fallback.join('、'));
  const ms=n=>n<1000?n+' ms':(n/1000).toFixed(2)+' 秒';
  if(e.warm_ms!=null) parts.push('启动预热 '+ms(e.warm_ms));
  if(e.upgrade_ms!=null) parts.push('后台任务 '+ms(e.upgrade_ms));
  const steps=Object.entries(e.steps||{}).map(([name,n])=>name+' '+ms(n));
  return parts.join(' · ')+(steps.length?'\n'+steps.join('  /  '):'');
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
    return setTimeout(refresh,document.hidden?6000:serverEngine.warming?350:serverEngine.upgrading?800:currentImport.running?550:5000);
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

function showTimings() {
  const out=document.getElementById('inferenceTimes');
  const t=job.timings || {};
  out.title=Object.entries({measure:'局部测量',png:'蒙版编码与保存'})
    .filter(([key])=>t[key]!=null).map(([key,label])=>label+' '+t[key]+' ms').join(' · ');
  out.textContent=Object.entries({load:'模型加载',detect:'定位',decode:'读取',segment:'分割与测量',classify:'评价',write:'写入'})
    .filter(([key])=>t[key]!=null && (t[key]>0 || !['load','decode'].includes(key))).map(([key,label])=>label+' '+t[key]+' ms').join(' · ');
  out.hidden=!out.textContent;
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
  const title=boxes.length?'粗检 · '+boxes.length+' 个候选框':'粗检 · 未发现';
  return '<div class="quick-summary"><strong>'+title+'</strong>'+
    boxes.map((f,n)=>'<div>区域 '+(n+1)+' · '+(f.uncertain?'待确认':'已检出')+' · '+(['RTMW','YOLOv8x + RTMW','YOLOv8x'].includes(f.source)?f.source:'脚部检测')+' · '+Math.round(f.score*100)+'% · '+
      (f.box[2]-f.box[0])+' × '+(f.box[3]-f.box[1])+'</div>').join('')+
    '<small>'+(boxes.length?'虚线为低置信度候选。精检后可查看蒙版和清晰度。':'局部或远处目标可能漏检，可使用精检复查。')+'</small></div>';
}

let fineSubmitting=false,quickSubmitting=false;
function updateFine(items,current,root) {
  const pending=i=>i && (i.quick||i.status==='待分析');
  const count=items.filter(pending).length;
  const blocked=!root?'图库目录未就绪':serverEngine.warming?'模型预热中，请稍候':
    quickSubmitting?'正在准备全库粗检':fineSubmitting?'正在提交精检请求':
    job.running && job.stage!=='quick' ? (job.paused?'任务已暂停，请先继续或停止':'正在执行其他任务 · '+(job.phase||'处理中')):'';
  const hint=$('fineReason');
  hint.textContent=blocked || (!count?'本页已处理完，已有蒙版可用仅重新分割':
    !pending(current)?'当前图片已处理或未选中':'');
  hint.hidden=!hint.textContent;
  $('fineCount').textContent='本页待处理 '+count;
  const quick=$('quickAll');
  quick.disabled=!!blocked || !!(job.running && job.paused);
  quick.textContent=job.running && job.stage==='quick_all' ? (job.paused?'全库粗检已暂停':'全库粗检中…') : '粗检全部';
  quick.title=blocked || '仅检测当前目录已索引的图片，包括隐藏图片，跳过已有结果';
  quick.onclick=async()=>{
    if(quickSubmitting || quick.disabled)return;
    if(!confirm('粗检当前目录中所有已索引的图片，包括隐藏图片？跳过已有结果，仅画框，不分割。'))return;
    quickSubmitting=true;
    updateFine(items,current,root);
    try{
      const {status}=await live.quickAll(root);
      toast(({queued:'已开始全库粗检',empty:'当前图库没有待粗检的图片',busy:'已有任务运行，请稍后重试',
        paused:'请先继续或停止暂停的任务',warming:'模型正在预热，请稍后重试',refresh:'图库已变化，请刷新'})[status] || '请刷新任务状态');
    }catch(e){toast(e.message)}
    finally{quickSubmitting=false;updateFine(items,current,root);await load()}
  };
  async function submit(scope){
    if (fineSubmitting) return;
    if(scope==='all'&&!confirm('精检并分割整个目录内所有尚未精检的图片，包括隐藏图片。作业可暂停或停止，继续时跳过已完成项。'))return;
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
