"use strict";

// Shared-edge geometry for bundled bus lines. Each edge of the line graph is rounded once
// into straight runs and circular arcs; every lane is an exact concentric offset of it, so
// routes sharing a street cannot weave. Trips are joined at junctions by tangent curves.

function simplifyLine(points, tolerance) {
  const n=points.length;
  if(n<3) return points.slice();
  const keep=new Uint8Array(n), stack=[[0,n-1]];
  keep[0]=keep[n-1]=1;
  while(stack.length) {
    const [a,b]=stack.pop(), [ax,ay]=points[a], [bx,by]=points[b];
    const dx=bx-ax, dy=by-ay, len2=dx*dx+dy*dy;
    let worst=-1, index=-1;
    for(let i=a+1;i<b;i++) {
      const [x,y]=points[i], t=len2?Math.max(0,Math.min(1,((x-ax)*dx+(y-ay)*dy)/len2)):0;
      const d=Math.hypot(x-ax-t*dx,y-ay-t*dy);
      if(d>worst) {worst=d;index=i;}
    }
    if(worst>tolerance) {keep[index]=1;stack.push([a,index],[index,b]);}
  }
  return points.filter((p,i)=>keep[i] && (i===0 || p[0]!==points[i-1][0] || p[1]!==points[i-1][1]));
}

const line=(x0,y0,x1,y1)=>({x0,y0,x1,y1,length:Math.hypot(x1-x0,y1-y0)});

// Fillet every corner of the simplified centerline with the largest radius up to `radius`
// that its two neighbouring straight runs can hold.
function roundTrack(points, tolerance, radius) {
  const P=simplifyLine(points,tolerance), n=P.length-1;
  if(n<1) return [line(...P[0],...P[0])];
  const runs=[];
  for(let i=0;i<n;i++) {
    const dx=P[i+1][0]-P[i][0], dy=P[i+1][1]-P[i][1], L=Math.hypot(dx,dy);
    runs.push({L,ux:dx/L,uy:dy/L});
  }
  const corners=[null];
  for(let i=1;i<n;i++) {
    const u=runs[i-1], w=runs[i];
    const theta=Math.acos(Math.max(-1,Math.min(1,u.ux*w.ux+u.uy*w.uy)));
    corners.push({theta,s:Math.sign(u.ux*w.uy-u.uy*w.ux)||1,want:theta<1e-3?0:radius*Math.tan(Math.min(theta,3.1)/2)});
  }
  // Neighbouring corners share a run in proportion to the setback each wants.
  const share=(run,mine,other)=>other===undefined ? .9*run.L : mine ? run.L*mine/(mine+other) : 0;
  for(let i=1;i<n;i++) {
    const c=corners[i];
    c.t=Math.min(c.want,share(runs[i-1],c.want,corners[i-1]?.want),share(runs[i],c.want,corners[i+1]?.want));
  }
  const track=[];
  let [x,y]=P[0];
  for(let i=1;i<n;i++) {
    const c=corners[i], u=runs[i-1], w=runs[i], [px,py]=P[i];
    if(!(c.t>1e-6)) continue;
    const r=c.t/Math.tan(c.theta/2), ax=px-u.ux*c.t, ay=py-u.uy*c.t;
    if(Math.hypot(ax-x,ay-y)>1e-6) track.push(line(x,y,ax,ay));
    const cx=ax-c.s*r*u.uy, cy=ay+c.s*r*u.ux;
    track.push({cx,cy,r,a0:Math.atan2(ay-cy,ax-cx),da:c.s*c.theta,length:r*c.theta,px,py,u,w});
    x=px+w.ux*c.t; y=py+w.uy*c.t;
  }
  const [ex,ey]=P[n];
  if(Math.hypot(ex-x,ey-y)>1e-6 || !track.length) track.push(line(x,y,ex,ey));
  return track;
}

