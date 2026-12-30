// Sandboxed copy of the real web page, inside Compare.html. CSP also blocks
// all outbound connections. Every reload drops the in-memory demonstration.
(() => {
  const values = {"spinprinter-lang":"ru", "spinprinter-theme":"dark"};
  Object.defineProperty(window, "localStorage", {value:{
    getItem: k => values[k] ?? null, setItem: (k, v) => {values[k] = String(v);}
  }});
  const shapes = [
    '<path d="M22 30l35 18 21-14m-21 14v33M22 30v34l35 17 21-14V34L44 17zM30 34v34m9-29v34m9-29v33m16-34v33m7-38v33M22 41l35 18 21-14M22 52l35 18 21-14M29 26l35 17M37 21l35 17M32 35l22-13M44 41l21-13"/>',
    '<g transform="rotate(-32 50 50)"><ellipse cx="50" cy="50" rx="38" ry="20"/><ellipse cx="50" cy="50" rx="26" ry="10"/><path d="M12 50v8a38 20 0 0 0 76 0v-8M31 67v8M67 68v8"/></g>',
    '<path d="M17 60l35 20 32-19v-8L51 34 17 52zm0-8 35 20 32-19M52 72v8M28 52V32l28 16v19zM56 48l19-11v20L56 67M28 32l18-11 29 16M38 52v-8l9 5v8z"/>',
    '<path d="M49 42Q37 17 19 24q-7 6 8 14l15 11Q16 58 22 78q9 7 28-20Q69 88 82 73q4-9-24-24Q81 27 66 17q-7-2-17 25z"/><circle cx="50" cy="50" r="8"/>'
  ];
  const files = [["Решётка.spin",4,6.4],["Кольцо 04.spin",4,5.35],["Опора для колбы, версия 12.spin",3,5],["Лопасти 9rpm.mp4",9,null]].map(([name,rpm,plan],i)=>({
    name, id:(i===3?"usb:":"lib:")+name, revision:"demo"+i, format:i===3?"video":"spin", source:i===3?"usb":"lib",
    rpm, width:1280, height:800, frames:360, fps:rpm*6, rev_s:60/rpm, revs:1, plan_revs:plan, size:6231533-i*385164,
    views:i===3?0:36, preview:i!==3, tolerance_pct:5, resin:i===3?null:{name:"OpenCAL"}, other_printer:i===2, warnings:[]
  }));
  window.__demoThumb = id => {
    const file=files.find(f=>f.id===decodeURIComponent(id));
    if(file?.revision===window.__local?.row.revision && file) return window.__local.thumbnail||"data:,";
    const i=Number(file?.revision.at(-1))||0;
    const svg='<svg xmlns="http://www.w3.org/2000/svg" width="144" height="144" viewBox="0 0 100 100"><rect width="100" height="100" rx="5" fill="#26262e"/><g stroke="#e9e9ef" fill="none" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">'+shapes[Math.max(0,i)%4]+'</g></svg>';
    return "data:image/svg+xml;base64,"+btoa(svg);
  };
  const setup=[1280,800,400,0,"cw_from_top",1];
  const history=files.slice(0,3).map((f,i)=>({
    n:14-i,id:f.id,file:f.name,revision:i===2?"old":f.revision,setup:setup.slice(),revs:i?5:6,rpm:i?f.rpm:3.8,delay_s:i?2:3,
    time_s:(i?5:6)*60/(i?f.rpm:3.8),result:["ok","under",null][i],factor:[1.04,.93,1][i],resin_factor:1,
    t:["2026-12-29 12:48","2026-12-27 21:15","2026-12-23 09:40"][i],manual_rpm:!i,plan_revs:f.plan_revs,resin:f.resin,frames_per_rev:360,
    ...(!i?{presented_frames:360,missed_vsync:0}:i===1?{presented_frames:358,missed_vsync:2}:{})
  })).reverse();
  if(window.__local) files.unshift(window.__local.row);
  let latest=0;
  function localFrame(f,sample,fit,signal) {
    const ticket=++latest, session=window.__local.session;
    const key={ticket,session,revision:f.revision};
    return new Promise(resolve=>{
      function finish(result) {
        window.removeEventListener("message",receive);
        signal?.removeEventListener("abort",stop);
        clearTimeout(timer);
        resolve(result);
      }
      function stop(){
        parent.postMessage({...key,action:"stopFrame"},"*");
        finish(null);
      }
      function receive(event) {
        const d=event.data;
        if(event.source!==parent || d?.revision!==f.revision || d.session!==session || d.ticket!==ticket) return;
        if(d.action==="frameResult") finish(d.frame);
        if(d.action==="progress" && ticket===latest){
          const counter=document.getElementById("counter");
          if(counter) counter.textContent=(document.documentElement.lang==="en"?"Reading ":"Читаю кадры ")+d.count+" / "+d.total;
        }
      }
      const timer=setTimeout(stop,26500);
      signal?.addEventListener("abort",stop);
      window.addEventListener("message",receive);
      parent.postMessage({...key,action:"frame",sample,left:fit.left,right:fit.right},"*");
    });
  }
  const status = {state:"idle",esp:true,projector:true,hdmi:true,engine:"angle",warmup_left_s:0,version:"0.9.0",esp_version:"0.9.0",
    library_rev:0,profile_rev:1,
    settings:{last_id:files[0].id,delay_s:3,warmup_min:5,factor:1,default_revs:5,prints:14},
    manual_motor:false,motor_rpm:0,motor_angle:0,history,drops:0};
  const profile={id:"lab-42",name:"Мастерская",projector:{width:1280,height:800,hz:60,irradiance_mw_cm2:null,contrast:null},vial:{diameter_mm:24,wall_mm:1.2,n_glass:1.5},motor:{direction:"cw_from_top",gear:1}};
  profile.revision=status.profile_rev;
  profile.calibration={vial_width_px:400,offset_x_px:0};
  const wifi={ap:["ap","offline"].includes(window.__scenario), web:window.__scenario!=="offline", token:"demo",state:"idle"};
  let savedFit={left:440,right:840,width:1280}, draft, start=0, source=null;
  let memory=[{left:395,right:885,date:"28.12 14:31"},{left:208,right:798,date:"21.12 10:14"}];
  function videoRevs(f,n) {
    if(f.format!=="video" || !n) return f;
    const frames=f.frames/n, rpm=60*f.fps/frames;
    return {...f,revs:n,frames_per_rev:frames,limit:Math.min(30,3600/frames),rpm,rev_s:60/rpm};
  }
  function plan(f,b) {
    f=videoRevs(f,b.video_revs);
    const {factor,need,cap,revs,rpm}=trialPlan(f,b);
    return {rpm,revs,rev_s:60/rpm,time_s:60*revs/rpm,plan_revs:f.plan_revs,reference_revs:f.reference_revs??f.plan_revs,factor,
      effective_pct:need?100*factor*(f.resin_factor??1):null,
      resin_factor:f.resin_factor??1, tolerance_pct:f.tolerance_pct, dose_dev_pct:need?100*(revs*f.rpm/rpm/need-1):null,
      reversed:f.format==="spin" && Boolean(f.reversed)!==(setup[4]==="ccw_from_top"),
      vial_mismatch:false,vial_fit:{known:!!f.vial,scaled:!!f.vial && f.vial!==setup[2]},warnings:f.warnings,
      cadence_ok:true, other_printer:f.other_printer, max_rpm:cap, revision:f.revision,plan_id:"preview",setup:setup.slice(),frames_per_rev:f.frames_per_rev||360,display_hz:60};
  }
  function begin(f,b,progress=0) {
    const p=plan(f,b);
    start=performance.now()-p.time_s*1000*progress;
    status.job={...p,id:f.id,file:f.name,delay_s:b.delay_s??3,manual_rpm:!!b.rpm,progress,left_s:p.time_s*(1-progress),turn:1};
    status.job.resin=f.resin;
    status.motor_rpm=p.rpm;
    status.state="print";
    status.settings.last_id=f.id;
  }
  if(window.__scenario==="print") begin(files[0],{},.41);
  if(window.__scenario==="confirm") status.request={state:"waiting_confirm",name:files[0].name};
  if(window.__scenario==="preparing") {
    begin(files[0],{});
    status.state="wait";
    status.job.decoded_frames=Math.floor(status.job.frames_per_rev/3);
  }
  if(window.__scenario==="incomplete") {
    begin(files.find(f=>f.revision==="demo0"),{},1);
    status.job.presented_frames=358;
    status.job.missed_vsync=2;
  }
  function emit() {
    const j=status.job;
    if(status.state==="wait") status.wait=document.getElementById("remainingLabel")?[0,"frames"]:[1,"spin"];
    if(j && status.state==="print") {
      const t=(performance.now()-start)/1000;
      j.progress=Math.min(1,t/j.time_s);
      j.turn=Math.min(j.revs,1+Math.floor(j.progress*j.revs));
      j.left_s=Math.max(0,j.time_s-t);
      status.motor_angle=(t*j.rpm*6)%360;
      if(j.progress===1) {
        status.state="done";
        status.motor_rpm=0;
        history.push({presented_frames:j.frames_per_rev,missed_vsync:0,...j,n:++status.settings.prints,result:null,t:"2026-12-29 14:36"});
      }
    }
    source?.onmessage?.({data:JSON.stringify(status)});
    // Links from the offline screenshot comparison open the corresponding controls.
    const entry=window.__entry;
    if(entry && source?.onmessage) {
      window.__entry="";
      const tab=entry==="fit"?"projector":entry;
      document.querySelector('[data-tab="'+tab+'"]')?.click();
      if(entry==="fit") document.getElementById("fitStart")?.click();
    }
  }
  window.EventSource=class {
    constructor(){source=this;setTimeout(emit,1);this.timer=setInterval(emit,450);}
    close(){clearInterval(this.timer); if(this===source) source=null;}
  };
  const json=(obj,code=200)=>new Response(JSON.stringify(obj),{status:code,headers:{"Content-Type":"application/json"}});
  window.fetch=async (path,options={})=>{
    if(options.signal?.aborted) throw new DOMException("Aborted","AbortError");
    const {pathname,searchParams}=new URL(path,"https://demo.invalid");
    if(pathname==="/api/wifi"){
      if(options.method!=="POST") return json(wifi);
      wifi.state="joining";
      setTimeout(()=>wifi.state="connected",1200);
      return json({},202);
    }
    const b=options.body ? JSON.parse(options.body) : {};
    const file=files.find(f=>f.id===b.id);
    switch(pathname) {
      case "/api/files":
        if(options.method!=="DELETE") return json(files.map(f=>({...f,suggested:plan(f,{factor:status.settings.factor})})));
        { const i=files.findIndex(f=>f.id===searchParams.get("id")); if(i>=0){files.splice(i,1);status.library_rev++;} }
        break;
      case "/api/pins": return json({pins:[9,8,6,7,5,-1,1,40,0,0,1,2,3,4,0,0,0,0,10,21],buzzer:20});
      case "/api/history": return json({prints:history});
      case "/api/printer":
        if(!options.body) return json(profile);
        if(b.revision && b.revision!==profile.revision) return json({ok:false,code:"stale",printer:profile},409);
        for(const [key,obj,prop] of [["name",profile,"name"],["motor_dir",profile.motor,"direction"],["motor_gear",profile.motor,"gear"],
          ["vial_diameter_mm",profile.vial,"diameter_mm"],["vial_wall_mm",profile.vial,"wall_mm"],["vial_n",profile.vial,"n_glass"],
          ["contrast",profile.projector,"contrast"],["irradiance_mw_cm2",profile.projector,"irradiance_mw_cm2"]])
          if(key in b) obj[prop]=b[key];
        setup[4]=profile.motor.direction;setup[5]=profile.motor.gear;
        profile.revision=++status.profile_rev;
        return json({ok:true,printer:profile});
      case "/api/frame": {
        const f=files.find(v=>v.id===searchParams.get("id"));
        if(!f || f.revision!==searchParams.get("rev")) return json({error:"unavailable"},409);
        const value=searchParams.get("sample");
        const sample=value==="section"?{row:+searchParams.get("row")}:value==="peak"?"peak":Number(value);
        const local=f.revision===window.__local?.row.revision;
        const frame=local?await localFrame(f,sample,savedFit,options.signal):
          sampleProjection(Number(f.revision.at(-1)),sample,savedFit.left,savedFit.right);
        if(!frame) return json({error:"unavailable"},409);
        frame.gray=btoa(String.fromCharCode(...frame.gray));
        return json(frame);
      }
      case "/api/plan":
        if(!file) return json({error:"Файл не найден"},404);
        if(plan(file,b).revs>100000) return json({error:"Больше 100 000 оборотов. Уменьши экспозицию или задай обороты вручную."},400);
        return json(plan(file,b));
      case "/api/revs":
        if(file?.format!=="video") return json({error:"Это не видео"},400);
        Object.assign(file,videoRevs(file,b.revs));status.library_rev++;break;
      case "/api/request/cancel": status.request=null;break;
      case "/api/print": if(!file) return json({error:"Файл не найден"},404); begin(file,b);break;
      case "/api/stop": Object.assign(status,{job:null,state:"idle",motor_rpm:0,manual_motor:false,optics:null,wait:null}); break;
      case "/api/result": {
        const h=history.at(-1);
        if(!h || (b.n!=null && b.n!==h.n)) return json({ok:false,code:"stale"});
        if(h.result) return json({ok:false,code:"already"});
        const sign={ok:0,under:1,over:-1}[b.result];
        if(sign==null) return json({ok:false,code:"invalid"});
        h.result=b.result;
        if(h.effective_pct===null) {
          emit();return json({ok:true,factor_pct:null,base_pct:null,effective_pct:null});
        }
        const k=1+sign*Math.min(.15,Math.max(.02,(h.tolerance_pct||5)/100));
        if(h.resin?.name){
          for(const f of files) if(f.resin?.name===h.resin.name)
            h.factor_after=f.resin_factor=Math.min(3,Math.max(.3,(f.resin_factor??1)*k));
        }else h.factor_after=status.settings.factor=Math.min(3,Math.max(.3,status.settings.factor*k));
        const base=100*status.settings.factor;
        emit();return json({ok:true,factor_pct:100*((h.factor_after??1)-1),base_pct:base,
          effective_pct:base*(h.resin?.name?(h.factor_after??1):1)});
      }
      case "/api/motor": status.manual_motor=!!b.on;status.motor_rpm=b.on?b.rpm:0;break;
      case "/api/settings": Object.assign(status.settings,b);break;
      case "/api/fit":
        if(b.action==="start") draft={...savedFit,previous:memory};
        if(["preview","save"].includes(b.action)) Object.assign(draft,{left:b.left,right:b.right});
        if(b.action==="save"){
          if(draft.right-draft.left<128) return json({ok:false,code:"fit_range"});
          memory=[{...savedFit,date:"29.12 17:20"},...memory].filter(p=>p.left!==draft.left||p.right!==draft.right).slice(0,3);
          savedFit={width:draft.width,left:draft.left,right:draft.right};
          setup[2]=draft.right-draft.left;setup[3]=draft.left-Math.floor((draft.width-setup[2])/2);
          profile.calibration={vial_width_px:setup[2],offset_x_px:setup[3]};
          profile.revision=++status.profile_rev;
        }
        if(["save","cancel"].includes(b.action)) draft=null;
        status.fit=draft?"web":null;
        emit();return json({ok:true,fit:draft});
      default: return json({ok:false,error:"Недоступно в демонстрации"},404);
    }
    emit();
    return json({ok:true,settings:status.settings});
  };
  // Show the same local-only picker when a .spin is dropped into the web UI.
  window.XMLHttpRequest=class {
    constructor(){this.upload={};}
    open(){}
    send(file){
      if(file instanceof File && /\.spin$/i.test(file.name)) {
        parent.postMessage({action:"tryFile",file},"*");
        this.responseText='{"ok":true}';
      } else this.responseText='{"ok":false,"error":"В эмуляторе доступны файлы .spin"}';
      this.onload?.();
      this.onloadend?.();
    }
    abort(){this.onabort?.();this.onloadend?.();}
  };
  document.addEventListener("click",event=>{
    if(!event.target.closest("a")) return;
    event.preventDefault();
    window.alert("Ссылки отключены в демонстрации");
  });
})();
