import {cpSync,copyFileSync,mkdirSync,statSync,readFileSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
process.chdir(fileURLToPath(new URL('.',import.meta.url)));
const model=process.argv[2] || '../models/footyolo_v8x_320.onnx';
if (!statSync(model).size) throw Error('Missing model');
mkdirSync('extension',{recursive:true});
cpSync('src','extension',{recursive:true});
for(const file of ['ort.webgpu.bundle.min.mjs','ort-wasm-simd-threaded.jsep.wasm','ort-wasm-simd-threaded.jsep.mjs']){
  copyFileSync('node_modules/onnxruntime-web/dist/'+file,'extension/'+file);
}
copyFileSync(model,'extension/foot.onnx');
console.log('Built',JSON.parse(readFileSync('extension/manifest.json')).name, 'in extension/');
