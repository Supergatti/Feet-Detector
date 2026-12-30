// Keep the current page in place while new entries and analysis results arrive.
let cursor=-1,serverInstance='',isHost=true,serverEngine={},fileMap=new Map();
const live=livePage(()=>({root:$('root').textContent,number:page,items:pageItems,pending:i=>i.status==='待分析'}));
let currentImport={},editingMode=false;
const http=async(url,options={})=>{
 const r=await fetch(url,{cache:'no-store',...options});
 if(r.status===401){location.reload();throw Error('请重新配对')}
 const result=await r.json();
 if(!r.ok)throw Error(result.error||'请求失败');
 return result;
};
const send=(url,payload)=>http(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
function duration(seconds){
 if(!Number.isFinite(seconds)||seconds<=0)return '';
 if(seconds<60)return Math.ceil(seconds)+' 秒';
 if(seconds<3600)return Math.ceil(seconds/60)+' 分钟';
 return Math.floor(seconds/3600)+' 小时 '+Math.ceil(seconds%3600/60)+' 分钟';
}
function updatePanel(){
 updateFine(pageItems,current,$('root').textContent);
 showTimings();
 const pending=galleryIndex.counts[navs.length];
 const loading=currentImport.running;
 const warming=!!serverEngine.warming;
 const upgrading=!!serverEngine.upgrading;
 const downloading=!!serverEngine.downloading;
 const health=engineHealth(serverEngine);
 const busyEngine=warming||upgrading||downloading;
 $('engineInfo').innerHTML=(busyEngine?'<i class="engine-spin"></i>':'')+engineCaption(serverEngine);
 $('engineInfo').title=engineDetails(serverEngine);
 $('engineInfo').classList.toggle('gpu',!busyEngine&&(health==='trt'||health==='cuda'));
 $('engineInfo').classList.toggle('warn',!busyEngine&&health==='degraded');
 $('engineInfo').classList.toggle('busy',busyEngine);
 $('networkBtn').textContent=isHost?'局域网':'退出配对';
 $('importInfo').textContent=loading?'整理中 · '+currentImport.done+' 张':'共 '+items.length+' 张';
 const remaining=job.stage==='quick_all'||job.stage==='resegment'||job.scope==='page'?Math.max(0,job.expected-job.done):
                  job.scope==='force'?Math.max(0,items.length-job.done):pending;
 let detail=job.running?(job.paused?'已暂停':job.phase)+' · 完成 '+job.done+' 张':warming?(serverEngine.status||'正在准备引擎')+'…':'准备就绪';
 if(job.running&&job.seconds>0){
  detail+=' · '+job.seconds+' 秒/张';
  if(remaining&&!loading)detail+=' · 约剩 '+duration(job.seconds*remaining);
 }
 $('run').textContent=detail;
 $('run').classList.toggle('working',job.running);
 $('startButtons').hidden=job.running;
 $('busyButtons').hidden=!job.running;
 $('progress').hidden=!job.running;
 $('progress').max=Math.max(1,job.done+remaining);
 $('progress').value=job.done;
 $('pauseJob').textContent=job.paused?'继续':'暂停';
 $('rescan').disabled=job.running||loading;
 const errors=[...currentImport.errors,...job.errors];
 const engWarn=engineWarningSummary(serverEngine);
 const warnText=errors.length?(errors.length+' 项失败 · '+(errors[0]??'')):engWarn;
 $('warn').hidden=!warnText;$('warn').textContent=warnText;
 $('force').disabled=job.running||warming;
 $('segPage').disabled=job.running||warming||!pageItems.some(i=>!i.quick&&i.feet.length);
 $('segAll').disabled=job.running||warming||!galleryIndex.counts[navs.length+1];
 if($('segOne'))$('segOne').disabled=job.running||warming;
 live.schedule();
 $('empty').textContent=loading?'正在导入图片…':items.length?'没有匹配的图片':'目录中没有 JPG 或 PNG 图片';
 $('deviceStatus').style.whiteSpace='pre-line';
 $('deviceStatus').textContent=engineDetails(serverEngine);
 updateEngineProgress($('engineProgressWrap'),$('engineProgressText'),serverEngine);
 const modalBusy=!isHost||job.running||busyEngine;
 renderEngineCards($('engineCards'),serverEngine,modalBusy,applyEngineMode);
 renderEngineModels($('engineModels'),serverEngine,{isHost,busy:modalBusy,onDownload:downloadGpuModels});
}
async function load(){
 const id=++loadId;
 clearTimeout(polling);
 try{
  const res=await http('/api/list?since='+cursor+'&instance='+serverInstance);
  if(id!==loadId)return;
  const changed=$('root').textContent!==res.root;
  if(changed){if(!$('viewer').hidden)closeViewer();view=0;current=null;random.clear()}
  serverInstance=res.instance;cursor=res.revision;
  isHost=res.local;job=res.state;currentImport=res.importing;serverEngine=res.engine;
  if(!editingMode&&res.engine.mode)editingMode=false;
  $('chooseFolder').title='选择图库目录 · '+res.root;
  $('root').textContent=res.root;
  if(res.full||res.items.length||changed){
   if(res.full||changed)fileMap.clear();
   res.items.forEach(i=>{fileMap.set(i.id,i);if(!random.has(i.id))random.set(i.id,Math.random())});
   if(!res.full&&!changed&&galleryIndex.patch(items,shown,res.items)){
    nav();displayPage(false,res.items);
   }else{
   items=Array.from(fileMap.values());

   const counts=new Map();
   for(const i of items)counts.set(i.token,1+(counts.get(i.token)||0));
   for(const i of items)i.dup=counts.get(i.token)>1;
   const folder=$('folder').value;
   const folders=[...new Set(items.map(i=>i.folder))];
   if(changed||folders.length+1!==$('folder').options.length||res.full){
    $('folder').replaceChildren(new Option('全部文件夹',''),...folders.map(f=>new Option(f==='.'?'根目录':f,f)));
    $('folder').value=folders.includes(folder)?folder:'';
   }
   galleryIndex.index(items);
   if(changed)reset();else apply();
   }
  }
  updatePanel();
  polling=nextRefresh(load);
 }catch(e){console.error(e);toast('连接中断，正在重试');polling=setTimeout(load,4500)}
}
async function resegment(scope,id){
 const payload={scope,id,root:$('root').textContent};
 if(scope==='page')payload.ids=pageItems.map(i=>i.id);
 try{await send('/api/resegment',payload);await load()}catch(e){toast(e.message)}
}
on('segPage',()=>resegment('page'));
on('segAll',()=>resegment('all'));
async function control(action){
 if(action==='stop')live.stop();
 const payload={action,root:$('root').textContent};
 if(action==='page')payload.ids=pageItems.map(i=>i.id);
 try{await send('/api/control',payload);await load()}catch(e){toast(e.message)}
}
on('networkBtn',async()=>{
 try{
  if(!isHost){await send('/api/logout',{});location.reload();return}
  const info=await http('/api/network');
  $('lanAddress').textContent=info.url||info.message;
  $('pairCode').textContent=info.code||'';
  $('fingerprint').textContent=info.fingerprint||'';
  $('lan').showModal();
 }catch(e){toast(e.message)}
});
async function applyEngineMode(mode){
 if(!isHost)return;
 try{
  await send('/api/engine',{mode,warm:true,reload:true});
  toast(mode==='trt'?'正在编译极速引擎，期间可正常浏览':mode==='cuda'?'正在开启显卡加速…':'已切换为标准模式');
  await load();
 }catch(e){$('deviceStatus').textContent=e.message}
}
async function downloadGpuModels(){
 if(!isHost)return;
 try{
  await send('/api/download-gpu-models',{});
  toast('已开始下载缺失的 GPU 模型…');
  await load();
 }catch(e){$('deviceStatus').textContent=e.message}
}
on('engineInfo',()=>{updatePanel();$('device').showModal()});
async function chooseKnown(){
 const known=await http('/api/directories');
 $('knownPaths').replaceChildren();
 for(const path of known.paths){
  const b=document.createElement('button');
  b.textContent=path;b.disabled=path===$('root').textContent;
  b.onclick=async()=>{try{await send('/api/directory',{path});$('directories').close();await load()}catch(e){toast(e.message)}};
  $('knownPaths').append(b);
 }
 $('directories').showModal();
}
for(const [id,action] of [['rescan','scan'],['stopJob','stop'],['force','force']])on(id,()=>control(action));
on('pauseJob',()=>control(job.paused?'resume':'pause'));
document.addEventListener('visibilitychange',()=>{if(!document.hidden)load()});
chips();setFlow(true);load();
