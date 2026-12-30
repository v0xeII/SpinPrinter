// No network, USB, serial port or storage. The C++ program supplies every
// LCD pixel. This object only plays the role of the other end of the cable.
const demoFiles = [
  ["Решётка.spin", 4, 6.4, 0],
  ["Кольцо 04.spin", 4, 5.35, 0],
  ["Опора для колбы, версия 12.spin", 3, 5, 0],
  ["Лопасти 9rpm.mp4", 9, -1, 1],
  ...Array.from({length: 12}, (_, i) => ["Образец " + String(5 + i).padStart(2, "0") + ".spin", 4, 4, 0])
];
function decode64(s) {
  return Uint8Array.from(atob(s), c => c.charCodeAt(0));
}
const encoder = new TextEncoder(), decoder = new TextDecoder();
function trialPlan(f,b={}) {
  const reference=f.reference_revs??f.plan_revs;
  const factor=b.factor??1, need=reference>0?reference*factor*(f.resin_factor??1):0, cap=f.limit??10;
  const exact=n=>{
    const r=f.rpm*n/need;
    return need && Math.abs(r/f.rpm-1)<=.200000001 && r>=1 && r<=30 ? r : 0;
  };
  const near=Math.max(1,Math.ceil((need||5)-.5));
  const best=Math.min(Math.max(near,Math.ceil(need/f.rpm-1e-9)),Math.floor(need*cap/f.rpm+1e-9));
  const atSpeed=b.rpm && need?Math.max(1,Math.round(need*b.rpm/f.rpm)):0;
  const revs=b.revs||atSpeed||(exact(best)?best:near), rpm=b.rpm||exact(revs)||f.rpm;
  return {revs,rpm,factor,cap,need};
}
function markEdges(view) {
  const {left,right,gray}=view;
  let l=0,r=0;
  if(left>=0 && right>left && right<=192) for(let i=0;i<gray.length;i++) if(gray[i]>=32) {
    if(i%192<left-1) l++;
    if(i%192>right) r++;
  }
  view.outside=Number(l>=3)+2*Number(r>=3);
  return view;
}
function combineSamples(output,frame) {
  if(!output) return {...frame,number:0,gray:frame.gray.slice()};
  for(let i=0;i<output.gray.length;i++) output.gray[i]=Math.max(output.gray[i],frame.gray[i]);
  return output;
}
// Orthographic line integrals of three tiny solids. Used by both simulated
// controllers only; these intensity values are illustrations, never print data.
function sampleProjection(model, sample, left, right, row) {
  if(typeof sample==="object"){
    const gray=new Uint8Array(36*192);
    for(let i=0;i<36;i++) gray.set(sampleProjection(model,i,left,right,sample.row),i*192);
    return {gray,views:36,total:360,left:Math.round(left*.15),right:Math.round(right*.15),row:sample.row,direction:-1};
  }
  if(sample==="peak"){
    let result=null;
    for(let i=0;i<36;i++) result=combineSamples(result,sampleProjection(model,i,left,right));
    return markEdges(result);
  }
  const phi=sample*Math.PI/18, cs=Math.cos(phi), sn=Math.sin(phi);
  const scan=Number.isInteger(row), gray=new Uint8Array(scan?192:192*120);
  const l=Math.round(left*.15), r=Math.round(right*.15), mid=Math.round((l+r)/2);
  function solid(x,y,z) {
    if(model===1) {
      // A sloped annulus with an opening.
      const a=y*.82+z*.572, b=z*.82-y*.572;
      return Math.abs(a)<3.5 && Math.abs(Math.hypot(x,b)-18)<4 && !(x>9 && Math.abs(b)<4);
    }
    if(model===2) {
      return Math.abs(x)<19 && Math.abs(z)<12 && (Math.abs(y-14)<2.7 ||
        Math.abs(z+7)<2.5 && y>-15 && y<15 && (Math.abs(x)>8 || Math.abs(y+7)>5));
    }
    if(Math.max(Math.abs(x),Math.abs(y),Math.abs(z))>16) return false;
    const rod=v=>Math.abs(v-Math.round(v/10)*10)<1.5;
    return rod(x+5)+rod(y+5)+rod(z+5)>=2;
  }
  for(let y=scan?row-60:-26;y<=(scan?row-60:26);y++) for(let u=-27;u<=27;u++) {
    if(mid+u<0 || mid+u>=192) continue;
    let sum=0;
    for(let d=-52;d<=52;d++) {
      const v=d*.5;
      if(solid(u*cs-v*sn,y,u*sn+v*cs)) sum++;
    }
    gray[(scan?0:60+y)*192+mid+u]=Math.round(255*Math.pow(sum/68,.7));
  }
  if(scan) return gray;
  return markEdges({left:l,right:r,views:36,number:sample*10+1,total:360,gray});
}