const trackLength=track=>track.reduce((sum,p)=>sum+p.length,0);
const arcPoint=(p,a,r=p.r)=>[p.cx+r*Math.cos(a),p.cy+r*Math.sin(a)];

function trimTrack(track, d0, d1) {
  const end=trackLength(track)-d1, out=[];
  let pos=0;
  for(const p of track) {
    const lo=Math.max(d0,pos)-pos, hi=Math.min(end,pos+p.length)-pos;
    if(hi>lo+1e-9) {
      if(p.cx===undefined) {
        const f=t=>p.length?t/p.length:0;
        out.push(line(p.x0+f(lo)*(p.x1-p.x0),p.y0+f(lo)*(p.y1-p.y0),p.x0+f(hi)*(p.x1-p.x0),p.y0+f(hi)*(p.y1-p.y0)));
      } else {
        const s=Math.sign(p.da);
        out.push({...p,a0:p.a0+s*lo/p.r,da:s*(hi-lo)/p.r,length:hi-lo});
      }
    }
    pos+=p.length;
  }
  return out.length ? out : track.slice(0,1);
}

// Offset along the left normal. Arcs stay concentric; where an inner lane would pass the
// centre of a tight corner, the neighbouring straight lanes meet at their miter instead.
function offsetTrack(track, o) {
  const out=track.map(p=>{
    if(p.cx===undefined) {
      if(!p.length) return {...p};
      const nx=-(p.y1-p.y0)/p.length, ny=(p.x1-p.x0)/p.length;
      return line(p.x0+o*nx,p.y0+o*ny,p.x1+o*nx,p.y1+o*ny);
    }
    const r=p.r-Math.sign(p.da)*o;
    return {...p,r,length:Math.abs(p.da*r)};
  });
  for(let i=0;i<out.length;i++) {
    const p=out[i];
    if(p.cx===undefined || p.r>.5) continue;
    const before=out[i-1], after=out[i+1], s=Math.sign(p.da);
    const k=p.u ? 1+p.u.ux*p.w.ux+p.u.uy*p.w.uy : 0;
    const m=k<.2 ? arcPoint(p,p.a0+p.da/2,0) : [p.px+o*(-p.u.uy-p.w.uy)/k,p.py+o*(p.u.ux+p.w.ux)/k];
    if(before && before.cx===undefined) Object.assign(before,line(before.x0,before.y0,...m));
    if(after && after.cx===undefined) Object.assign(after,line(...m,after.x1,after.y1));
    const tangent=a=>[-s*Math.sin(a),s*Math.cos(a)];
    out[i]={...line(...m,...m),t0:tangent(p.a0),t1:tangent(p.a0+p.da)};
  }
  return out;
}

function reverseTrack(track) {
  const flip=t=>t && [-t[0],-t[1]];
  return track.slice().reverse().map(p=>p.cx===undefined ?
    Object.assign(line(p.x1,p.y1,p.x0,p.y0),p.t0?{t0:flip(p.t1),t1:flip(p.t0)}:{}) :
    {...p,a0:p.a0+p.da,da:-p.da});
}

function trackEnds(track) {
  const unit=p=>[(p.x1-p.x0)/(p.length||1),(p.y1-p.y0)/(p.length||1)];
  const start=p=>p.cx===undefined ? [[p.x0,p.y0],p.t0||unit(p)] :
    [arcPoint(p,p.a0),[-Math.sign(p.da)*Math.sin(p.a0),Math.sign(p.da)*Math.cos(p.a0)]];
  const finish=p=>p.cx===undefined ? [[p.x1,p.y1],p.t1||unit(p)] :
    [arcPoint(p,p.a0+p.da),[-Math.sign(p.da)*Math.sin(p.a0+p.da),Math.sign(p.da)*Math.cos(p.a0+p.da)]];
  const [p0,t0]=start(track[0]), [p1,t1]=finish(track.at(-1));
  return {p0,t0,p1,t1};
}

const xy=p=>`${p[0].toFixed(2)},${p[1].toFixed(2)}`;

