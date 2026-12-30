// Read the directory and selected entries in place. The slicer stores its video
// uncompressed, so even a multi-GB job becomes a Blob slice, not an ArrayBuffer.
const badSpin = "Не удалось прочитать .spin. Проверь файл в SpinSlicer.";
const badCodec = "Браузер не открыл видео. Попробуй Chrome или Edge с поддержкой MP4.";
function requireSpin(condition, message = badSpin) {
  if (!condition) throw new Error(message);
}
async function archive(file) {
  const part = async (position, length) => {
    requireSpin(position >= 0 && length >= 0 && position + length <= file.size && length <= 4 * 1024 * 1024);
    return new DataView(await file.slice(position, position + length).arrayBuffer());
  };
  const u16 = (v, i) => v.getUint16(i, true), u32 = (v, i) => v.getUint32(i, true);
  function u64(v, i) {
    const n = Number(v.getBigUint64(i, true));
    requireSpin(Number.isSafeInteger(n));
    return n;
  }
  const base = Math.max(0, file.size - 65557);
  const tail = await part(base, file.size - base);
  let e = tail.byteLength - 22;
  while (e >= 0 && (u32(tail, e) !== 0x06054b50 || e + 22 + u16(tail, e+20) !== tail.byteLength)) e--;
  requireSpin(e >= 0 && !u16(tail, e+4) && !u16(tail, e+6));
  let count = u16(tail, e+10), bytes = u32(tail, e+12), offset = u32(tail, e+16);
  if (offset === 0xffffffff || bytes === 0xffffffff || count === 0xffff) {
    const locator = await part(base + e - 20, 20);
    requireSpin(u32(locator, 0) === 0x07064b50 && u32(locator, 16) === 1);
    const large = await part(u64(locator, 8), 56);
    requireSpin(u32(large, 0) === 0x06064b50 && !u32(large, 16) && !u32(large, 20));
    count = u64(large, 32); bytes = u64(large, 40); offset = u64(large, 48);
  }
  requireSpin(count > 0 && count <= 4096 && offset + bytes <= base + e);
  const dir = await part(offset, bytes), entries = new Map();
  let i = 0;
  for (let k = 0; k < count; k++) {
    requireSpin(i + 46 <= bytes && u32(dir, i) === 0x02014b50);
    const nameLen = u16(dir, i+28), extra = i + 46 + nameLen, end = extra + u16(dir, i+30);
    requireSpin(end <= bytes);
    const name = decoder.decode(new Uint8Array(dir.buffer, i + 46, nameLen));
    const method = u16(dir, i+10);
    requireSpin(!entries.has(name) && !(u16(dir, i+8) & 1));
    let compressed = u32(dir, i+20), size = u32(dir, i+24), start = u32(dir, i+42);
    for (let x = extra; x + 4 <= end; x += 4 + u16(dir, x+2)) {
      if (u16(dir, x) !== 1) continue;
      const limit = x + 4 + u16(dir, x+2);
      let cursor = x + 4;
      function extended(value) {
        if (value !== 0xffffffff) return value;
        requireSpin(limit <= end && cursor + 8 <= limit);
        cursor += 8;
        return u64(dir, cursor-8);
      }
      size = extended(size); compressed = extended(compressed); start = extended(start);
      break;
    }
    entries.set(name, {method, compressed, size, start});
    i = end + u16(dir, i+32);
  }
  return async function entry(name, type, maximum) {
    const record = entries.get(name);
    if (!record) return null;
    const {size, compressed, start, method} = record;
    requireSpin(size > 0 && size <= maximum && compressed <= maximum);
    const local = await part(start, 30);
    requireSpin(u32(local, 0) === 0x04034b50 && u16(local, 8) === method && !(u16(local, 6) & 1));
    const len = u16(local, 26), contents = start + 30 + len + u16(local, 28);
    requireSpin(contents + compressed <= offset);
    requireSpin(decoder.decode((await part(start+30, len)).buffer) === name);
    const blob = file.slice(contents, contents+compressed, type);
    if (method === 0) {
      requireSpin(size === compressed);
      return blob;
    }
    requireSpin(method === 8 && type !== "video/mp4" && typeof DecompressionStream !== "undefined",
      "Для просмотра нужен .spin со встроенным видео без ZIP-сжатия. Экспортируй его заново в SpinSlicer.");
    const reader = blob.stream().pipeThrough(new DecompressionStream("deflate-raw")).getReader();
    const chunks = [];
    let total = 0;
    try {
      while (true) {
        const {value, done} = await reader.read();
        if (done) break;
        total += value.length;
        requireSpin(total <= size);
        chunks.push(value);
      }
    } finally { await reader.cancel(); }
    requireSpin(total === size);
    return new Blob(chunks, {type});
  };
}