class VirtualBoard {
  constructor(module, canvas, proposed, theme, english) {
    this.canvas = canvas;
    this.projector = new VirtualProjector(canvas.closest("section"),proposed);
    this.ctx = canvas.getContext("2d", {alpha: false});
    this.image = this.ctx.createImageData(320, 240);
    const imports = {wasi_snapshot_preview1: {random_get: (p, len) => {
      // Fixed seed for repeatable comparison. No secrets exist in this demo.
      new Uint8Array(this.wasm.memory.buffer, p, len).fill(37);
      return 0;
    }}};
    this.wasm = new WebAssembly.Instance(module, imports).exports;
    this.wasm._initialize();
    this.proposed = proposed;
    this.historyMenu = proposed || baseHistory;  // 0.8.15 already has the flat projector menu
    this.film = openedFilm;
    this.library = demoFiles.slice();
    this.factors = new Map();
    if (this.film) {
      const r = this.film.row;
      this.own = this.library.push([shortName(r.name),r.rpm,(proposed?r.reference_revs:r.plan_revs)||-1,1]) - 1;
    }
    this.english = english;
    this.time = this.ping = this.page = 0;
    this.left = 440;
    this.right = 840;
    this.fits = [[395,885,"28.12 14:31"],[208,798,"21.12 10:14"],[604,924,"18.12 20:03"]];
    this.exposure = 100;
    this.outputs = [];
    this.log = [
      {n: 14, id: 0, date:"29.12", rpm:3.8, turns:6, pct:104, delay:3, verdict:2, total:360, shown:360},
      {n: 13, id: 1, date:"27.12", rpm:4, turns:5, pct:93, delay:2, verdict:1, total:360, shown:358},
      {n: 12, id: 2, date:"23.12", rpm:3, turns:5, pct:100, delay:3, verdict:0, reason:1}
    ];
    this.wasm.init(theme === "light", english);
    this.wasm.radio(0);
    this.send("URL http://192.168.1.42");
    this.send("NET Workshop");
    this.send("HOST spinprinter.local");
    this.send("SYS ip=192.168.1.42 wifi=72 temp=48.3 sd=12.4 usb=7.1 prints=14 proj=3.2 hdmi=1 ver=0.9.0 ui=2 wscan=1");
    this.advance(3600);
  }
  send(line) {
    const bytes = encoder.encode(line);
    if (bytes.length >= 384) throw new RangeError("Serial input overflow");
    const buffer = new Uint8Array(this.wasm.memory.buffer, this.wasm.input(), 384);
    buffer.set(bytes);
    buffer[bytes.length] = 0;
    this.wasm.receive();
  }
  drain() {
    for (let i = 0; i < 80; i++) {
      const p = this.wasm.readLine();
      if (!p) return;
      const buffer = new Uint8Array(this.wasm.memory.buffer, p, 256);
      const line = decoder.decode(buffer.subarray(0, buffer.indexOf(0)));
      if (line.startsWith("EV ")) {
        this.outputs.push(line.split(" ").slice(1, 3).join(" "));
        if (this.outputs.length > 32) this.outputs.shift();
        this.onEvent(line.slice(3).split(" "));
      }
    }
    throw new Error("Too many serial replies");
  }
  files(offset, recent, paged) {
    this.page++;
    this.records = recent ? this.log.slice(0, 8) : null;
    const list=demoFiles.map((_,i)=>i);
    if(this.film) list.unshift(this.own);
    this.rows = recent ? this.records.map(item => item.id) : list.slice(offset, offset + (paged ? 12 : 32));
    const total = recent ? this.records.length : list.length;
    const suffix = paged ? " " + offset + " " + this.page + " " + Number(recent) : "";
    this.send("FL BEGIN " + this.rows.length + " " + Math.round(this.exposure-100) + " 3 5 1 " + total + suffix);
    this.rows.forEach((id, i) => {
      const [name, rpm, plan, usb] = this.library[id];
      const f = id===this.own ? this.film.row : null;
      const rf=this.factors.get(id)??1;
      if (recent) {
        const h = this.records[i];
        const reason=h.reason || ((h.left??440)!==this.left || (h.right??840)!==this.right || (h.rf??1)!==rf ? 4 : 0);
        this.send(["FL REC", i, h.n, h.date, h.verdict, h.turns, h.rpm, h.pct, h.delay,
          (60 * h.turns / h.rpm).toFixed(1), reason, ...(h.total ? [h.shown,h.total] : [])].join(" "));
        if (reason) {
          this.send("FL " + i + " 0 0 -1 -1 0 0 " + name);
          if(h.rf && h.rf!==1) this.send("FL RESIN "+i+" "+h.rf.toFixed(4));
          return;
        }
      }
      this.send(["FL", i, rpm.toFixed(5), usb, (plan*rf).toFixed(5), Math.min(f?.tolerance_pct??5,1e30), (60 / rpm).toFixed(3), 1, name].join(" "));
      if(rf!==1) this.send("FL RESIN "+i+" "+rf.toFixed(4));
      if(f && !f.plan_revs && plan>0) this.send("FL BASE "+i+" "+plan);
      this.send("FL SPEED " + i + " " + (f?.limit??10).toFixed(4));
      if (f?.vial && f.vial!==this.right-this.left) this.send("FL FIT " + i + " 1");
      else if (f && !f.vial) this.send("FL FIT " + i + " 2");
      if (paged && /\.spin$/i.test(name)) this.send("FL VIEWS " + i + " " + (f?.frames_per_rev||360));
    });
    this.send("FL EXPOSURE " + this.exposure);
    this.send(paged ? "FL END " + this.page : "FL END");
  }
  shape() {
    this.send("SHAPE BEGIN 56 56");
    for (let y = 0; y < 56; y += 8) {
      let bits = "";
      for (let j = y; j < y + 8; j++) {
        const bar = ((j - 5) % 14 < 4 || j > 46);
        bits += j < 5 || j >= 51 ? "00000000000000" : bar ? "07FFFFFFFFFFE0" : "07801E007801E0";
      }
      this.send("SHAPE " + y + " " + bits);
    }
    this.send("SHAPE END");
  }
  start(id = 0, turns = 6, pct = 100, delay = 3, speed = 4, skip = 0) {
    const [name, nominal, plan] = this.library[id];
    const file = id===this.own ? this.film.row : null;
    const rf=this.factors.get(id)??1;
    const {rpm}=trialPlan({rpm:nominal,plan_revs:plan,resin_factor:rf},{revs:turns,factor:pct/100,rpm:Number(speed)});
    if (!Number.isInteger(turns) || turns < 1 || turns > 100000) {
      this.send(this.english?"STATE ERROR Check turn count":"STATE ERROR Проверь число оборотов");
      return;
    }
    if (rpm<1 || rpm>(file?.limit??10)+1e-8) {
      this.send(this.english?"STATE ERROR Speed out of range":"STATE ERROR Проверь скорость печати");
      return;
    }
    const duration = 60 * turns / rpm;
    this.job = {id, turns, pct, rf, delay, rpm, duration, total:file?.frames_per_rev||360,
      left:this.left,right:this.right,at:this.time-skip*duration*1000};
    if (file) this.localShape();
    else if (name.endsWith(".spin")) this.shape();
    else this.send("SHAPE -");
    this.send("FILE " + name);
    this.send(["TURNS", turns, duration.toFixed(2), plan>0?pct*rf:0, delay, file?.frames_per_rev||360, rpm.toFixed(4)].join(" "));
    this.send("RPM " + rpm.toFixed(4));
    this.send("SPIN 1");
    this.send("STATE PRINT");
    this.nextData = 0;
    if (skip) this.job.at -= delay * 1000;
  }
  localShape() {
    const bits=this.film.picture?.bits;
    if (!bits) return this.send("SHAPE -");
    this.send("SHAPE BEGIN 56 56");
    for (let y=0;y<56;y+=8) this.send("SHAPE "+y+" "+bits.slice(14*y,14*(y+8)));
    this.send("SHAPE END");
  }
  projection(prefix,v) {
    this.send(prefix+"BEGIN "+v.left+" "+v.right+(v.outside?" "+v.outside:""));
    let chunk="", n=0;
    for(let y=0;y<120;y+=2) for(let x=0;x<192;x+=2) {
      const i=y*192+x, g=v.gray;
      chunk+=Math.round((g[i]+g[i+1]+g[i+192]+g[i+193])/68).toString(16);
      if(chunk.length===128) {this.send(prefix+(n++)+" "+chunk);chunk="";}
    }
    this.send(prefix+"END");
  }
  tickJob() {
    const j = this.job;
    if (!j || this.nextData > this.time) return;
    this.nextData = this.time + 300;
    const elapsed = (this.time - j.at) / 1000 - j.delay;
    if (elapsed < 0) this.send("WAIT " + Math.ceil(-elapsed) + " dark");
    else if (elapsed < j.duration) {
      const ratio = elapsed / j.duration;
      this.send(["PROG", (ratio * 100).toFixed(1), Math.ceil(j.duration - elapsed),
        Math.floor(ratio * j.turns) + 1].join(" "));
    } else {
      this.send("PROG 100 0");
      this.send("SPIN 0");
      const n=this.log[0].n + 1, shown=j.shown??j.total;
      this.log.unshift({...j, n, shown, date:"29.12", verdict:0});
      this.send(this.historyMenu ? ["STATE DONE", n, shown, j.total].join(" ") : "STATE DONE");
      this.job = null;
    }
  }
  onEvent([command, ...args]) {
    const [verb, p] = args;
    switch (command) {
      case "LIST": this.files(Number(verb || 0), false, verb !== undefined); break;
      case "RECENT": this.files(0, true, true); break;
      case "VIEW": {
        this.ticket = args[2];
        if (Number(verb)!==this.page || verb==="CLOSE") break;
        const prefix="VIEW "+args[2]+" ";
        const sample=args[3]==="peak"?"peak":Number(args[3]);
        if (this.rows[+p]===this.own && this.film) {
          const current=()=>this.film===openedFilm && this.ticket===args[2] && boards.includes(this);
          this.film.frame(sample,this.left,this.right,current)
            .then(v=>{if(current()) this.projection(prefix,v);})
            .catch(()=>{if(current()) this.send(prefix+"ERROR");});
        } else {
          this.projection(prefix, sampleProjection(this.rows[+p], sample, this.left, this.right));
        }
        break;
      }
      case "RUN":
        if (Number(verb) === this.page && args[6] === "end")
          this.start(this.rows[Number(p)], +args[2], +args[3], +args[4], args[5]);
        break;
      case "PRINT": case "PRINT_JOB": case "PRINT_RPM":
        this.start(this.rows[Number(verb)], +p, 100 + (+args[2]), +args[3], args[4] || "auto");
        break;
      case "GO": this.trialJob(); break;
      case "NO": this.send("ASK END"); break;
      case "STOP": this.job = null; this.send("SPIN 0"); this.send("STATE IDLE"); break;
      case "RESULT": {
        const h=this.log[0];
        if(!h || h.verdict || (p && +p!==h.n)) break;
        h.verdict={ok:2,under:1,over:3}[verb];
        if(!this.proposed || !h.verdict || this.library[h.id][2]<=0) break;
        const f=h.id===this.own?this.film.row:null;
        const step=Math.min(.15,Math.max(.02,(f?.tolerance_pct||5)/100));
        const k=1+({ok:0,under:1,over:-1}[verb])*step;
        const after=v=>+Math.min(3,Math.max(.3,v*k)).toFixed(4);
        if(f && !f.resin) this.exposure=100*after(this.exposure/100);
        else this.factors.set(h.id,after(h.rf??1));
        const target=+(this.exposure*(this.factors.get(h.id)??1)).toFixed(2);
        this.send("MSG "+(this.english?"Target ":"Цель ")+target+"%");
        break;
      }
      case "EXPOSURE":
        if (verb === "SET") this.exposure = +p;
        this.send("EXPOSURE " + (verb === "SET" ? "SAVED " : "") + this.exposure);
        break;
      case "FIT":
        if (verb === "START") {
          this.projector.show("fit", this.left, this.right);
          this.send("FIT 1280 " + this.left + " " + this.right);
          if (this.historyMenu) for (const row of this.fits) this.send("VIAL 1280 " + row.join(" "));
        }
        if (verb === "PREVIEW") this.projector.show("fit", +p, +args[2]);
        if (verb === "CANCEL") {this.projector.off(); this.send("FIT END");}
        if (verb === "SAVE") {
          if (+args[2] - +p < 128) this.send("FIT RANGE");
          else {
            this.fits=[[this.left,this.right,"29.12 17:20"],...this.fits]
              .filter(([l,r])=>l!==+p||r!==+args[2]).slice(0,3);
            this.projector.off();
            this.left = +p; this.right = +args[2]; this.send("FIT SAVED");
          }
        }
        break;
      case "OPTICS":
        if(verb==="START") this.projector.show(p,this.left,this.right);
        else this.projector.off();
        this.send(verb === "START" ? "OPTICS START " + p : "OPTICS END");
        break;
      case "WIFI":
        if (verb === "SCAN") {
          this.send("WIFI BEGIN");
          this.piScan=[];
          ["Workshop","Studio","Guest","Home"].forEach((name,i)=>{
            if(p && p!==Array.from(encoder.encode(name),c=>c.toString(16).padStart(2,"0")).join("")) return;
            const active=(this.piNetwork??0)===i?1:0;
            const id=this.piScan.push(i)-1;
            this.send("WIFI AP "+[id,95-15*i,[1,1,0,3][i],active,name].join(" "));
          });
          this.send("WIFI END");
        } else if(verb==="JOIN") {
          if(this.piScan?.[p]===undefined) {this.send("WIFI ERROR STALE"); break;}
          this.piNetwork=this.piScan[p];
          this.send("NET "+["Workshop","Studio","Guest","Home"][this.piNetwork]);
          this.send("WIFI OK 192.168.1.42");
        }
        break;
      case "UPDCHECK": this.send("UPD NONE"); break;
      case "REBOOT": case "POWEROFF": this.send(this.english ? "MSG Simulation" : "MSG Демонстрация"); break;
    }
  }
  key(k) {
    this.wasm.press(k);
    this.drain();
  }
  advance(ms) {
    do {
      const step = Math.min(42, ms);
      this.time += step;
      if (this.time >= this.ping) { this.send("PING"); this.ping = this.time + 1000; }
      this.tickJob();
      this.ptr = this.wasm.frame(step);
      this.drain();
      ms -= step;
    } while (ms > 0);
  }
  paint() {
    const fb = new Uint16Array(this.wasm.memory.buffer, this.ptr, 320 * 240);
    const out = this.image.data;
    for (let i = 0, j = 0; i < fb.length; i++) {
      const p = fb[i];
      out[j++] = ((p >> 11) << 3) | (p >> 13);
      out[j++] = ((p >> 5 & 63) << 2) | (p >> 9 & 3);
      out[j++] = ((p & 31) << 3) | (p >> 2 & 7);
      out[j++] = 255;
    }
    this.ctx.putImageData(this.image, 0, 0);
  }
  trialJob(skip=0) {
    const f=this.film?.row||{rpm:demoFiles[0][1],plan_revs:demoFiles[0][2]};
    const {rpm,revs}=trialPlan({...f,resin_factor:this.factors.get(this.film?this.own:0)??1},{factor:this.exposure/100});
    this.start(this.film?this.own:0,revs,this.exposure,3,rpm,skip);
  }
  scene(name) {
    const paths = {files:"o", setup:"oo", frames:this.historyMenu?"oouo":"oo", sweep:this.historyMenu?"oouou":"oo",
      speed:"ooddo", settings:"ddo", projector:"ddodo",
      focus:"ddodooo", collimation:"ddodoodddo", runout:"ddodooddddo", fit:"ddodoodo", exposure:"ddododo", motor:"ddoodo",
      connect:"do", wifi:"doo", password:"doodo", ap:"do", system:"ddoddddo", pins:"ddoddddo", history:this.historyMenu?"dddo":"o",
      record:this.historyMenu?"dddoo":"oo", input:"ddoddo",
      memory:"ddodoodo"};
    if(this.historyMenu) Object.assign(paths,{focus:"ddodoo",fit:"ddododo",collimation:"ddododdo",
      runout:"ddododddo",exposure:"ddodouuo",memory:"ddodododdod",pins:"ddoddddodo"});
    if (name === "ap") {this.wasm.radio(1); this.send("URL http://127.0.0.1");}
    for (const action of paths[name] || "") {
      this.key({o:3, d:2, u:1, b:4}[action]);
      this.advance(360);
    }
    if (["print","detail","done","incomplete"].includes(name)) {
      this.trialJob(["done","incomplete"].includes(name) ? 1 : .41);
      if(name==="incomplete" && this.job) this.job.shown=Math.max(0,this.job.total-2);
      this.advance(850);
      if (name === "detail") this.key(3);
    }
    if (name === "ask") {
      if (this.film) {
        this.localShape();
        const {rpm,revs}=trialPlan(this.film.row);
        this.send("ASK "+revs+" "+Math.round(60*revs/rpm)+" "+shortName(this.film.row.name));
      } else {
        this.shape(); this.send("ASK 6 96 Решётка.spin");
      }
      this.send(this.english ? "ASKW Sliced for a different printer" : "ASKW Файл для другого принтера");
    }
    if (name === "warmup") {
      this.trialJob(); this.job = null; this.send("WAIT 124 warm");
    }
    if (name === "preparing") {
      this.trialJob();
      if(this.job){
        const n=Math.floor(this.job.total/3);
        this.job=null;
        this.send(this.historyMenu?"WAIT 0 frames "+n:"WAIT 1 spin");
      }
    }
    if (name === "error") this.send(this.english ? "STATE ERROR Projector disconnected" : "STATE ERROR Нет сигнала HDMI. Проверь подключение проектора.");
    this.advance(700);
    this.paint();
  }
}