function trackPath(track) {
  return track.map(p=>p.cx===undefined ? "L"+xy([p.x1,p.y1]) :
    `A${Math.abs(p.r).toFixed(2)},${Math.abs(p.r).toFixed(2)} 0 0,${(p.da>0)!==(p.r<0)?1:0} ${xy(arcPoint(p,p.a0+p.da))}`).join("");
}

function sampleTrack(track, step) {
  const points=[];
  for(const p of track) {
    if(p.cx===undefined) {points.push([p.x1,p.y1]);continue;}
    const n=Math.max(1,Math.ceil(p.length/step));
    for(let i=1;i<=n;i++) points.push(arcPoint(p,p.a0+p.da*i/n));
  }
  return points;
}

// Dashes for limited service are fixed to the line, not to the trip drawing it: they are centred
// on the middle of each piece of line, so trips sharing a lane dash in step whichever way they
// run, instead of filling each other's gaps. `dash` is [dash, gap]; a dash covers [a, b] of a
// piece `total` long where it falls in the part [lo, hi] a trip draws. Where the trip begins
// (`capLo`) or ends (`capHi`), the nearest dash runs on to it, so the line reaches its end.
function dashSpans(total, [on, off], lo=0, hi=total, capLo=false, capHi=false) {
  const period=on+off, spans=[];
  for(let k=Math.floor((lo-total/2-on/2)/period);;k++) {
    const a=total/2+k*period-on/2, b=a+on;
    if(a>=hi) break;
    if(Math.min(b,hi)>Math.max(a,lo)+1e-6) spans.push([Math.max(a,lo),Math.min(b,hi)]);
  }
  if(!spans.length && (capLo || capHi) && hi>lo) spans.push(capLo?[lo,Math.min(hi,lo+on)]:[Math.max(lo,hi-on),hi]);
  if(capLo && spans.length) spans[0][0]=lo;
  if(capHi && spans.length) spans.at(-1)[1]=hi;
  return spans;
}

// Where along an offset lane a point `u` along its centre track lies: the lane has the centre's
// pieces, each concentric with its own.
function laneDistance(centre, lane, u) {
  let pos=0, s=0;
  for(let i=0;i<centre.length;i++) {
    const c=centre[i], l=lane[i];
    if(u<=pos+c.length) return s+(c.length?(u-pos)/c.length:0)*l.length;
    pos+=c.length; s+=l.length;
  }
  return s;
}

function dashTrack(track, dash, lo, hi, capLo, capHi, backwards=false) {
  const total=trackLength(track), spans=dashSpans(total,dash,lo,hi,capLo,capHi);
  return (backwards?spans.reverse():spans).map(([a,b])=>{
    const piece=backwards?reverseTrack(trimTrack(track,a,total-b)):trimTrack(track,a,total-b);
    return "M"+xy(trackEnds(piece).p0)+trackPath(piece);
  }).join("");
}

// The parts [a, b] of a polyline, by distance along it, as path data.
function polylineSpans(points, spans) {
  const at=[0];
  for(let i=1;i<points.length;i++) at.push(at[i-1]+Math.hypot(points[i][0]-points[i-1][0],points[i][1]-points[i-1][1]));
  const point=s=>{
    const i=Math.max(1,at.findIndex(v=>v>=s)), f=(s-at[i-1])/((at[i]-at[i-1])||1);
    return [points[i-1][0]+f*(points[i][0]-points[i-1][0]),points[i-1][1]+f*(points[i][1]-points[i-1][1])];
  };
  return spans.map(([a,b])=>"M"+[point(a),...points.filter((_,i)=>at[i]>a&&at[i]<b),point(b)].map(xy).join("L")).join("");
}

function dashPolyline(points, dash, capLo, capHi) {
  let total=0;
  for(let i=1;i<points.length;i++) total+=Math.hypot(points[i][0]-points[i-1][0],points[i][1]-points[i-1][1]);
  return polylineSpans(points,dashSpans(total,dash,0,total,capLo,capHi));
}

