(()=>{
  if(globalThis.xfeet){globalThis.xfeet.refresh();return}
  const host=document.createElement('div');
  const root=host.attachShadow({mode:'closed'});
  document.documentElement.append(host);
  root.innerHTML=`<style>
  :host{all:initial;position:fixed;inset:0;z-index:2147483647;pointer-events:none;color-scheme:dark;font:13px system-ui,sans-serif}
  aside{pointer-events:auto;position:absolute;right:16px;top:16px;width:min(296px,calc(100vw - 64px));padding:14px;background:#14171df7;color:#f7f8fa;box-shadow:0 10px 30px #0005;border:1px solid #ffffff20;border-radius:17px}
  header,section,footer{display:flex;align-items:center;gap:7px}
  strong{font:bold 19px system-ui;letter-spacing:-.6px;margin-right:auto}
  strong:before{content:"";display:inline-block;width:11px;height:11px;border:3px solid #ff90af;border-radius:5px;margin-right:9px;vertical-align:-1px}
  button{border:none;border-radius:9px;background:#ffffff12;color:inherit;cursor:pointer;font:inherit;height:32px;min-width:32px;padding:0 9px}
  button:hover{background:#ffffff28}button:disabled{opacity:.35;cursor:default}
  section{margin-top:14px}b{font-size:17px;margin-right:auto;font-variant-numeric:tabular-nums;color:#ffabc2}
  progress{accent-color:#ff90af;width:100%;height:6px;margin:12px 0}
  footer{justify-content:space-between;color:#c3c7d0;font-size:12px}
  small{display:block;color:#ffbd96;overflow-wrap:anywhere;max-height:62px;overflow:auto}
  div{position:absolute;box-sizing:border-box;border:2px solid #ff98b4;background:#ff709825;border-radius:7px;box-shadow:0 0 0 1px #12071160}
  div.current{border:3px solid #51edb0;background:#51edb025}
  details{margin-top:10px;color:#ccd2da}summary{cursor:pointer}
  #history{max-height:200px;overflow:auto}#history a{color:#ffabc2;text-decoration:none;font-size:12px;margin-right:auto}
  #history p{display:flex;align-items:center;gap:8px;margin:6px 0}
  #history button{height:26px;flex:none}#history img{width:34px;height:34px;object-fit:cover;border-radius:5px;flex:none;background:#0d1015}
  #stats{color:#c3c7d0;line-height:1.8;font-size:12px}
  </style>
  <main></main><aside><header><strong>xfeet</strong>
  <button id="restart" title="重扫当前页面，保留历史命中">重扫</button><button id="pause">暂停</button>
  <button id="close" title="关闭 (Esc)">×</button></header>
  <section><b id="position">查找中</b><button id="prev" title="上一张 (Shift + Enter)">↑</button><button id="next" title="下一张 (Enter)">↓</button></section>
  <progress></progress><footer><span id="count"></span><span id="backend"></span></footer>
  <section><span id="peak" style="margin-right:auto;color:#c3c7d0"></span>
  <button id="review" title="仅追加检查当前页面图片的下半部分">补检</button></section>
  <footer id="stats"></footer>
  <details><summary id="summary"></summary><nav id="history"></nav>
  <section><button id="gpu">试用 GPU</button><button id="clear">清空记录</button></section></details>
  <small></small></aside>`;
  const $=q=>root.querySelector(q), results=new Map(), events=new AbortController();
  let version=0,gpu=false,started=0,elapsed=0,clock,historyKey='';
  const records=new Map(), extra=new Set();
  let items=[],hits=[],current=null,paused=false,busy=false,closed=false,backend='',timer,frame;
  const urlOf=img=>img.currentSrc || img.src;
  const visible=el=>{const r=el.getBoundingClientRect();return r.bottom>0&&r.top<innerHeight&&r.right>0&&r.left<innerWidth};
  function postURL(img){
    const a=img.closest('a[href*="/status/"]') || img.closest('article')?.querySelector('time')?.closest('a');
    if(!a)return '';
    const u=new URL(a.href,location.href);
    return u.origin===location.origin && /\/status\/\d+/.test(u.pathname)?u.origin+u.pathname:'';
  }
  function collect(){
    if(closed)return;
    items=[];
    for(const img of document.images){
      const url=urlOf(img);
      if(!/^https:\/\/pbs\.twimg\.com\/media\//.test(url))continue;
      const rect=img.getBoundingClientRect();
      if(!rect.width||!rect.height)continue;
      const key=new URL(url).pathname.replace(/\.(jpe?g|webp|png|avif)$/i,'');
      // Keep only strings and predictions in the session archive, never detached DOM nodes.
      const old=records.get(key);
      records.set(key,{url,post:postURL(img)||old?.post||''});
      items.push({img,url,key});
    }
    update();pump();
  }
  function schedule(){clearTimeout(timer);timer=setTimeout(collect,160)}
  function redraw(){
    if(frame||closed)return;
    frame=requestAnimationFrame(()=>{
      frame=0;
      const layer=$('main');layer.replaceChildren();
      for(const {img,url,key} of hits){
        if(!img.isConnected || urlOf(img)!==url || !visible(img) || !img.naturalWidth)continue;
        const rect=img.getBoundingClientRect();
        const style=getComputedStyle(img);
        // X uses a transparent image above a centered background-size:cover layer.
        const fit=style.opacity==='0' && img.closest('[data-testid="tweetPhoto"]')?'cover':style.objectFit;
        let w=rect.width,h=rect.height;
        if(fit==='cover'||fit==='contain'){
          const scale=(fit==='cover'?Math.max:Math.min)(w/img.naturalWidth,h/img.naturalHeight);
          w=img.naturalWidth*scale;h=img.naturalHeight*scale;
        }
        const [px,py]=style.objectPosition.split(' ').map(v=>v.endsWith('%')?parseFloat(v)/100:.5);
        const ox=rect.left+(rect.width-w)*px,oy=rect.top+(rect.height-h)*py;
        for(const box of results.get(key)?.boxes||[]){
          const x=Math.max(rect.left,ox+w*box.x),y=Math.max(rect.top,oy+h*box.y);
          const right=Math.min(rect.right,ox+w*box.r),bottom=Math.min(rect.bottom,oy+h*box.b);
          if(right<=x||bottom<=y)continue;
          const div=document.createElement('div');
          div.style.cssText='left:'+x+'px;top:'+y+'px;width:'+(right-x)+'px;height:'+(bottom-y)+'px';
          if(img===current)div.className='current';
          layer.append(div);
        }
      }
    });
  }
  function showHistory(keys,live){
    if(!$('details').open)return;
    const mark=JSON.stringify([keys,[...live]]);
    if(mark===historyKey)return;
    historyKey=mark;
    const list=$('#history');list.replaceChildren();
    keys.forEach((key,i)=>{
      const row=document.createElement('p'),thumb=document.createElement('img'),link=document.createElement('a'),button=document.createElement('button');
      const rec=records.get(key);
      if(!rec)return;
      thumb.src=rec.url;thumb.alt='';thumb.loading='lazy';thumb.referrerPolicy='no-referrer';
      link.textContent='#'+(i+1)+' · '+(rec.post?'打开原帖 ↗':'打开图片 ↗');
      link.href=rec.post||rec.url;link.target='_blank';link.rel='noopener noreferrer';
      button.textContent=live.has(key)?'定位':'已滚出';
      button.disabled=!live.has(key);
      button.onclick=()=>{
        const hit=hits.find(h=>h.key===key);
        if(hit){current=hit.img;current.scrollIntoView({block:'center',behavior:'smooth'});update()}
      };
      row.append(thumb,link,button);list.append(row);
    });
  }
  function status(){
    const sec=((performance.now()-started)/1000).toFixed(1);
    $('#stats').textContent=paused?'已暂停':busy?(backend?'识别中':'读图与初始化')+' · '+sec+' 秒':
      elapsed?'上次推理 '+(elapsed/1000).toFixed(2)+' 秒':'滚动以扫描更多图片';
  }
  function update(){
    if(closed)return;
    const live=new Set();
    hits=items.filter(i=>{
      if(!results.get(i.key)?.boxes?.length||live.has(i.key))return false;
      live.add(i.key);return true;
    });
    if(!hits.some(i=>i.img===current))current=null;
    const all=[],errors=[];
    let best=0;
    for(const [key,r] of results){
      if(r.boxes?.length)all.push(key);
      if(r.error)errors.push(r.error);
      best=Math.max(best,r.peak||0);
    }
    const pending=items.filter(i=>!results.has(i.key));
    const todo=new Set(pending.map(i=>i.key)).size;
    const curIndex=current?hits.findIndex(i=>i.img===current):-1;
    $('#peak').textContent=results.size?'最高分 '+(best*100).toFixed(1)+'% · 阈值 50%':'阈值 50%';
    $('#count').textContent='累计扫描 '+results.size+' 张 · 待扫 '+todo;
    $('#backend').textContent=backend || (gpu?'WebGPU 优先':'CPU');
    $('#position').textContent=curIndex>=0?'第 '+(curIndex+1)+' / '+hits.length+' 张（共 '+all.length+'）':all.length?'累计命中 '+all.length+' 张':busy||todo?'查找中…':results.size?'暂无命中':'等待图片';
    $('#summary').textContent='命中记录 '+all.length+' · 当前可定位 '+hits.length+(curIndex>=0?' · 第 '+(curIndex+1)+' 张':'');
    $('#prev').disabled=$('#next').disabled=!hits.length;
    $('#review').textContent=extra.size?'补检中 '+extra.size:'补检';
    $('#review').disabled=!!extra.size||!items.length;
    $('#gpu').textContent=gpu?'使用 CPU':'试用 GPU';
    $('progress').max=results.size+todo||1;
    $('progress').value=results.size;
    $('small').textContent=errors.length?errors.length+' 张失败 · '+String(errors[0]).slice(0,120):'';
    status();showHistory(all,live);redraw();
  }
  const retry=new Set();
  async function pump(){
    if(busy||paused||closed)return;
    const pending=items.filter(i=>(!results.has(i.key)||retry.has(i.key))&&i.img.isConnected);
    const next=pending.find(i=>visible(i.img)) || pending[0];
    const lower=!next;
    const key=next?.key||extra.values().next().value;
    if(!key)return;
    const url=records.get(key).url;
    const requestVersion=version;
    busy=true;started=performance.now();clock=setInterval(status,300);update();
    try{
      const data=await chrome.runtime.sendMessage({to:'background',url,lower,gpu});
      if(closed||version!==requestVersion)return;
      if(!data||data.error)throw Error(data?.error||'扩展未响应，请重载扩展');
      const old=results.get(key);
      // Revisiting a smaller rendition or switching backends must not erase a hit.
      const boxes=[...data.boxes,...(old?.boxes||[])].sort((a,b)=>b.score-a.score);
      data.boxes=[];
      for(const a of boxes){
        if(!data.boxes.some(b=>{
          const area=Math.max(0,Math.min(a.r,b.r)-Math.max(a.x,b.x))*Math.max(0,Math.min(a.b,b.b)-Math.max(a.y,b.y));
          return area/Math.min((a.r-a.x)*(a.b-a.y),(b.r-b.x)*(b.b-b.y))>.6;
        }))data.boxes.push(a);
      }
      data.peak=Math.max(data.peak,old?.peak||0);
      results.set(key,data);
      backend=data.backend;elapsed=data.ms;
    }catch(e){
      if(version===requestVersion)results.set(key,{...results.get(key),error:e.message});
    }finally{
      if(version===requestVersion)(lower?extra:retry).delete(key);
      clearInterval(clock);busy=false;if(!closed){update();pump()}
    }
  }
  function move(delta){
    if(!hits.length)return;
    const index=hits.findIndex(i=>i.img===current);
    current=hits[index<0?(delta>0?0:hits.length-1):(index+delta+hits.length)%hits.length].img;
    current.scrollIntoView({block:'center',inline:'nearest',behavior:'smooth'});
    update();
  }
  const observer=new MutationObserver(schedule);
  observer.observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:['src','srcset']});
  function refresh(){
    version++;retry.clear();extra.clear();backend='';paused=false;$('#pause').textContent='暂停';
    for(const item of items)retry.add(item.key);
    collect();
  }
  $('details').ontoggle=update;
  $('#gpu').onclick=()=>{gpu=!gpu;refresh()};
  $('#clear').onclick=()=>{records.clear();results.clear();historyKey='';current=null;refresh()};
  function close(){
    closed=true;clearInterval(clock);observer.disconnect();events.abort();clearTimeout(timer);cancelAnimationFrame(frame);
    host.remove();delete globalThis.xfeet;
  }
  $('#close').onclick=close;
  $('#restart').onclick=refresh;
  $('#review').onclick=()=>{
    for(const item of items)extra.add(item.key);
    paused=false;$('#pause').textContent='暂停';update();pump();
  };
  $('#prev').onclick=()=>move(-1);
  $('#next').onclick=()=>move(1);
  $('#pause').onclick=()=>{paused=!paused;$('#pause').textContent=paused?'继续':'暂停';update();pump()};
  const opts={signal:events.signal,capture:true};
  window.addEventListener('scroll',()=>{redraw();schedule()},opts);
  window.addEventListener('resize',schedule,opts);
  document.addEventListener('load',e=>{if(e.target.tagName==='IMG')schedule()},opts);
  window.addEventListener('keydown',e=>{
    if(e.target.isContentEditable || e.target.closest?.('input,textarea,select,[role="textbox"]') || e.ctrlKey || e.metaKey || e.altKey)return;
    if(e.key==='Escape')close();
    else if(e.key==='Enter' && hits.length)move(e.shiftKey?-1:1);
    else return;
    e.preventDefault();e.stopPropagation();
  },opts);
  globalThis.xfeet={refresh};collect();
})();
