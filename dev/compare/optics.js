// Virtual HDMI target for Compare.html. Coordinates use the same half-open
// intervals as fit_pattern / optics_pattern. dev/check_browser.py compares
// the raw mask byte for byte with the PGM emitted by the controller.
function opticalMask(mode,left,right,fill) {
  const width=right-left, cx=(left+right)>>1, cy=400;
  if(mode==="fit" || mode==="runout"){
    for(const x of [left,right-2]) fill(x,0,2,800,255);
    for(let i=0;i<800;i+=20) fill(cx,i,1,8,64);
    fill(cx,cy-9,1,19,64);
    const arm=Math.min(12,(width>>1)-3);
    fill(cx-arm,cy,arm*2+1,1,64);
  } else if(mode==="center"){
    const arm=Math.min(24,width>>2);
    fill(cx,0,1,800,255);
    fill(cx-arm,cy,arm*2+1,1,255);
  } else if(mode==="collimation"){
    const length=Math.min(12,Math.floor(width/5));
    for(const x of [left,right-1]) fill(x,100,1,600,255);
    for(const y of [100,699]) fill(left,y,width,1,255);
    for(let k=1;k<=3;k++){
      const x=left+Math.floor(width*k/4), y=100+150*k;
      for(const u of [left,right-length]) fill(u,y,length,1,255);
      for(const v of [100,700-length]) fill(x,v,1,length,255);
    }
  } else if(mode==="focus"){
    const size=Math.min(48,width>>3), gap=Math.max(1,Math.floor(size/6));
    const top=cy-((3*size+2*gap)>>1);
    for(const x of [left+gap,cx-size-(gap>>1),right-2*size-2*gap]){
      for(let group=0;group<3;group++){
        const step=Math.min(group+1,Math.max(1,size>>1)), y=top+group*(size+gap);
        for(let i=0;i<size;i+=step*2){
          const bar=Math.min(step,size-i);
          fill(x+i,y,bar,size,255);
          fill(x+size+gap,y+i,size,bar,255);
        }
      }
    }
  }
}

class VirtualProjector {
  constructor(pane,proposed) {
    this.figure=pane.querySelector(".projector-output");
    this.viewport=this.figure.querySelector(".beam");
    this.caption=this.figure.querySelector("strong");
    this.name=this.figure.querySelector("figcaption span");
    this.id=proposed?"benchNew":"benchOld";
    this.off();
  }
  off() {
    this.figure.hidden=true;
    this.mode="";
    this.viewport.replaceChildren();
  }
  show(mode,left,right) {
    if(!Number.isInteger(left) || !Number.isInteger(right) || left<0 || right>1280 || right-left<20) return;
    if(this.mode===mode && this.left===left && this.right===right) return;
    Object.assign(this,{mode,left,right});
    const l=395,r=885; // Known edges of the simulated vial, not sensor readings.
    const delta=right-left-(r-l), aligned=l===left && r===right;
    const marks=mode==="fit" || mode==="runout", glass=marks || mode==="center";
    this.name.textContent=glass?"Виртуальная колба":"Мишень проектора";
    let text={center:"Ось вращения",focus:"Фокус",collimation:"Параллельность",runout:"Проверка биения"}[mode];
    if(mode==="fit"){
      if(aligned) text="Метки совпали";
      else if(l===left) text="Левый край совпал";
      else if(r===right) text="Правый край совпал";
      else if(left>l && right<r) text="Поле уже колбы";
      else if(left<l && right>r) text="Поле шире колбы";
      else if(left+right!==l+r) text=left+right<l+r?"Сдвиг влево":"Сдвиг вправо";
      else text=delta>0?"Поле шире колбы":"Поле уже колбы";
    }
    this.caption.textContent=text;
    this.caption.classList.toggle("aligned", aligned && mode==="fit");
    let bright="",dim="";
    opticalMask(mode,left,right,(x,y,w,h,tone)=>{
      const rect="M"+x+" "+y+"h"+w+"v"+h+"h-"+w+"Z";
      if(tone===255) bright+=rect; else dim+=rect;
    });
    const center=Math.floor((left+right)/2), glassId=this.id;
    const box=mode==="collimation"?"-640 0 2560 800":"0 241 1280 318";
    const ink=aligned && marks?"#75eed4":"#ff8baf";
    // The throw is cropped vertically around the working height. A subtle
    // bloom makes one- and two-pixel rails legible on a scaled-down panel.
    const flask='<defs><linearGradient id="'+glassId+'">'+
      '<stop stop-color="#878ca2"/><stop offset=".014" stop-color="#343446"/><stop offset=".045" stop-color="#555668"/>'+
      '<stop offset=".12" stop-color="#232635"/><stop offset=".275" stop-color="#151724"/>'+
      '<stop offset=".59" stop-color="#1b1d2b"/><stop offset=".85" stop-color="#212433"/>'+
      '<stop offset=".956" stop-color="#3b3d51"/><stop offset=".983" stop-color="#202332"/><stop offset="1" stop-color="#83889d"/>'+
      '</linearGradient></defs>'+
      '<path d="M395 239v222a245 66 0 0 0 490 0V239" fill="url(#'+glassId+')"/>'+
      '<g fill="none" stroke="#b3bbda" stroke-width="2" opacity=".38">'+
      '<path d="M402 459a238 60 0 0 0 476 0M407 442a233 52 0 0 0 466 0"/>'+
      '<path d="M405 444a235 42 0 0 1 470 0" opacity=".55"/>'+
      '<path d="M420 241v214m20-214v229m405-229v232" opacity=".33" stroke-width="6"/>'+
      '</g><path d="M395 241v222m490-222v222" stroke="'+ink+'" stroke-width="4"/>'+
      '<path d="M395 478l-12 22h24ZM885 478l-12 22h24Z" fill="'+ink+'"/>';
    const edge=marks?'<g fill="#fff" opacity=".12"><rect x="'+(left-6)+'" y="241" width="14" height="318"/>'+
         '<rect x="'+(right-8)+'" y="241" width="14" height="318"/></g>':"";
    const axis=glass?'<path stroke="#eeeaff" opacity=".46" stroke-dasharray="10 10" stroke-width="2" d="M'+center+' 240v320"/>':"";
    this.viewport.innerHTML='<svg aria-hidden="true" viewBox="'+box+'">'+
      (glass?flask:"")+edge+axis+
      '<path d="'+dim+'" stroke="#8d8e9b" fill="#404040" stroke-width="1"/>'+
      '<path d="'+bright+'" stroke="#fff" fill="#fff" stroke-width="'+(mode==="focus"?0:mode==="collimation"?3:1.6)+'"/>'+
      '</svg>';
    this.figure.hidden=false;
  }
}