// A cubic between two lane ends with the handle length of a circular arc through the same
// turn: d/3 for a straight lane shift, about 0.39d at a right angle and 2d/3 for a U-turn.
function connector(p0, t0, p3, t3) {
  const dx=p3[0]-p0[0], dy=p3[1]-p0[1], d=Math.hypot(dx,dy);
  if(d<.01) return {d:"",points:[]};
  const phi=Math.acos(Math.max(-1,Math.min(1,t0[0]*t3[0]+t0[1]*t3[1])));
  const h=d/(3*Math.cos(phi/4)**2);
  const p1=[p0[0]+t0[0]*h,p0[1]+t0[1]*h], p2=[p3[0]-t3[0]*h,p3[1]-t3[1]*h], points=[];
  for(let i=1;i<=8;i++) {
    const t=i/8, a=(1-t)**3, b=3*(1-t)**2*t, c=3*(1-t)*t*t, e=t**3;
    points.push([a*p0[0]+b*p1[0]+c*p2[0]+e*p3[0],a*p0[1]+b*p1[1]+c*p2[1]+e*p3[1]]);
  }
  return {d:`C${xy(p1)} ${xy(p2)} ${xy(p3)}`,points};
}

function arrowsAlong(points) {
  const arrows=[];
  let walked=0, total=0;
  for(let i=1;i<points.length;i++) total+=Math.hypot(points[i][0]-points[i-1][0],points[i][1]-points[i-1][1]);
  let next=Math.min(100,total/2);
  for(let i=1;i<points.length;i++) {
    const [a,b]=points[i-1], [c,d]=points[i], step=Math.hypot(c-a,d-b);
    while(step>0 && next<=walked+step) {
      const t=(next-walked)/step;
      arrows.push([a+t*(c-a),b+t*(d-b),Math.atan2(d-b,c-a)*180/Math.PI]);
      next+=420;
    }
    walked+=step;
  }
  return arrows;
}

// Lanes moving together through a junction follow one shared guide: the centreline curve
// between the two edges, offset by each lane (blending if the lane moves across the bundle).
// Every route between the same two edges thus nests in the same curve. With no room for a
// guide (a turn-back at the junction itself), the lane ends are joined directly.
function bend(from, to, start, end) {
  const dx=to.p[0]-from.p[0], dy=to.p[1]-from.p[1], d=Math.hypot(dx,dy);
  if(d<1) return connector(start,from.t,end,to.t);
  const phi=Math.acos(Math.max(-1,Math.min(1,from.t[0]*to.t[0]+from.t[1]*to.t[1])));
  const h=d/(3*Math.cos(phi/4)**2);
  const p0=from.p, p1=[p0[0]+from.t[0]*h,p0[1]+from.t[1]*h], p3=to.p, p2=[p3[0]-to.t[0]*h,p3[1]-to.t[1]*h];
  const n=Math.max(8,Math.ceil((d+h)/6)), points=[];
  for(let i=1;i<n;i++) {
    const t=i/n, s=1-t, w=t*t*(3-2*t), o=from.o+(to.o-from.o)*w;
    const x=s*s*s*p0[0]+3*s*s*t*p1[0]+3*s*t*t*p2[0]+t*t*t*p3[0];
    const y=s*s*s*p0[1]+3*s*s*t*p1[1]+3*s*t*t*p2[1]+t*t*t*p3[1];
    const vx=3*(s*s*(p1[0]-p0[0])+2*s*t*(p2[0]-p1[0])+t*t*(p3[0]-p2[0]));
    const vy=3*(s*s*(p1[1]-p0[1])+2*s*t*(p2[1]-p1[1])+t*t*(p3[1]-p2[1]));
    const v=Math.hypot(vx,vy)||1;
    points.push([x-o*vy/v,y+o*vx/v]);
  }
  points.push(end);
  return {d:points.map(p=>"L"+xy(p)).join(""),points};
}