function shortName(name) {
  const bytes = encoder.encode(name);
  if (bytes.length <= 60) return name;
  const last = [...name].slice(-12).join("");
  return decoder.decode(bytes.slice(0, 57 - encoder.encode(last).length)).replace(/\uFFFD$/, "") + "…" + last;
}

async function makePicture(png) {
  if (!png) return null;
  const header = new DataView(await png.slice(0, 24).arrayBuffer());
  requireSpin(header.byteLength === 24 && header.getUint32(0) === 0x89504e47 &&
    header.getUint32(16) <= 4096 && header.getUint32(20) <= 4096);
  const picture = await createImageBitmap(png, {resizeWidth:112, resizeHeight:112, resizeQuality:"high"});
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 112;
  const ctx = canvas.getContext("2d");
  ctx.drawImage(picture, 0, 0);
  picture.close();
  const data = ctx.getImageData(0, 0, 112, 112).data;
  // Same foreground rule as shape_mask() on the controller.
  const alpha = data.some((v,i) => i % 4 === 3 && v < 250);
  const bg = [0,1,2].map(c => [0,111,112*111,112*112-1].reduce((a,p)=>a+data[p*4+c],0)/4);
  const mask = [];
  let x0=112, y0=112, x1=-1, y1=-1;
  for (let y=0;y<112;y++) for (let x=0;x<112;x++) {
    const i=4*(112*y+x);
    const on=alpha?data[i+3]>128:bg.reduce((sum,c,j)=>sum+Math.abs(data[i+j]-c),0)>60;
    mask.push(on);
    if (on) { x0=Math.min(x,x0); y0=Math.min(y,y0); x1=Math.max(x,x1); y1=Math.max(y,y1); }
  }
  const thumbnail=canvas.toDataURL();
  const size=Math.max(x1-x0+1, y1-y0+1);
  if (size<=0 || (x1-x0===111 && y1-y0>=109)) return {thumbnail};
  let bits="";
  for(let y=0;y<56;y++) for(let x=0;x<56;x+=4) {
    let n=0;
    for(let d=0;d<4;d++) {
      const px=Math.round((x0+x1)/2+(x+d-27.5)*size/56);
      const py=Math.round((y0+y1)/2+(y-27.5)*size/56);
      n=n*2+Number(px>=0 && px<112 && py>=0 && py<112 && mask[py*112+px]);
    }
    bits+=n.toString(16);
  }
  return {thumbnail,bits};
}

