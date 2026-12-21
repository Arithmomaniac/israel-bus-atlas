"use strict";

function terminusPosition([px,py],[bw,bh],[w,h],ink,overlap,onHead=()=>false) {
  const clamp=([x,y])=>[Math.min(w-bw/2-5,Math.max(bw/2+5,x)),Math.min(h-bh/2-5,Math.max(bh/2+5,y))];
  const near=[[0,-bh/2-10],[0,bh/2+10],[bw/2+10,0],[-bw/2-10,0],
    [bw/2+10,-bh/2-10],[-bw/2-10,-bh/2-10],[bw/2+10,bh/2+10],[-bw/2-10,bh/2+10]]
    .map(([dx,dy])=>clamp([px+dx,py+dy]));
  const cover=(x,y)=>overlap(x,y)+(onHead(x,y)?bw*bh:0);
  const score=points=>points.map(([x,y],k)=>({p:[x,y],cover:cover(x,y),ink:ink(x,y),k}));
  const local=score(near).sort((a,b)=>a.cover-b.cover||a.ink-b.ink||a.k-b.k);
  if(!local[0].cover) return local[0].p;
  const cost=a=>Math.hypot(a.p[0]-px,a.p[1]-py)+a.ink*2;
  let best=local[0], bestCost=cost(best);
  for(const candidate of local.slice(1)) {
    const next=cost(candidate);
    if(candidate.cover<best.cover || candidate.cover===best.cover && next<bestCost) {
      best=candidate; bestCost=next;
    }
  }
  // Distance is a lower bound on cost, so covered or distant candidates need no ink scan.
  const step=w<480?9:18;
  for(let y=bh/2+5;y<=h-bh/2-5;y+=step) for(let x=bw/2+5;x<=w-bw/2-5;x+=step) {
    const occupied=cover(x,y), distance=Math.hypot(x-px,y-py);
    if(occupied>best.cover || occupied===best.cover && distance>=bestCost) continue;
    const next=distance+ink(x,y)*2;
    if(occupied<best.cover || next<bestCost) {
      best={p:[x,y],cover:occupied}; bestCost=next;
    }
  }
  return best.p;
}

function layoutTermini(specs,[w,h],used,ink,onHead,baseScale) {
  const reserved=used.length, scales=[baseScale,...[.85,.75,.72,.65,.6].filter(s=>s<baseScale)];
  // A centered layout can trap later badges even when a shifted compact layout fits.
  const trials=scales.flatMap(scale=>[{scale,shift:0},...[-.5,.5].map(shift=>({scale,shift}))]);
  let best, least=Infinity;
  for(const {scale,shift} of trials) {
    used.length=reserved;
    let occupied=0;
    const placements=specs.map(spec=>{
      const {px,py}=spec, bw=spec.bw*scale, bh=spec.bh*scale;
      const box=(x,y)=>[x-bw/2-3,y-bh/2-2,x+bw/2+3,y+bh/2+2];
      const overlap=(x,y)=>{
        const r=box(x,y);
        return used.reduce((sum,b)=>sum+Math.max(0,Math.min(r[2],b[2])-Math.max(r[0],b[0]))*
          Math.max(0,Math.min(r[3],b[3])-Math.max(r[1],b[1])),0);
      };
      const [x,y]=terminusPosition([px+bw*shift,py],[bw,bh],[w,h],
        (x,y)=>ink(x,y,bw,bh,box(x,y)),overlap,(x,y)=>onHead(box(x,y)));
      const bounds=box(x,y);
      occupied+=overlap(x,y)+(onHead(bounds)?bw*bh:0);
      used.push(bounds);
      return {...spec,bw,bh,scale,x,y,box:bounds};
    });
    if(occupied<least) {best=placements;least=occupied;}
    if(!occupied) break;
  }
  used.length=reserved;
  used.push(...best.map(p=>p.box));
  return best;
}

function openLabelPosition([ww,hh],[w,h],distance,free,priority,[ax],maxDistance=320,step=6) {
  const x0=ww/2+6, y0=hh/2+6, columns=Math.floor((w-ww/2-6-x0)/step)+1;
  if(columns<=0) return;
  const center=Math.max(0,Math.min(columns-1,Math.round((ax-x0)/step))), heap=[];
  const before=(a,b)=>a.d-b.d || a.y-b.y || a.i-b.i;
  const push=p=>{
    let i=heap.push(p)-1;
    while(i>0) {
      const parent=Math.floor((i-1)/2);
      if(before(heap[parent],p)<=0) break;
      heap[i]=heap[parent];i=parent;
    }
    heap[i]=p;
  };
  const pop=()=>{
    const first=heap[0], last=heap.pop();
    if(heap.length) {
      let i=0;
      while(2*i+1<heap.length) {
        let child=2*i+1;
        if(child+1<heap.length && before(heap[child+1],heap[child])<0) child++;
        if(before(last,heap[child])<=0) break;
        heap[i]=heap[child];i=child;
      }
      heap[i]=last;
    }
    return first;
  };
  // Within a row, distance to the destination grows away from its x-coordinate.
  for(let y=y0;y<=h-hh/2-6;y+=step) {
    const x=x0+center*step;
    push({i:center,y,d:distance(x,y),left:center-1,right:center+1});
  }
  let best, bestRank=Infinity;
  while(heap.length) {
    const row=pop(), x=x0+row.i*step, {y}=row;
    if(row.d>maxDistance) break;
    if(free(x,y)) {
      const rank=priority(x,y);
      if(rank<bestRank) {
        best=[x,y]; bestRank=rank;
      }
      if(!rank) break;
    }
    const dl=row.left>=0?distance(x0+row.left*step,y):Infinity;
    const dr=row.right<columns?distance(x0+row.right*step,y):Infinity;
    if(dl===Infinity && dr===Infinity) continue;
    const i=dl<=dr?row.left--:row.right++;
    push({...row,i,d:Math.min(dl,dr)});
  }
  return best;
}

function fittedView([x0,y0,x1,y1],[w,h],bottom) {
  const scale=Math.min(w/(x1-x0),Math.max(1,h-bottom)/(y1-y0))*.95;
  return {x:(x0+x1)/2,y:(y0+y1)/2+bottom/(2*scale),scale};
}

function exitTangent(points) {
  for(let i=points.length-1;i>0;i--) {
    const dx=points[i][0]-points[i-1][0],dy=points[i][1]-points[i-1][1],length=Math.hypot(dx,dy);
    if(length>=1e-6) return [dx/length,dy/length];
  }
  return [0,0];
}

function arrowheadPoints(tail,[ux,uy],length,wing,arriving) {
  const normal=[-uy,ux], local=(x,v)=>[tail[0]-ux*x+normal[0]*v,tail[1]-uy*x+normal[1]*v];
  return arriving ? [local(0,0),local(0,-wing),local(length,0),local(0,wing)] :
    [local(0,0),local(length,-wing),local(length,wing)];
}

function polygonsOverlap(a,b) {
  for(const [p,q] of [[a,b],[b,a]]) for(let i=0;i<p.length;i++) {
    const u=p[i],v=p[(i+1)%p.length],axis=[v[1]-u[1],u[0]-v[0]];
    if(!axis[0]&&!axis[1]) continue;
    const project=poly=>poly.map(x=>x[0]*axis[0]+x[1]*axis[1]);
    const ap=project(p),bp=project(q),amin=Math.min(...ap),amax=Math.max(...ap),bmin=Math.min(...bp),bmax=Math.max(...bp);
    if(amax<=bmin || bmax<=amin) return false;
  }
  return true;
}

function polygonIntersectionArea(subject,clip) {
  const signedArea=points=>points.reduce((sum,p,i)=>{
    const q=points[(i+1)%points.length];
    return sum+p[0]*q[1]-q[0]*p[1];
  },0)/2;
  const orientation=Math.sign(signedArea(clip))||1;
  let output=subject;
  for(let i=0;i<clip.length&&output.length;i++) {
    const a=clip[i],b=clip[(i+1)%clip.length],dx=b[0]-a[0],dy=b[1]-a[1],input=output;
    output=[];
    const side=p=>orientation*(dx*(p[1]-a[1])-dy*(p[0]-a[0]));
    for(let j=0;j<input.length;j++) {
      const current=input[j],previous=input[(j+input.length-1)%input.length];
      const c=side(current),p=side(previous),currentInside=c>=-1e-9,previousInside=p>=-1e-9;
      if(currentInside!==previousInside) {
        const t=p/(p-c);
        output.push([previous[0]+(current[0]-previous[0])*t,previous[1]+(current[1]-previous[1])*t]);
      }
      if(currentInside) output.push(current);
    }
  }
  return output.length<3?0:Math.abs(signedArea(output));
}

function chooseExitDirection(tail,preferred,fallback,length,wing,arriving,previous=[],alternatives=[]) {
  const overlap=direction=>{
    const points=arrowheadPoints(tail,direction,length,wing,arriving);
    return previous.reduce((total,other)=>total+polygonIntersectionArea(points,other),0);
  };
  let chosen=preferred, least=overlap(preferred), alignment=preferred[0]*preferred[0]+preferred[1]*preferred[1];
  for(const direction of [fallback,...alternatives]) {
    const area=overlap(direction), dot=direction[0]*preferred[0]+direction[1]*preferred[1];
    if(area<least-1e-8 || Math.abs(area-least)<=1e-8&&dot>alignment) {
      chosen=direction;least=area;alignment=dot;
    }
  }
  return chosen;
}

function chooseExitPlacement(center,preferred,fallback,length,wing,arriving,previous=[],alternatives=[]) {
  if(!previous.length) {
    const direction=chooseExitDirection(center,preferred,fallback,length,wing,arriving,[],alternatives);
    return {tail:center,direction,points:arrowheadPoints(center,direction,length,wing,arriving),area:0,
      alignment:direction[0]*preferred[0]+direction[1]*preferred[1],offset:0};
  }
  const normal=[-preferred[1],preferred[0]], maxOffset=Math.ceil(2*wing+4);
  const offsets=[0];
  for(let distance=2;distance<=maxOffset;distance+=2) offsets.push(-distance,distance);
  let best;
  for(const offset of offsets) {
    const tail=[center[0]+normal[0]*offset,center[1]+normal[1]*offset];
    const direction=chooseExitDirection(tail,preferred,fallback,length,wing,arriving,previous,alternatives);
    const points=arrowheadPoints(tail,direction,length,wing,arriving);
    const area=previous.reduce((total,other)=>total+polygonIntersectionArea(points,other),0);
    const alignment=direction[0]*preferred[0]+direction[1]*preferred[1];
    if(!best || area<best.area-1e-8 ||
      Math.abs(area-best.area)<=1e-8&&(alignment>best.alignment+1e-8 ||
        Math.abs(alignment-best.alignment)<=1e-8&&Math.abs(offset)<Math.abs(best.offset))) {
      best={tail,direction,points,area,alignment,offset};
    }
  }
  return best;
}

function exitDestination(shown) {
  const destinations=new Set(shown.map(l=>l.he));
  return destinations.size===1?destinations.values().next().value:null;
}

function exitRoutes(routes,chosenRoutes) {
  return chosenRoutes.size?routes.filter(n=>chosenRoutes.has(n)):routes;
}

if(typeof module!=="undefined" && module.exports)
  module.exports={terminusPosition,layoutTermini,openLabelPosition,fittedView,exitTangent,arrowheadPoints,
    chooseExitDirection,chooseExitPlacement,polygonIntersectionArea,exitDestination,exitRoutes};