// Join a trip's edges. `graph.edges[e]` carries its rounded `track`, `length`, lane order
// and end-node keys; `graph.nodes` maps each node to the widest incident bundle. Edges are
// trimmed back from a junction to leave room for the connecting curve, except where the bus
// turns back (more than 120°): that loop is drawn out at the junction itself rather than
// across the lanes of the lines that continue through it. With `dash`, each part's `dashed` is
// its line in dashes fixed to each edge's lane and each connecting curve (see `dashSpans`), and
// `dashed` the rest's. Steps before `city[0]` and from `city[1]` are the roads it comes in and
// leaves by, beyond the city: drawn on their own, as `before` and `after`. `pale` lists stretches
// of the city section, as [from, to] positions along the steps (step i runs from i to i+1), drawn
// on their own as `pale`: where the bus does not serve the city. Pieces of
// different kinds meet halfway round the curve between two steps, or where a stretch begins
// within a step. `d`, `points` and `runs` are the rest, the line in full; `arrows` mark the
// direction along the whole city section.
function drawTrip(graph, steps, group, dash, city=[0,steps.length], pale=[]) {
  const {spec,edges,nodes}=graph;
  const heading=([e,dir],end)=>{
    const {t0,t1}=trackEnds(edges[e].track), t=(end===1)===(dir>0)?t1:t0;
    return dir>0 ? t : [-t[0],-t[1]];
  };
  const reverses=i=>{
    if(i<0 || i>=steps.length-1) return true;
    const a=heading(steps[i],1), b=heading(steps[i+1],0);
    return a[0]*b[0]+a[1]*b[1]<-.5;
  };
  const [i0,i1]=city, cuts=pale.flat().filter(u=>u>i0 && u<i1);
  const kindAt=u=>u<i0?"before":u>i1?"after":pale.some(([a,b])=>u>a && u<b)?"pale":"dark";
  // Each step in pieces of one kind.
  const segs=steps.flatMap((_,i)=>{
    const at=[i,...cuts.filter(u=>u>i && u<i+1).sort((a,b)=>a-b),i+1];
    return at.slice(1).map((u1,k)=>({i,u0:at[k],u1,kind:kindAt((at[k]+u1)/2)}));
  });
  segs.forEach((s,k)=>{s.k=k;});
  const runs=[], line=pts=>pts.map(p=>"L"+xy(p)).join("");
  let run=null, prev=null;
  const dashed={dark:"",before:"",after:"",pale:""};
  const open=(kind,p)=>{run={kind,d:"M"+xy(p),points:[p]};runs.push(run);};
  steps.forEach(([e,dir],i)=>{
    const edge=edges[e], ends=dir>0?edge.ends:[edge.ends[1],edge.ends[0]];
    const trim=key=>Math.min(1.25*nodes.get(key)+2*spec.pitch,.4*edge.length);
    const first=reverses(i-1) ? 0 : trim(ends[0]);
    const last=reverses(i) ? 0 : trim(ends[1]);
    const offset=spec.pitch*(edge.index.get(group)-(edge.groups.length-1)/2);
    let centre=dir>0?trimTrack(edge.track,first,last):trimTrack(edge.track,last,first);
    let piece=offsetTrack(centre,offset);
    if(dir<0) {centre=reverseTrack(centre);piece=reverseTrack(piece);}
    const c=trackEnds(centre), lane=trackEnds(piece), Lc=trackLength(centre), Ll=trackLength(piece);
    // Where along the centre a position on the step lies, from the start of its trimmed track.
    const at=u=>Math.max(0,Math.min(Lc,(u-i)*edge.length-first));
    let mine=segs.filter(s=>s.i===i).map(s=>({...s,a:at(s.u0),b:at(s.u1)}));
    if(mine.length>1) mine=mine.filter(s=>s.b-s.a>1e-6).concat(mine.every(s=>s.b-s.a<=1e-6)?[mine[0]]:[]);
    const kind=mine[0].kind;
    if(!prev) open(kind,lane.p0);
    else {
      const k=bend(prev,{p:c.p0,t:c.t0,o:dir*offset},prev.end,lane.p0);
      if(kind===run.kind) {
        run.d+=k.d;run.points.push(...k.points);
        if(dash) dashed[kind]+=dashPolyline([prev.end,...k.points],dash);
      } else {
        const pts=[prev.end,...k.points], m=Math.floor(pts.length/2);
        run.d+=line(pts.slice(1,m+1));run.points.push(...pts.slice(1,m+1));
        if(dash) dashed[run.kind]+=dashPolyline(pts.slice(0,m+1),dash,false,true);
        open(kind,pts[m]);run.d+=line(pts.slice(m+1));run.points.push(...pts.slice(m+1));
        if(dash) dashed[kind]+=dashPolyline(pts.slice(m),dash,true,false);
      }
    }
    for(const s of mine) {
      const sub=mine.length>1 ? trimTrack(piece,laneDistance(centre,piece,s.a),Ll-laneDistance(centre,piece,s.b)) : piece;
      if(s.kind!==run.kind) open(s.kind,trackEnds(sub).p0);
      run.d+=trackPath(sub);run.points.push(...sampleTrack(sub,10));
      if(dash) {
        // Dashes are fixed to the edge's lane, so the piece is found along it in the edge's direction.
        const laneE=offsetTrack(edge.track,offset);
        const [lo,hi]=dir>0?[first+s.a,first+s.b]:[edge.length-first-s.b,edge.length-first-s.a];
        const starts=s.k===0 || segs[s.k-1].kind!==s.kind, stops=s.k===segs.length-1 || segs[s.k+1].kind!==s.kind;
        dashed[s.kind]+=dashTrack(laneE,dash,laneDistance(edge.track,laneE,lo),laneDistance(edge.track,laneE,hi),
          dir>0?starts:stops,dir>0?stops:starts,dir<0);
      }
    }
    prev={p:c.p1,t:c.t1,o:dir*offset,end:lane.p1};
  });
  // Each kind's runs, which a pale stretch can split, as separate polylines (`runs`) and joined.
  const part=kind=>{
    const parts=runs.filter(r=>r.kind===kind);
    return {d:parts.map(r=>r.d).join(""),points:parts.flatMap(r=>r.points),runs:parts.map(r=>r.points),dashed:dashed[kind]};
  };
  const dark=part("dark"), paleRuns=part("pale");
  // Direction arrows run along the whole city section, pale stretches too, in travel order.
  const arrows=runs.filter(r=>r.kind==="dark"||r.kind==="pale").flatMap(r=>arrowsAlong(r.points));
  return {d:dark.d,points:dark.points,runs:dark.runs,arrows,dashed:dark.dashed,
    before:part("before"),after:part("after"),pale:paleRuns};
}
// Where a view of one drawing of the network lies in another drawing of it. `from` and `to`
// hold the same landmarks, as flat x,y lists, drawn each way. The view is its centre (x,y) in
// drawn units, its scale s in pixels per unit and its size in pixels. Styles fold the plane, so
// no formula maps one drawing to another; instead each point moves as its nearest landmarks do.
// The new scale keeps the landmarks around the centre as far apart on screen as they were.
function transferView(from, to, {x, y, s, w, h}, {near=8, soft=25, spread=.35}={}) {
  const count=from.length/2;
  const move=(px,py)=>{
    const best=[];
    for(let i=0;i<count;i++) {
      const dx=from[2*i]-px, dy=from[2*i+1]-py, d=dx*dx+dy*dy;
      if(best.length<near || d<best[best.length-1][0]) {
        let at=best.length;
        while(at>0 && best[at-1][0]>d) at--;
        best.splice(at,0,[d,i]);
        if(best.length>near) best.pop();
      }
    }
    let total=0, mx=0, my=0;
    for(const [d,i] of best) {
      const weight=1/(d+soft);
      total+=weight; mx+=weight*(to[2*i]-from[2*i]); my+=weight*(to[2*i+1]-from[2*i+1]);
    }
    return total ? [px+mx/total,py+my/total] : [px,py];
  };
  const offsets=[-1,0,1].flatMap(i=>[-1,0,1].map(j=>[i*spread*w,j*spread*h]));
  const before=offsets.map(([ox,oy])=>[x+ox/s,y+oy/s]), after=before.map(p=>move(...p));
  const centre=move(x,y);
  const rms=(points,[cx,cy])=>Math.sqrt(points.reduce((sum,[px,py])=>sum+(px-cx)**2+(py-cy)**2,0)/points.length);
  const wide=rms(after,centre);
  const onScreen=Math.hypot(spread*w,spread*h)*Math.sqrt(6/9);
  return {x:centre[0], y:centre[1], s:wide>0 && isFinite(wide) ? onScreen/wide : s};
}
// A longitude and latitude on the map's undistorted plane, by the build's mesh of projected
// points; null outside the mesh, which covers the city limits and the map with a margin.
function geoToMap(geo, lon, lat) {
  if(!geo || !Number.isFinite(lon) || !Number.isFinite(lat) || !Number.isFinite(geo.step) || geo.step<=0 ||
    !Number.isInteger(geo.nx) || geo.nx<2 || !Number.isInteger(geo.ny) || geo.ny<2 ||
    !Array.isArray(geo.mesh) || geo.mesh.length<2*geo.nx*geo.ny) return null;
  const gx=(lon-geo.lon)/geo.step, gy=(lat-geo.lat)/geo.step;
  if(!(gx>-1e-9 && gy>-1e-9 && gx<geo.nx-1+1e-9 && gy<geo.ny-1+1e-9)) return null;
  const i=Math.max(0,Math.min(geo.nx-2,Math.floor(gx))), j=Math.max(0,Math.min(geo.ny-2,Math.floor(gy))), u=gx-i, v=gy-j;
  const m=geo.mesh, k=2*(j*geo.nx+i), r=k+2*geo.nx;
  const at=a=>(1-v)*((1-u)*m[k+a]+u*m[k+a+2])+v*((1-u)*m[r+a]+u*m[r+a+2]);
  return [at(0),at(1)];
}
// Whether a point is within rings given as flat [x,y,...] lists, holes included (even-odd).
function insideRings(rings, x, y) {
  let inside=false;
  for(const ring of rings) for(let a=0,b=ring.length-2;a<ring.length;b=a,a+=2) {
    const [x0,y0,x1,y1]=[ring[a],ring[a+1],ring[b],ring[b+1]];
    if((y0>y)!==(y1>y) && x<(x1-x0)*(y-y0)/(y1-y0)+x0) inside=!inside;
  }
  return inside;
}
function ringsDistance(rings, x, y) {
  let best=Infinity;
  for(const ring of rings) for(let a=0,b=ring.length-2;a<ring.length;b=a,a+=2) {
    const [ax,ay,bx,by]=[ring[b],ring[b+1],ring[a],ring[a+1]], dx=bx-ax, dy=by-ay;
    const t=Math.max(0,Math.min(1,((x-ax)*dx+(y-ay)*dy)/(dx*dx+dy*dy||1)));
    best=Math.min(best,Math.hypot(x-ax-t*dx,y-ay-t*dy));
  }
  return best;
}
if(typeof module!=="undefined" && module.exports)
  module.exports={simplifyLine,roundTrack,trimTrack,offsetTrack,reverseTrack,trackEnds,trackLength,sampleTrack,
    connector,bend,arrowsAlong,dashSpans,dashPolyline,polylineSpans,drawTrip,transferView,geoToMap,insideRings,ringsDistance};