// The decoder never plays the file. Seek to a point inside the requested frame
// of the constant-frame-rate MP4, downsample once and keep at most 36 gray frames.
class SpinFilm {
  constructor(file, blob, row, offset, picture, vial) {
    this.file = file;
    this.row = row;
    this.offset = offset;
    this.picture = picture;
    this.vial = vial;
    this.video = document.createElement("video");
    this.video.preload = "auto";
    this.video.muted = true;
    this.video.playsInline = true;
    this.url = URL.createObjectURL(blob);
    this.canvas = document.createElement("canvas");
    this.canvas.width = 192;
    this.canvas.height = 120;
    this.ctx = this.canvas.getContext("2d", {willReadFrequently:true});
    this.ctx.imageSmoothingQuality = "high";
    this.frames = new Map();
    this.queue = Promise.resolve();
    this.sweeps = 0;
    this.abort = new AbortController();
  }
  async load() {
    await this.waitFor("loadedmetadata", () => {this.video.src = this.url;});
    const v = this.video, f = this.row;
    requireSpin(v.videoWidth === f.width && v.videoHeight === f.height &&
      Number.isFinite(v.duration) && v.duration + .1 >= f.frames_per_rev / f.fps,
      "Размер или длительность видео не совпадает с описанием .spin.");
    await this.frame(0,440,840);
  }
  // Populate the small strip of samples while the user is looking at the
  // first projection. Queue one seek at a time so a detent can go first.
  // Leave big jobs and slow decoders on demand.
  prime() {
    const {width,height,views,frames_per_rev:n}=this.row;
    if (width*height>2100000 || n>1800 || navigator.connection?.saveData) return;
    let i=1;
    const next=async()=>{
      if(this.abort.signal.aborted || i>=views || document.hidden) return;
      const t=performance.now();
      if(this.sweeps===0) {
        try { await this.frame(i++,440,840); } catch { return; }
      }
      if(performance.now()-t<400) this.primer=setTimeout(next,16);
    };
    this.primer=setTimeout(next,100);
  }
  close() {
    if (this.abort.signal.aborted) return;
    clearTimeout(this.primer);
    this.abort.abort();
    this.video.removeAttribute("src");
    this.video.load();
    URL.revokeObjectURL(this.url);
    this.frames.clear();
  }
  waitFor(event, action) {
    const {video,abort} = this;
    return new Promise((ok,fail)=>{
      if(abort.signal.aborted) return fail(new Error(badCodec));
      const clean = () => {
        clearTimeout(timer);
        video.removeEventListener(event, done);
        video.removeEventListener("error", error);
        abort.signal.removeEventListener("abort", error);
      };
      const done = () => {clean();ok();};
      const error = () => {clean();fail(new Error(badCodec));};
      const timer=setTimeout(error, 11000);
      abort.signal.addEventListener("abort",error);
      video.addEventListener(event,done);
      video.addEventListener("error",error);
      try {action();} catch {error();}
    });
  }
  async read(index,left,right) {
    const saved=this.frames.get(index);
    if (saved && saved.left===left && saved.right===right) return saved.gray;
    const {ctx,video,row} = this;
    await this.waitFor("seeked", () => { video.currentTime = (index+.3) / row.fps; });
    const span=this.vial || right-left;
    const scale=.15*(right-left)/span;
    const source=Math.floor((row.width-span)/2)+this.offset;
    ctx.fillStyle="black";
    ctx.fillRect(0,0,192,120);
    // Same pitch for both axes. Preserve spill in the preview for markEdges.
    ctx.imageSmoothingQuality="high";
    ctx.drawImage(video,.15*left-source*scale,60-row.height*scale/2,row.width*scale,row.height*scale);
    const rgba=ctx.getImageData(0,0,192,120).data;
    const gray=new Uint8Array(192*120);
    for(let i=0;i<gray.length;i++) {
      const j=4*i;
      gray[i]=(77*rgba[j]+150*rgba[j+1]+29*rgba[j+2]+128)>>8;
    }
    this.frames.set(index,{left,right,gray});
    return gray;
  }
  async frame(sample,left,right,current=()=>true,progress=()=>{}) {
    const {views,frames_per_rev:total}=this.row;
    requireSpin(left>=0 && right<=1280 && left<right);
    if(typeof sample==="object" && Number.isInteger(sample?.row)){
      const row=sample.row;
      requireSpin(row>=0 && row<120);
      const gray=new Uint8Array(views*192);
      let frame;
      for(let i=0;i<views;i++){
        frame=await this.frame(i,left,right,current);
        gray.set(frame.gray.subarray(row*192,row*192+192),i*192);
      }
      return {gray,views,total,left:frame.left,right:frame.right,row,direction:this.row.reversed?1:-1};
    }
    if(sample==="peak"){
      this.sweeps++;
      try {
        let output=null;
        for(let i=0;i<views;i++) {
          const frame=await this.frame(i,left,right,current);
          output=combineSamples(output,frame);
          if(i+1<views) progress(i+1,views);
        }
        return markEdges(output);
      } finally { this.sweeps--; }
    }
    requireSpin(Number.isInteger(sample) && sample>=0 && sample<views);
    const index=Math.floor(sample*total/views);
    const saved=this.frames.get(index);
    let gray=saved && saved.left===left && saved.right===right ? saved.gray : null;
    if(!gray) {
      const work=this.queue.then(()=>current() && !this.abort.signal.aborted ? this.read(index,left,right) : null);
      this.queue=work.catch(()=>null);
      gray=await work;
    }
    requireSpin(gray && current());
    const result={total,views,number:index+1,left:Math.round(left*.15),right:Math.round(right*.15),gray};
    return markEdges(result);
  }
}

