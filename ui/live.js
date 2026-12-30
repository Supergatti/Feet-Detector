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
    const blocked=stopped || !root || document.hidden || sending || engineWarming || (job.running && !ours);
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
  function stop(){ clearTimeout(timer); timer=null; stopped=true; }
  document.addEventListener('visibilitychange',()=>{if(document.hidden){clearTimeout(timer);timer=null;}});
  return {schedule,stop,resume(){stopped=false;submitted='';schedule()}};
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
  if (!job.running || document.hidden) {
    disconnectStream();
    return setTimeout(refresh,document.hidden?6000:serverEngine.warming?350:currentImport.running?550:5000);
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
  return setTimeout(refresh,4000);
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
  if (!item.quick || !item.feet.length || !item.w || !item.h) return '';
  const rects=item.feet.map(f=>{
    const [x,y,X,Y]=f.box.map(Number);
    return '<rect x="'+x+'" y="'+y+'" width="'+(X-x)+'" height="'+(Y-y)+'" fill="none" stroke="'+
      (f.uncertain?'#ffcb71':'#69eac5')+'" '+(f.uncertain?'stroke-dasharray="6 4"':'')+
      ' stroke-width="2" vector-effect="non-scaling-stroke"/>';
  }).join('');
  return '<div class="quick-frame" aria-hidden="true"><svg style="display:block;width:100%;height:100%" viewBox="0 0 '+
    Number(item.w)+' '+Number(item.h)+'" preserveAspectRatio="xMidYMid meet">'+rects+'</svg></div>';
}

function quickSummary(item) {
  const boxes=item.feet||[];
  const title=boxes.length?'粗检 · '+boxes.length+' 个候选框':'粗检 · 未发现';
  return '<div class="quick-summary"><strong>'+title+'</strong>'+
    boxes.map((f,n)=>'<div>区域 '+(n+1)+' · '+(f.uncertain?'待确认':'已检出')+' · '+Math.round(f.score*100)+'% · '+
      (f.box[2]-f.box[0])+' × '+(f.box[3]-f.box[1])+'</div>').join('')+
    '<small>'+(boxes.length?'虚线为低置信度候选。精检后可查看蒙版和清晰度。':'局部或远处目标可能漏检，可使用精检复查。')+'</small></div>';
}

let fineSubmitting=false;
function updateFine(items,current,root) {
  const pending=i=>i && (i.quick||i.status==='待分析');
  const count=items.filter(pending).length;
  const blocked=fineSubmitting || !root || serverEngine.warming || (job.running && job.stage!=='quick');
  $('fineCount').textContent='本页待处理 '+count;
  async function submit(scope){
    if (fineSubmitting) return;
    if(scope==='all'&&!confirm('精检并分割整个目录内所有尚未精检的图片，包括隐藏图片。作业可暂停或停止，继续时跳过已完成项。'))return;
    fineSubmitting=true;
    const payload={root,scope};
    if(scope==='page')payload.ids=items.map(i=>i.id);
    if(scope==='one')payload.id=current.id;
    try{
      await send('/api/fine',payload);
    } catch(e) {toast(e.message)}
    finally {fineSubmitting=false;await load()}
  }
  for(const [id,scope,available] of [['fineOne','one',pending(current)],['finePage','page',count],['fineAll','all',true]]){
    const button=$(id);
    button.disabled=!!blocked || !available;
    button.onclick=()=>submit(scope);
  }
}
