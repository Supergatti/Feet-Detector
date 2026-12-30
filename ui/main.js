'use strict';
const $=id=>document.getElementById(id), on=(id,fn)=>$(id).onclick=fn;
const paths={
 mark:'M6 4a2 2 0 1 1-.01 0M12 2a1 1 0 1 1 0 2a1 1 0 1 1 0-2M16 4a1 1 0 1 1 0 2a1 1 0 1 1 0-2M19 8a1 1 0 1 1 0 2a1 1 0 1 1 0-2M6 13C5 8 13 6 15 10s-2 4-1 8-6 6-7 1z',
 folder:'M2 6V4h7l3 3h10v13H2z',search:'M17 10a7 7 0 1 1-14 0a7 7 0 1 1 14 0M15 15l6 6',
 refresh:'M21 4v6h-6M3 20v-6h6M4 9a8.5 8.5 0 0 1 16-1M20 15a8.5 8.5 0 0 1-16 1',
 more:'M5 12h.5m6.5 0h.5m6.5 0h.5', lock:'M5 10h14v11H5zM8 10V7a4 4 0 0 1 8 0v3',
 grid:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
 flow:'M3 3h7v11H3zM14 3h7v6h-7zM3 18h7v3H3zM14 13h7v8h-7z',
 panel:'M3 4h18v16H3zM9 4v16',info:'M3 4h18v16H3zM15 4v16',
 heart:'M12 21 3 12C-2 5 7 0 12 6c5-6 14-1 9 6z',
 dup:'M9 9h12v12H9zM5 15H3V3h12v2',hidden:'M2 2l20 20M9 5a12 12 0 0 1 13 7l-3 4M6 6l-4 6q5 9 15 6',
 x:'M5 5l14 14M19 5 5 19',screen:'M3 9V3h6M15 3h6v6M3 15v6h6M15 21h6v-6',
 pic:'M3 4h18v16H3zM3 17l5-5 4 4 3-3 6 6M15 9h.5',
};
const icon=k=>'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="'+(k==='more'?3:1.7)+'" stroke-linecap="round" stroke-linejoin="round"><path d="'+paths[k]+'"/></svg>';
document.querySelectorAll('[data-icon]').forEach(i=>i.outerHTML=icon(i.dataset.icon));
const esc=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const num=n=>n==null?'—':n.toLocaleString(), pct=n=>n==null?'—':n.toFixed(2)+'%';
const asset=(it,type)=>'/asset/'+it.id+'/'+type+'?v='+it.token+(type==='mask'?'&m='+(it.mask_version||0):'');
const sharp=i=>Math.max(...i.feet.map(f=>f.sharp??-1),-1);
const pageSize=10;
const fileOrder=new Intl.Collator('zh',{numeric:true});
let renderedPage='',renderedDetail='';
let page=1,pageItems=[];
let items=[],shown=[],current,positions=[],view=0,flow=false,job={},mode='none',random=new Map(),timer;
let filters={};
const navs=[
 ['全部图片','pic',i=>!i.hidden],['我的收藏','heart',i=>i.fav&&!i.hidden],
 ['待确认','search',i=>!i.hidden&&i.status==='待确认'],['重复图片','dup',i=>i.dup&&!i.hidden],['已隐藏','hidden',i=>i.hidden]
];
const groups={status:['识别结果','已检出','待确认','未检出','待分析'],wear:['穿着状态','裸足','露脚鞋','丝袜','袜子','其他鞋','不确定'],parts:['可见部位','脚趾','脚背','脚底','后脚跟','足弓'],view:['观察方向','脚背','脚底','侧面','后跟']};
function toast(text){$('toast').textContent=text;$('toast').hidden=false;clearTimeout(timer);timer=setTimeout(()=>$('toast').hidden=true,2300)}
const galleryIndex=incrementalGallery([...navs.map(n=>n[2]),i=>i.status==='待分析',i=>!i.quick&&i.feet.length]);
function nav(){
 $('nav').innerHTML=navs.map(([name,k,fn],j)=>'<button data-n="'+j+'" class="'+(j===view?'active':'')+'">'+icon(k)+name+'<span>'+galleryIndex.counts[j]+'</span></button>').join('');
 $('heading').textContent=navs[view][0];
}
on('nav',e=>{let b=e.target.closest('button');if(b){view=+b.dataset.n;reset()}});
function chips(){
 $('filters').innerHTML=Object.entries(groups).map(([k,[name,...opts]])=>'<h3>'+name+'</h3><div class="chips">'+opts.map(o=>'<button class="chip '+(filters[k]?.includes(o)?'active':'')+'" data-k="'+k+'">'+o+'</button>').join('')+'</div>').join('');
}
on('filters',e=>{
 const b=e.target.closest('button');if(!b)return;
 const k=b.dataset.k,v=b.textContent,a=filters[k]??[];
 filters[k]=a.includes(v)?a.filter(x=>x!==v):[...a,v];chips();apply(true);
});
function reset(){
 filters={};$('query').value='';$('folder').value='';for(const id of ['area','focus','stars'])$(id).value=0;
 chips();apply(true);
}
on('reset',reset);
for(const id of ['area','focus','stars','folder','query','sort'])$(id).oninput=()=>apply(true);
function apply(top=false){
 nav();
 const q=$('query').value.trim().toLowerCase(),r=+$('stars').value,area=+$('area').value,focus=+$('focus').value;
 $('areaVal').value=area+'%';$('focusVal').value=focus;
 const match=(k,x)=>!filters[k]?.length||filters[k].some(v=>Array.isArray(x)?x.includes(v):x===v);
 const accepts=i=>{
   if(!navs[view][2](i)||($('folder').value&&i.folder!==$('folder').value)||!match('status',i.status))return false;
   if((r<0?i.rating>0:i.rating<r)||(area&&(i.percent??0)<area))return false;
   if((focus||['wear','parts','view'].some(k=>filters[k]?.length))&&!i.feet.some(f=>(f.sharp??0)>=focus&&['wear','parts','view'].every(k=>match(k,f[k]))))return false;
   return !q||[i.name,i.folder,i.status,...i.feet.flatMap(f=>[f.wear,f.view,...f.parts])].join(' ').toLowerCase().includes(q);
 };
 const key=$('sort').value;
 const metric=i=>key==='sharp'?sharp(i):key==='random'?random.get(i.id):i[key]??-1;
 shown=galleryIndex.sort(items,accepts,(a,b)=>['name','desc'].includes(key)?((a.folder===b.folder?0:fileOrder.compare(a.folder||'',b.folder||''))||fileOrder.compare(a.name,b.name))*(key==='desc'?-1:1):metric(b)-metric(a));
 displayPage(top);
}
function displayPage(top=false,changes=null){
 const oldPage=pageItems;
 $('count').textContent=shown.length+' 张';
 if(top)page=1;
 const pages=Math.max(1,Math.ceil(shown.length/pageSize));
 page=Math.min(page,pages);
 const offset=(page-1)*pageSize;
 pageItems=shown.slice(offset,offset+pageSize);
 $('summary').textContent=shown.length?(offset+1)+'–'+(offset+pageItems.length)+' / '+shown.length+' 张':'0 张';
 $('backPage').disabled=page<=1;
 $('forwardPage').disabled=page>=pages;
 $('pages').textContent=pages;
 $('pageNumber').max=pages;
 if(document.activeElement!==$('pageNumber'))$('pageNumber').value=page;
 $('autoPage').textContent='本页自动粗检 · '+pageItems.filter(i=>i.status!=='待分析').length+'/'+pageItems.length;
 live.schedule();
 $('empty').hidden=!!shown.length;
 if(top)$('scroll').scrollTop=0;
 $('segPage').disabled=job.running||!pageItems.some(i=>!i.quick&&i.feet.length);
 const prev=current?.id, previousMask=current?.mask_version;
 current=pageItems.find(i=>i.id===prev)??(!$('viewer').hidden&&prev!=null?shown.find(i=>i.id===prev):null)??pageItems[0];
 const detailKey=JSON.stringify(current), detailChanged=renderedDetail!==detailKey;
 if(!current&&!$('viewer').hidden)closeViewer();
 if(current?.id!==prev&&!$('viewer').hidden)openViewer(mode);
 else if(current&&!$('viewer').hidden&&(current.mask_version!==previousMask||detailChanged))showMode(mode);
 const pageKey=JSON.stringify(pageItems);
 if(changes && oldPage.length===pageItems.length && oldPage.every((i,n)=>i.id===pageItems[n].id)){
   const changed=new Set(changes.map(i=>i.id));
   for(const el of [...$('grid').children])if(changed.has(+el.dataset.id))el.remove();
   paint();renderedPage=pageKey;
 }else if(renderedPage!==pageKey||top){renderedPage=pageKey;layout()}
 if(detailChanged||top)details();
}