async function openLocalPrint(file,revision) {
  requireSpin(/\.spin$/i.test(file.name), "Выбери файл .spin из SpinSlicer.");
  const get=await archive(file);
  const manifest=await get("spin.json","application/json",4*1024*1024);
  requireSpin(manifest);
  const meta=JSON.parse(await manifest.text());
  requireSpin(meta?.format==="spin" && meta.version===1, "Эмулятор открывает файлы .spin версии 1.");
  const v=meta.video, p=meta.plan||{}, projector=meta.printer?.projector;
  requireSpin(v && Number.isFinite(v.fps) && v.fps>0 && v.fps<=10000 &&
    [v.width,v.height,v.frames].every(x=>Number.isSafeInteger(x)&&x>0) &&
    v.width<=16384 && v.height<=16384 && v.width*v.height<=36000000);
  const turn=v.frames_per_rev??v.frames, need=p.revolutions;
  requireSpin(Number.isInteger(turn) && turn>0 && turn<=Math.min(v.frames,100000) &&
    (need==null || (Number.isFinite(need) && need>=.00001 && need<=100000)));
  const video=await get(v.file||"video.mp4","video/mp4",file.size);
  requireSpin(video, "В файле нет видео с проекциями.");
  // Avoid allocating a second copy of large videos just for a local preview.
  // The actual printer verifies its complete input on every new upload.
  if(video.size<=32*1024*1024 && v.sha256 && window.crypto?.subtle) {
    const hash=new Uint8Array(await crypto.subtle.digest("SHA-256",await video.arrayBuffer()));
    requireSpin(Array.from(hash,n=>n.toString(16).padStart(2,"0")).join("")===String(v.sha256).toLowerCase(),
      "Видео повреждено. Проверь исходный файл .spin.");
  }
  let picture;
  try { picture=await makePicture(await get("preview.png","image/png",8*1024*1024)); } catch {}
  const name=file.name.replace(/[\x00-\x1f\x7f]/g," ");
  const warnings=Array.isArray(p.warnings)?p.warnings.filter(w=>typeof w==="string").slice(0,8).map(w=>w.slice(0,180)):[];
  const baked=v.offset_px??projector?.offset_px??0;
  const offset=Array.isArray(baked)?baked[0]:baked;
  let vial=projector?.vial_width_px;
  const extra=await get("slicer.json","application/json",8*1024*1024);
  if(extra) {
    let info;
    try { info=JSON.parse(await extra.text()); } catch {}
    const params=info?.slice_parameters;
    if(params && Object.hasOwn(params,"output_res")) {
      vial=params.output_res;
      requireSpin(info.complete===true && info.frame_count===v.frames &&
        (params.num_frames===undefined || params.num_frames===v.frames) &&
        Array.isArray(info.frame_size) && info.frame_size.length===2 && info.frame_size[0]===vial &&
        Number.isInteger(info.frame_size[1]) && info.frame_size[1]>0,
        "Проверь профиль и пересчитай свет в SpinSlicer.");
    }
  }
  const source=Math.floor((v.width-vial)/2)+offset;
  requireSpin(vial==null ? v.width===1280 && v.height===800 :
    Number.isInteger(vial) && vial>=20 && source>=0 && source+vial<=v.width,
    "Проверь профиль и пересчитай свет в SpinSlicer.");
  const rpm=60*v.fps/turn;
  requireSpin(Number.isInteger(offset) && Math.abs(offset)<=v.width && rpm>=.001 && rpm<=10000);
  const row={name,id:"local/"+revision,revision,format:"spin",source:"usb",rpm,
    frames:v.frames,width:v.width,height:v.height,fps:v.fps,frames_per_rev:turn,rev_s:turn/v.fps,
    revs:v.frames/turn,plan_revs:need??null,reference_revs:need||5,size:file.size,views:Math.min(36,turn),preview:!!picture,
    tolerance_pct:Number.isFinite(p.tolerance_pct)?p.tolerance_pct:null,
    resin:typeof meta.resin?.name==="string"?{name:meta.resin.name.slice(0,100)}:null, warnings,
    limit:Math.floor(Math.min(30,3600/turn)*10000+1e-9)/10000,
    reversed:v.rotation==="ccw_from_top",vial:Number.isFinite(vial)?vial:null};
  const film=new SpinFilm(file,video,row,offset,picture,row.vial);
  try { await film.load(); return film; } catch(err) { film.close(); throw err; }
}
