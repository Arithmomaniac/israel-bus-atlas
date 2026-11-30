"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const D = JSON.parse($("manifest").textContent), svg = $("atlas"), guide = $("guide");
  const ns = "http://www.w3.org/2000/svg";
  const create = (tag, text, cls) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  };
  const makeSvg = (tag, attrs, text) => {
    const el = document.createElementNS(ns, tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    if (text !== undefined) el.textContent = text;
    return el;
  };
  const setDrawer = open => {
    guide.classList.toggle("open", open);
    $("browse").setAttribute("aria-expanded", String(open));
    $("browse").textContent=open?"מפה · Show map":"קווים · Browse";
  };
  $("browse").onclick = () => setDrawer(!guide.classList.contains("open"));
  const inks = D.colors.map(color => {
    const [r,g,b] = color.slice(1).match(/../g).map(v => parseInt(v,16)/255)
      .map(v => v <= .04045 ? v/12.92 : ((v+.055)/1.055)**2.4);
    return .2126*r+.7152*g+.0722*b > .179 ? "var(--cp-ink-dark)" : "var(--cp-ink-light)";
  });
  let selection = null, hover = null, frame = 0, stopLink = null;
  // The drawn network's extent at the current layout: enlarged districts may push past the frame.
  const extent = {x0:0, y0:0, x1:D.w, y1:D.h};
  const camera = {x:D.w/2, y:D.h/2, s:0, fit:0, w:0, h:0};
  const pagePoint = (x,y) => [(x-camera.x)*camera.s+camera.w/2, (y-camera.y)*camera.s+camera.h/2];
  const mapPoint = (x,y) => [(x-camera.w/2)/camera.s+camera.x, (y-camera.h/2)/camera.s+camera.y];
  const panLimit = () => {
    camera.x = Math.max(extent.x0, Math.min(extent.x1, camera.x));
    camera.y = Math.max(extent.y0, Math.min(extent.y1, camera.y));
  };
  const schedule = () => { if (!frame) frame = requestAnimationFrame(draw); };
  const fitScale = () => Math.min(camera.w/(extent.x1-extent.x0), camera.h/(extent.y1-extent.y0))*.95;
  const fit = () => {
    camera.x = (extent.x0+extent.x1)/2; camera.y = (extent.y0+extent.y1)/2; camera.s = camera.fit; schedule();
  };
  function zoom(factor, px=camera.w/2, py=camera.h/2) {
    const [x,y] = mapPoint(px,py);
    camera.s = Math.max(camera.fit, Math.min(Math.max(2.5,camera.fit*20), camera.s*factor));
    camera.x = x-(px-camera.w/2)/camera.s; camera.y = y-(py-camera.h/2)/camera.s;
    if (camera.s === camera.fit) fit(); else {panLimit(); schedule();}
  }
  function stopAt(id, navigate, sharedMarker=false) {
    const s = D.stops[id];
    if (navigate) {camera.x=s.x; camera.y=s.y; camera.s=Math.max(.55,camera.fit*3);}
    // Some station platforms share both their public code and exact coordinates.
    const ids=sharedMarker ? Object.keys(D.stops).filter(i=>{
      const other=D.stops[i]; return other.code===s.code && other.x===s.x && other.y===s.y;
    }).sort((a,b)=>D.stops[a].platform.localeCompare(D.stops[b].platform,"en",{numeric:true})) : [id];
    choose({stop:id,ids,local:[...new Set(ids.flatMap(i=>D.stops[i].routes))]});
  }
  const allPaths = [...svg.querySelectorAll("path[data-route]")];
  const allStops = [...$("stops").children];
  const layout=D.layout;
  const decode=(text,Type)=>new Type(Uint8Array.from(atob(text),c=>c.charCodeAt(0)).buffer);
  function unpack({nx,ny,step,offsets}) {
    const values=decode(offsets,Int16Array);
    return (x,y)=>{
      const gx=Math.max(0,Math.min(nx-1,x/step[0])),gy=Math.max(0,Math.min(ny-1,y/step[1]));
      const i=Math.min(nx-2,Math.floor(gx)),j=Math.min(ny-2,Math.floor(gy));
      const u=gx-i,v=gy-j,k=2*(j*nx+i);
      const delta=a=>(1-v)*((1-u)*values[k+a]+u*values[k+a+2]) +
        v*((1-u)*values[k+a+2*nx]+u*values[k+a+2*nx+2]);
      return [x+delta(0)/4,y+delta(1)/4];
    };
  }
  // The network is laid out at evenly spaced straightening strengths; the slider blends the
  // two nearest. A located point is its raw position followed by its position at each level:
  // bus lines and stops use their solved positions, every other layer a field fitted to them.
  const levels=layout.levels.map(l=>({vertices:decode(l.vertices,Int16Array),stops:decode(l.stops,Int16Array),
    field:unpack(l.field),pegs:l.pegs&&decode(l.pegs,Int16Array)}));
  const vertex=(x,y)=>[x,y,...levels.flatMap(l=>l.field(x,y))];
  // Streets, rail and their labels follow the lines through pegged points solved for each level.
  const rawPegs=layout.pegs?decode(layout.pegs,Int32Array):null;
  const pegVertex=i=>{
    const x=rawPegs[2*i]/4,y=rawPegs[2*i+1]/4;
    return [x,y,...levels.flatMap(l=>[x+l.pegs[2*i]/4,y+l.pegs[2*i+1]/4])];
  };
  const rawVertices=decode(layout.vertices,Uint16Array);
  const graphVertex=i=>{
    const x=rawVertices[2*i]/4,y=rawVertices[2*i+1]/4;
    return [x,y,...levels.flatMap(l=>[x+l.vertices[2*i]/4,y+l.vertices[2*i+1]/4])];
  };
  const stopIndex=new Map(layout.stopIds.map((id,i)=>[id,i]));
  const stopVertex=id=>{
    const {x,y}=D.stops[id],i=stopIndex.get(id);
    return [x,y,...levels.flatMap(l=>[x+l.stops[2*i]/4,y+l.stops[2*i+1]/4])];
  };
  let strength=layout.straight, geographic=false;
  function locate(p) {
    if(geographic) return [p[0],p[1]];
    const s=strength*(levels.length-1),k=Math.min(levels.length-2,Math.floor(s)),f=s-k,i=2+2*k;
    return [p[i]+f*(p[i+2]-p[i]),p[i+1]+f*(p[i+3]-p[i+1])];
  }
  // Subdivide long source segments before projecting; warping just their end points can
  // put a curved street on the wrong side of a bus line.
  const outlines=[...svg.querySelectorAll("#land path,#streets path,#rail path")].map(el=>{
    const raw=el.getAttribute("d");
    if(el.dataset.peg!==undefined)
      return {el,raw,parts:D.pegPaths[el.dataset.peg].map(ids=>({points:ids.map(pegVertex),closed:false}))};
    const parts=(raw.match(/M[^M]+/g)||[]).map(part=>{
      const closed=part.endsWith("Z"), coords=part.slice(1,closed?-1:undefined).split(" ").map(pair=>pair.split(",").map(Number));
      const points=[vertex(...coords[0])];
      for(let k=1;k<coords.length;k++){
        const [a,b]=coords[k-1],[x,y]=coords[k],steps=Math.max(1,Math.ceil(Math.hypot(x-a,y-b)/layout.segmentLength));
        for(let i=1;i<=steps;i++) points.push(vertex(a+(x-a)*i/steps,b+(y-b)*i/steps));
      }
      return {points,closed};
    });
    return {el,parts,raw};
  });
  const byTrip=Object.fromEntries(Object.values(D.lines).flat().map(line=>[line.id,line]));
  const overviews=new Map([...$("overview").children].map(el=>[el.dataset.trip,el]));
  // One shared line graph, rounded separately for each zoom level: lane pitch and stroke
  // match the CSS line widths, and corners get at least the bundle's half-width plus a lane.
  const LEVELS={detail:{pitch:6.5,stroke:4.8,tolerance:5,radius:70},overview:{pitch:32,stroke:26,tolerance:14,radius:160}};
  const network=layout.edges.map(([ids,groups])=>({points:ids.map(graphVertex),groups,ends:[ids[0],ids.at(-1)],
    index:new Map(groups.map((g,i)=>[g,i]))}));
  const graphs=Object.fromEntries(Object.entries(LEVELS).map(([level,spec])=>{
    const nodes=new Map();
    const edges=network.map(base=>{
      const half=Math.max(0,base.groups.length-1)/2*spec.pitch+spec.stroke/2;
      for(const key of base.ends) nodes.set(key,Math.max(nodes.get(key)||0,half));
      return {...base,half};
    });
    return [level,{spec,edges,nodes}];
  }));
  const trips=[...$("detail").children].map(el=>{
    const line=byTrip[el.dataset.trip], group=D.family[el.dataset.route];
    const raw=el.getAttribute("d").slice(1).split(" ").map(pair=>pair.split(",").map(Number));
    const steps=line.path.map(s=>[Math.abs(s)-1,Math.sign(s)]);
    const layers=[{el,level:"detail",arrows:"arrows"},{el:overviews.get(line.id),level:"overview",arrows:"overviewArrows"}];
    return {line,raw,layers,group,steps,route:el.dataset.route,limited:el.classList.contains("limited")};
  });
  const tripById=new Map(trips.map(t=>[t.line.id,t]));
  const locations=[...Object.entries(D.stops).map(([id,obj])=>({obj,p:stopVertex(id),tangent:null})),...D.labels.map(obj=>{
    const p=obj.peg!==undefined?pegVertex(obj.peg):obj.vertex!==undefined?graphVertex(obj.vertex):
      obj.stop?stopVertex(obj.stop):vertex(obj.x,obj.y);
    const tangent=obj.angle===undefined?null:pegVertex(obj.tangent);
    return {obj,p,tangent};
  })];
  const railStations=[...$("rail").querySelectorAll("circle")].map(el=>[el,pegVertex(+el.dataset.peg)]);
  const bend=$("bend"), actual=$("geography");
  bend.value=Math.round(strength*1000);
  function applyLayout() {
    stopLink=null;
    const anchor=(camera.s>camera.fit) && Object.values(D.stops).reduce((best,p)=>
      Math.hypot(p.x-camera.x,p.y-camera.y)<Math.hypot(best.x-camera.x,best.y-camera.y)?p:best);
    const offset=anchor && [camera.x-anchor.x,camera.y-anchor.y];
    for(const {el,parts,raw} of outlines) el.setAttribute("d",geographic?raw:parts.map(({points,closed})=>
      "M"+points.map(p=>{const [x,y]=locate(p);return `${x.toFixed(1)},${y.toFixed(1)}`;}).join(" ")+(closed?"Z":"")).join(""));
    for(const {spec,edges} of Object.values(graphs)) for(const edge of edges) {
      if(geographic) break;
      edge.track=roundTrack(edge.points.map(locate),spec.tolerance,Math.max(spec.radius,edge.half+spec.pitch));
      edge.length=trackLength(edge.track);
    }
    for(const {line,raw,layers,group,steps} of trips) {
      for(const layer of layers) {
        const curve=geographic ? {d:"M"+raw.map(p=>p.join(",")).join(" "),points:raw,arrows:arrowsAlong(raw)} :
          drawTrip(graphs[layer.level],steps,group);
        layer.el.setAttribute("d",curve.d);line[layer.arrows]=curve.arrows;
        layer.drawn=curve.points;
      }
    }
    for(const {obj,p,tangent} of locations){
      [obj.x,obj.y]=locate(p);
      if(tangent) {
        const [x,y]=locate(tangent);
        obj.angle=(Math.atan2(y-obj.y,x-obj.x)*180/Math.PI+270)%180-90;
      }
    }
    for(const g of allStops){
      const p=D.stops[g.dataset.stop];g.setAttribute("transform",`translate(${p.x} ${p.y})`);
    }
    const stops=Object.values(D.stops), xs=stops.map(p=>p.x), ys=stops.map(p=>p.y), wasFit=camera.s===camera.fit;
    Object.assign(extent,{x0:Math.min(...xs)-350,y0:Math.min(...ys)-350,x1:Math.max(...xs)+350,y1:Math.max(...ys)+350});
    if(camera.w){camera.fit=fitScale();if(wasFit) fit(); else if(camera.s<camera.fit) camera.s=camera.fit;}
    for(const [el,p] of railStations){const [x,y]=locate(p);el.setAttribute("cx",x);el.setAttribute("cy",y);}
    if(anchor){camera.x=anchor.x+offset[0];camera.y=anchor.y+offset[1];panLimit();}
    const table=layout.reductions,i=strength*(table.length-1),k=Math.min(table.length-2,Math.floor(i));
    const pct=Math.round(100*(table[k]+(i-k)*(table[k+1]-table[k])));
    $("bend-value").textContent=geographic?"Geographic street and stop positions":!layout.sample?"No reference corridors in this extract":
      `${Math.abs(pct)}% ${pct<0?"more":"less"} excess length than geography · median of ${layout.sample} local bus corridors`;
    bend.disabled=geographic;
    $("north").lastElementChild.textContent=geographic?"N":"≈ N";
    schedule();
  }
  let layoutFrame=0;
  function changeLayout(){
    strength=Number(bend.value)/1000;geographic=actual.checked;
    if(!layoutFrame) layoutFrame=requestAnimationFrame(()=>{layoutFrame=0;applyLayout();});
  }
  bend.oninput=actual.onchange=changeLayout;
  if(layout.style==="chicago") $("nyc").textContent="ברירת מחדל · Chicago diagram";
  $("nyc").onclick=()=>{actual.checked=false;bend.value=Math.round(layout.straight*1000);changeLayout();};
  applyLayout();
  const paletteButtons = new Map();
  function emphasize() {
    const number = hover || selection?.route;
    const sid = selection?.stop;
    const trip = !hover && selection?.trip;
    const going = !number && selection?.destination && new Set(D.destinations[selection.destination].routes);
    for (const p of allPaths) {
      const faded = number ? (p.dataset.route !== number || (trip && p.dataset.trip !== trip)) :
        going ? !going.has(p.dataset.route) : (sid && !selection.local.includes(p.dataset.route));
      p.classList.toggle("muted", Boolean(faded));
    }
    const tripStops = trip && new Set(D.lines[number].find(d => d.id===trip).stops);
    for (const g of allStops) {
      const id=g.dataset.stop, routes=D.stops[id].routes;
      g.classList.toggle("picked", Boolean(sid && selection.ids.includes(id)));
      g.classList.toggle("dim-stop", Boolean(number ? !(tripStops ? tripStops.has(id) : routes.includes(number)) :
        going && !routes.some(n=>going.has(n))));
    }
    for (const [n,b] of paletteButtons) b.setAttribute("aria-pressed",String(n===selection?.route));
    schedule();
  }
  function button(text, fn, cls) {
    const b=create("button",text,cls);
    b.type="button"; b.onclick=fn;
    return b;
  }
  function bullet(n) {
    const i=D.family[n];
    const b=button(n,()=>choose({route:n}),"bullet f"+i);
    b.style.setProperty("--ink",inks[i]); b.setAttribute("aria-label",`Route ${n}`);
    return b;
  }
  const platformText = s => s.platform ? ` · רציף ${s.platform} / Platform ${s.platform}` : "";
  function choose(next) {
    selection=next; hover=null;
    const info=$("info"); info.replaceChildren(); info.hidden=!next;
    $("matches").replaceChildren();
    if (next) {
      info.append(button("×",()=>choose(null),"clear"));
      info.firstChild.setAttribute("aria-label","Clear selection");
      if (next.stop) {
        const s=D.stops[next.stop], title=create("h3",s.he); title.dir="auto"; info.append(title,create("small",s.en));
        const single=next.ids.length===1, kinds=next.ids.map(i=>D.stops[i].kind);
        info.append(create("p",`${kinds.includes("terminal")?"Terminus":kinds.includes("junction")?"Route junction":"Stop"} · ${s.code}${single?platformText(s):""}`));
        for(const id of next.ids) {
          const p=D.stops[id], chips=create("div",undefined,"chips");
          if(!single) info.append(create("small",p.platform?`רציף ${p.platform} / Platform ${p.platform}`:`Stop ${id} · platform not specified`));
          for(const n of p.routes) chips.append(bullet(n));
          info.append(chips);
        }
      } else if (next.route) {
        info.append(create("h3",`קו ${next.route} · Route ${next.route}`));
        const lines=D.lines[next.route];
        const picker=create("select"); picker.setAttribute("aria-label","Travel direction");
        picker.append(new Option("כל הכיוונים · All directions",""));
        for (const d of lines) {
          const s=d.to || D.stops[d.end];
          picker.append(new Option(`${s.he} · ${d.trips} trips`,d.id));
        }
        picker.value=next.trip || "";
        picker.onchange=()=>choose({route:next.route,trip:picker.value});
        info.append(picker);
        for (const d of lines.filter(d=>!next.trip || d.id===next.trip)) {
          // A route that leaves the city is named by where it comes from or goes to.
          const a=d.from || D.stops[d.start], b=d.to || D.stops[d.end];
          const endpoints=create("p",`${a.he} ← ${b.he}`); endpoints.dir="rtl";
          info.append(endpoints,create("small",[a.en,b.en].filter(Boolean).join(" → ")),
            create("p",`${d.trips} trips/day · ${d.peak} from 07–09 · ${d.first}–${d.last}${d.limited?" · limited":""}`));
          if (next.trip) {
            const stopList=create("select"); stopList.setAttribute("aria-label","Stops in travel order");
            stopList.append(new Option(d.from || d.to ? "תחנות בעיר לפי הסדר · Stops in the city, in order" :
              "תחנות לפי הסדר · Stops in order",""));
            for (const [i,id] of d.stops.entries()) stopList.append(new Option(`${i+1}. ${D.stops[id].he}`,id));
            stopList.onchange=()=>{if(stopList.value){stopAt(stopList.value,true);setDrawer(false);}}; info.append(stopList);
          }
        }
      } else if (next.destination) {
        const d=D.destinations[next.destination], title=create("h3",next.destination), chips=create("div",undefined,"chips");
        title.dir="auto";
        for (const n of d.routes) chips.append(bullet(n));
        info.append(title,create("small",d.en),create("p","קווים שממשיכים לשם · Routes continuing there"),chips);
      }
    }
    emphasize();
    if(next && guide.classList.contains("open")) info.scrollIntoView({block:"nearest"});
  }
  $("date").textContent=D.date;
  $("intro").textContent=`${D.numbers.length} routes · ${D.colors.length} corridor families. Choose a number to see its directions and trips.`;
  for (const i of D.colors.keys()) {
    const row=create("div",undefined,"family-row f"+i);
    for (const n of D.numbers.filter(n=>D.family[n]===i)) {
      const b=bullet(n); paletteButtons.set(n,b);
      b.onpointerenter=e=>{if(e.pointerType==="mouse" && !selection){hover=n;emphasize();}};
      b.onpointerleave=()=>{if(hover){hover=null;emphasize();}};
      row.append(b);
    }
    $("palette").append(row);
  }
  const places=Object.entries(D.destinations);
  $("connections").hidden=$("exit-key").hidden=!places.length;
  for (const [place,d] of places) {
    const b=button(place,()=>{fit();choose({destination:place});setDrawer(false);});
    // Isolate each number so a Hebrew suffix (60א) does not reorder the list.
    const routes=d.routes.map(n=>`\u2068${n}\u2069`).join(" · ");
    b.append(create("small",[d.en,routes].filter(Boolean).join(" · "))); $("cities").append(b);
  }
  $("city").onchange=e=>{location.href=e.target.value;};
  // The other style of the same city keeps the selection, carried in the URL fragment.
  $("style").onchange=e=>{
    const s=selection, keep=new URLSearchParams();
    if(s?.route){keep.set("route",s.route);if(s.trip)keep.set("trip",s.trip);}
    else if(s?.stop) keep.set("stop",s.stop);
    else if(s?.destination) keep.set("destination",s.destination);
    location.href=e.target.value+(String(keep)?"#"+keep:"");
  };
  const searchable=Object.entries(D.stops).map(([id,s])=>[id,`${s.he} ${s.en} ${s.code} ${id}`.toLocaleLowerCase()]);
  $("lookup").oninput=()=>{
    const out=$("matches"); out.replaceChildren();
    const q=$("lookup").value.trim().toLocaleLowerCase();
    if (!q) return;
    const results=searchable.filter(([,v])=>v.includes(q)).slice(0,12);
    if (!results.length) out.append(create("p","No scheduled stop found."));
    for (const [id] of results) {
      const s=D.stops[id], b=button(s.he,()=>{stopAt(id,true); $("lookup").value=""; setDrawer(false);});
      b.append(create("small",`${s.en} · ${s.code}${platformText(s)}`)); out.append(b);
    }
  };
  $("lookup").onkeydown=e=>{if(e.key==="Enter") $("matches").querySelector("button")?.click();};
  $("in").onclick=()=>zoom(1.65); $("out").onclick=()=>zoom(1/1.65); $("fit").onclick=fit;
  $("theme").onclick=()=>{
    document.documentElement.dataset.theme=document.documentElement.dataset.theme==="dark"?"light":"dark";
    schedule();
  };

  const ctx=document.createElement("canvas").getContext("2d"), widths=new Map();
  function textWidth(text,size,weight) {
    const key=`${size}/${weight}/${text}`;
    if (!widths.has(key)) {
      ctx.font=`${weight} ${size}px "Segoe UI", Arial, sans-serif`;
      widths.set(key,ctx.measureText(text).width);
    }
    return widths.get(key);
  }
  const order={station:1,place:2,exit:3,terminal:4,junction:5,street:6};
  D.labels.sort((a,b)=>order[a.kind]-order[b.kind] || Number(!!b.major)-Number(!!a.major));
  function nearestServingLine(id,detail) {
    if(stopLink?.id===id && stopLink.detail===detail) return stopLink.point;
    const {x,y}=D.stops[id];
    let best=Infinity,point=null;
    for(const {line,layers} of trips) {
      if(!line.stops.includes(id)) continue;
      const pts=layers[detail?0:1].drawn;
      for(let i=1;i<pts.length;i++) {
        const [a,b]=pts[i-1],[c,d]=pts[i],dx=c-a,dy=d-b;
        const t=Math.min(1,Math.max(0,((x-a)*dx+(y-b)*dy)/(dx*dx+dy*dy || 1)));
        const u=a+t*dx,v=b+t*dy,dist=(u-x)**2+(v-y)**2;
        if(dist<best){best=dist;point=[u,v];}
      }
    }
    stopLink={id,detail,point};return point;
  }
  function annotations(detail) {
    const {w,h,s}=camera, frag=document.createDocumentFragment(), used=[], exitArrows=[], named=new Map();
    function available(x,y,ww,hh) {
      const r=[x-ww/2-3,y-hh/2-2,x+ww/2+3,y+hh/2+2];
      if (r[0]<3 || r[1]<4 || r[2]>w-3 || r[3]>h-4 ||
          used.some(b=>r[0]<b[2]&&r[2]>b[0]&&r[1]<b[3]&&r[3]>b[1])) return false;
      used.push(r);return true;
    }
    const bounds=svg.getBoundingClientRect();
    for (const id of ["tools","scale","north","browse"]) {
      const b=$(id).getBoundingClientRect();
      if (b.width) used.push([b.left-bounds.left-3,b.top-bounds.top-3,b.right-bounds.left+3,b.bottom-bounds.top+3]);
    }
    const header=document.querySelector(".map-heading").getBoundingClientRect();
    if(header.width) used.push([0,0,header.right-bounds.left+3,header.bottom-bounds.top+3]);
    const picked=selection?.stop;
    const selectedNumbers=selection?.route ? [selection.route] : picked ? selection.local : [];
    const selectedTrip=!hover && selection?.trip;
    const selectedDir=selectedTrip && D.lines[selection.route].find(d=>d.id===selectedTrip);
    const arrows=line=>detail ? line.arrows : line.overviewArrows;
    if(selectedDir) for (const [x,y,angle] of arrows(selectedDir)) {
      const [sx,sy]=pagePoint(x,y);
      if(sx<0||sx>w||sy<0||sy>h) continue;
      frag.append(makeSvg("path",{d:"M-3,-3 2,0 -3,3",transform:`translate(${sx} ${sy}) rotate(${angle})`,
        fill:"none",stroke:"var(--cp-text)","stroke-width":1.4}));
    }
    const selectedStop=picked?{...D.stops[picked],kind:"selected",stop:picked}:null;
    function place(l) {
      const [px,py]=pagePoint(l.x,l.y), type=l.kind;
      const active=l===selectedStop;
      if(px<-22||py<-22||px>w+22||py>h+22) return;
      if(!active && ((type==="place" && !l.major && s<.135) ||
          (type==="street" && s<(l.major?.24:.41)) || (type==="terminal" && s<.20) ||
          (type==="junction" && s<.48))) return;
      if(l.stop && l!==selectedStop && (l.stop===picked || (selectedNumbers.length &&
          !selectedNumbers.some(n=>D.stops[l.stop].routes.includes(n))))) return;
      const name=(l.stop?"stop":type)+"/"+l.he;
      if(named.get(name)?.some(p=>Math.hypot(px-p[0],py-p[1]) < (type==="street"?190:260))) return;
      const size=type==="street"?11:type==="place"||type==="station"?14:12, weight=type==="street"?500:700;
      const subsize=size-2, english=l.en && l.en!==l.he ? l.en : "";
      const ww=Math.max(textWidth(l.he,size,weight),textWidth(english,subsize,500))+9, hh=english?size+subsize+6:size+5;
      const angle=type==="street"?l.angle:0, rad=angle*Math.PI/180;
      const bw=Math.abs(ww*Math.cos(rad))+Math.abs(hh*Math.sin(rad)), bh=Math.abs(ww*Math.sin(rad))+Math.abs(hh*Math.cos(rad));
      const opts=type==="street" ? [[0,-bh/2-3],[0,bh/2+3]] :
        [[0,-hh/2-6],[0,hh/2+6],[ww/2+6,0],[-ww/2-6,0]];
      for(const [dx,dy] of opts) {
        const x=Math.min(w-bw/2-5,Math.max(bw/2+5,px+dx)),y=Math.min(h-bh/2-5,Math.max(bh/2+5,py+dy));
        if(!available(x,y,bw,bh)) continue;
        if(!named.has(name)) named.set(name,[]); named.get(name).push([px,py]);
        if(active) frag.append(makeSvg("line",{x1:px,y1:py,x2:x,y2:y,class:"leader"}));
        const g=makeSvg("g",{transform:`translate(${x} ${y}) rotate(${angle})`,"text-anchor":"middle","data-kind":type});
        if(active) g.append(makeSvg("rect",{x:-ww/2,y:-hh/2,width:ww,height:hh,rx:3,class:"label-box"}));
        g.append(makeSvg("text",{y:english?-1:size/3,"font-size":size,"font-weight":weight,direction:"rtl"},l.he));
        if(english) g.append(makeSvg("text",{y:subsize+1,"font-size":subsize,"font-weight":500,class:"sub"},english));
        frag.append(g);return;
      }
    }
    // A route leaving the city runs on past its last stop in the city and ends in an arrowhead
    // pointing the way it goes on, named for where it goes. Each family's stripe leaves its own line
    // end and curves into the arrow's heading; the stripes share one arrowhead, striped like them.
    // Every arrow is reserved before any name is placed, so no name sits on an arrow; the returned
    // function places the name.
    function exitArrow(l) {
      const active=l.he===selection?.destination || l.routes.includes(selection?.route);
      if(selection && !active) return;
      const [px,py]=pagePoint(l.x,l.y), name="exit/"+l.he;
      if(px<-40||py<-40||px>w+40||py>h+40 || (!detail && !active && named.has(name))) return;
      if(!named.has(name)) named.set(name,[]); named.get(name).push([px,py]);
      const chicago=layout.style==="chicago", spread=chicago?45:30, turn=(a,b)=>((a-b)%360+540)%360-180;
      const width=Math.max(2,(detail?4.8:26)*s), pitch=Math.max(width+1,(detail?6.5:32)*s), level=detail?0:1;
      const unit=v=>{const n=Math.hypot(...v)||1;return [v[0]/n,v[1]/n];};
      const lanes=new Map();
      for(const [id,last] of l.trips||[]){
        const t=tripById.get(id), P=t?.layers[level].drawn;
        if(!P || P.length<2 || (selection?.route && t.route!==selection.route)) continue;
        // The line's heading over its last stretch, so a tight junction curve at the very end
        // doesn't decide where it goes on.
        const end=last?P.length-1:0, step=last?-1:1, E=pagePoint(...P[end]);
        let k=end+step, B=pagePoint(...P[k]);
        while(k+step>=0 && k+step<P.length && Math.hypot(B[0]-E[0],B[1]-E[1])<Math.max(30,6*width)) {k+=step;B=pagePoint(...P[k]);}
        const lane=lanes.get(t.group) || {group:t.group,E,T:unit([E[0]-B[0],E[1]-B[1]]),limited:true,routes:new Set()};
        lane.limited&&=t.limited; lane.routes.add(t.route); lanes.set(t.group,lane);
      }
      let angle=chicago?Math.round(l.heading/45)*45:l.heading;
      if(!lanes.size) lanes.set(-1,{group:D.family[l.routes[0]],E:[px,py],T:[Math.cos(angle*Math.PI/180),Math.sin(angle*Math.PI/180)],
        limited:false,routes:new Set(l.routes)});
      const stripes=[...lanes.values()];
      const C=[0,1].map(i=>stripes.reduce((sum,lane)=>sum+lane.E[i],0)/stripes.length);
      const T=unit([0,1].map(i=>stripes.reduce((sum,lane)=>sum+lane.T[i],0))), ahead=Math.atan2(T[1],T[0])*180/Math.PI;
      // In the shaft the stripes run at the lines' own spacing, in their order across the bundle.
      stripes.sort((a,b)=>((a.E[0]-C[0])*-T[1]+(a.E[1]-C[1])*T[0])-((b.E[0]-C[0])*-T[1]+(b.E[1]-C[1])*T[0]));
      stripes.forEach((lane,i)=>lane.o=(i-(stripes.length-1)/2)*pitch);
      const half=(stripes.length-1)/2*pitch+width/2;
      // A continuation turns at most a right angle off its line, toward where the route goes, rather
      // than hooking back over its own bundle; where that is behind it, the way the route turns.
      const within=a=>Math.abs(turn(a,ahead))<=90.01;
      if(!within(angle)) angle=ahead+(Math.sign(l.turn||0)||Math.sign(turn(angle,ahead))||1)*90;
      // Arrows leaving from one place fan out, so each stays distinct, on the side that keeps them
      // within a right angle of their line where they can.
      const near=exitArrows.filter(a=>Math.hypot(a.origin[0]-px,a.origin[1]-py)<Math.max(16,4*width));
      const clash=a=>near.find(b=>Math.abs(turn(a,b.angle))<spread-.01), first=clash(angle);
      if(first){
        const lean=Math.sign(turn(l.heading,first.heading)||turn(angle,first.angle))||1;
        const options=[1,-1,2,-2,3,-3].map(k=>first.angle+lean*k*spread);
        angle=options.find(a=>!clash(a)&&within(a)) ?? options.find(a=>!clash(a)) ?? options[0];
      }
      const rad=angle*Math.PI/180, ux=Math.cos(rad), uy=Math.sin(rad), normal=[-uy,ux];
      // The shaft starts where a circular arc from the bundle's end, wide enough for its inner
      // stripe, turns into the arrow's heading; each stripe runs from its own line end into its
      // place there on a curve that leaves along the line and arrives along the shaft.
      const bendBy=turn(angle,ahead), theta=Math.abs(bendBy)*Math.PI/180, r=Math.max(10,half+4);
      const across=bendBy>=0?[-T[1],T[0]]:[T[1],-T[0]];
      const tail=[0,1].map(i=>C[i]+r*(Math.sin(theta)*T[i]+(1-Math.cos(theta))*across[i]));
      for(const lane of stripes){
        const S=[tail[0]+lane.o*normal[0],tail[1]+lane.o*normal[1]], reach=Math.max(2,Math.hypot(S[0]-lane.E[0],S[1]-lane.E[1])*.45);
        const c1=[lane.E[0]+lane.T[0]*reach,lane.E[1]+lane.T[1]*reach], c2=[S[0]-ux*reach,S[1]-uy*reach];
        lane.curve=Array.from({length:13},(_,i)=>{
          const t=i/12, v=1-t;
          return [0,1].map(j=>v*v*v*lane.E[j]+3*v*v*t*c1[j]+3*v*t*t*c2[j]+t*t*t*S[j]);
        });
      }
      const wing=half+Math.max(3,width/2), head=Math.max(10,1.6*wing);
      // The shaft is long enough for arrows fanning from one line end to part before their heads.
      const arrow={box:[],arcBox:[],origin:[px,py],angle,heading:l.heading}, base=Math.max(24,3*wing)+head;
      const pad=wing+2, curves=stripes.flatMap(lane=>lane.curve);
      arrow.arcBox.push(Math.min(...curves.map(p=>p[0]))-pad,Math.min(...curves.map(p=>p[1]))-pad,
        Math.max(...curves.map(p=>p[0]))+pad,Math.max(...curves.map(p=>p[1]))+pad);
      const stretch=len=>{
        arrow.tip=[tail[0]+ux*len,tail[1]+uy*len]; arrow.mid=[tail[0]+ux*len/2,tail[1]+uy*len/2];
        arrow.box.splice(0,4,Math.min(tail[0],arrow.tip[0])-pad,Math.min(tail[1],arrow.tip[1])-pad,
          Math.max(tail[0],arrow.tip[0])+pad,Math.max(tail[1],arrow.tip[1])+pad);
      };
      stretch(base); used.push(arrow.box,arrow.arcBox); exitArrows.push(arrow);
      return ()=>{
        const he=`אל ${l.he}`, en=l.en?`to ${l.en}`:"", size=12, subsize=10;
        const ww=Math.max(textWidth(he,size,700),textWidth(en,subsize,500))+6, hh=en?size+subsize+6:size+5;
        const toEdge=Math.min(Math.abs(ux)>.01?(ww/2+7)/Math.abs(ux):Infinity,Math.abs(uy)>.01?(hh/2+6)/Math.abs(uy):Infinity)+1;
        const clamp=([sx,sy])=>[Math.min(w-ww/2-6,Math.max(ww/2+6,sx)),Math.min(h-hh/2-6,Math.max(hh/2+6,sy))];
        // Beyond the arrowhead first, stepping sideways, then beside the arrow, as where it points off
        // the map. Sideways is the side the arrow leans towards or, when another arrow starts close
        // by, the side away from it, so each name stays with its own arrow.
        const beside=Math.abs(uy)*ww/2+Math.abs(ux)*hh/2+8, along=Math.abs(ux)*ww+Math.abs(uy)*hh+4;
        const dist=a=>Math.hypot(a.mid[0]-arrow.mid[0],a.mid[1]-arrow.mid[1]);
        const near=exitArrows.filter(a=>a!==arrow&&dist(a)<60).sort((a,b)=>dist(a)-dist(b))[0]?.mid;
        const lean=(Math.abs(uy)>=Math.abs(ux)?Math.sign(-ux*uy):Math.sign(ux*uy))||1;
        const side=near?-Math.sign(-uy*(near[0]-arrow.mid[0])+ux*(near[1]-arrow.mid[1]))||lean:lean;
        const sided=s=>{
          const {tip,mid}=arrow, ahead=(a,k)=>[tip[0]+ux*(toEdge+a)-uy*k*(hh+3),tip[1]+uy*(toEdge+a)+ux*k*(hh+3)];
          const b=[mid[0]-uy*s*beside,mid[1]+ux*s*beside], back=k=>[b[0]-ux*k*(hh+8),b[1]-uy*k*(hh+8)];
          return [ahead(0,s),b,back(1),ahead(0,2*s),ahead(along,s),ahead(along,2*s),ahead(0,3*s),back(2)].map(clamp);
        };
        const spots=()=>{
          const {tip}=arrow, ahead=a=>[tip[0]+ux*(toEdge+a),tip[1]+uy*(toEdge+a)];
          return [clamp(ahead(0)),...sided(side),clamp(ahead(along)),...sided(-side)];
        };
        // A name sits about as near its own arrowhead as any other, so it can't be read as another's.
        const reach=(t,[sx,sy])=>Math.hypot(Math.max(Math.abs(t[0]-sx)-ww/2,0),Math.max(Math.abs(t[1]-sy)-hh/2,0));
        const mine=s=>exitArrows.every(a=>a===arrow||reach(a.tip,s)>=.85*reach(arrow.tip,s));
        // Where arrows crowd, a longer arrow carries its name clear of the others; a name far from
        // its arrow is the last resort.
        let x,y;
        // Spots by the arrowhead keep their order of preference; farther ones go nearest first.
        const far=s=>reach(arrow.tip,s)>24;
        const close=limit=>spots().filter(s=>reach(arrow.tip,s)<=limit&&mine(s))
          .sort((a,b)=>far(a)-far(b)||(far(a)?reach(arrow.tip,a)-reach(arrow.tip,b):0))
          .find(s=>available(s[0],s[1],ww,hh)) || [];
        for(const len of [base,base+16,base+32]){
          if(len>base){
            const from=arrow.tip, to=[tail[0]+ux*len,tail[1]+uy*len];
            const extra=[Math.min(from[0],to[0])-4,Math.min(from[1],to[1])-4,Math.max(from[0],to[0])+4,Math.max(from[1],to[1])+4];
            if(to[0]<6||to[1]<6||to[0]>w-6||to[1]>h-6||
                used.some(b=>b!==arrow.box&&extra[0]<b[2]&&extra[2]>b[0]&&extra[1]<b[3]&&extra[3]>b[1])) break;
            stretch(len);
          }
          [x,y]=close(24);
          if(x!==undefined) break;
        }
        if(x===undefined){ stretch(base); [x,y]=close(Infinity); }
        if(x===undefined){
          // With no free spot, the name goes where it covers least, above all no arrow, weighing
          // heavily how much nearer it would sit to another arrowhead than to its own.
          const cover=([sx,sy],b)=>Math.max(0,Math.min(sx+ww/2,b[2])-Math.max(sx-ww/2,b[0]))*
            Math.max(0,Math.min(sy+hh/2,b[3])-Math.max(sy-hh/2,b[1]));
          const boxes=new Set(exitArrows.flatMap(a=>[a.box,a.arcBox]));
          const overlap=s=>used.reduce((sum,b)=>sum+cover(s,b)*(boxes.has(b)?10:1),0);
          const astray=s=>Math.max(0,reach(arrow.tip,s)-Math.min(...exitArrows.filter(a=>a!==arrow).map(a=>reach(a.tip,s))));
          const cost=s=>overlap(s)+400*astray(s);
          [x,y]=spots().reduce((best,s)=>cost(s)<cost(best)?s:best);
          used.push([x-ww/2-3,y-hh/2-2,x+ww/2+3,y+hh/2+2]);
        }
        const {tip}=arrow, butt=[tip[0]-ux*(head-.5),tip[1]-uy*(head-.5)];
        const at=(p,o)=>`${(p[0]+o*normal[0]).toFixed(1)},${(p[1]+o*normal[1]).toFixed(1)}`;
        const local=(x,v)=>[tip[0]-ux*x+normal[0]*v,tip[1]-uy*x+normal[1]*v];
        const g=makeSvg("g",{"data-kind":"exit","data-destination":l.he});
        const spine=`M${C.join(",")} L${tail.join(",")} L${tip.join(",")}`, casing=makeSvg("g",{});
        g.append(makeSvg("path",{d:spine,class:"exit-hit","stroke-width":Math.max(16,2*wing+6)}),
          makeSvg("path",{d:`M${tail.join(",")} L${butt.join(",")}`,class:"exit-halo","stroke-width":2*half+3}),
          makeSvg("path",{d:`M${[local(0,0),local(head,-wing),local(head,wing)].map(p=>p.join(",")).join(" ")}Z`,class:"exit-halo","stroke-width":3}),
          casing);
        // Each stripe's share of the arrowhead: the triangle cut along the lines between stripes.
        const clip=(poly,f)=>poly.flatMap((p,i)=>{
          const q=poly[(i+1)%poly.length], a=f(p), b=f(q), out=a>=0?[p]:[];
          return (a<0)!==(b<0) ? [...out,[p[0]+(q[0]-p[0])*a/(a-b),p[1]+(q[1]-p[1])*a/(a-b)]] : out;
        });
        const offsetOf=p=>(p[0]-tip[0])*normal[0]+(p[1]-tip[1])*normal[1];
        stripes.forEach((lane,i)=>{
          const lo=i?(stripes[i-1].o+lane.o)/2:-Infinity, hi=i<stripes.length-1?(lane.o+stripes[i+1].o)/2:Infinity;
          const faded=hover && !lane.routes.has(hover);
          const stripe=makeSvg("g",{class:`f${lane.group}`,opacity:faded?.15:1});
          const d=`M${lane.curve.map(p=>p.map(v=>v.toFixed(1)).join(",")).join(" ")} L${at(butt,lane.o)}`;
          const dash=lane.limited ? `${Math.max(5,2.5*width).toFixed(1)} ${Math.max(3,1.5*width).toFixed(1)}` : "none";
          const part=clip(clip([local(0,0),local(head,-wing),local(head,wing)],p=>offsetOf(p)-lo),p=>hi-offsetOf(p));
          stripe.append(makeSvg("path",{d,class:"exit-lane","stroke-width":width,"stroke-dasharray":dash}));
          if(part.length>2) stripe.append(makeSvg("path",{d:`M${part.map(p=>p.map(v=>v.toFixed(1)).join(",")).join(" ")}Z`,class:"exit-head"}));
          g.append(stripe);
        });
        const text=makeSvg("g",{transform:`translate(${x} ${y})`,"text-anchor":"middle"});
        text.append(makeSvg("text",{y:en?-1:size/3,"font-size":size,"font-weight":700,direction:"rtl"},he));
        if(en) text.append(makeSvg("text",{y:subsize+1,"font-size":subsize,"font-weight":500,class:"sub"},en));
        g.append(text);
        exitGroups.push([stripes.length,g,stripes.map(lane=>[...lane.curve,[butt[0]+lane.o*normal[0],butt[1]+lane.o*normal[1]]]),width,casing]);
      };
    }
    if (selectedStop) {
      const [cx,cy]=pagePoint(selectedStop.x,selectedStop.y);
      const onRoute=nearestServingLine(picked,detail);
      if(onRoute && !geographic){
        const [x,y]=pagePoint(...onRoute);
        if(Math.hypot(cx-x,cy-y)>6) frag.append(makeSvg("line",{x1:cx,y1:cy,x2:x,y2:y,
          stroke:"var(--cp-accent)","stroke-width":1.5,"stroke-dasharray":"2 2"}));
      }
      frag.append(makeSvg("circle",{cx,cy,r:5,fill:"none",stroke:"var(--cp-accent)","stroke-width":2}));
      place(selectedStop);
    }
    const exitGroups=[];
    for(const name of D.labels.filter(l=>l.kind==="exit").map(exitArrow).filter(Boolean)) name();
    // A single line crossing a wider bundle goes over it; under, its shaft would hide behind the
    // bundle it shares a lane end with. Where arrows from one place can't help crossing, the one on
    // top is cased there, as at a flyover; arrows forking from one line end part without one.
    const below=[];
    for(const [,g,lines,width,casing] of exitGroups.sort((a,b)=>b[0]-a[0])){
      for(const a of lines) for(const b of below) for(let i=1;i<a.length;i++) for(let j=1;j<b.length;j++){
        const p=a[i-1], d=[a[i][0]-p[0],a[i][1]-p[1]], r=b[j-1], e=[b[j][0]-r[0],b[j][1]-r[1]];
        const den=d[0]*e[1]-d[1]*e[0], f=[r[0]-p[0],r[1]-p[1]];
        if(Math.abs(den)<1e-9) continue;
        const u=(f[0]*e[1]-f[1]*e[0])/den, v=(f[0]*d[1]-f[1]*d[0])/den;
        if(u<0||u>1||v<0||v>1) continue;
        const X=[p[0]+u*d[0],p[1]+u*d[1]];
        if([a[0],b[0]].some(s=>Math.hypot(X[0]-s[0],X[1]-s[1])<1.5*width)) continue;
        const n=Math.hypot(...d), sine=Math.abs(den)/(n*Math.hypot(...e)), reach=(width/2+2)/Math.max(.35,sine)/n;
        casing.append(makeSvg("path",{d:`M${X[0]-d[0]*reach},${X[1]-d[1]*reach} L${X[0]+d[0]*reach},${X[1]+d[1]*reach}`,
          class:"exit-halo","stroke-width":width+3}));
      }
      frag.append(g); below.push(...lines);
    }
    // At overview scale, geographic labels come first. At street scale, reserve
    // some map space for route-number bullets before placing minor street names.
    for(const l of D.labels) if(l.kind!=="street" && l.kind!=="junction" && l.kind!=="exit") place(l);
    const shownFamilies=new Set(), overviewKey=!selection && s<.135;
    for (const n of selection ? selectedNumbers : D.numbers) {
      if(overviewKey && shownFamilies.has(D.family[n])) continue;
      const line=selectedDir || D.lines[n][0];
      if (!line) continue;
      const probes=[...arrows(line)].sort((a,b)=>Math.abs(a[0]-camera.x)+Math.abs(a[1]-camera.y)-Math.abs(b[0]-camera.x)-Math.abs(b[1]-camera.y));
      for (const [x,y] of probes) {
        const [sx,sy]=pagePoint(x,y), radius=selectedNumbers.length?10:8.5;
        const padding=overviewKey?18:4;
        if(!available(sx,sy,radius*2+padding,radius*2+padding)) continue;
        const g=makeSvg("g",{class:`f${D.family[n]}`,"data-route":n,opacity:hover && n!==hover ? .22 : 1,
          style:`--ink:${inks[D.family[n]]}`});
        g.append(makeSvg("circle",{cx:sx,cy:sy,r:radius,fill:"var(--line)",stroke:"var(--cp-surface)","stroke-width":1}),
          makeSvg("text",{x:sx,y:sy+3.4,class:"badge-text","font-size":10,"text-anchor":"middle"},n));
        frag.append(g);shownFamilies.add(D.family[n]);break;
      }
    }
    if(detail) for(const l of D.labels) if(l.kind==="street" || l.kind==="junction") place(l);
    $("annotations").replaceChildren(frag);
  }
  function draw() {
    frame=0;
    const {s,w,h,x,y}=camera;
    // Street detail starts at a fixed zoom, but never at the fitted view, which is always the overview.
    const detail=s>=Math.max(.28,camera.fit*1.3);
    svg.classList.toggle("street-level",detail);
    svg.setAttribute("viewBox",`0 0 ${w} ${h}`);
    $("world").setAttribute("transform",`translate(${w/2-x*s} ${h/2-y*s}) scale(${s})`);
    svg.style.setProperty("--key-r",`${Math.max(5,1.35/s)}px`);
    svg.style.setProperty("--hit-r",`${Math.max(8,3/s)}px`);
    $("viewlevel").textContent=geographic?"Actual geography · trip paths":detail?"Street detail · individual routes":"Overview · corridor families";
    const meters=[10,20,50,100,200,500,1000,2000].filter(v=>v*s<=82).pop() || 10;
    $("scale").firstElementChild.style.width=`${meters*s}px`;
    $("scale").firstElementChild.hidden=!geographic;
    $("scale").lastElementChild.textContent=geographic?`≈ ${meters>=1000?meters/1000+" km":meters+" m"}`:"לא לפי קנה מידה · Not to scale";
    annotations(detail);
  }
  new ResizeObserver(()=>{
    const {width:w,height:h}=svg.getBoundingClientRect();
    if(!w||!h) return;
    const oldFit=camera.fit;
    camera.w=w; camera.h=h; camera.fit=fitScale();
    camera.s=oldFit ? camera.s/oldFit*camera.fit : camera.fit;
    if(!oldFit){camera.x=(extent.x0+extent.x1)/2;camera.y=(extent.y0+extent.y1)/2;}
    schedule();
  }).observe(svg);
  function pointer(e) {const r=svg.getBoundingClientRect();return [e.clientX-r.left,e.clientY-r.top];}
  svg.addEventListener("wheel",e=>{e.preventDefault();zoom(Math.exp(-Math.max(-180,Math.min(180,e.deltaY*.9))*.003),...pointer(e));},{passive:false});
  const pointers=new Map();let moved=false,start=null,target=null;
  svg.onpointerdown=e=>{
    if(e.button!==0)return;
    const p=pointer(e);pointers.set(e.pointerId,p);
    if(pointers.size===1){start=p;target=e.target.closest("[data-stop],[data-route],[data-destination]");moved=false;}
    else moved=true;
    svg.setPointerCapture(e.pointerId);
  };
  svg.onpointermove=e=>{
    const p=pointer(e);
    if(!pointers.has(e.pointerId)){
      if(e.pointerType==="mouse" && !selection) {
        const n=e.target.closest("[data-route]")?.dataset.route || null;
        if(n!==hover){hover=n;emphasize();}
      }
      return;
    }
    const before=[...pointers.values()], prev=pointers.get(e.pointerId);pointers.set(e.pointerId,p);
    if(pointers.size===2){
      const [a,b]=[...pointers.values()], [u,v]=before;
      const dist=(a,b)=>Math.hypot(a[0]-b[0],a[1]-b[1]);
      const cx=(u[0]+v[0])/2, cy=(u[1]+v[1])/2;
      zoom(dist(a,b)/Math.max(1,dist(u,v)),cx,cy);
      camera.x-=(a[0]/2+b[0]/2-cx)/camera.s;camera.y-=(a[1]/2+b[1]/2-cy)/camera.s;
    }else if(pointers.size===1){
      if(Math.hypot(p[0]-start[0],p[1]-start[1])>3)moved=true;
      if(moved){camera.x-=(p[0]-prev[0])/camera.s;camera.y-=(p[1]-prev[1])/camera.s;}
    }
    if(moved){svg.classList.add("dragging");panLimit();schedule();}
  };
  svg.onpointerleave=()=>{if(hover){hover=null;emphasize();}};
  svg.onpointerup=e=>{
    if(!pointers.has(e.pointerId))return;
    pointers.delete(e.pointerId);
    if(!pointers.size){
      svg.classList.remove("dragging");
      if(!moved && target) {
        if(target.dataset.stop)stopAt(target.dataset.stop,false,true);
        else if(target.dataset.destination)choose({destination:target.dataset.destination});
        else choose({route:target.dataset.route});
        if(matchMedia("(max-width:700px)").matches)setDrawer(true);
        $("info").scrollIntoView({block:"nearest"});
      }
    }
  };
  svg.onpointercancel=e=>{pointers.delete(e.pointerId);moved=true;svg.classList.remove("dragging");};
  svg.onkeydown=e=>{
    if(e.key==="+" || e.key==="=")zoom(1.65);
    else if(e.key==="-")zoom(1/1.65);
    else if(e.key==="Home")fit();
    else if(e.key==="Escape")choose(null);
    else if(e.key.startsWith("Arrow")){
      camera.x+=({"ArrowRight":1,"ArrowLeft":-1}[e.key]||0)*80/camera.s;
      camera.y+=({"ArrowDown":1,"ArrowUp":-1}[e.key]||0)*80/camera.s;panLimit();schedule();
    }else return;
    e.preventDefault();
  };
  const kept=new URLSearchParams(location.hash.slice(1)), route=kept.get("route");
  if(D.lines[route]) choose({route,trip:D.lines[route].some(d=>d.id===kept.get("trip"))?kept.get("trip"):undefined});
  else if(D.stops[kept.get("stop")]) stopAt(kept.get("stop"),false,true);
  else if(D.destinations[kept.get("destination")]) choose({destination:kept.get("destination")});
})();