function goPage(value,selected){
 const last=Math.max(1,Math.ceil(shown.length/pageSize));
 page=Math.max(1,Math.min(last,Math.floor(Number(value))||1));
 $('pageNumber').value=page;
 $('scroll').scrollTop=0;
 current=selected;
 displayPage();
}
on('backPage',()=>goPage(page-1));
on('forwardPage',()=>goPage(page+1));
$('pageNumber').onchange=e=>goPage(e.target.value);
$('pageNumber').onkeydown=e=>{if(e.key==='Enter')e.target.blur()};
function layout(){
 const w=$('grid').clientWidth,gap=13,cols=Math.max(1,Math.round((w+gap)/(+$('size').value+gap)));
 const cw=(w-gap*(cols-1))/cols,ys=Array(cols).fill(0);
 positions=pageItems.map((i,n)=>{
  let c=flow?ys.indexOf(Math.min(...ys)):n%cols;
  const ratio=(i.w&&i.h)?(i.h/i.w):1.29;
  const h=Math.round((cw-4)*(flow?ratio:1.29))+42, y=ys[c];ys[c]+=h+gap;
  return {x:c*(cw+gap),y,w:cw,h};
 });
 $('grid').style.height=Math.max(...ys)+'px';paint(true);
}
function paint(force=false){
 const grid=$('grid'),t=$('scroll').scrollTop,b=t+$('scroll').clientHeight;
 if(force)grid.replaceChildren();
 const nodes=new Map([...grid.children].map(c=>[+c.dataset.id,c]));
 positions.forEach(({x,y,w,h},n)=>{
   if(y> b+500||y+h<t-500)return;
   let i=pageItems[n],el=nodes.get(i.id);
   if(el){nodes.delete(i.id);return}
   el=document.createElement('div');el.dataset.id=i.id;el.className='card'+(i===current?' selected':'');
   el.style.cssText='left:'+x+'px;top:'+y+'px;width:'+w+'px;height:'+h+'px';
   let label=i.quick?'粗检 · '+i.status:i.status==='已检出'?pct(i.percent):i.status;
   el.innerHTML='<img draggable="false" alt="'+esc(i.name)+'" src="'+asset(i,'thumb')+'">'+quickFrame(i)+(!i.quick&&i.feet.length?'<span class="badge">'+i.feet[0].wear+'</span>':'')+
    '<button title="收藏" class="'+(i.fav?'liked':'')+'">'+icon('heart')+'</button><div class="label"><span>'+esc(i.name)+'</span><b class="'+(i.feet.length?'found':'')+'">'+label+'</b></div>';
   el.onclick=()=>select(i);el.ondblclick=()=>{select(i);openViewer()};
   el.querySelector('button').onclick=e=>{e.stopPropagation();update(i,{fav:1-i.fav})};
   grid.append(el);
 });
 nodes.forEach(el=>el.remove());
}
$('scroll').onscroll=()=>paint();
new ResizeObserver(layout).observe($('scroll'));
$('size').oninput=layout;
function setFlow(value){flow=value;$('gridBtn').classList.toggle('active',!flow);$('flowBtn').classList.toggle('active',flow);layout()}
on('gridBtn',()=>setFlow(false));on('flowBtn',()=>setFlow(true));
function select(i){
 current=i;for(const el of $('grid').children)el.classList.toggle('selected',+el.dataset.id===i.id);details();
}
function reveal(){
 const pos=positions[pageItems.indexOf(current)],s=$('scroll');if(!pos)return;
 if(pos.y<s.scrollTop||pos.y+pos.h>s.scrollTop+s.clientHeight)s.scrollTop=pos.y;
}
async function post(url,body){
 const response=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
 if(!response.ok)throw Error('操作失败');return response.json();
}
async function update(i,fields){
 try{
  let data=await post('/api/rate/'+i.id,fields);
  await load();heart();
 }catch(e){toast(e.message)}
}
function row(a,b){return '<div class="data"><span>'+esc(a)+'</span><b>'+esc(b)+'</b></div>'}
let previewMode='box';
function details(){
 renderedDetail=JSON.stringify(current);
 const i=current,p=$('rightDetail');
 updateFine(pageItems,current,$('root').textContent);
 if(!i){p.innerHTML='<h2>图片详情</h2><h3>请选择图片</h3>';return}
 const pMode=effectiveOverlayMode(i,previewMode,true);
 p.innerHTML='<div class="line"><h2>'+esc(i.name)+'</h2><button id="fav" class="'+(i.fav?'liked':'')+'">'+icon('heart')+'</button></div>'+
 '<div class="stars">'+[1,2,3,4,5].map(n=>'<button data-star="'+n+'" class="'+(i.rating>=n?'on':'')+'">★</button>').join('')+'<span>'+i.status+'</span></div>'+
 '<div class="preview" id="preview"><img src="'+asset(i,'thumb')+'"><div class="preview-overlay-host">'+overlay(i,pMode)+'</div>'+previewModeBar(i,pMode)+'</div>'+
 (i.quick?quickSummary(i):i.feet.length?'<div class="block"><div class="line"><strong>脚部占比</strong><span class="total">'+pct(i.percent)+'</span></div>'+row('分割并集',i.pixels?num(i.pixels)+' px':'分割失败')+
 '<div class="line actions"><button id="boxes">查看检测框</button><button id="masks" '+(!i.pixels?'disabled':'')+'>查看极光分割</button></div><button class="locate" id="segOne">仅重新分割</button></div>':'')+
 (i.quick?[]:i.feet).map((f,j)=>'<div class="foot"><div class="line"><b>区域 '+(j+1)+' · '+f.wear+'</b><small>'+(f.uncertain?'待确认':f.source)+'</small></div><div class="chips">'+f.parts.map(v=>'<span class="tag">'+v+'</span>').join('')+'</div>'+
 row('观察方向',f.view)+row('方向角',f.angle==null?'—':f.angle+'°')+row('区域像素',num(f.pixels))+row('分割质量',f.seg_quality==null?'—':f.seg_quality+' / 100'+(f.seg_quality<40?' · 不可靠':f.seg_quality<65?' · 待复核':'')+(f.seg_retried?' · 已重试':''))+row('局部清晰度',f.sharp==null?'—':f.sharp+' / 100')+row('焦点估计',f.sharp==null?'未知':f.sharp>=65?'较清晰':f.sharp>=45?'一般':'偏模糊')+
 row('检测框',(f.box[2]-f.box[0])+' × '+(f.box[3]-f.box[1]))+row('检测分值',f.score.toFixed(2))+(f.partial?row('边界','可能未完整入镜'):'')+'<button class="locate" data-zoom="'+j+'">'+icon('search')+'放大该区域</button></div>').join('')+
 '<div class="block"><strong>图片信息</strong>'+row('分辨率',(i.w&&i.h)?(i.w+' × '+i.h):'按需读取中')+row('大小',(i.bytes/1048576).toFixed(2)+' MB')+Object.entries(i.exif).map(([a,b])=>row(a,b)).join('')+
 '<div class="line actions"><button id="copy">复制路径</button><button id="hide">'+(i.hidden?'恢复显示':'隐藏图片')+'</button></div></div>';
 p.querySelectorAll('[data-pview]').forEach(b=>b.onclick=ev=>{
  ev.stopPropagation();previewMode=b.dataset.pview;
  const m=effectiveOverlayMode(i,previewMode,true);
  p.querySelector('.preview-overlay-host').innerHTML=overlay(i,m);
  p.querySelectorAll('[data-pview]').forEach(x=>x.classList.toggle('active',x.dataset.pview===m));
 });
 on('preview',()=>openViewer(effectiveOverlayMode(i,previewMode,true)));on('fav',()=>update(i,{fav:1-i.fav}));
 on('hide',()=>update(i,{hidden:1-i.hidden}));on('copy',async()=>{await navigator.clipboard.writeText(i.path);toast('已复制路径')});
 if(!i.quick&&i.feet.length){on('segOne',()=>resegment('one',i.id));on('boxes',()=>openViewer('box'));on('masks',()=>openViewer('mask'))}
 p.querySelectorAll('[data-zoom]').forEach(b=>b.onclick=()=>{
  const [x,y,X,Y]=i.feet[+b.dataset.zoom].box;openViewer('box');
  scale=Math.min(3,innerWidth*.76/(X-x),innerHeight*.68/(Y-y));
  dx=(innerWidth-(x+X)*scale)/2;dy=(innerHeight-(y+Y)*scale)/2;draw();
 });
 p.querySelectorAll('[data-star]').forEach(b=>b.onclick=()=>update(i,{rating:i.rating===+b.dataset.star?0:+b.dataset.star}));
}
function overlay(i,k){
 return renderOverlay(i,k,i?.pixels?asset(i,'mask'):'');
}
let scale=1,dx=0,dy=0,drag=null;
function fitScale(){const img=$('full'),ok=img.complete&&img.dataset.id===String(current.id)&&img.naturalWidth&&img.naturalHeight,iw=(ok?img.naturalWidth:current.w)||1200,ih=(ok?img.naturalHeight:current.h)||900;return Math.min(innerWidth/iw,Math.max(100,innerHeight-158)/ih)}
function fit(){const img=$('full'),ok=img.complete&&img.dataset.id===String(current.id)&&img.naturalWidth&&img.naturalHeight,iw=(ok?img.naturalWidth:current.w)||1200,ih=(ok?img.naturalHeight:current.h)||900;scale=fitScale();dx=(innerWidth-scale*iw)/2;dy=(innerHeight-scale*ih)/2-12;draw()}
function draw(){
 const img=$('full'),ok=img.complete&&img.dataset.id===String(current.id)&&img.naturalWidth&&img.naturalHeight,iw=(ok?img.naturalWidth:current.w)||1200,ih=(ok?img.naturalHeight:current.h)||900;
 const w=scale*iw,h=scale*ih;
 dx=Math.max(32-w,Math.min(dx,innerWidth-32));dy=Math.max(32-h,Math.min(dy,innerHeight-32));
 $('canvas').style.cssText='width:'+w+'px;height:'+h+'px;left:'+dx+'px;top:'+dy+'px';
 $('zoom').textContent=Math.round(scale*100)+'%';
}
function zoom(z,x=innerWidth/2,y=innerHeight/2){
 z=Math.max(fitScale()*.35,Math.min(Math.max(6,fitScale()*3),z));
 dx=x-(x-dx)*z/scale;dy=y-(y-dy)*z/scale;scale=z;draw();
}
function showMode(k){
 mode=effectiveOverlayMode(current,k);$('overlays').innerHTML=overlay(current,mode);
 document.querySelectorAll('[data-mode]').forEach(b=>{b.classList.toggle('active',b.dataset.mode===mode);b.disabled=false});
}
function heart(){if(current){$('vheart').innerHTML=icon('heart');$('vheart').classList.toggle('liked',!!current.fav)}}
function openViewer(k='none'){
 if(!current)return;
 const item=current,img=$('full');
 $('viewer').hidden=false;$('title').textContent=item.name;$('pos').textContent=(shown.indexOf(item)+1)+' / '+shown.length;
 img.onload=()=>{if(current===item&&img.naturalWidth&&img.naturalHeight){const changed=item.w!==img.naturalWidth||item.h!==img.naturalHeight;item.w=img.naturalWidth;item.h=img.naturalHeight;fit();showMode(mode);if(changed)details()}};
 if(img.dataset.id!==String(item.id)){img.removeAttribute('src');img.dataset.id=String(item.id)}
 img.src=asset(item,'original');heart();showMode(k);fit();
}
function closeViewer(){live.cancelView();$('viewer').hidden=true;$('full').removeAttribute('src');if(document.fullscreenElement)document.exitFullscreen();reveal()}
function move(step){
 if(!shown.length)return;
 const next=shown[(shown.indexOf(current)+step+shown.length)%shown.length];
 if(!pageItems.includes(next))goPage(Math.floor(shown.indexOf(next)/pageSize)+1,next);
 else select(next);
 reveal();if(!$('viewer').hidden)openViewer(mode);
}
function fullscreen(){if(document.fullscreenElement)document.exitFullscreen();else $('viewer').requestFullscreen().catch(()=>toast('当前浏览器不支持全屏'))}
on('close',closeViewer);on('prev',()=>move(-1));on('next',()=>move(1));on('screen',fullscreen);
on('minus',()=>zoom(scale/1.3));on('plus',()=>zoom(scale*1.3));on('fit',fit);on('zoom',()=>scale===1?fit():zoom(1));
on('vheart',()=>update(current,{fav:1-current.fav}));
document.querySelectorAll('[data-mode]').forEach(b=>b.onclick=()=>live.viewerModeClick(current,b.dataset.mode,()=>current,showMode));
$('stage').onwheel=e=>{e.preventDefault();zoom(scale*(e.deltaY<0?1.2:1/1.2),e.clientX,e.clientY)};
$('stage').ondblclick=e=>scale===1?fit():zoom(1,e.clientX,e.clientY);
$('stage').onpointerdown=e=>{drag=[e.clientX-dx,e.clientY-dy];$('stage').setPointerCapture(e.pointerId)};
$('stage').onpointermove=e=>{if(drag){dx=e.clientX-drag[0];dy=e.clientY-drag[1];draw()}};
$('stage').onlostpointercapture=()=>drag=null;
window.onresize=()=>{if(!$('viewer').hidden)fit()};
window.onkeydown=e=>{
 if(e.target.matches('input,select')||document.querySelector('dialog[open]')||!current)return;
 const k=e.key;
 if(k==='Escape'&&!$('viewer').hidden)closeViewer();
 else if(k==='ArrowRight'||k==='ArrowLeft')move(k==='ArrowRight'?1:-1);
 else if(k===' ')update(current,{fav:1-current.fav});
 else if(/^[0-5]$/.test(k)){update(current,{rating:+k});toast(k==='0'?'已清除评分':k+' 星')}
 else if(!$('viewer').hidden&&k.toLowerCase()==='b')live.viewerModeClick(current,mode==='box'?'none':'box',()=>current,showMode);
 else if(!$('viewer').hidden&&k.toLowerCase()==='m')live.viewerModeClick(current,current.pixels?nextMaskMode(mode):'mask',()=>current,showMode);
 else if(k.toLowerCase()==='f'){if($('viewer').hidden)openViewer();fullscreen()}
 else if(k==='Enter'&&$('viewer').hidden)openViewer();
 else return;
 e.preventDefault();
};
function toggle(k){
 $(k).hidden=!$(k).hidden;if(innerWidth<=900)$(k==='left'?'right':'left').hidden=true;
}
on('panel',()=>toggle('left'));on('info',()=>toggle('right'));
if(innerWidth<=900)$('left').hidden=$('right').hidden=true;
on('more',()=>$('menu').hidden=!$('menu').hidden);
document.addEventListener('click',e=>{if(!e.target.closest('#more'))$('menu').hidden=true});
on('help',()=>$('guide').showModal());
on('export',()=>{
 let rows=[['文件','状态','总占比%','总像素','评分','收藏','区域','穿着','视角','部位','方向角','清晰度','区域像素','框坐标','定位模型','检测分值','待确认']];
 for(const i of shown)(i.feet.length?i.feet:[{}]).forEach((f,n)=>rows.push([i.path,i.status,i.percent,i.pixels,i.rating,i.fav,f.box?n+1:'',f.wear,f.view,f.parts?.join(' '),f.angle,f.sharp,f.pixels,f.box?.join(' '),f.source,f.score,f.uncertain]));
 const csv=rows.map(row=>row.map(x=>'"'+String(x??'').replaceAll('"','""')+'"').join(',')).join('\r\n');
 const a=document.createElement('a');a.href=URL.createObjectURL(new Blob(['\ufeff',csv],{type:'text/csv;charset=utf-8'}));a.download='Feet-Detector.csv';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000);
});
let polling,loadId=0;
on('chooseFolder',async()=>{
 if(!isHost){try{await chooseKnown()}catch(e){toast(e.message)}return}
 const btn=$('chooseFolder'),label=btn.querySelector('span');
 btn.disabled=true;label.textContent='选择中…';
 clearTimeout(polling);
 if(typeof disconnectStream==='function')disconnectStream();
 try{
  const response=await fetch('/api/choose-folder',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
  const result=await response.json();
  if(!response.ok)throw Error(result.error||'切换目录失败');
  if(!result.cancelled)await load();
 }catch(e){toast(e.message)}
 finally{btn.disabled=false;label.textContent='切换'}
});