// Draws one map from its data, ``D``: called by loader.js once the map's data file has loaded, with
// the path of its grid layouts and the preset to show when the query names no layout.
function startAtlas(D, options={}) {
  const $ = id => document.getElementById(id);
  const svg = $("atlas"), guide = $("guide");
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
  // The guide is a side panel, or on a phone a bottom sheet: closed, half the map or all of it.
  const phone = () => matchMedia("(max-width:700px), (max-height:500px) and (orientation:landscape)").matches;
  const tabs = [...guide.querySelectorAll("[role=tab]")];
  function showTab(name, focus=false) {
    for (const tab of tabs) {
      const on = tab.id === "tab-"+name;
      tab.setAttribute("aria-selected", String(on)); tab.tabIndex = on ? 0 : -1;
      $(tab.getAttribute("aria-controls")).hidden = !on;
      if (on && focus) tab.focus();
    }
  }
  tabs.forEach((tab, i) => {
    tab.onclick = () => showTab(tab.id.slice(4));
    tab.onkeydown = e => {
      const step = {ArrowRight:1, ArrowLeft:-1, Home:-i, End:tabs.length-1-i}[e.key];
      if (step === undefined) return;
      e.preventDefault(); showTab(tabs[(i+step+tabs.length)%tabs.length].id.slice(4), true);
    };
  });
  let sheetOpener = null;
  function setSheet(state) {
    guide.dataset.sheet = state;
    $("map-panel").inert = phone() && state === "full";
    $("browse").setAttribute("aria-expanded", String(state !== "closed"));
    $("sheet-size").textContent = state === "full" ? "⤡" : "⤢";
    $("sheet-size").setAttribute("aria-label", state === "full" ? "Shrink panel" : "Expand panel");
    if (state === "closed" && sheetOpener && guide.contains(document.activeElement)) sheetOpener.focus();
  }
  const setDrawer = (open, tab="browse") => {
    if (open) showTab(tab);
    if (phone()) setSheet(open ? (guide.dataset.sheet === "full" ? "full" : "half") : "closed");
  };
  const openFrom = (opener, tab) => {
    sheetOpener = opener; setDrawer(true, tab);
    if (phone()) guide.querySelector("[aria-selected=true]").focus();
  };
  $("browse").onclick = () => { openFrom($("browse"), "browse"); };
  $("key-entry").onclick = () => { openFrom($("key-entry"), "help"); if (!phone()) $("tab-help").focus(); };
  $("sheet-close").onclick = () => setSheet("closed");
  $("sheet-size").onclick = () => setSheet(guide.dataset.sheet === "full" ? "half" : "full");
  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && phone() && guide.dataset.sheet !== "closed") {
      e.preventDefault(); e.stopPropagation(); setSheet("closed");
    }
  });
  const inks = D.colors.map(color => {
    const [r,g,b] = color.slice(1).match(/../g).map(v => parseInt(v,16)/255)
      .map(v => v <= .04045 ? v/12.92 : ((v+.055)/1.055)**2.4);
    return .2126*r+.7152*g+.0722*b > .179 ? "var(--cp-ink-dark)" : "var(--cp-ink-light)";
  });
  let selection = null, hover = null, frame = 0, stopLink = null, hideOthers = false, labelsDirty = true;
  // Which stops count as serving the city, for where a line is drawn in full (see corridors.py
  // `serving_stops`): "strict", where riders may board and alight, or "all".
  const startQuery=new URLSearchParams(location.search);
  let stopRule = startQuery.get("stops")==="all" ? "all" : "strict";
  // Routes the rider has ruled out, hidden whatever else is chosen; and whether choosing a route
  // in the key or on the map rules it out rather than shows it.
  // Which routes are on the map: each route's checkbox in the route key. Routes serving the city
  // start on and routes with few stops in it off; `excluded` and `switchedOn` hold the routes the
  // rider has turned off or on against that. Visibility is apart from the selection, which only
  // brings the chosen routes forward: hiding a route takes it out of the selection, and choosing a
  // hidden route shows it.
  const excluded = new Set(startQuery.getAll("exclude").filter(n=>D.lines[n]));
  // Directions making too few stops in the city to serve it (see corridors.py `classify_routes`),
  // and the routes that are sparse both ways, listed apart in their own family and off at first. A
  // sparse direction of a route serving the city is drawn while that route is chosen or hovered.
  const sparseTrips=new Set(D.sparse?.trips||[]), sparseRoutes=new Set(D.sparse?.routes||[]);
  const routeOf=new Map(Object.entries(D.lines).flatMap(([n,ls])=>ls.map(l=>[l.id,n])));
  // A link from when these routes were a separate intercity map shows them all.
  const ticked=q=>q.get("intercity")==="1" && !q.has("add") ? [...(D.sparse?.routes||[])] : q.getAll("add").filter(n=>D.lines[n]);
  const switchedOn=new Set(ticked(startQuery));
  const routeOn=n=>sparseRoutes.has(n) ? switchedOn.has(n) : !excluded.has(n);
  // Hovering a route in the key previews it, but not one the rider has hidden. Fit ignores hover.
  const lineHidden=(n,id,withHover=true)=>{
    const previewed=withHover && hover===n;
    if(sparseRoutes.has(n)) return !switchedOn.has(n) && !previewed;
    if(excluded.has(n)) return true;
    return sparseTrips.has(id) && !selection?.routes?.includes(n) && !previewed &&
      !selection?.ids?.some(stop=>tripStops.get(id)?.has(stop));
  };
  // A sparse direction of a route serving the city is drawn while one of its stops is chosen.
  const tripStops=new Map(Object.values(D.lines).flat().map(l=>[l.id,new Set(l.stops)]));
  const routeHidden=n=>D.lines[n].every(l=>lineHidden(n,l.id));
  const stopCalls=new Map();
  for(const [n,ls] of Object.entries(D.lines)) for(const l of ls) for(const id of l.stops) {
    if(!stopCalls.has(id)) stopCalls.set(id,[]); stopCalls.get(id).push([n,l.id]);
  }
  const stopHidden=(id,withHover=true)=>(stopCalls.get(id)||[]).every(([n,t])=>lineHidden(n,t,withHover));
  // The routes an exit arrow names that are shown.
  const exitShown=l=>[...new Set(l.trips.filter(([id])=>!lineHidden(routeOf.get(id),id)).map(([id])=>routeOf.get(id)))];
  // Landmark symbols, as on the official city maps, in a 14-unit square.
  const ICONS={
    school:{name:"בית ספר · School",d:["M-4.8,-3.1C-3,-4.1-1.2,-3.9-.3,-3V4C-1.2,3.1-3,2.9-4.8,3.7ZM.3,-3C1.2,-3.9 3,-4.1 4.8,-3.1V3.7C3,2.9 1.2,3.1 .3,4Z",""]},
    college:{name:"מכללה · College",d:["M0,-4.4 5.6,-1.9 0,.6-5.6,-1.9ZM-3.3,-.4V2.1C-1.5,3.6 1.5,3.6 3.3,2.1V-.4L0,1.1ZM4.2,-1.6H5V2.2H4.2Z",""]},
    health:{name:"מרפאה · Clinic",d:["M-1.6,-4.6H1.6V-1.6H4.6V1.6H1.6V4.6H-1.6V1.6H-4.6V-1.6H-1.6Z",""]},
    shopping:{name:"מרכז קניות · Shopping",d:["M-2.2,3.6A1.1,1.1 0 1 0-2.19,3.6ZM3,3.6A1.1,1.1 0 1 0 3.01,3.6Z","M-5.4,-3.9H-3.7L-2.4,1.7H3.5L4.8,-2.3H-3.1"]}};
  // The drawn network's extent at the current layout: enlarged districts may push past the frame.
  const extent = {x0:0, y0:0, x1:D.w, y1:D.h};
  let you=null, asking=0;
  const camera = {x:D.w/2, y:D.h/2, s:0, fit:0, w:0, h:0};
  const pagePoint = (x,y) => [(x-camera.x)*camera.s+camera.w/2, (y-camera.y)*camera.s+camera.h/2];
  const mapPoint = (x,y) => [(x-camera.w/2)/camera.s+camera.x, (y-camera.h/2)/camera.s+camera.y];
  const cameraKeep = () => {
    if(!you) return null;
    const [x,y]=locate(you.p), inset=phone() && guide.dataset.sheet!=="closed" ? guide.getBoundingClientRect().height : 0;
    return [x,y+inset/(2*camera.s)];
  };
  const panLimit = keep => {
    keep ??= cameraKeep();
    const x0=keep?Math.min(extent.x0,keep[0]):extent.x0, x1=keep?Math.max(extent.x1,keep[0]):extent.x1;
    const y0=keep?Math.min(extent.y0,keep[1]):extent.y0, y1=keep?Math.max(extent.y1,keep[1]):extent.y1;
    camera.x = Math.max(x0, Math.min(x1, camera.x));
    camera.y = Math.max(y0, Math.min(y1, camera.y));
  };
  const schedule = () => { if (!frame) frame = requestAnimationFrame(draw); };
  const fitView = () => {
    const bounds=svg.getBoundingClientRect(), tools=$("tools").getBoundingClientRect();
    const bottom=tools.width?Math.max(0,Math.min(camera.h-1,bounds.bottom-tools.top+10)):0;
    return fittedView([extent.x0,extent.y0,extent.x1,extent.y1],[camera.w,camera.h],bottom);
  };
  const fitScale = () => fitView().scale;
  const maxScale = () => Math.max(2.5, camera.fit*20);
  const fit = () => {
    const {x,y,scale}=fitView();
    Object.assign(camera,{x,y,s:scale,fit:scale}); schedule();
  };
  function zoom(factor, px=camera.w/2, py=camera.h/2) {
    const [x,y] = mapPoint(px,py);
    camera.s = Math.max(camera.fit, Math.min(maxScale(), camera.s*factor));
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
  // The network is laid out at evenly spaced straightening strengths for each neighbourhood
  // enlargement; the two sliders blend the four nearest levels. Bus lines and stops use their
  // solved positions, every other layer a field fitted to them. A located point is its raw
  // position, its source and that source's index, then its position at each level. Each level
  // also has an octilinear layout, loaded with the grid and shown one at a time.
  const S=layout.strengths.length, E=layout.enlargements.length;
  const readLevel=l=>({vertices:decode(l.vertices,Int16Array),stops:decode(l.stops,Int16Array),
    field:unpack(l.field),pegs:l.pegs&&decode(l.pegs,Int16Array)});
  const levels=layout.levels.map(readLevel), sources=[null,"pegs","vertices","stops"];
  function place(level,x,y,kind,i) {
    if(!kind) return level.field(x,y);
    const d=level[sources[kind]];
    return [x+d[2*i]/4,y+d[2*i+1]/4];
  }
  const point=(x,y,kind=0,i=0)=>[x,y,kind,i,...levels.flatMap(l=>place(l,x,y,kind,i))];
  const vertex=(x,y)=>point(x,y);
  // Streets, rail and their labels follow the lines through pegged points solved for each level.
  const rawPegs=layout.pegs?decode(layout.pegs,Int32Array):null;
  const pegVertex=i=>point(rawPegs[2*i]/4,rawPegs[2*i+1]/4,1,i);
  const rawVertices=decode(layout.vertices,layout.wideVertices?Int32Array:Uint16Array);
  const graphVertex=i=>point(rawVertices[2*i]/4,rawVertices[2*i+1]/4,2,i);
  const stopIndex=new Map(layout.stopIds.map((id,i)=>[id,i]));
  const rawStops=layout.stopIds.map(id=>[D.stops[id].x,D.stops[id].y]);
  const stopVertex=id=>point(D.stops[id].x,D.stops[id].y,3,stopIndex.get(id));
  const locationAnchors=[
    ...rawStops.map(([x,y],index)=>({x,y,kind:3,index})),
    ...[rawPegs&&[1,rawPegs], [2,rawVertices]].filter(Boolean).flatMap(([kind,coordinates])=>
      Array.from({length:coordinates.length/2},(_,index)=>({x:coordinates[2*index]/4,
        y:coordinates[2*index+1]/4,kind,index})))
  ];
  function locationSources(x,y) {
    const radius2=25**2, exact=locationAnchors.find(anchor=>anchor.kind===3 &&
      (x-anchor.x)**2+(y-anchor.y)**2<1e-4);
    if(exact) return [{...exact,weight:1e12}];
    const sources=[];
    for(const anchor of locationAnchors) {
      const distance2=(x-anchor.x)**2+(y-anchor.y)**2;
      if(distance2>=radius2) continue;
      const proximity=1-distance2/radius2;
      const weight=proximity*proximity*radius2/(distance2+.01);
      if(weight>1e-6) sources.push({...anchor,weight});
    }
    return sources;
  }
  const locationPoint=(x,y,sources)=>Object.assign(point(x,y),{locationSources:sources});
  // The layout shown: blended levels, as weighted offsets into a point, or one grid level. With
  // neither straightening nor enlargement, the lines are at their true positions, drawn to scale.
  const view={straight:0,enlarge:0,grid:false,align:false};
  let corners=[[4,1]], gridLevel=null, gridData=null, trueScale=false;
  const axis=(t,n)=>{
    const s=t*(n-1), k=Math.max(0,Math.min(n-2,Math.floor(s)));
    return n>1?[[k,1-(s-k)],[k+1,s-k]]:[[0,1]];
  };
  const gridIndex=()=>Math.round(view.enlarge*(E-1))*S+Math.round(view.straight*(S-1));
  function locate(p) {
    if(!p.locationSources?.length) {
      if(gridLevel) return place(gridLevel,p[0],p[1],p[2],p[3]);
      let x=0,y=0;
      for(const [i,w] of corners){x+=w*p[i];y+=w*p[i+1];}
      return [x,y];
    }
    const warped=(level,x,y)=>{
      const base=level.field(x,y);
      let dx=0,dy=0,total=1;
      for(const {x:ax,y:ay,kind,index,weight} of p.locationSources) {
        const [sx,sy]=place(level,ax,ay,kind,index), [fx,fy]=level.field(ax,ay);
        dx+=weight*(sx-fx); dy+=weight*(sy-fy); total+=weight;
      }
      return [base[0]+dx/total,base[1]+dy/total];
    };
    if(gridLevel) return warped(gridLevel,p[0],p[1]);
    let x=0,y=0;
    for(const [i,w] of corners) {
      const [px,py]=warped(levels[(i-4)/2],p[0],p[1]);
      x+=w*px; y+=w*py;
    }
    return [x,y];
  }
  // Subdivide long source segments before projecting; warping just their end points can
  // put a curved street on the wrong side of a bus line.
  const outlines=[...svg.querySelectorAll("#land path,#streets path,#rail path")].map(el=>{
    const raw=el.getAttribute("d");
    if(el.dataset.peg!==undefined)
      return {el,parts:D.pegPaths[el.dataset.peg].map(ids=>({points:ids.map(pegVertex),closed:false}))};
    const parts=(raw.match(/M[^M]+/g)||[]).map(part=>{
      const closed=part.endsWith("Z"), coords=part.slice(1,closed?-1:undefined).split(" ").map(pair=>pair.split(",").map(Number));
      const samples=[coords[0]];
      for(let k=1;k<coords.length;k++){
        const [a,b]=coords[k-1],[x,y]=coords[k],steps=Math.max(1,Math.ceil(Math.hypot(x-a,y-b)/layout.segmentLength));
        for(let i=1;i<=steps;i++) samples.push([a+(x-a)*i/steps,b+(y-b)*i/steps]);
      }
      return {points:samples.map(([x,y])=>vertex(x,y)),closed};
    });
    return {el,parts};
  });
  const byTrip=Object.fromEntries(Object.values(D.lines).flat().map(line=>[line.id,line]));
  const overviews=new Map([...$("overview").children].map(el=>[el.dataset.trip,el]));
  // One shared line graph, rounded separately for each zoom level: lane pitch and stroke
  // match the CSS line widths, and corners get at least the bundle's half-width plus a lane.
  const LEVELS={detail:{pitch:6.5,stroke:4.8,tolerance:5,radius:70,dash:[22,14]},
    overview:{pitch:32,stroke:26,tolerance:14,radius:160,dash:[36,50]}};
  const network=layout.edges.map(([ids,groups],e)=>({points:ids.map(graphVertex),groups,ends:[ids[0],ids.at(-1)],
    index:new Map(groups.map((g,i)=>[g,i])),streets:(D.streets?.edges[e]||[]).flatMap(([n,s])=>Array(n).fill(s))}));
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
    const decodeSteps=path=>(path||[]).map(s=>[Math.abs(s)-1,Math.sign(s)]);
    // Its whole run: in by its road from beyond the city, the city section, out by its road.
    const into=decodeSteps(line.beyond?.from), city=decodeSteps(line.path), out=decodeSteps(line.beyond?.to);
    const steps=[...into,...city,...out], cut=[into.length,into.length+city.length];
    const layers=[{el,level:"detail",arrows:"arrows"},{el:overviews.get(line.id),level:"overview",arrows:"overviewArrows"}];
    return {line,layers,group,steps,cut,route:el.dataset.route,limited:el.classList.contains("limited")};
  });
  // A road in or out is drawn pale, under every line, as part of its route; so is any stretch of its
  // city section where it does not serve the city.
  for(const t of trips) for(const layer of t.layers) {
    layer.roads={};
    for(const end of ["from","to"]) if(t.line.beyond?.[end]) {
      const road=makeSvg("path",{"data-route":t.route,"data-trip":t.line.id,"data-beyond":end,class:`beyond f${t.group}`});
      layer.el.parentNode.prepend(road); allPaths.push(road); layer.roads[end]=road;
    }
    if(t.line.pale) {
      layer.pale=makeSvg("path",{"data-route":t.route,"data-trip":t.line.id,"data-pale":"",class:`beyond f${t.group}`});
      layer.el.parentNode.prepend(layer.pale); allPaths.push(layer.pale);
    }
  }
  const tripById=new Map(trips.map(t=>[t.line.id,t]));
  // A limited trip is drawn in dashes; an invisible solid twin over it takes the pointer, so the
  // line can be hovered, clicked and read in its gaps too.
  // Its pale stretches get their own, at their own depth under the other lines.
  for(const t of trips) if(t.limited) for(const layer of t.layers) {
    layer.hit=layer.el.cloneNode(false); layer.hit.classList.add("hit");
    layer.el.after(layer.hit); allPaths.push(layer.hit);
    if(layer.pale) {
      layer.paleHit=layer.pale.cloneNode(false); layer.paleHit.classList.add("hit");
      layer.pale.after(layer.paleHit); allPaths.push(layer.paleHit);
    }
  }
  const locations=[...Object.keys(D.stops).map(id=>({obj:D.stops[id],p:stopVertex(id)})),...D.labels.map(obj=>{
    const raw=[obj.x,obj.y];
    const place=()=>obj.peg!==undefined?pegVertex(obj.peg):obj.vertex!==undefined?graphVertex(obj.vertex):
      obj.stop?stopVertex(obj.stop):vertex(...raw);
    return {obj,p:place(),tangent:obj.angle===undefined?null:pegVertex(obj.tangent)};
  })];
  const railStations=[...$("rail").querySelectorAll("circle")].map(el=>({el,p:pegVertex(+el.dataset.peg)}));
  // The city's area on the map: the cells its lines pass through, with the gaps between lines up
  // to CITY.close apart and every space they enclose, such as the inside of a ring road. Exit
  // arrows end outside it, so a line leaving the city is seen to leave it.
  const CITY={cell:50,close:350};
  let city=null;
  function buildCityArea(){
    const c=CITY.cell, r=Math.ceil(CITY.close/c), lines=trips.flatMap(t=>t.layers.flatMap(l=>l.lines||[]));
    let x0=Infinity,y0=Infinity,x1=-Infinity,y1=-Infinity;
    for(const P of lines) for(const [x,y] of P){x0=Math.min(x0,x);y0=Math.min(y0,y);x1=Math.max(x1,x);y1=Math.max(y1,y);}
    if(!isFinite(x0)){city=null;return;}
    const pad=r+2, ox=x0-pad*c, oy=y0-pad*c, nx=Math.ceil((x1-x0)/c)+2*pad+1, ny=Math.ceil((y1-y0)/c)+2*pad+1;
    let A=new Uint8Array(nx*ny);
    for(const P of lines) for(let k=1;k<P.length;k++){
      const [a,b]=P[k-1],[e,f]=P[k],n=Math.max(1,Math.ceil(Math.hypot(e-a,f-b)/(c/2)));
      for(let t=0;t<=n;t++) A[Math.floor((b+(f-b)*t/n-oy)/c)*nx+Math.floor((a+(e-a)*t/n-ox)/c)]=1;
    }
    // Square-window dilation (max) or erosion (min), one axis at a time.
    const sweep=(S,max)=>{
      for(const [len,count,stride,step] of [[nx,ny,nx,1],[ny,nx,1,nx]]){
        const T=new Uint8Array(S.length);
        for(let q=0;q<count;q++) for(let i=0;i<len;i++){
          let v=max?0:1;
          for(let d=-r;d<=r&&v!==(max?1:0);d++){const j=i+d; v=(j<0||j>=len)?(max?v:0):S[q*stride+j*step];}
          T[q*stride+i*step]=v;
        }
        S=T;
      }
      return S;
    };
    const grown=sweep(A,true), outside=new Uint8Array(nx*ny), queue=[];
    for(let i=0;i<nx;i++) for(const j of [0,ny-1]) queue.push(j*nx+i);
    for(let j=0;j<ny;j++) for(const i of [0,nx-1]) queue.push(j*nx+i);
    while(queue.length){
      const k=queue.pop();
      if(outside[k]||grown[k]) continue;
      outside[k]=1;
      const i=k%nx, j=(k-i)/nx;
      if(i>0) queue.push(k-1); if(i<nx-1) queue.push(k+1); if(j>0) queue.push(k-nx); if(j<ny-1) queue.push(k+nx);
    }
    for(let k=0;k<A.length;k++) A[k]=outside[k]?0:1;
    city={ox,oy,c,nx,ny,cells:sweep(A,false)};
  }
  const inCity=(x,y)=>{
    if(!city) return false;
    const i=Math.floor((x-city.ox)/city.c), j=Math.floor((y-city.oy)/city.c);
    return i>=0&&j>=0&&i<city.nx&&j<city.ny&&city.cells[j*city.nx+i]===1;
  };
  const bend=$("bend"), enlarge=$("enlarge"), gridBox=$("grid"), picker=$("style"), presets=layout.presets;
  const interp=(list,t)=>{
    const s=t*(list.length-1), k=Math.max(0,Math.min(list.length-2,Math.floor(s)));
    return list.length>1?list[k]+(s-k)*(list[k+1]-list[k]):list[0];
  };
  // Fit covers what is shown: the stops of the routes on the map and their whole roads out, or
  // with nothing on it, the frame of the whole map.
  function visibleExtent() {
    const xs=[], ys=[];
    for(const id in D.stops) if(!stopHidden(id,false)) {xs.push(D.stops[id].x);ys.push(D.stops[id].y);}
    for(const l of D.labels) if(l.kind==="exit") for(const [id,end] of l.trips) {
      const P=!lineHidden(routeOf.get(id),id,false) && tripById.get(id)?.layers[1].out?.[end];
      if(P) for(const [x,y] of P){xs.push(x);ys.push(y);}
    }
    if(!xs.length) xs.push(0,D.w), ys.push(0,D.h);
    let x0=Infinity,y0=Infinity,x1=-Infinity,y1=-Infinity;
    for(let i=0;i<xs.length;i++){x0=Math.min(x0,xs[i]);x1=Math.max(x1,xs[i]);y0=Math.min(y0,ys[i]);y1=Math.max(y1,ys[i]);}
    return {x0:x0-350,y0:y0-350,x1:x1+350,y1:y1+350};
  }
  // After routes are turned on or off: the drawing stays, and Fit follows what is now shown.
  function visibilityChanged() {
    const next=visibleExtent();
    if(["x0","y0","x1","y1"].every(k=>next[k]===extent[k])) return;
    const wasFit=camera.s===camera.fit;
    Object.assign(extent,next);
    if(camera.w){camera.fit=fitScale(); if(wasFit || camera.s<=camera.fit) fit(); else panLimit();}
    schedule();
  }
  function applyLayout() {
    labelsDirty=true;
    stopLink=null;
    const foundAt=camera.w && you?.focus ? pagePoint(...locate(you.p)) : null;
    const sheetTop=phone() && guide.dataset.sheet!=="closed" ?
      guide.getBoundingClientRect().top-svg.getBoundingClientRect().top : camera.h;
    const keepFound=foundAt && foundAt[0]>=0 && foundAt[0]<=camera.w &&
      foundAt[1]>=0 && foundAt[1]<Math.min(camera.h,sheetTop);
    const landmarks=()=>{
      const at=new Float64Array(rawVertices.length);
      for(let i=0;i<at.length/2;i++) at.set(locate(graphVertex(i)),2*i);
      return at;
    };
    const from=camera.w && landmarks();
    const gridSet=view.grid&&gridData?(view.align&&gridData.aligned||gridData):null;
    gridLevel=gridSet?gridSet.levels[gridIndex()]:null;
    corners=[];
    for(const [j,g] of axis(view.enlarge,E)) for(const [k,f] of axis(view.straight,S))
      if(g*f>1e-9) corners.push([4+2*(j*S+k),g*f]);
    trueScale=!gridLevel&&!view.straight&&!view.enlarge;
    const target=from && transferView(from,landmarks(),camera);
    for(const {el,parts} of outlines) el.setAttribute("d",parts.map(({points,closed})=>
      "M"+points.map(p=>{const [x,y]=locate(p);return `${x.toFixed(1)},${y.toFixed(1)}`;}).join(" ")+(closed?"Z":"")).join(""));
    for(const edge of network) edge.at=edge.points.map(locate);
    for(const {spec,edges} of Object.values(graphs)) edges.forEach((edge,i)=>{
      edge.track=roundTrack(network[i].at,spec.tolerance,Math.max(spec.radius,edge.half+spec.pitch));
      edge.length=trackLength(edge.track);
    });
    for(const {line,layers,group,steps,cut,limited} of trips) {
      for(const layer of layers) {
        // A limited trip is drawn in dashes (see network.js `dashSpans`), with round caps
        // lengthening each by the line's width.
        const dash=limited && graphs[layer.level].spec.dash;
        const pale=(line.pale?.[stopRule]||[]).map(([a,b])=>[a+cut[0],b+cut[0]]);
        const curve=drawTrip(graphs[layer.level],steps,group,dash,cut,pale);
        layer.el.setAttribute("d",dash?curve.dashed:curve.d);line[layer.arrows]=curve.arrows;
        layer.hit?.setAttribute("d",curve.d);
        layer.paleHit?.setAttribute("d",curve.pale.d);
        layer.pale?.setAttribute("d",dash?curve.pale.dashed:curve.pale.d);
        // Its line in the city, dark and pale, as separate polylines.
        layer.lines=[...curve.runs,...curve.pale.runs];
        // Each road's points run outwards, from the city to where it leaves the map.
        layer.out={};
        for(const [end,part] of [["from",curve.before],["to",curve.after]]) if(layer.roads[end]) {
          layer.roads[end].setAttribute("d",dash?part.dashed:part.d);
          layer.out[end]=end==="from"?part.points.slice().reverse():part.points;
        }
      }
    }
    buildCityArea();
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
    const wasFit=camera.s===camera.fit;
    Object.assign(extent,visibleExtent());
    if(camera.w){
      camera.fit=fitScale();
      if(target) Object.assign(camera,{x:target.x,y:target.y,s:Math.min(maxScale(),target.s)});
      if(wasFit || camera.s<=camera.fit) fit(); else {panLimit();}
      if(keepFound && you && !wasFit && camera.s>camera.fit) {
        const [x,y]=locate(you.p);
        camera.x=x-(foundAt[0]-camera.w/2)/camera.s;
        camera.y=y-(foundAt[1]-camera.h/2)/camera.s;
        panLimit();
      }
    }
    for(const {el,p} of railStations){const [x,y]=locate(p);el.setAttribute("cx",x);el.setAttribute("cy",y);}
    const g=gridLevel&&gridIndex();
    const pct=Math.round(100*(gridLevel?gridSet.reductions[g]:
      interp(layout.reductions.map(row=>interp(row,view.straight)),view.enlarge)));
    $("layout-value").textContent=(!layout.sample?"No reference corridors in this extract":
      `${Math.abs(pct)}% ${pct<0?"more":"less"} excess length than geography · median of ${layout.sample} local bus corridors`)+
      (gridLevel?` · ${Math.round(100*gridSet.octilinear[g])}% of line length on the grid`+
        (gridSet.failed[g]?`, ${gridSet.failed[g]} edges off it`:""):"");
    $("north").lastElementChild.textContent=trueScale?"N":"≈ N";
    // A turned map turns its north with it.
    $("north").firstElementChild.style.transform=gridSet?.angle?`rotate(${-gridSet.angle}deg)`:"";
    schedule();
  }
  // The controls show the view: a preset sets all three, and any other setting is custom. With
  // the grid on, the sliders step between its layouts.
  let gridOffered=Boolean(options.grid&&presets.chicago);
  $("grid-pick").hidden=!gridOffered;
  // Where turning the diagram fits its lines to the grid better, it may be turned: grid only.
  const alignBox=$("align");
  let alignOffered=Boolean(gridOffered&&options.align);
  if(alignOffered) $("align-angle").textContent=` · ${Math.abs(options.align)}° ${options.align>0?"↺":"↻"}`;
  for(const option of [...picker.options]) if(option.value!=="custom" && !presets[option.value]) option.remove();
  const preset=()=>Object.keys(presets).find(name=>{
    const p=presets[name];
    return p.grid===view.grid && Math.abs(p.straight-view.straight)<5e-4 && Math.abs(p.enlarge-view.enlarge)<5e-4;
  });
  let layoutFrame=0, gridScript=null;
  const say=(text,failed=false)=>{
    $("busy").hidden=!text; $("busy").classList.toggle("failed",failed);
    $("busy").lastElementChild.textContent=text;
  };
  function setView(next, now=false) {
    Object.assign(view,next);
    view.grid=view.grid&&gridOffered;
    for(const [key,n,input] of [["straight",S,bend],["enlarge",E,enlarge]]) {
      if(view.grid&&n>1) view[key]=Math.round(view[key]*(n-1))/(n-1);
      input.disabled=n<2;
      input.step=view.grid&&n>1?1000/(n-1):1;
      input.value=Math.round(view[key]*1000);
    }
    gridBox.checked=view.grid;
    view.align=view.align&&alignOffered;
    $("align-pick").hidden=!(alignOffered&&view.grid);
    alignBox.checked=view.align;
    const name=preset();
    picker.querySelector('[value="custom"]').hidden=Boolean(name);
    picker.value=name||"custom";
    if(view.grid&&!gridData) loadGrid();
    else if(!view.grid&&gridScript) {
      svg.style.visibility="";
      gridBox.disabled=false;
      say("");
    }
    if(now) applyLayout();
    else if(!layoutFrame) layoutFrame=requestAnimationFrame(()=>{layoutFrame=0;applyLayout();});
  }
  // The grid's layouts are loaded the first time it is switched on, by script tag like the map.
  function loadGrid() {
    if(window.atlasGrid) {
      const g=window.atlasGrid;
      gridData={...g,levels:g.levels.map(readLevel),
        aligned:g.aligned&&{...g.aligned,levels:g.aligned.levels.map(readLevel)}};
      // A grid built without the turn the page expects offers none.
      if(!gridData.aligned) alignOffered=false;
      svg.style.visibility="";
      return;
    }
    say("טוען · Loading");
    gridBox.disabled=true;
    if(gridScript) return;
    gridScript=Object.assign(document.createElement("script"),{src:options.grid});
    const finish=loaded=>{
      gridScript=null;
      if(!view.grid) return;
      gridBox.disabled=false;
      if(loaded&&window.atlasGrid) {
        say("");
        setView({});
        return;
      }
      $("grid-pick").hidden=true; svg.style.visibility="";
      picker.querySelector('[value="chicago"]')?.remove(); gridOffered=false; setView({});
      rememberLayout();
      say("המפה לא נטענה · Could not load the grid layout",true);
    };
    gridScript.onload=()=>finish(true);
    gridScript.onerror=()=>finish(false);
    document.head.append(gridScript);
  }
  // The layout is kept in the query, after the city: a preset by name, any other by its settings.
  function rememberLayout(how="replaceState") {
    const q=new URLSearchParams(location.search), name=preset();
    for(const key of ["s","e","grid","align"]) q.delete(key);
    if(name) q.set("style",name);
    else {q.delete("style");q.set("s",view.straight);q.set("e",view.enlarge);if(view.grid)q.set("grid","1");}
    if(view.grid&&view.align) q.set("align","1");
    history[how](null,"","?"+q+location.hash);
  }
  bend.oninput=()=>setView({straight:bend.value/1000});
  enlarge.oninput=()=>setView({enlarge:enlarge.value/1000});
  bend.onchange=enlarge.onchange=()=>rememberLayout();
  gridBox.onchange=()=>{setView({grid:gridBox.checked});rememberLayout();};
  alignBox.onchange=()=>{setView({align:alignBox.checked});rememberLayout();};
  picker.onchange=()=>{
    if(!presets[picker.value]) return;
    const {straight,enlarge,grid}=presets[picker.value];
    setView({straight,enlarge,grid});rememberLayout("pushState");
  };
  function recallLayout(q) {
    const number=key=>Math.max(0,Math.min(1,Number(q.get(key))||0));
    const {straight,enlarge,grid}=presets[q.get("style")] || (["s","e","grid"].some(k=>q.has(k)) ?
      {straight:number("s"),enlarge:number("e"),grid:q.get("grid")==="1"} : presets[options.preset]||presets.nyc);
    // A shared link to a grid layout waits for the grid rather than showing another layout first.
    if(grid&&gridOffered&&!window.atlasGrid) svg.style.visibility="hidden";
    setView({straight,enlarge,grid,align:q.get("align")==="1"},true);
  }
  recallLayout(new URLSearchParams(location.search));
  // Which stops draw a line in full, and whether the routes making few stops in the city are shown,
  // both kept in the query.
  const keepQuery=q=>history.replaceState(null,"","?"+q+location.hash);
  function showStopRule() {
    for(const r of document.getElementsByName("stop-rule")) r.checked=r.value===stopRule;
  }
  for(const r of document.getElementsByName("stop-rule")) r.onchange=()=>{
    stopRule=r.value; applyLayout();
    const q=new URLSearchParams(location.search);
    if(stopRule==="all") q.set("stops","all"); else q.delete("stops");
    keepQuery(q);
  };
  showStopRule();

  const paletteButtons = new Map();
  // Lines stack in the build's order: where lines cross, the busier family goes over. A hovered or
  // selected route, or the routes of a selected stop or destination, rise above all other lines.
  const stacks=["overview","detail"].map(id=>({el:$(id),base:[...$(id).children]}));
  // Each route's place in that order, by its highest direction.
  const rank=new Map(stacks[0].base.map((p,i)=>[p.dataset.route,i]));
  // The selected routes; several may be chosen together, each in all its directions or one.
  const chosen=()=>new Set(selection?.routes||[]);
  const chosenDirection=n=>selection?.trips?.[n] && D.lines[n].find(d=>d.id===selection.trips[n]);
  function emphasize() {
    const numbers = new Set(hover ? [hover] : selection?.routes || []);
    const trips = hover ? {} : selection?.trips || {};
    const sid = selection?.stop;
    const going = !numbers.size && selection?.destination && new Set(D.destinations[selection.destination].routes);
    // Whether a line is one of those shown in full; null when nothing is selected.
    const shown=(route,trip)=>numbers.size ? numbers.has(route) && (!trips[route] || trip===trips[route]) :
      going ? going.has(route) : sid ? selection.local.includes(route) : null;
    for (const p of allPaths) {
      p.classList.toggle("muted", shown(p.dataset.route,p.dataset.trip)===false);
      p.classList.toggle("excluded", lineHidden(p.dataset.route,p.dataset.trip));
    }
    labelsDirty=true;
    const lifted=p=>shown(p.dataset.route,p.dataset.trip)===true;
    for(const {el,base} of stacks){
      const order=[...base.filter(p=>!lifted(p)),...base.filter(lifted)];
      if(order.some((p,i)=>el.children[i]!==p)) el.append(...order);
    }
    const served=id=>{
      const routes=D.stops[id].routes;
      return numbers.size ? [...numbers].some(n=>trips[n] ? D.lines[n].find(d=>d.id===trips[n]).stops.includes(id) : routes.includes(n)) :
        going ? routes.some(n=>going.has(n)) : sid ? routes.some(n=>selection.local.includes(n)) : true;
    };
    for (const g of allStops) {
      const id=g.dataset.stop;
      g.classList.toggle("picked", Boolean(sid && selection.ids.includes(id)));
      g.classList.toggle("dim-stop", !served(id));
      g.classList.toggle("excluded", stopHidden(id));
    }
    // The other routes fade, or are hidden altogether when the rider asks.
    svg.classList.toggle("hide-others", hideOthers && Boolean(selection));
    const pressed=chosen();
    for (const [n,b] of paletteButtons) {
      b.setAttribute("aria-pressed",String(pressed.has(n)));
      b.parentNode.classList.toggle("off",!routeOn(n));
      b.previousSibling.checked=routeOn(n);
    }
    for(const {box,numbers} of groupBoxes) {
      const on=numbers.filter(routeOn).length;
      box.checked=on===numbers.length; box.indeterminate=on>0 && on<numbers.length;
    }
    const changed=excluded.size+switchedOn.size;
    $("visibility-note").hidden=!changed;
    $("visibility-count").textContent=[excluded.size&&`${excluded.size} hidden`,switchedOn.size&&`${switchedOn.size} with few stops shown`].filter(Boolean).join(" · ");
    schedule();
  }
  function button(text, fn, cls) {
    const b=create("button",text,cls);
    b.type="button"; b.onclick=fn;
    return b;
  }
  // A route whose every direction is limited service is shown dashed and hollow wherever its
  // number appears, as its line is.
  const limitedRoute = n => D.lines[n].every(d=>d.limited);
  function bullet(n) {
    const i=D.family[n], limited=limitedRoute(n);
    const b=button(n,e=>pickRoute(n,e),"bullet f"+i+(limited?" limited":""));
    b.style.setProperty("--ink",inks[i]); b.setAttribute("aria-label",`Route ${n}${limited?", limited service":""}`);
    return b;
  }
  function svgBullet(n,cx,cy,r,size,extra={}) {
    const limited=limitedRoute(n), g=makeSvg("g",{class:`f${D.family[n]}${limited?" limited-bullet":""}`,"data-route":n,
      style:`--ink:${inks[D.family[n]]}`,...extra});
    g.append(makeSvg("circle",limited ? {cx,cy,r:r-.9,fill:"var(--cp-surface)",stroke:"var(--line)","stroke-width":1.8,
      "stroke-dasharray":`${(.55*r).toFixed(1)} ${(.3*r).toFixed(1)}`} : {cx,cy,r,fill:"var(--line)",stroke:"var(--cp-surface)","stroke-width":1}),
      makeSvg("text",{x:cx,y:cy+.36*size,class:"badge-text","font-size":size,"text-anchor":"middle"},n));
    return g;
  }
  const platformText = s => s.platform ? ` · רציף ${s.platform} / Platform ${s.platform}` : "";
  // Choosing a route in the list adds it to those shown, or takes it away again. A route chosen on
  // the map or by its number replaces the selection; with Ctrl, ⌘ or Shift held it is added or taken away.
  function toggleRoute(n, scroll=true) {
    const routes=[...(selection?.routes||[])], trips={...(selection?.trips||{})}, i=routes.indexOf(n);
    if(i<0) routes.push(n); else {routes.splice(i,1); delete trips[n];}
    choose(routes.length?{routes,trips}:null, scroll);
  }
  const pickRoute=(n,e)=>e?.ctrlKey||e?.metaKey||e?.shiftKey ? toggleRoute(n) : choose({routes:[n]});
  // Turn routes on or off the map. Those turned off leave the selection.
  function setRoutesOn(numbers, on) {
    hover=null;
    for(const n of numbers) {
      if(sparseRoutes.has(n)) {if(on) switchedOn.add(n); else switchedOn.delete(n);}
      else if(on) excluded.delete(n); else excluded.add(n);
    }
    afterVisibility();
  }
  const setRouteOn=(n,on)=>setRoutesOn([n],on);
  // Only this route on the map, from Alt-clicking its checkbox or its details.
  const onlyRoute=n=>{setRoutesOn(D.numbers.filter(r=>r!==n),false);setRoutesOn([n],true);};
  // A checkbox for a group of routes: ticked when all are on, a dash when some are.
  const groupBoxes=[];
  function groupBox(numbers, label) {
    const box=create("input"); box.type="checkbox"; box.setAttribute("aria-label",label);
    box.onchange=()=>setRoutesOn(numbers,box.checked);
    groupBoxes.push({box,numbers});
    return box;
  }
  $("reset-visibility").onclick=()=>{excluded.clear();switchedOn.clear();afterVisibility();};
  // Whatever turned routes on or off, those now off leave the selection, Fit follows and the key,
  // the search results and the address catch up.
  function afterVisibility() {
    stopLink=null;
    // A chosen stop no route on the map serves, or place none goes to, is let go.
    if(selection?.stop && selection.ids.every(id=>stopHidden(id,false))) return choose(null,false);
    if(selection?.destination && !placeShown(selection.destination)) return choose(null,false);
    const left=(selection?.routes||[]).filter(routeOn);
    if(selection?.routes && left.length<selection.routes.length) {
      const trips=Object.fromEntries(Object.entries(selection.trips||{}).filter(([n])=>left.includes(n)));
      return choose(left.length?{routes:left,trips}:null,false);
    }
    visibilityChanged(); refreshSearch(); emphasize(); remember();
  }
  function routeCard(n, next) {
    const card=create("div",undefined,"route-card"), trip=next.trips?.[n], title=create("h3",`קו ${n} · Route ${n}`);
    if(next.routes.length>1){
      const remove=button("×",()=>toggleRoute(n),"remove"); remove.setAttribute("aria-label",`Remove route ${n}`);
      title.append(remove);
    }
    card.append(title);
    const lines=D.lines[n];
    const picker=create("select"); picker.setAttribute("aria-label",`Route ${n} travel direction`);
    picker.append(new Option("כל הכיוונים · All directions",""));
    for (const d of lines) picker.append(new Option(`${d.head.he} · ${d.trips} trips`,d.id));
    picker.value=trip || "";
    picker.onchange=()=>{
      const trips={...next.trips}; if(picker.value) trips[n]=picker.value; else delete trips[n];
      choose({routes:next.routes,trips});
    };
    card.append(picker,button("רק הקו הזה במפה · Only this route on the map",()=>onlyRoute(n),"link only-route"));
    for (const d of lines.filter(d=>!trip || d.id===trip)) {
      // A route that leaves the city is named by where it comes from or goes to.
      const a=d.from || D.stops[d.start], b=d.to || D.stops[d.end];
      const endpoints=create("p",`${a.he} ← ${b.he}`); endpoints.dir="rtl";
      card.append(endpoints,create("small",[a.en,b.en].filter(Boolean).join(" → ")),
        create("p",`${d.trips} trips/day · ${d.peak} from 07–09 · ${d.first}–${d.last}${d.limited?" · limited":""}`));
      if (trip) {
        const stopList=create("select"); stopList.setAttribute("aria-label","Stops in travel order");
        stopList.append(new Option(d.from || d.to ? "תחנות בעיר לפי הסדר · Stops in the city, in order" :
          "תחנות לפי הסדר · Stops in order",""));
        for (const [i,id] of d.stops.entries()) stopList.append(new Option(`${i+1}. ${D.stops[id].he}`,id));
        stopList.onchange=()=>{if(stopList.value){stopAt(stopList.value,true);setDrawer(false);}}; card.append(stopList);
      }
    }
    return card;
  }
  function choose(next, scroll=true) {
    if(next && you) you.focus=false;
    // A chosen route is turned on.
    for(const n of next?.routes||[]) {excluded.delete(n); if(sparseRoutes.has(n)) switchedOn.add(n);}
    selection=next; hover=null;
    // Fit covers the routes with few stops only while they are shown.
    visibilityChanged(); refreshSearch();
    const info=$("info"); info.replaceChildren(); info.hidden=!next;
    if (next) {
      info.append(button("×",()=>choose(null),"clear"));
      info.firstChild.setAttribute("aria-label","Clear selection");
      const hide=create("label",undefined,"hide-others"), box=create("input");
      box.type="checkbox"; box.checked=hideOthers;
      box.onchange=()=>{hideOthers=box.checked;emphasize();remember();};
      hide.append(box,"רק הקווים שנבחרו · Only selected routes");
      if (next.stop) {
        const s=D.stops[next.stop], title=create("h3",s.he); title.dir="auto"; info.append(title,create("small",s.en),hide);
        const single=next.ids.length===1, kinds=next.ids.map(i=>D.stops[i].kind);
        info.append(create("p",`${kinds.includes("terminal")?"Terminus":kinds.includes("junction")?"Route junction":"Stop"} · ${s.code}${single?platformText(s):""}`));
        for(const id of next.ids) {
          const p=D.stops[id], chips=create("div",undefined,"chips");
          if(!single) info.append(create("small",p.platform?`רציף ${p.platform} / Platform ${p.platform}`:`Stop ${id} · platform not specified`));
          for(const n of p.routes) chips.append(bullet(n));
          info.append(chips);
        }
      } else if (next.routes) {
        info.append(hide);
        for (const n of next.routes) info.append(routeCard(n,next));
      } else if (next.destination) {
        const d=D.destinations[next.destination], title=create("h3",next.destination), chips=create("div",undefined,"chips");
        title.dir="auto";
        for (const n of d.routes) chips.append(bullet(n));
        info.append(title,create("small",d.en),hide,create("p","קווים שממשיכים לשם · Routes continuing there"),chips);
      }
    }
    emphasize();
    remember();
    if(next) showTab("browse");
    if(next && scroll && !(phone() && guide.dataset.sheet==="closed")) info.scrollIntoView({block:"nearest"});
  }
  $("date").textContent=D.date;
  if(D.geo?.source) $("boundary-date").textContent=` (city limits as of ${D.geo.source.timestamp.slice(0,10)})`;
  // The rules deciding what the map shows, from the build's own settings.
  const R=D.rules, day=new Date(D.date+"T12:00");
  const dayHe=day.toLocaleDateString("he-IL",{weekday:"long"}), dayEn=day.toLocaleDateString("en-GB",{weekday:"long"});
  for(const [he,en] of [
    [`כל קו שעוצר ב${R.city.he} לפחות ${R.stops} פעמים בתחנות שאפשר לעלות בהן ולרדת בהן, ללא קשר למספר הקו או למפעיל.${R.extent[0]?" "+R.extent[0]:""} לא נספרות תחנות בכביש ממוספר או בלי רחוב, מחוץ לגבול העיר או עד ${R.edge} מ' ממנו: צמתים בכביש שעובר ליד העיר.`,
     `Every route making at least ${R.stops} stops in ${R.city.en} where riders may both board and alight, whatever its number or operator.${R.extent[1]?" "+R.extent[1]:""} Stops on a numbered road, or with no street, outside the city limits or within ${R.edge} m of them do not count: they are junctions on a highway passing the city.`],
    [`קווי הסעה לתלמידים אינם מוצגים: עד ${R.limited} נסיעות בכיוון, שמתחילות או מסתיימות בבית ספר.`,
     `School runs are left out: directions with at most ${R.limited} trips that start or end at a school.`],
    ["קו שמגיע ממקום אחר או ממשיך אליו מצויר רק בתוך העיר. מעבר לתחנה האחרונה בעיר הוא ממשיך כקו בהיר, בלי תחנות, אל חץ שנושא את שם המקום: פונה החוצה בכביש שבו האוטובוסים יוצאים, ופנימה בכביש שבו הם רק נכנסים. מקום שכבישי הכניסה והיציאה שלו קרובים זה לזה מסומן פעם אחת.",
     "A route from or to elsewhere is drawn within the city only. Past its last stop in the city it runs on as a pale line, without stops, to an arrow named for the place: pointing out where buses leave by that road, and in where they only come in by it. A place is named once where its roads in and out leave the map close together."],
    [`קו מצויר במלואו רק בין התחנה הראשונה לאחרונה שבהן הוא משרת את העיר, ובהיר בשאר הדרך, וגם במקום שבו הוא עובר ${R.skipped} תחנות או יותר של קווים אחרים בדרכו בלי לעצור.`,
     `A line is drawn in full only between its first and last stops serving the city, and pale elsewhere, including where it passes ${R.skipped} or more stops other routes serve on its road without stopping. By default a stop serves the city where riders may board and alight (at a trip's first stop, board; at its last, alight); under Appearance, every stop can count instead.`],
    ...(sparseTrips.size ? [[`מוצגים בבחירה גם קווים שעוצרים בעיר פחות מ־${R.stops} פעמים כאלה, מהתחנה הראשונה שלהם בעיר עד האחרונה. קו שבו רק כיוון אחד עוצר מספיק, ושני כיווניו נוסעים באותן דרכים, נחשב כזה.`,
      `Routes making fewer than ${R.stops} such stops in the city are listed apart and shown when chosen, from their first to their last stop in it; those making too few both ways are grey. Where a route's two directions share their roads in the city, it serves the city only if both directions make enough stops, since its one line stands for both.`]] : []),
    [`לפי לוח הזמנים של ${dayHe}, ${D.date}; קווים שאינם נוסעים ביום זה אינם מוצגים.`,
     `As scheduled on ${dayEn}, ${D.date}; routes not running that day are left out.`],
    [`קו מקווקו: עד ${R.limited} נסיעות בכיוון ביום זה. הקיווקו מציין רק שירות מוגבל.`,
     `Dashed: at most ${R.limited} trips in that direction that day. Dashes mean limited service only.`],
    [`כל צבע הוא משפחת קווים, המצוירת כקו אחד במקום שבו הקווים נוסעים יחד. ${R.approved?"המשפחות אושרו.":"החלוקה למשפחות היא הצעה שממתינה לבדיקה."}`,
     `Each colour is a family of routes, drawn as one line where they run together. ${R.approved?"Families approved.":"Families proposed, pending review."}`]]) {
    const item=create("li"), text=create("span",he); text.dir="rtl"; text.lang="he";
    item.append(text,create("small",en)); $("rules").append(item);
  }
  $("limited-key").textContent=`עד ${R.limited} נסיעות בכיוון · Up to ${R.limited} trips per direction on this date`;
  // The route key, as on the official city maps: each route with the places it runs between, as
  // its buses' headsigns name them (⇄ both ways, ← one way, ↺ a loop).
  function routeEnds(n) {
    const pairs=[];
    for(const d of [...D.lines[n]].sort((a,b)=>b.trips-a.trips)) {
      const back=pairs.find(p=>p.a.he===d.head.he && p.b.he===d.origin.he && p.a.he!==p.b.he);
      if(back) back.both=true;
      else if(!pairs.some(p=>p.a.he===d.origin.he && p.b.he===d.head.he)) pairs.push({a:d.origin,b:d.head,both:false});
    }
    // A second pair only where one number covers two unrelated routes, as when two operators share it.
    const shown=pairs.filter((p,i)=>!i || ![p.a.he,p.b.he].some(x=>[pairs[0].a.he,pairs[0].b.he].includes(x))).slice(0,2);
    const english=shown.every(({a,b})=>a.en && b.en);
    return [shown.map(({a,b,both})=>a.he===b.he?`${a.he} ↺`:`${a.he} ${both?"⇄":"←"} ${b.he}`).join(" · "),
      english ? shown.map(({a,b,both})=>a.he===b.he?`${a.en} ↺`:`${a.en} ${both?"⇄":"→"} ${b.en}`).join(" · ") : ""];
  }
  // A checkbox at the head of each list turns all of it on or off.
  for(const [list,numbers,he,en] of [["palette",D.numbers.filter(n=>!sparseRoutes.has(n)),"כל הקווים","All routes"],
    ["sparse-palette",D.numbers.filter(n=>sparseRoutes.has(n)),"כולם","All of these"]]) if(numbers.length) {
    const head=create("label",undefined,"all-routes");
    head.append(groupBox(numbers,`Show ${en.toLowerCase()} on the map`),`${he} · ${en}`);
    $(list).append(head);
  }
  // Routes are listed in number order; each number's badge carries its colour.
  for (const list of ["palette","sparse-palette"]) {
    const row=create("div",undefined,"route-list");
    for (const n of D.numbers.filter(n=>sparseRoutes.has(n)===(list==="sparse-palette"))) {
      const i=D.family[n];
      const entry=button("",()=>{
        // The list stays put under the pointer as the selection above it grows or shrinks.
        const top=entry.getBoundingClientRect().top;
        toggleRoute(n,false);
        guide.scrollTop+=entry.getBoundingClientRect().top-top;
      },"route-entry"), [he,en]=routeEnds(n);
      // Its checkbox turns it on or off the map; the entry itself chooses it.
      const item=create("div",undefined,"route-item"), box=create("input");
      box.type="checkbox"; box.setAttribute("aria-label",`Show route ${n} on the map`);
      box.onchange=()=>setRouteOn(n,box.checked);
      // The cancelled click restores the box after this handler, so the key is redrawn after it.
      box.onclick=e=>{if(e.altKey){e.preventDefault();onlyRoute(n);setTimeout(emphasize);}};
      box.title="Alt-click: only this route";
      const b=create("span",n,"bullet f"+i+(limitedRoute(n)?" limited":"")), ends=create("span",undefined,"ends"), names=create("span",he);
      b.style.setProperty("--ink",inks[i]); names.dir="rtl"; names.lang="he";
      ends.append(names); if(en) ends.append(create("small",en));
      entry.append(b,ends); entry.setAttribute("aria-label",`Route ${n}${limitedRoute(n)?", limited service":""}: ${en||he}`);
      paletteButtons.set(n,entry);
      entry.onpointerenter=e=>{if(e.pointerType==="mouse" && !selection && !excluded.has(n)){hover=n;emphasize();}};
      entry.onpointerleave=()=>{if(hover){hover=null;emphasize();}};
      item.append(box,entry); row.append(item);
    }
    $(list).append(row);
  }
  // The routes with few stops in the city are listed apart; each is shown when chosen, alone or
  // with any others.
  $("sparse-routes").hidden=!sparseRoutes.size;
  $("sparse-note").textContent=`Fewer than ${D.rules.stops} stops in the city where riders can both board and alight, each way. Tick one to show it on the map, or choose it.`;
  $("intro").textContent=`${D.numbers.filter(n=>!sparseRoutes.has(n)).length} routes · ${D.colors.length-(sparseRoutes.size?1:0)} corridor families. Choose routes to see them together, with their directions and trips; choose a route again to take it away. Untick a route to hide it from the map.`;
  $("exit-key").hidden=!Object.keys(D.destinations).length;
  const kinds=Object.keys(ICONS).filter(k=>D.labels.some(l=>l.kind==="landmark" && l.icon===k));
  $("landmark-key").hidden=!kinds.length;
  for(const k of kinds) {
    const svgIcon=makeSvg("svg",{viewBox:"-7 -7 14 14","aria-hidden":"true"}), [fill,stroke]=ICONS[k].d;
    svgIcon.append(makeSvg("rect",{x:-6.5,y:-6.5,width:13,height:13,rx:3,class:"landmark-box"}),makeSvg("path",{d:fill,class:"landmark-icon"}));
    if(stroke) svgIcon.append(makeSvg("path",{d:stroke,class:"landmark-stroke"}));
    const item=create("span",undefined); item.append(svgIcon,ICONS[k].name); $("landmark-key").append(item);
  }
  // The selection is kept in the query, after the city and layout, which loader.js and
  // rememberLayout set; the layout controls keep it.
  function remember() {
    const q=new URLSearchParams(location.search), s=selection;
    for(const key of ["route","trip","stop","destination","hide","exclude","add","intercity"]) q.delete(key);
    for(const n of switchedOn) q.append("add",n);
    for(const n of excluded) q.append("exclude",n);
    if(s?.routes){for(const n of s.routes){q.append("route",n);if(s.trips?.[n])q.append("trip",s.trips[n]);}}
    else if(s?.stop) q.set("stop",s.stop);
    else if(s?.destination) q.set("destination",s.destination);
    if(s && hideOthers) q.set("hide","1");
    history.replaceState(null,"","?"+q+location.hash);
  }
  const searchable=Object.entries(D.stops).map(([id,s])=>[id,`${s.he} ${s.en} ${s.code} ${id}`.toLocaleLowerCase()]);
  // The search finds stops on the map and the places beyond the city its routes go to, so either
  // can be chosen from the keyboard.
  const placeShown=place=>D.destinations[place].routes.some(n=>D.lines[n].some(l=>
    !lineHidden(n,l.id,false) && (l.from?.he===place || l.to?.he===place)));
  function refreshSearch() {
    const out=$("matches"); out.replaceChildren();
    const q=$("lookup").value.trim().toLocaleLowerCase();
    if (!q) return;
    const places=Object.entries(D.destinations).filter(([he,d])=>`${he} ${d.en}`.toLocaleLowerCase().includes(q) && placeShown(he)).slice(0,4);
    const results=searchable.filter(([id,v])=>v.includes(q) && !stopHidden(id,false)).slice(0,12-places.length);
    if (!results.length && !places.length) out.append(create("p","No scheduled stop or place found."));
    for (const [place,d] of places) {
      const b=button(`→ ${place}`,()=>{if(!placeShown(place)) return refreshSearch(); $("lookup").value=""; out.replaceChildren(); setDrawer(false); fit(); choose({destination:place});});
      b.append(create("small",`${d.en?d.en+" · ":""}routes to and from there: ${d.routes.map(n=>`\u2068${n}\u2069`).join(" · ")}`)); out.append(b);
    }
    for (const [id] of results) {
      const s=D.stops[id], b=button(s.he,()=>{if(stopHidden(id,false)) return refreshSearch(); $("lookup").value=""; stopAt(id,true); setDrawer(false);});
      b.append(create("small",`${s.en} · ${s.code}${platformText(s)}`)); out.append(b);
    }
  }
  $("lookup").oninput=refreshSearch;
  $("lookup").onkeydown=e=>{if(e.key==="Enter") $("matches").querySelector("button")?.click();};
  $("in").onclick=()=>zoom(1.65); $("out").onclick=()=>zoom(1/1.65);
  $("fit").onclick=()=>{if(you) you.focus=false;fit();};
  $("theme").onclick=()=>{
    document.documentElement.dataset.theme=document.documentElement.dataset.theme==="dark"?"light":"dark";
    schedule();
  };

  // Find me: the device's position, asked for on each click and never kept, placed through the
  // build's mesh and then the shown layout, like any other point on the map. Only inside the city.
  const youLayer=makeSvg("g",{id:"you"}); $("annotations").after(youLayer);
  const locateButton=$("locate"), status=$("locate-status");
  function sayLocation(text, note, warn=false) {
    const p=status.querySelector("p"); p.replaceChildren(text);
    if(note) p.append(create("small",note));
    status.classList.toggle("warn",warn); status.hidden=false;
  }
  status.querySelector(".dismiss").onclick=()=>{
    status.hidden=true;
    if(locateButton.getAttribute("aria-busy")==="true") {
      asking++;
      locateButton.removeAttribute("aria-busy");
    }
  };
  function drawYou() {
    youLayer.replaceChildren();
    if(!you) return;
    let ring=you.ring.map(p=>pagePoint(...locate(p)));
    const [x,y]=pagePoint(...locate(you.p));
    let inside=false;
    for(let i=0,j=ring.length-1;i<ring.length;j=i++) {
      const [px,py]=ring[i],[qx,qy]=ring[j];
      if((py>y)!==(qy>y) && x<(qx-px)*(y-py)/(qy-py)+px) inside=!inside;
    }
    if(!inside) {
      // Keep the fix inside a conservative footprint when the layout warps its perimeter.
      const points=[...ring,...Array.from({length:8},(_,i)=>{
        const angle=i/8*2*Math.PI;
        return [x+8*Math.cos(angle),y+8*Math.sin(angle)];
      })].sort((a,b)=>a[0]-b[0]||a[1]-b[1]);
      const cross=(o,a,b)=>(a[0]-o[0])*(b[1]-o[1])-(a[1]-o[1])*(b[0]-o[0]);
      const half=points=>points.reduce((h,p)=>{
        while(h.length>1&&cross(h[h.length-2],h[h.length-1],p)<=0) h.pop();
        h.push(p);return h;
      },[]);
      const lower=half(points), upper=half([...points].reverse());
      ring=[...lower.slice(0,-1),...upper.slice(0,-1)];
    }
    const ringPoints=ring.map(p=>p.map(v=>v.toFixed(1)).join(","));
    youLayer.append(makeSvg("polygon",{class:"spread",points:ringPoints.join(" ")}),
      makeSvg("circle",{class:"dot",cx:x.toFixed(1),cy:y.toFixed(1),r:7}));
  }
  function found(position) {
    const {longitude,latitude,accuracy}=position.coords, geo=D.geo;
    if (![longitude,latitude,accuracy,position.timestamp].every(Number.isFinite) || accuracy<0)
      return sayLocation("The browser returned an invalid location.", "No position has been shown.", true);
    const at=geoToMap(geo,longitude,latitude), meters=Math.round(accuracy);
    if(!at) return sayLocation("The map couldn't place this location.", "Its geographic reference doesn't cover this point; no dot is shown.", true);
    const away=ringsDistance(geo.boundary,...at), inCity=insideRings(geo.boundary,...at);
    if(!inCity) {
      const km=away==null ? null : Math.max(.1,Math.round(away/100)/10);
      const note=away<accuracy ? "The reported accuracy reaches the city limit; a dot is shown only when the reported point is inside it." :
        km===null ? "This map only shows riders inside the city limits." :
        `About ${km} km beyond the city limits; the map shows you only inside them.`;
      return sayLocation("You're outside "+D.rules.city.en+".",note,true);
    }
    const [x,y]=at;
    const sources=locationSources(x,y);
    if(x<0 || y<0 || x>D.w || y>D.h) return sayLocation(`You're in ${D.rules.city.en}, but beyond the area this map covers.`,undefined,true);
    you={p:locationPoint(x,y,sources), focus:true, ring:Array.from({length:32},(_,i)=>{
      const a=i/32*2*Math.PI, px=x+accuracy*Math.cos(a), py=y+accuracy*Math.sin(a);
      return locationPoint(px,py,locationSources(px,py));
    })};
    const time=new Date(position.timestamp).toLocaleTimeString([], {hour:"2-digit",minute:"2-digit"});
    const notes=["Approximate: the map is redrawn for clarity, so your dot is placed among the streets and lines, not to scale."];
    if(away<accuracy) notes.unshift("You may be near or beyond the city limits.");
    if(accuracy>500) notes.unshift("Your device gave only a rough location.");
    sayLocation(`You are about here (±${meters} m, at ${time}).`, notes.join(" "), away<accuracy || accuracy>500);
    const inset=phone() && guide.dataset.sheet!=="closed" ? guide.getBoundingClientRect().height : 0;
    camera.s=Math.max(camera.s,camera.fit*3);
    const mapBounds=svg.getBoundingClientRect(), notice=status.getBoundingClientRect();
    const noticeBottom=notice.bottom-mapBounds.top;
    const visibleBottom=camera.h-inset, unobscuredTop=phone()?noticeBottom+16:0;
    const overlays=[status,$("tools"),$("north"),$("browse"),$("scale")].map(el=>el.getBoundingClientRect())
      .filter(rect=>rect.width&&rect.height);
    const [mx,my]=locate(you.p);
    const clampTarget=(x,y)=>[
      Math.max(8,Math.min(camera.w-8,x)),
      Math.max(8,Math.min(visibleBottom-8,y))
    ];
    const preferred=clampTarget(camera.w/2,Math.max(visibleBottom/2,unobscuredTop));
    const xs=[preferred[0]], ys=[preferred[1]];
    for(const overlay of overlays) {
      const left=overlay.left-mapBounds.left, right=overlay.right-mapBounds.left;
      const top=overlay.top-mapBounds.top, bottom=overlay.bottom-mapBounds.top;
      if(left>=24) xs.push(left/2);
      if(camera.w-right>=24) xs.push((right+camera.w)/2);
      if(top>=24) ys.push(top/2);
      if(visibleBottom-bottom>=24) ys.push((bottom+visibleBottom)/2);
    }
    xs.push(camera.w*.25,camera.w*.75);
    ys.push(visibleBottom*.25,visibleBottom*.75);
    const unique=(values,limit)=>[...new Set(values.map(v=>Math.max(8,Math.min(limit-8,v))))];
    const candidates=unique(xs,camera.w).flatMap(x=>unique(ys,visibleBottom).map(y=>[x,y]))
      .sort((a,b)=>Math.hypot(a[0]-preferred[0],a[1]-preferred[1])-
        Math.hypot(b[0]-preferred[0],b[1]-preferred[1]));
    let best=null;
    for(const [targetX,targetY] of candidates) {
      camera.x=mx+(camera.w/2-targetX)/camera.s;
      camera.y=my+(camera.h/2-targetY)/camera.s;
      panLimit();
      const [x,y]=pagePoint(mx,my), radius=7;
      let score=Math.max(0,radius-x)+Math.max(0,x+radius-camera.w)+
        Math.max(0,radius-y)+Math.max(0,y+radius-visibleBottom);
      for(const overlay of overlays) {
        const left=overlay.left-mapBounds.left, right=overlay.right-mapBounds.left;
        const top=overlay.top-mapBounds.top, bottom=overlay.bottom-mapBounds.top;
        const dx=Math.max(left-x,0,x-right), dy=Math.max(top-y,0,y-bottom);
        score+=Math.max(0,radius-Math.hypot(dx,dy));
      }
      if(!best || score<best.score) best={x:camera.x,y:camera.y,score};
      if(score===0) break;
    }
    if(best) {camera.x=best.x;camera.y=best.y;panLimit();}
    schedule();
  }
  locateButton.onclick=()=>{
    if(locateButton.getAttribute("aria-busy")==="true") return;
    if(!D.geo?.boundary?.length) return sayLocation("Finding your location isn't available for this map.",undefined,true);
    if(!("geolocation" in navigator)) return sayLocation("This browser can't share your location.",undefined,true);
    if(!window.isSecureContext) return sayLocation("Finding your location needs the page to be opened over https.",undefined,true);
    const token=++asking; you=null; schedule(); locateButton.setAttribute("aria-busy","true");
    sayLocation("Finding your location…","Your position stays on this device; it isn't saved or sent anywhere.");
    navigator.geolocation.getCurrentPosition(position=>{
      if(token!==asking) return;
      locateButton.removeAttribute("aria-busy"); found(position);
    },error=>{
      if(token!==asking) return;
      locateButton.removeAttribute("aria-busy");
      sayLocation({1:"Location permission was denied.",2:"Your location isn't available right now.",3:"Finding your location took too long."}[error.code] ||
        "Your location couldn't be found.", error.code===1 ? "Allow location for this site in your browser's settings to use Find me." : "Try again in a moment.", true);
    },{enableHighAccuracy:true,timeout:15000,maximumAge:0});
  };
  locateButton.disabled=false; locateButton.title="Show where you are, if you're in the city";

  const ctx=document.createElement("canvas").getContext("2d"), widths=new Map();
  function textWidth(text,size,weight) {
    const key=`${size}/${weight}/${text}`;
    if (!widths.has(key)) {
      ctx.font=`${weight} ${size}px "Segoe UI", Arial, sans-serif`;
      widths.set(key,ctx.measureText(text).width);
    }
    return widths.get(key);
  }
  const order={station:1,terminus:2,place:3,exit:4,terminal:5,junction:6,landmark:7,street:8};
  D.labels.sort((a,b)=>order[a.kind]-order[b.kind] || Number(!!b.major)-Number(!!a.major));
  function nearestServingLine(id,detail) {
    if(stopLink?.id===id && stopLink.detail===detail) return stopLink.point;
    const {x,y}=D.stops[id];
    let best=Infinity,point=null;
    for(const {line,layers,route} of trips) {
      if(!line.stops.includes(id) || lineHidden(route,line.id,false)) continue;
      for(const pts of layers[detail?0:1].lines||[]) for(let i=1;i<pts.length;i++) {
        const [a,b]=pts[i-1],[c,d]=pts[i],dx=c-a,dy=d-b;
        const t=Math.min(1,Math.max(0,((x-a)*dx+(y-b)*dy)/(dx*dx+dy*dy || 1)));
        const u=a+t*dx,v=b+t*dy,dist=(u-x)**2+(v-y)**2;
        if(dist<best){best=dist;point=[u,v];}
      }
    }
    stopLink={id,detail,point};return point;
  }
  function annotations(detail) {
    const {w,h,s}=camera, compactLabels=h<360&&w>h*1.35, frag=document.createDocumentFragment(), used=[], controlBoxes=[],
      routeHitBoxes=[], nameHitBoxes=[], exitArrows=[], named=new Map();
    const textMeasure=makeSvg("g",{visibility:"hidden","aria-hidden":"true","pointer-events":"none","text-anchor":"middle"});
    $("annotations").append(textMeasure);
    const measureTextBounds=lines=>{
      textMeasure.replaceChildren(...lines);
      const boxes=lines.map(line=>{
        const {x,y,width,height}=line.getBBox();
        return [x,y,x+width,y+height];
      });
      return [
        Math.min(...boxes.map(b=>b[0])),Math.min(...boxes.map(b=>b[1])),
        Math.max(...boxes.map(b=>b[2])),Math.max(...boxes.map(b=>b[3]))
      ];
    };
    // Exit arrows reserve their own shape, the shaft and the curves into it, as segments with a
    // half-width, not their bounding boxes: a diagonal arrow's box would fill the space by its head.
    const overlaps=(r,b)=>r[0]<b[2]&&r[2]>b[0]&&r[1]<b[3]&&r[3]>b[1];
    const overlapArea=(r,b)=>Math.max(0,Math.min(r[2],b[2])-Math.max(r[0],b[0]))*
      Math.max(0,Math.min(r[3],b[3])-Math.max(r[1],b[1]));
    const ptSeg=(p,a,b)=>{
      const dx=b[0]-a[0],dy=b[1]-a[1],t=Math.max(0,Math.min(1,((p[0]-a[0])*dx+(p[1]-a[1])*dy)/(dx*dx+dy*dy||1)));
      return Math.hypot(p[0]-a[0]-t*dx,p[1]-a[1]-t*dy);
    };
    const crosses=(a,b,r)=>{
      let t0=0,t1=1;const dx=b[0]-a[0],dy=b[1]-a[1];
      for(const [p,q] of [[-dx,a[0]-r[0]],[dx,r[2]-a[0]],[-dy,a[1]-r[1]],[dy,r[3]-a[1]]]){
        if(!p){if(q<0)return false;continue;}
        const t=q/p; if(p<0)t0=Math.max(t0,t); else t1=Math.min(t1,t); if(t0>t1)return false;
      }
      return true;
    };
    const segRect=(a,b,r)=>crosses(a,b,r)?0:Math.min(...[[r[0],r[1]],[r[2],r[1]],[r[0],r[3]],[r[2],r[3]]].map(p=>ptSeg(p,a,b)),
      ...[a,b].map(p=>Math.hypot(Math.max(r[0]-p[0],0,p[0]-r[2]),Math.max(r[1]-p[1],0,p[1]-r[3]))));
    const onArrow=(r,ignore)=>exitArrows.some(a=>a!==ignore&&overlaps(r,a.bounds)&&a.caps.some(c=>segRect(c.a,c.b,r)<c.r));
    const onArrowHead=r=>exitArrows.some(a=>overlaps(r,a.head.bounds)&&segRect(a.head.a,a.head.b,r)<a.head.r);
    function free(x,y,ww,hh,ignore,headsOnly=false) {
      const r=[x-ww/2-3,y-hh/2-2,x+ww/2+3,y+hh/2+2];
      return !(r[0]<3 || r[1]<4 || r[2]>w-3 || r[3]>h-4 || used.some(b=>overlaps(r,b)) ||
        (headsOnly?onArrowHead(r):onArrow(r,ignore)));
    }
    function available(x,y,ww,hh,ignore,headsOnly=false) {
      if(!free(x,y,ww,hh,ignore,headsOnly)) return false;
      const r=[x-ww/2-3,y-hh/2-2,x+ww/2+3,y+hh/2+2];
      used.push(r);return true;
    }
    const bounds=svg.getBoundingClientRect();
    for (const id of ["tools","scale","north","browse"]) {
      const el=$(id),b=el.getBoundingClientRect();
      if(el.hidden || getComputedStyle(el).display==="none" || !b.width || !b.height) continue;
      const box=[b.left-bounds.left-4,b.top-bounds.top-4,b.right-bounds.left+4,b.bottom-bounds.top+4];
      controlBoxes.push(box); used.push(box);
    }
    const header=document.querySelector(".map-heading").getBoundingClientRect();
    if(header.width) used.push([0,0,header.right-bounds.left+3,header.bottom-bounds.top+3]);
    const picked=selection?.stop, chosenRoutes=chosen();
    const selectedNumbers=selection?.routes ? selection.routes : picked ? selection.local : [];
    // Each selected route shown in one direction has arrows along it.
    const selectedDirs=hover ? [] : [...chosenRoutes].map(chosenDirection).filter(Boolean);
    const arrows=line=>detail ? line.arrows : line.overviewArrows;
    for (const dir of selectedDirs) for (const [x,y,angle] of arrows(dir)) {
      const [sx,sy]=pagePoint(x,y);
      if(sx<0||sx>w||sy<0||sy>h) continue;
      frag.append(makeSvg("path",{d:"M-3,-3 2,0 -3,3",transform:`translate(${sx} ${sy}) rotate(${angle})`,
        fill:"none",stroke:"var(--cp-text)","stroke-width":1.4}));
    }
    const selectedStop=picked?{...D.stops[picked],kind:"selected",stop:picked}:null;
    // Screen cells the drawn lines pass through, so a badge or landmark can stand clear of them.
    const CELL=6, cols=Math.ceil(w/CELL)+1, rows=Math.ceil(h/CELL)+1;
    const cells=new Uint8Array(cols*rows), outsideInk=new Set();
    const mark=(x,y)=>{
      const i=Math.floor(x/CELL),j=Math.floor(y/CELL);
      if(i>=0 && i<cols && j>=0 && j<rows) cells[j*cols+i]=1;
      else outsideInk.add(i+","+j);
    };
    for(const t of trips) for(const pts of [...(t.layers[detail?0:1].lines||[]),...Object.values(t.layers[detail?0:1].out||{})]) {
      if(!pts) continue;
      let prev=null;
      for(const p of pts) {
        const q=pagePoint(p[0],p[1]);
        if(prev && !((prev[0]<0&&q[0]<0)||(prev[0]>w&&q[0]>w)||(prev[1]<0&&q[1]<0)||(prev[1]>h&&q[1]>h))) {
          const n=Math.ceil(Math.hypot(q[0]-prev[0],q[1]-prev[1])/(CELL/2));
          for(let k=0;k<=n;k++) mark(prev[0]+(q[0]-prev[0])*k/n,prev[1]+(q[1]-prev[1])*k/n);
        }
        prev=q;
      }
    }
    const stride=cols+1, integral=new Uint32Array((rows+1)*stride);
    for(let j=0;j<rows;j++) {
      let sum=0;
      for(let i=0;i<cols;i++) {
        sum+=cells[j*cols+i];
        integral[(j+1)*stride+i+1]=integral[j*stride+i+1]+sum;
      }
    }
    function ink(x,y,ww,hh) {
      const x0=Math.floor((x-ww/2)/CELL),x1=Math.floor((x+ww/2)/CELL);
      const y0=Math.floor((y-hh/2)/CELL),y1=Math.floor((y+hh/2)/CELL);
      const a=Math.max(0,x0),b=Math.min(cols-1,x1),c=Math.max(0,y0),d=Math.min(rows-1,y1);
      let hits=0;
      if(a<=b && c<=d) hits=integral[(d+1)*stride+b+1]-integral[c*stride+b+1]-
        integral[(d+1)*stride+a]+integral[c*stride+a];
      if(x0<0 || y0<0 || x1>=cols || y1>=rows)
        for(let i=x0;i<=x1;i++) for(let j=y0;j<=y1;j++)
          if(i<0 || i>=cols || j<0 || j>=rows) hits+=outsideInk.has(i+","+j);
      return hits;
    }
    // A terminus, as on the official city maps: the place its routes' headsigns name, over the
    // numbers of the routes ending there, beside the stop and as clear of the lines as it can be.
    const badges=[], labelScale=w<350 && h<550 ? (h<400?.72:.75) : w<400 && h<550 ? .85 : 1,
      exitLabelScale=compactLabels&&w>=350&&w<450?.9:labelScale;
    function terminusSpec(l) {
      const routes=(selection?.routes || picked ? l.routes.filter(n=>selectedNumbers.includes(n)) : selection ? [] : l.routes)
        .filter(n=>!routeHidden(n));
      if(!routes.length) return;
      const [px,py]=pagePoint(l.x,l.y);
      if(px<-80||py<-80||px>w+80||py>h+80) return;
      const compactBadge=compactLabels&&w>=450, nameSize=compactBadge?10:12, pitch=compactBadge?14:17,
        routeRadius=compactBadge?6.2:7.8, routeSize=compactBadge?7:9;
      const english=compactLabels?"":l.en||"", tw=Math.max(textWidth(l.he,nameSize,700),textWidth(english,10,600))+12,
        th=english?28:compactBadge?15:18;
      const per=Math.min(routes.length,Math.max(4,Math.ceil(Math.sqrt(2*routes.length)))), rows=Math.ceil(routes.length/per);
      const bw=Math.max(tw,per*pitch), bh=th+3+rows*pitch;
      return {l,routes,px,py,english,tw,th,per,pitch,routeRadius,routeSize,nameSize,bw,bh};
    }
    function terminusBadge(spec, layer) {
      const {l,routes,px,py,english,tw,th,per,pitch,routeRadius,routeSize,nameSize,bw,bh,scale,x,y}=spec;
      const top=-bh/(2*scale), g=makeSvg("g",{transform:`translate(${x} ${y}) scale(${scale})`,"data-kind":"terminus"});
      const name=makeSvg("g",{"data-stop":l.stop,class:"terminus-name"});
      name.append(makeSvg("rect",{x:-tw/2,y:top,width:tw,height:th,rx:5}),
        makeSvg("text",{y:top+nameSize+1,"font-size":nameSize,"font-weight":700,direction:"rtl","text-anchor":"middle"},l.he));
      if(english) name.append(makeSvg("text",{y:top+24.5,"font-size":10,"font-weight":600,"text-anchor":"middle",class:"sub"},english));
      nameHitBoxes.push([x-tw*scale/2,y+top*scale,x+tw*scale/2,y+(top+th)*scale]);
      g.append(name);
      routes.forEach((n,i)=>{
        const row=Math.floor(i/per), inRow=Math.min(per,routes.length-row*per);
        const cx=(i%per-(inRow-1)/2)*pitch, cy=top+th+3+row*pitch+pitch/2;
        const hitRadius=routeRadius*scale+1, hitX=x+cx*scale, hitY=y+cy*scale;
        routeHitBoxes.push([hitX-hitRadius,hitY-hitRadius,hitX+hitRadius,hitY+hitRadius]);
        g.append(svgBullet(n,cx,cy,routeRadius,n.length>2?routeSize-.8:routeSize));
      });
      const ex=Math.max(x-bw/2,Math.min(x+bw/2,px)), ey=Math.max(y-bh/2,Math.min(y+bh/2,py));
      layer.append(makeSvg("line",{x1:px,y1:py,x2:ex,y2:ey,class:"terminus-leader"}),g);
      badges.push([l.he,px,py]);
    }
    // Landmarks a rider finds the way by, drawn as small symbols, as on the official city maps.
    function landmark(l) {
      if(!detail && !l.major) return;
      const [px,py]=pagePoint(l.x,l.y);
      if(px<-10||py<-10||px>w+10||py>h+10) return;
      for(const [dx,dy] of [[0,0],[0,-15],[0,15],[15,0],[-15,0]]) {
        const x=px+dx,y=py+dy;
        if(ink(x,y,14,14) || !available(x,y,14,14)) continue;
        const [fill,stroke]=ICONS[l.icon].d, g=makeSvg("g",{transform:`translate(${x} ${y})`,"data-kind":"landmark"});
        g.append(makeSvg("rect",{x:-7,y:-7,width:14,height:14,rx:3,class:"landmark-box"}),makeSvg("path",{d:fill,class:"landmark-icon"}));
        if(stroke) g.append(makeSvg("path",{d:stroke,class:"landmark-stroke"}));
        const title=makeSvg("title",{});title.textContent=[l.he,l.en].filter(Boolean).join(" · ");g.append(title);
        frag.append(g);
        // Named where there is room at close range, and for the major ones.
        if(l.major || s>=.42) {
          const ww=textWidth(l.he,10,600)+6;
          for(const side of [1,-1]) {
            const tx=x+side*(7+3+ww/2);
            if(!available(tx,y,ww,13)) continue;
            frag.append(makeSvg("text",{x:tx,y:y+3.5,"font-size":10,"font-weight":600,"text-anchor":"middle",direction:"rtl",class:"landmark-name"},l.he));
            break;
          }
        }
        return;
      }
    }
    function place(l) {
      const [px,py]=pagePoint(l.x,l.y), type=l.kind;
      const active=l===selectedStop;
      if(px<-22||py<-22||px>w+22||py>h+22) return;
      if(!active && ((type==="place" && !l.major && s<.135) ||
          (type==="street" && s<(l.major?.24:.41)) || (type==="terminal" && s<.20) ||
          (type==="junction" && s<.48))) return;
      if(l.stop && l!==selectedStop && (l.stop===picked || stopHidden(l.stop) || (selectedNumbers.length &&
          !selectedNumbers.some(n=>D.stops[l.stop].routes.includes(n))))) return;
      const bare=t=>t.replace(/["'״׳]/g,"");
      if(type==="place" && badges.some(([n,bx,by])=>(bare(l.he).includes(bare(n))||bare(n).includes(bare(l.he))) && Math.hypot(px-bx,py-by)<300)) return;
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
    // A route leaving the city runs on, pale, and dashed as its line is where it is limited service,
    // along the road it takes until it leaves the map, and ends there in an arrowhead named for where
    // its buses go. Routes on one road out share it as they share a street in the city, and part
    // where their roads do; routes leaving the map together share one arrowhead, striped like their
    // lines, with a name for each place they go. Every arrowhead is reserved before any name is
    // placed, so no name sits on one; the returned function places the names.
    function exitArrow(group) {
      // The trips an arrow stands for: those on the map, of the chosen routes and directions if any.
      // Each place is named only for those, and only with their routes.
      const counted=id=>{
        const n=routeOf.get(id), trip=selection?.trips?.[n];
        return !lineHidden(n,id) && (!chosenRoutes.size || (chosenRoutes.has(n) && (!trip || trip===id)));
      };
      const shown=group.filter(l=>l.trips.some(([id])=>counted(id)) &&
        (!selection || l.he===selection.destination || chosenRoutes.size));
      if(!shown.length) return;
      // A road only buses coming in take points in, its names saying where they come from.
      const inbound=l=>l.trips.every(([id,end])=>end==="from" || !counted(id));
      const arriving=shown.every(inbound);
      const spec=graphs[detail?"detail":"overview"].spec, level=detail?0:1;
      const width=Math.max(2,spec.stroke*s), pitch=Math.max(width+1,spec.pitch*s);
      const unit=v=>{const n=Math.hypot(...v)||1;return [v[0]/n,v[1]/n];};
      const oldTangent=pts=>{
        const E=pts.at(-1);let k=pts.length-2;
        while(k>0 && Math.hypot(pts[k][0]-E[0],pts[k][1]-E[1])<Math.max(30,6*width)) k--;
        return unit([E[0]-pts[k][0],E[1]-pts[k][1]]);
      };
      // Each colour's lane where its road leaves the map, heading the way it runs over its last stretch.
      const lanes=new Map();
      for(const l of shown) for(const [id,end] of l.trips){
        const t=tripById.get(id), P=t?.layers[level].out?.[end];
        if(!P || P.length<2 || !counted(id)) continue;
        const pts=P.map(p=>pagePoint(...p)), E=pts.at(-1);
        const lane=lanes.get(t.group) || {group:t.group,E,T:exitTangent(pts),oldT:oldTangent(pts),pts,routes:new Set()};
        lane.routes.add(t.route); lanes.set(t.group,lane);
      }
      const seen=([x,y],m=0)=>x>=-m&&y>=-m&&x<=w+m&&y<=h+m;
      if(!lanes.size || ![...lanes.values()].some(lane=>lane.pts.some(p=>seen(p,40)))) return;
      const stripes=[...lanes.values()];
      const C=[0,1].map(i=>stripes.reduce((sum,lane)=>sum+lane.E[i],0)/stripes.length);
      const preferred=unit([0,1].map(i=>stripes.reduce((sum,lane)=>sum+lane.T[i],0)));
      const fallback=unit([0,1].map(i=>stripes.reduce((sum,lane)=>sum+lane.oldT[i],0)));
      const half=(stripes.length-1)/2*pitch+width/2, wing=half+Math.max(compactLabels?1:3,width/2),
        head=Math.max(compactLabels?7:10,1.6*wing);
      const alternatives=stripes.flatMap(lane=>[lane.T,lane.oldT]);
      const {tail,direction,points}=chooseExitPlacement(C,preferred,fallback,head,wing,arriving,
        exitArrows.map(a=>a.points),alternatives);
      const [ux,uy]=direction, normal=[-uy,ux];
      // The stripes keep their places across the bundle, a lane apart.
      stripes.sort((p,q)=>((p.E[0]-C[0])*normal[0]+(p.E[1]-C[1])*normal[1])-((q.E[0]-C[0])*normal[0]+(q.E[1]-C[1])*normal[1]));
      stripes.forEach((lane,i)=>lane.o=(i-(stripes.length-1)/2)*pitch);
      const arrow={caps:[]};
      arrow.points=points;
      const pad=wing+2, shaft={a:[tail[0]-ux*head,tail[1]-uy*head],b:tail,r:pad};
      arrow.head={...shaft,r:Math.max(pad,8)};
      const {a,b,r}=arrow.head;
      arrow.head.bounds=[Math.min(a[0],b[0])-r,Math.min(a[1],b[1])-r,Math.max(a[0],b[0])+r,Math.max(a[1],b[1])+r];
      // The last stretch of each road is reserved too, where a name would otherwise go.
      for(const lane of stripes){
        let run=0;
        for(let i=lane.pts.length-1;i>0&&run<160;i--){
          arrow.caps.push({a:lane.pts[i-1],b:lane.pts[i],r:width/2+2});
          run+=Math.hypot(lane.pts[i][0]-lane.pts[i-1][0],lane.pts[i][1]-lane.pts[i-1][1]);
        }
      }
      arrow.caps.push(shaft);
      // Where the road's end is beyond the view, its names go where it leaves the view.
      const lead=stripes[Math.floor(stripes.length/2)].pts, m=12;
      const inside=p=>p[0]>=m&&p[1]>=m&&p[0]<=w-m&&p[1]<=h-m;
      arrow.tip=tail;
      arrow.edge=!inside(arrow.tip);
      if(arrow.edge){
        let k=lead.length-1; while(k>0&&!inside(lead[k])) k--;
        arrow.at=inside(lead[k])?lead[k]:[Math.min(w-m,Math.max(m,arrow.tip[0])),Math.min(h-m,Math.max(m,arrow.tip[1]))];
      } else arrow.at=arrow.tip;
      arrow.mid=[(tail[0]+arrow.at[0])/2,(tail[1]+arrow.at[1])/2];
      const xs=arrow.caps.flatMap(c=>[c.a[0]-c.r,c.b[0]-c.r,c.a[0]+c.r,c.b[0]+c.r]), ys=arrow.caps.flatMap(c=>[c.a[1]-c.r,c.b[1]-c.r,c.a[1]+c.r,c.b[1]+c.r]);
      arrow.bounds=[Math.min(...xs),Math.min(...ys),Math.max(...xs),Math.max(...ys)];
      const clearOf=([sx,sy],rx,ry=rx)=>{
        const [wx,wy]=mapPoint(sx,sy), step=Math.max(2,Math.min(10,(city?.c||50)*s/2));
        for(let dx=-rx;dx<=rx+.01;dx+=Math.min(step,rx||step)) for(let dy=-ry;dy<=ry+.01;dy+=Math.min(step,ry||step))
          if(inCity(wx+dx/s,wy+dy/s)) return false;
        return true;
      };
      arrow.out=clearOf(tail,wing+4);
      exitArrows.push(arrow);
      const destination=exitDestination(shown);
      const g=makeSvg("g",{"data-kind":"exit",...(destination?{"data-destination":destination}:{})});
      return ()=>{
        const names=[];
        // A place is named once where its roads in and out leave the map near each other; the
        // arrowheads say which way each runs. At overview, once for the whole map each way.
        for(const l of shown){
          const active=l.he===selection?.destination || l.routes.some(n=>chosenRoutes.has(n));
          const key=`exit/${l.he}`, way=`${key}/${inbound(l)?"in":"out"}`;
          // The name is shown once; a nearby arrow keeps just its own routes' numbers.
          if(named.get(key)?.some(([x,y])=>Math.hypot(arrow.tip[0]-x,arrow.tip[1]-y)<220)) {
            names.push(...placeName(l,exitLabelScale,true)); continue;
          }
          if(!detail && !active && named.has(way)) continue;
          if(!named.has(key)) named.set(key,[]);
          named.get(key).push(arrow.tip); named.set(way,[]);
          names.push(...placeName(l));
        }
        const {tip}=arrow, butt=[tip[0]-ux*(head-.5),tip[1]-uy*(head-.5)];
        const at=(p,o)=>`${(p[0]+o*normal[0]).toFixed(1)},${(p[1]+o*normal[1]).toFixed(1)}`;
        const point=arrow.points;
        const hit=destination&&makeSvg("path",{d:`M${shaft.a.join(",")} L${tip.join(",")}`,class:"exit-hit",
          "data-destination":destination,"stroke-width":Math.max(16,2*wing+6)});
        g.append(makeSvg("path",{d:`M${point.map(p=>p.join(",")).join(" ")}Z`,class:"exit-halo","stroke-width":3}));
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
          const part=clip(clip(point,p=>offsetOf(p)-lo),p=>hi-offsetOf(p));
          stripe.append(makeSvg("path",{d:`M${lane.E.map(v=>v.toFixed(1)).join(",")} L${at(arriving?tail:butt,lane.o)}`,
            class:"exit-lane","stroke-width":width}));
          if(part.length>2) stripe.append(makeSvg("path",{d:`M${part.map(p=>p.map(v=>v.toFixed(1)).join(",")).join(" ")}Z`,class:"exit-head"}));
          g.append(stripe);
        });
        g.append(...names);
        exitGroups.push([g,stripes.some(lane=>lane.routes.has(hover)),
          Math.max(...stripes.flatMap(lane=>[...lane.routes].map(n=>rank.get(n)??-1))),hit]);
      };
      function placeName(l,scale=exitLabelScale,numbersOnly=false){        // Beside the name, as on a terminus badge, the numbers of the routes going there, in a column
        // no taller than the name, so crowded names keep their height.
        const routes=l.routes.filter(n=>l.trips.some(([id])=>routeOf.get(id)===n && counted(id)));
        // The arrowhead says which way buses run; only a place buses just come from, sharing an
        // arrow pointing out, is named as where they come from.
        const from=!arriving && inbound(l);
        // A number-only label next to the place's name keeps "from" where its arrow points the other way.
        const he=numbersOnly?(from?"מ־":""):from?`מ${l.he}`:l.he,
          en=!compactLabels&&(numbersOnly?from:l.en)?(numbersOnly?"from":`${from?"from ":""}${l.en}`):"",
          size=compactLabels?9:12, subsize=size-2, textH=en?size+subsize+6:size+5;
        const rows=routes.length?Math.min(routes.length,Math.max(1,Math.floor(textH/17))):0, cols=routes.length?Math.ceil(routes.length/rows):0;
        const tw=Math.max(textWidth(he,size,700),textWidth(en,subsize,500))+6;
        const width=tw+(cols?2+cols*17:0), height=Math.max(textH,rows*17);
        const ww=width*scale, hh=height*scale;
        const tx=width/2-tw/2;
        const textLines=[makeSvg("text",{x:tx,y:en?-1:size/3,"font-size":size,"font-weight":700,direction:"rtl"},he)];
        if(en) textLines.push(makeSvg("text",{x:tx,y:subsize+1,"font-size":subsize,"font-weight":500,class:"sub"},en));
        const textBounds=measureTextBounds(textLines);
        const toEdge=Math.min(Math.abs(ux)>.01?(ww/2+7)/Math.abs(ux):Infinity,Math.abs(uy)>.01?(hh/2+6)/Math.abs(uy):Infinity)+1;
        const clamp=([sx,sy])=>[Math.min(w-ww/2-6,Math.max(ww/2+6,sx)),Math.min(h-hh/2-6,Math.max(hh/2+6,sy))];
        // Beyond the arrowhead first, stepping sideways, then beside the arrow, as where it points off
        // the map. Sideways is the side the arrow leans towards or, when another arrow ends close
        // by, the side away from it, so each name stays with its own arrow.
        const beside=Math.abs(uy)*ww/2+Math.abs(ux)*hh/2+8, along=Math.abs(ux)*ww+Math.abs(uy)*hh+4;
        const dist=a=>Math.hypot(a.mid[0]-arrow.mid[0],a.mid[1]-arrow.mid[1]);
        const near=exitArrows.filter(a=>a!==arrow&&dist(a)<60).sort((a,b)=>dist(a)-dist(b))[0]?.mid;
        const lean=(Math.abs(uy)>=Math.abs(ux)?Math.sign(-ux*uy):Math.sign(ux*uy))||1;
        const side=near?-Math.sign(-uy*(near[0]-arrow.mid[0])+ux*(near[1]-arrow.mid[1]))||lean:lean;
        const sided=s=>{
          const tip=arrow.at, {mid}=arrow, ahead=(a,k)=>[tip[0]+ux*(toEdge+a)-uy*k*(hh+3),tip[1]+uy*(toEdge+a)+ux*k*(hh+3)];
          const b=[mid[0]-uy*s*beside,mid[1]+ux*s*beside], back=k=>[b[0]-ux*k*(hh+8),b[1]-uy*k*(hh+8)];
          return [ahead(0,s),b,back(1),ahead(0,2*s),ahead(along,s),ahead(along,2*s),ahead(0,3*s),back(2)].map(clamp);
        };
        const spots=()=>{
          const tip=arrow.at, ahead=a=>[tip[0]+ux*(toEdge+a),tip[1]+uy*(toEdge+a)];
          return [clamp(ahead(0)),...sided(side),clamp(ahead(along)),...sided(-side)];
        };
        // A name sits about as near its own arrowhead as any other, so it can't be read as another's.
        const reach=(t,[sx,sy])=>Math.hypot(Math.max(Math.abs(t[0]-sx)-ww/2,0),Math.max(Math.abs(t[1]-sy)-hh/2,0));
        const mine=s=>exitArrows.every(a=>a===arrow||reach(a.at,s)>=.85*reach(arrow.at,s));
        let x,y;
        const boxAt=(x,y)=>[x-ww/2-3,y-hh/2-2,x+ww/2+3,y+hh/2+2];
        const nameBoxAt=(cx,cy)=>{
          const margin=2*scale;
          return [cx+textBounds[0]*scale-margin,cy+textBounds[1]*scale-margin,
            cx+textBounds[2]*scale+margin,cy+textBounds[3]*scale+margin];
        };
        const routePositions=(cx,cy)=>routes.map((_,i)=>{
          const col=Math.floor(i/rows), row=i%rows, inCol=Math.min(rows,routes.length-col*rows);
          return [cx+(-width/2+(cols-col-.5)*17)*scale,
            cy+(row-(inCol-1)/2)*17*scale];
        });
        const routeBoxesAt=(cx,cy)=>{
          const radius=7.8*scale+1;
          return routePositions(cx,cy).map(([bx,by])=>[bx-radius,by-radius,bx+radius,by+radius]);
        };
        const hitBoxesAt=(cx,cy)=>[nameBoxAt(cx,cy),...routeBoxesAt(cx,cy)];
        const routeHitsClear=(cx,cy)=>{
          return hitBoxesAt(cx,cy).every(box=>!routeHitBoxes.some(b=>overlaps(box,b))&&
            !nameHitBoxes.some(b=>overlaps(box,b)));
        };
        // Spots by the arrowhead keep their order of preference; farther ones go nearest first.
        const far=s=>reach(arrow.at,s)>24;
        const close=limit=>{
          // Outside the city too, where the arrow reaches it.
          const fits=spots().filter(s=>reach(arrow.at,s)<=limit&&mine(s)&&routeHitsClear(...s)&&
            (!arrow.out||arrow.edge||clearOf(s,ww/2,hh/2)))
            .sort((a,b)=>far(a)-far(b)||(far(a)?reach(arrow.at,a)-reach(arrow.at,b):0));
          // Clear of the lines if it can be, then anywhere free.
          return fits.find(s=>!ink(s[0],s[1],ww,hh)&&available(s[0],s[1],ww,hh)) || fits.find(s=>available(s[0],s[1],ww,hh)) || [];
        };
        [x,y]=close(24);
        if(x===undefined) [x,y]=close(Infinity);
        if(x===undefined){
          // Search the remaining screen, preferring the arrow's side, clear ground and proximity.
          const out=s=>!arrow.out||arrow.edge||clearOf(s,ww/2,hh/2);
          const priority=(x,y)=>{
            const s=[x,y], own=mine(s);
            const clear=!ink(x,y,ww,hh);
            const base=(own ? clear?0:1 : clear?2:3)+(out(s)?0:4);
            const r=boxAt(x,y), overlap=used.reduce((sum,b)=>sum+overlapArea(r,b),0);
            return overlap*100+base;
          };
          const distance=(x,y)=>reach(arrow.at,[x,y]);
          const relaxedFree=(x,y)=>{
            const r=boxAt(x,y);
            return r[0]>=3 && r[1]>=4 && r[2]<=w-3 && r[3]<=h-4 &&
              hitBoxesAt(x,y).every(box=>!controlBoxes.some(b=>overlaps(box,b))&&!onArrowHead(box)) &&
              routeHitsClear(x,y);
          };
          const canPlace=(x,y)=>free(x,y,ww,hh,undefined,true)&&routeHitsClear(x,y);
          let found=openLabelPosition([ww,hh],[w,h],distance,canPlace,priority,arrow.at);
          if(!found) found=openLabelPosition([ww,hh],[w,h],distance,canPlace,priority,arrow.at,Math.hypot(w,h));
          if(!found) found=openLabelPosition([ww,hh],[w,h],distance,relaxedFree,priority,arrow.at,Math.hypot(w,h));
          if(!found) found=openLabelPosition([ww,hh],[w,h],distance,relaxedFree,priority,arrow.at,
            Math.hypot(w,h),w<480?3:6);
          if(found){
            [x,y]=found;
            if(!available(x,y,ww,hh,undefined,true)) used.push(boxAt(x,y));
          }
        }
        if(x===undefined&&scale>.54) return placeName(l,Math.max(.54,scale*.8),numbersOnly);
        if(x===undefined){
          // With no free spot, the name goes where it covers least, above all no arrow, weighing
          // heavily how much nearer it would sit to another arrowhead than to its own.
          const cover=([sx,sy],b)=>Math.max(0,Math.min(sx+ww/2,b[2])-Math.max(sx-ww/2,b[0]))*
            Math.max(0,Math.min(sy+hh/2,b[3])-Math.max(sy-hh/2,b[1]));
          const overlap=s=>used.reduce((sum,b)=>sum+cover(s,b),0)+
            (onArrow([s[0]-ww/2,s[1]-hh/2,s[0]+ww/2,s[1]+hh/2])?10*ww*hh:0);
          const hitOverlap=s=>{
            return hitBoxesAt(...s).reduce((sum,box)=>sum+
                nameHitBoxes.reduce((area,b)=>area+overlapArea(box,b),0)+
                routeHitBoxes.reduce((area,b)=>area+overlapArea(box,b),0),0);
          };
          const astray=s=>Math.max(0,reach(arrow.at,s)-Math.min(...exitArrows.filter(a=>a!==arrow).map(a=>reach(a.at,s))));
          const cost=s=>hitOverlap(s)*1000+overlap(s)+400*astray(s);
          const candidates=spots(), clickSafe=candidates.filter(s=>routeHitsClear(...s)),
            controlFree=(clickSafe.length?clickSafe:candidates).filter(s=>
              hitBoxesAt(...s).every(box=>!controlBoxes.some(b=>overlaps(box,b))));
          const preferred=controlFree.length?controlFree:clickSafe.length?clickSafe:candidates;
          [x,y]=preferred.reduce((best,s)=>cost(s)<cost(best)?s:best);
          used.push([x-ww/2-3,y-hh/2-2,x+ww/2+3,y+hh/2+2]);
        }
        nameHitBoxes.push(nameBoxAt(x,y));
        routeHitBoxes.push(...routeBoxesAt(x,y));
        const parts=[];
        const text=makeSvg("g",{transform:`translate(${x} ${y}) scale(${scale})`,"text-anchor":"middle",class:"exit-name","data-destination":l.he});
        // A name not touching its own arrow, or as near another arrow or arrowhead, is tied to its arrowhead.
        const gap=b=>segRect(b.caps.at(-1).a,b.tip,[x-ww/2,y-hh/2,x+ww/2,y+hh/2]);
        const anchor=arrow.at, touching=gap(arrow)<=8 && exitArrows.every(a=>a===arrow||gap(a)>1.5*gap(arrow)+4&&reach(a.at,[x,y])>1.5*reach(anchor,[x,y]));
        if(!touching && reach(anchor,[x,y])>6) parts.push(makeSvg("line",{x1:anchor[0],y1:anchor[1],x2:Math.max(x-ww/2,Math.min(x+ww/2,anchor[0])),
          y2:Math.max(y-hh/2,Math.min(y+hh/2,anchor[1])),class:"exit-leader"}));
        // Hebrew reads from the right: the name, then the numbers.
        text.append(...textLines);
        routePositions(x,y).forEach(([bx,by],i)=>{
          const n=routes[i];
          text.append(svgBullet(n,(bx-x)/scale,(by-y)/scale,7.8,n.length>2?7.4:9,
            {opacity:hover && n!==hover ? .22 : 1}));
        });
        parts.push(text);
        return parts;
      }
    }
    if (selectedStop) {
      const [cx,cy]=pagePoint(selectedStop.x,selectedStop.y);
      const onRoute=nearestServingLine(picked,detail);
      if(onRoute){
        const [x,y]=pagePoint(...onRoute);
        if(Math.hypot(cx-x,cy-y)>6) frag.append(makeSvg("line",{x1:cx,y1:cy,x2:x,y2:y,
          stroke:"var(--cp-accent)","stroke-width":1.5,"stroke-dasharray":"2 2"}));
      }
      frag.append(makeSvg("circle",{cx,cy,r:5,fill:"none",stroke:"var(--cp-accent)","stroke-width":2}));
      place(selectedStop);
    }
    const exitGroups=[], ends=new Map();
    for(const l of D.labels) if(l.kind==="exit"){ if(!ends.has(l.vertex)) ends.set(l.vertex,[]); ends.get(l.vertex).push(l); }
    const exitNames=[...ends.values()].map(exitArrow).filter(Boolean), terminusLayer=document.createDocumentFragment();
    const terminuses=D.labels.filter(l=>l.kind==="terminus").map(terminusSpec).filter(Boolean)
      .sort((a,b)=>b.bw*b.bh-a.bw*a.bh);
    const placements=layoutTermini(terminuses,[w,h],used,
      (x,y,bw,bh,box)=>ink(x,y,bw,bh)+(onArrow(box)?1000:0),onArrowHead,labelScale);
    for(const spec of placements) terminusBadge(spec,terminusLayer);
    for(const names of exitNames) names();
    // A hovered route's arrows go over all others; otherwise the one carrying the line drawn higher.
    exitGroups.sort((a,b)=>a[1]-b[1]||a[2]-b[2]);
    for(const [,,,hit] of exitGroups) if(hit) frag.append(hit);
    for(const [g] of exitGroups) frag.append(g);
    frag.append(terminusLayer);
    // At overview scale, geographic labels come first. At street scale, reserve
    // some map space for route-number bullets before placing minor street names.
    for(const l of D.labels) if(!["street","junction","exit","terminus","landmark"].includes(l.kind)) place(l);
    const shownFamilies=new Set(), overviewKey=!selection && s<.135;
    // At overview one bullet stands for each family: its first full-service route, if it has one.
    const numbers=selection ? selectedNumbers : overviewKey ?
      [...D.numbers].sort((a,b)=>limitedRoute(a)-limitedRoute(b)) : D.numbers;
    for (const n of numbers.filter(n=>!routeHidden(n))) {
      if(overviewKey && shownFamilies.has(D.family[n])) continue;
      const line=chosenDirection(n) || D.lines[n].find(l=>!lineHidden(n,l.id));
      if (!line) continue;
      const probes=[...arrows(line)].sort((a,b)=>Math.abs(a[0]-camera.x)+Math.abs(a[1]-camera.y)-Math.abs(b[0]-camera.x)-Math.abs(b[1]-camera.y));
      for (const [x,y] of probes) {
        const [sx,sy]=pagePoint(x,y), radius=selectedNumbers.length?10:8.5;
        const padding=overviewKey?18:4;
        if(!available(sx,sy,radius*2+padding,radius*2+padding)) continue;
        frag.append(svgBullet(n,sx,sy,radius,10,{opacity:hover && n!==hover ? .22 : 1}));shownFamilies.add(D.family[n]);break;
      }
    }
    for(const l of D.labels) if(l.kind==="landmark") landmark(l);
    if(detail) for(const l of D.labels) if(l.kind==="street" || l.kind==="junction") place(l);
    $("annotations").replaceChildren(frag);
  }
  function draw() {
    frame=0;
    const {s,w,h,x,y}=camera;
    if(!(w>0 && h>0 && s>0)) return;
    // Street detail starts at a fixed zoom, but never at the fitted view, which is always the overview.
    const detail=s>=Math.max(.28,camera.fit*1.3);
    svg.classList.toggle("street-level",detail);
    svg.setAttribute("viewBox",`0 0 ${w} ${h}`);
    $("world").setAttribute("transform",`translate(${w/2-x*s} ${h/2-y*s}) scale(${s})`);
    svg.style.setProperty("--key-r",`${Math.max(5,1.35/s)}px`);
    svg.style.setProperty("--hit-r",`${Math.max(8,3/s)}px`);
    $("viewlevel").textContent=(trueScale?"Actual geography · ":"")+(detail?"Street detail · individual routes":"Overview · corridor families");
    const meters=[10,20,50,100,200,500,1000,2000].filter(v=>v*s<=82).pop() || 10;
    $("scale").firstElementChild.style.width=`${meters*s}px`;
    $("scale").firstElementChild.hidden=!trueScale;
    $("scale").lastElementChild.textContent=trueScale?`≈ ${meters>=1000?meters/1000+" km":meters+" m"}`:"לא לפי קנה מידה · Not to scale";
    // Where placing the labels is slow, as with many places beyond the city shown, a pan moves the
    // labels already placed and places them afresh once it stops.
    // Anything else changing them (the selection, visibility, hover or layout) places them afresh.
    const key=`${s}|${w}|${h}|${detail}`, layer=$("annotations");
    if(slowLabels && labelsAt?.key===key && !relabel && !labelsDirty) {
      clearTimeout(settle);
      if(x===labelsAt.x && y===labelsAt.y) layer.removeAttribute("transform");
      else {
        layer.setAttribute("transform",`translate(${(labelsAt.x-x)*s} ${(labelsAt.y-y)*s})`);
        settle=setTimeout(()=>{relabel=true;schedule();},150);
      }
    } else {
      relabel=false; labelsDirty=false; clearTimeout(settle);
      const t0=performance.now();
      annotations(detail);
      slowLabels=performance.now()-t0>40; labelsAt={x,y,key}; layer.removeAttribute("transform");
    }
    drawYou();
  }
  let slowLabels=false, labelsAt=null, relabel=false, settle=0;
  new ResizeObserver(()=>{
    const {width:w,height:h}=svg.getBoundingClientRect();
    if(!w||!h) return;
    $("map-panel").inert = phone() && guide.dataset.sheet === "full";
    const oldFit=camera.fit;
    const wasFit=!oldFit || camera.s===oldFit;
    camera.w=w; camera.h=h; camera.fit=fitScale();
    if(wasFit) fit();
    else {camera.s=camera.s/oldFit*camera.fit;panLimit();schedule();}
  }).observe(svg);
  function pointer(e) {const r=svg.getBoundingClientRect();return [e.clientX-r.left,e.clientY-r.top];}
  // Hovering a line names the street under the pointer and the routes on that colour's line there.
  const tip=create("div"); tip.id="tip"; tip.hidden=true; tip.setAttribute("role","tooltip"); $("map-panel").append(tip);
  for(const p of allPaths){const t=p.querySelector("title"); if(t){p.setAttribute("aria-label",t.textContent);t.remove();}}
  function lineTip(e,p){
    const el=e.target.closest?.("#overview path[data-trip],#detail path[data-trip]"), t=el&&tripById.get(el.dataset.trip);
    if(!t){tip.hidden=true;return;}
    const [wx,wy]=mapPoint(...p);
    let best=Infinity,edge=-1,seg=-1;
    for(const [i] of t.steps){
      const pts=network[i].at||[];
      for(let k=1;k<pts.length;k++){
        const [a,b]=pts[k-1],[c,d]=pts[k],dx=c-a,dy=d-b;
        const u=Math.max(0,Math.min(1,((wx-a)*dx+(wy-b)*dy)/(dx*dx+dy*dy||1)));
        const dist=Math.hypot(wx-a-u*dx,wy-b-u*dy);
        if(dist<best){best=dist;edge=i;seg=k-1;}
      }
    }
    const street=edge>=0 && D.streets?.names[network[edge].streets[seg]];
    const routes=D.numbers.filter(n=>trips.some(o=>o.route===n&&o.group===t.group&&o.steps.some(([i])=>i===edge)));
    tip.replaceChildren();
    if(street){
      const name=create("strong",street[0]); name.dir="rtl"; tip.append(name);
      if(street[1]&&street[1]!==street[0]) tip.append(create("small",street[1]));
    }
    const chips=create("div",undefined,"chips");
    for(const n of routes.length?routes:[t.route]){
      const b=create("span",n,"bullet f"+D.family[n]+(limitedRoute(n)?" limited":"")); b.style.setProperty("--ink",inks[D.family[n]]);
      chips.append(b);
    }
    tip.append(chips); tip.hidden=false;
    const {width:w,height:h}=svg.getBoundingClientRect(), tw=tip.offsetWidth, th=tip.offsetHeight;
    tip.style.left=`${p[0]+14+tw>w?p[0]-14-tw:p[0]+14}px`; tip.style.top=`${p[1]+16+th>h?p[1]-12-th:p[1]+16}px`;
  }
  svg.addEventListener("wheel",e=>{
    e.preventDefault();tip.hidden=true;if(you) you.focus=false;
    zoom(Math.exp(-Math.max(-180,Math.min(180,e.deltaY*.9))*.003),...pointer(e));
  },{passive:false});
  const pointers=new Map();let moved=false,start=null,target=null;
  svg.onpointerdown=e=>{
    if(e.button!==0)return;
    tip.hidden=true;
    const p=pointer(e);pointers.set(e.pointerId,p);
    if(pointers.size===1){start=p;target=e.target.closest("[data-stop],[data-route],[data-destination]");moved=false;}
    else moved=true;
    svg.setPointerCapture(e.pointerId);
  };
  svg.onpointermove=e=>{
    const p=pointer(e);
    if(!pointers.has(e.pointerId)){
      if(e.pointerType==="mouse") lineTip(e,p);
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
    if(moved){if(you) you.focus=false;svg.classList.add("dragging");panLimit();schedule();}
  };
  svg.onpointerleave=()=>{tip.hidden=true;if(hover){hover=null;emphasize();}};
  svg.onpointerup=e=>{
    if(!pointers.has(e.pointerId))return;
    pointers.delete(e.pointerId);
    if(!pointers.size){
      svg.classList.remove("dragging");
      if(!moved && target) {
        if(target.dataset.stop)stopAt(target.dataset.stop,false,true);
        else if(target.dataset.destination)choose({destination:target.dataset.destination});
        else pickRoute(target.dataset.route,e);
        if(phone())setDrawer(true);
        $("info").scrollIntoView({block:"nearest"});
      }
    }
  };
  svg.onpointercancel=e=>{pointers.delete(e.pointerId);moved=true;svg.classList.remove("dragging");};
  svg.onkeydown=e=>{
    if(e.key==="+" || e.key==="=")zoom(1.65);
    else if(e.key==="-")zoom(1/1.65);
    else if(e.key==="Home"){if(you) you.focus=false;fit();}
    else if(e.key==="Escape" && !(phone() && guide.dataset.sheet!=="closed"))choose(null);
    else if(e.key.startsWith("Arrow")){
      if(you) you.focus=false;
      camera.x+=({"ArrowRight":1,"ArrowLeft":-1}[e.key]||0)*80/camera.s;
      camera.y+=({"ArrowDown":1,"ArrowUp":-1}[e.key]||0)*80/camera.s;panLimit();schedule();
    }else return;
    e.preventDefault();
  };
  // The query keeps the selection after the city and style, so a reload, a shared link or going
  // back to another style shows it.
  function recall(kept) {
    const routes=kept.getAll("route").filter(n=>D.lines[n]);
    hideOthers=kept.get("hide")==="1";
    const on=ticked(kept).join();
    if(on!==[...switchedOn].join()) {
      switchedOn.clear(); for(const n of on.split(",").filter(Boolean)) switchedOn.add(n);
    }
    excluded.clear();
    for(const n of kept.getAll("exclude")) if(D.lines[n]) excluded.add(n);
    const rule=kept.get("stops")==="all"?"all":"strict";
    if(rule!==stopRule) {stopRule=rule;showStopRule();applyLayout();}
    if(routes.length) choose({routes,trips:Object.fromEntries(kept.getAll("trip").flatMap(id=>
      routes.filter(n=>D.lines[n].some(d=>d.id===id)).map(n=>[n,id])))});
    else if(D.stops[kept.get("stop")]) stopAt(kept.get("stop"),false,true);
    else if(D.destinations[kept.get("destination")]) choose({destination:kept.get("destination")});
    else if(selection) choose(null);
    visibilityChanged(); refreshSearch(); emphasize();
  }
  recall(new URLSearchParams(location.search));
  addEventListener("popstate",()=>{
    const q=new URLSearchParams(location.search), slug=q.get("city")||$("city").value;
    if(slug!==$("city").value) return location.reload();
    recallLayout(q);
    recall(q);
  });
}
