import * as ort from './ort.webgpu.bundle.min.mjs';
const threads=self.crossOriginIsolated && !self.location.search
  ? Math.min(3,Math.max(1,Math.floor((navigator.hardwareConcurrency||2)/2))) : 1;
ort.env.wasm.numThreads=threads;
ort.env.wasm.proxy=false;
ort.env.wasm.wasmPaths=new URL('./',import.meta.url).href;
const S=320, pixels=S*S;
const canvas=new OffscreenCanvas(S,S);
const ctx=canvas.getContext('2d',{willReadFrequently:true});
let session,backend,failedGPU=false;
async function selectBackend(gpu){
  const next=gpu && !failedGPU && navigator.gpu?'webgpu':'wasm';
  if(backend===next)return;
  if(session)await session.release().catch(()=>{});
  session=null;
  backend=next;
}

async function infer(input){
  try {
    session ??= await ort.InferenceSession.create(new URL('foot.onnx',import.meta.url).href,{
      executionProviders:backend==='webgpu'?['webgpu','wasm']:['wasm']
    });
    const output=(await session.run({images:input})).boxes;
    if(!output.data.every(Number.isFinite) || !output.data.some(v=>v!==0)){
      output.dispose();
      throw Error('模型输出异常');
    }
    return output;
  } catch(error) {
    if(backend==='wasm') throw error;
    console.warn('WebGPU failed, switching to WASM',error);
    failedGPU=true;
    backend='wasm';
    if(session) await session.release().catch(()=>{});
    session=null;
    return infer(input);
  }
}

function overlap(a,b){
  const intersection=Math.max(0,Math.min(a.r,b.r)-Math.max(a.x,b.x))*
    Math.max(0,Math.min(a.b,b.b)-Math.max(a.y,b.y));
  return intersection/((a.r-a.x)*(a.b-a.y)+(b.r-b.x)*(b.b-b.y)-intersection);
}

function decode(output,w,h,left,top){
  const [batch,channels,n]=output.dims;
  if(batch!==1 || channels!==5 || !n) throw Error('模型输出格式应为 [1,5,N]');
  const data=output.data, boxes=[];
  const clamp=x=>Math.min(1,Math.max(0,x));
  for(let i=0;i<n;i++){
    const score=data[4*n+i];
    if(!(score>=.5)) continue;
    const cx=data[i]-left,cy=data[n+i]-top,dx=data[2*n+i]/2,dy=data[3*n+i]/2;
    const x=clamp((cx-dx)/w),y=clamp((cy-dy)/h),r=clamp((cx+dx)/w),b=clamp((cy+dy)/h);
    if(r>x && b>y) boxes.push({x,y,r,b,score});
  }
  const keep=[];
  for(const box of boxes.sort((a,b)=>b.score-a.score)){
    if(!keep.some(k=>overlap(k,box)>.45)) keep.push(box);
  }
  return keep;
}

async function pass(img,start){
  const height=img.height-start;
  const ratio=S/Math.max(img.width,height);
  const w=Math.max(1,Math.round(img.width*ratio)),h=Math.max(1,Math.round(height*ratio));
  const left=(S-w)>>1,top=(S-h)>>1;
  ctx.fillStyle='#727272';
  ctx.fillRect(0,0,S,S);
  ctx.save();
  if(start){ctx.translate(left*2+w,0);ctx.scale(-1,1)}
  try{ctx.drawImage(img,0,start,img.width,height,left,top,w,h)}
  finally{ctx.restore()}
  const rgba=ctx.getImageData(0,0,S,S).data;
  const data=new Float32Array(3*pixels);
  for(let i=0;i<pixels;i++){
    data[i]=rgba[4*i]/255;
    data[i+pixels]=rgba[4*i+1]/255;
    data[i+2*pixels]=rgba[4*i+2]/255;
  }
  const tensor=new ort.Tensor('float32',data,[1,3,S,S]);
  let output;
  try {
    output=await infer(tensor);
    const boxes=decode(output,w,h,left,top);
    for(const box of boxes){
      if(start) [box.x,box.r]=[1-box.r,1-box.x];
      box.y=(start+box.y*height)/img.height;
      box.b=(start+box.b*height)/img.height;
    }
    const scores=output.data.subarray(4*output.dims[2]);
    return {boxes,peak:scores.reduce((a,b)=>Math.max(a,b),0)};
  } finally {tensor.dispose();output?.dispose()}
}

async function detect({url,lower,gpu}){
  const response=await fetch(url,{credentials:'omit',redirect:'error',referrerPolicy:'no-referrer',
    signal:AbortSignal.timeout(18000)});
  if(!response.ok) throw Error('图片读取失败 HTTP '+response.status);
  const img=await createImageBitmap(await response.blob());
  try{
    await selectBackend(gpu);
    const t=performance.now();
    const result=await pass(img,lower?Math.floor(img.height/2):0);
    return {...result,ms:Math.round(performance.now()-t),
      backend:backend==='webgpu'?'WebGPU 优先':'CPU · '+threads+' 线程'};
  }finally{img.close()}
}
self.onmessage=async ({data})=>{
  try{self.postMessage(await detect(data))}
  catch(e){
    self.postMessage({error:e.message||String(e),retrySingle:threads>1 && !session && backend==='wasm'});
  }
};
