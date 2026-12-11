const test = require("node:test");
const assert = require("node:assert/strict");
const {roundTrack, trackLength, drawTrip, transferView} = require("../scripts/atlas/network.js");
const {terminusPosition, layoutTermini, openLabelPosition, fittedView, exitTangent, arrowheadPoints,
  chooseExitDirection, chooseExitPlacement, polygonIntersectionArea, exitDestination, exitRoutes} = require("../scripts/atlas/map.js");

test("an exit arrow is selectable only when it represents one destination", () => {
  assert.equal(exitDestination([{he:"קרית מלאכי"},{he:"קרית מלאכי"}]),"קרית מלאכי");
  assert.equal(exitDestination([{he:"קרית מלאכי"},{he:"לוזית"}]),null);
  assert.equal(exitDestination([]),null);
});

test("compact exit labels retain their destination route badges", () => {
  assert.deepEqual(exitRoutes(["33","35"],new Set()),["33","35"]);
  assert.deepEqual(exitRoutes(["33","35"],new Set(["35"])),["35"]);
});

test("a crowded terminus remains visible outside its eight neighbouring positions", () => {
  const anchor=[300,250], size=[120,50], viewport=[600,500];
  const blocked=(x,y)=>Math.abs(x-anchor[0])<150 && Math.abs(y-anchor[1])<100 ? 1 : 0;
  const [x,y]=terminusPosition(anchor,size,viewport,()=>0,blocked);
  assert.equal(blocked(x,y),0);
  assert.ok(x>=size[0]/2 && x<=viewport[0]-size[0]/2);
  assert.ok(y>=size[1]/2 && y<=viewport[1]-size[1]/2);
});

test("a crowded terminus can use a narrow gap on a phone", () => {
  const blocked=(x,y)=>Math.abs(x-144)>4 || Math.abs(y-223)>4 ? 1 : 0;
  const [x,y]=terminusPosition([160,200],[80,40],[320,440],()=>0,blocked);
  assert.equal(blocked(x,y),0);
});

test("a terminus avoids an arrowhead even when all nearby positions cover it", () => {
  const anchor=[300,250], onArrow=(x,y)=>Math.hypot(x-anchor[0],y-anchor[1])<80;
  const [x,y]=terminusPosition(anchor,[120,50],[600,500],()=>0,()=>0,onArrow);
  assert.equal(onArrow(x,y),false);
});

test("crowded termini are repacked before their badges obscure each other", () => {
  const specs=Array.from({length:3},()=>({px:120,py:45,bw:110,bh:50}));
  const placements=layoutTermini(specs,[240,90],[],()=>0,()=>false,1);
  assert.ok(placements.every(p=>p.scale<1));
  for(const [i,a] of placements.entries()) for(const b of placements.slice(i+1)) {
    assert.ok(a.box[2]<=b.box[0] || b.box[2]<=a.box[0] || a.box[3]<=b.box[1] || b.box[3]<=a.box[1]);
  }
});

test("a terminus tries a same-scale shift before shrinking", () => {
  const clear=box=>Math.abs((box[0]+box[2])/2-80)<.1&&Math.abs((box[1]+box[3])/2-30)<.1;
  const [placement]=layoutTermini([{px:100,py:50,bw:40,bh:20}],[200,100],[],()=>0,box=>!clear(box),1);
  assert.equal(placement.scale,1);
  assert.deepEqual([placement.x,placement.y],[80,30]);
});

test("a terminus badge avoids reserved map controls when space is available", () => {
  const control=[440,170,568,220];
  const [badge]=layoutTermini([{px:500,py:200,bw:100,bh:30}],[568,264],[control],()=>0,()=>false,1);
  assert.ok(badge.box[2]<=control[0] || badge.box[0]>=control[2] ||
    badge.box[3]<=control[1] || badge.box[1]>=control[3]);
});

test("a destination can use a free gap missed by nearby positions", () => {
  const free=(x,y)=>Math.abs(x-183)<=3 && Math.abs(y-213)<=3;
  const [x,y]=openLabelPosition([90,30],[375,543],(x,y)=>Math.hypot(x-183,y-213),free,()=>0,[183,213]);
  assert.equal(free(x,y),true);
});

test("a destination search checks the preferred radius without scanning the whole screen", () => {
  let scores=0;
  const found=openLabelPosition([90,30],[800,600],(x,y)=>Math.hypot(x-400,y-300),()=>true,()=>{scores++;return 1;},[400,300]);
  assert.ok(found);
  assert.ok(scores>48);
  assert.ok(scores<10000,`Scored ${scores} positions`);
});

test("a destination search on a large display generates nearby candidates lazily", () => {
  let candidates=0;
  const anchor=[3100,1750];
  const found=openLabelPosition([90,30],[3840,2160],(x,y)=>{
    candidates++; return Math.hypot(x-anchor[0],y-anchor[1]);
  },()=>true,()=>0,anchor);
  assert.ok(found);
  assert.ok(candidates<2000,`Generated ${candidates} candidates`);
});

test("a destination can use a clear position farther than the preferred radius", () => {
  const free=(x,y)=>Math.abs(x-501)<=3&&Math.abs(y-99)<=3;
  const distance=(x,y)=>Math.hypot(x-100,y-100);
  assert.equal(openLabelPosition([90,30],[800,600],distance,free,()=>0,[100,100]),undefined);
  const found=openLabelPosition([90,30],[800,600],distance,free,()=>0,[100,100],600);
  assert.ok(found);
  assert.equal(free(...found),true);
});

test("a dense destination search finds a clear gap missed by the regular grid", () => {
  const free=(x,y)=>x===189&&y===117;
  const distance=(x,y)=>Math.hypot(x-189,y-117);
  assert.equal(openLabelPosition([24,12],[300,200],distance,free,()=>0,[189,117]),undefined);
  assert.deepEqual(openLabelPosition([24,12],[300,200],distance,free,()=>0,[189,117],320,3),[189,117]);
});

test("Fit keeps the network above the reserved bottom controls", () => {
  const {x,y,scale}=fittedView([0,0,100,100],[200,200],40);
  const top=(0-y)*scale+100, bottom=(100-y)*scale+100;
  assert.ok(top>=0 && bottom<=160);
  assert.equal(x,50);
});

test("an exit arrow follows the road's final local turn", () => {
  assert.deepEqual(exitTangent([[0,0],[0,25],[0,40],[0,15]]),[0,-1]);
});

test("an exit arrow keeps the direction of a short final road segment", () => {
  assert.deepEqual(exitTangent([[0,0],[10,0],[10,1],[9,1]]),[-1,0]);
});

test("an exit arrow falls back to its longer bearing to avoid an adjacent arrowhead", () => {
  const previous=arrowheadPoints([0,0],[-1,0],10,5,false);
  assert.deepEqual(chooseExitDirection([15,0],[1,0],[0,1],10,5,false,[previous]),[0,1]);
  assert.deepEqual(chooseExitDirection([15,0],[1,0],[0,1],10,5,false,[]),[1,0]);
  const second=arrowheadPoints([15,-5],[0,1],10,5,false);
  assert.deepEqual(chooseExitDirection([15,0],[1,0],[0,1],10,5,false,[previous,second],[[-1,0]]),[-1,0]);
});

test("arrowhead placement minimizes overlap area while preserving the road tangent", () => {
  const previous=arrowheadPoints([0,0],[1,0],10,5,false);
  assert.equal(polygonIntersectionArea(previous,previous),50);
  assert.equal(polygonIntersectionArea(previous,arrowheadPoints([0,20],[1,0],10,5,false)),0);
  const placement=chooseExitPlacement([0,0],[1,0],[0,1],10,5,false,[previous]);
  assert.deepEqual(placement.direction,[1,0]);
  assert.ok(Math.abs(placement.offset)>=10);
  assert.equal(placement.area,0);
});

test("a terminus uses the least obstructed position even when no free position exists", () => {
  const [x,y]=terminusPosition([150,100],[100,40],[300,200],()=>0,(x,y)=>x<100 ? 1 : 2);
  assert.ok(x<100);
  assert.ok(y>=20 && y<=180);
});

test("a crowded terminus does not score every screen position for line ink", () => {
  let inkCalls=0;
  const anchor=[960,540];
  const blocked=(x,y)=>Math.hypot(x-anchor[0],y-anchor[1])<180 ? 1 : 0;
  const [x,y]=terminusPosition(anchor,[120,50],[1920,1080],()=>{inkCalls++;return 0;},blocked);
  assert.equal(blocked(x,y),0);
  assert.ok(inkCalls<300, `Scored ${inkCalls} positions`);
});

// Two families share an L-shaped street of two edges that meet at a junction.
const spec = {pitch: 6.5, stroke: 4.8, tolerance: 1, radius: 70};
const half = (spec.pitch+spec.stroke)/2;
const edge = (points, ends) => {
  const track = roundTrack(points, spec.tolerance, spec.radius);
  return {track, length: trackLength(track), groups: [0, 1], index: new Map([[0, 0], [1, 1]]), ends, half};
};
const graph = {spec, nodes: new Map([["a", half], ["b", half], ["c", half]]),
  edges: [edge([[0, 0], [300, 0]], ["a", "b"]), edge([[300, 0], [300, 300]], ["b", "c"])]};
const steps = [[0, 1], [1, 1]];
const distance = (p, line) => Math.min(...line.slice(1).map((b, i) => {
  const a = line[i], dx = b[0]-a[0], dy = b[1]-a[1], length2 = dx*dx+dy*dy || 1;
  const t = Math.max(0, Math.min(1, ((p[0]-a[0])*dx+(p[1]-a[1])*dy)/length2));
  return Math.hypot(p[0]-a[0]-t*dx, p[1]-a[1]-t*dy);
}));

test("lanes turning together through a junction stay one lane apart, like nested curves", () => {
  const [outer, inner] = [0, 1].map(group => drawTrip(graph, steps, group).points);
  const turn = outer.filter(([x, y]) => x > 260 && y < 40);
  assert.ok(turn.length > 5);
  for (const p of turn) assert.ok(Math.abs(distance(p, inner)-spec.pitch) < .1*spec.pitch, `${p} ${distance(p, inner)}`);
});

test("a route's two directions on one lane dash in step, and each line's dashes reach its ends", () => {
  const dash = [22, 14];
  const out = drawTrip(graph, steps, 0, dash), back = drawTrip(graph, [[1, -1], [0, -1]], 0, dash);
  const pieces = d => d.split("M").filter(Boolean).map(s => s.match(/-?[\d.]+,-?[\d.]+/g).map(p => p.split(",").map(Number)));
  const ends = d => pieces(d).map(p => [p[0], p.at(-1)].sort((a, b) => a[0]-b[0] || a[1]-b[1]));
  const near = (p, q) => Math.hypot(p[0]-q[0], p[1]-q[1]) < 1;
  const theirs = ends(back.dashed);
  const mine = ends(out.dashed);
  assert.ok(mine.length > 10);
  for (const [a, b] of mine) assert.ok(theirs.some(([c, d]) => near(a, c) && near(b, d)), `${a} ${b}`);
  for (const trip of [out, back]) {
    assert.ok(near(pieces(trip.dashed)[0][0], trip.points[0]));
    assert.ok(near(pieces(trip.dashed).at(-1).at(-1), trip.points.at(-1)));
  }
});

test("a pale stretch within a step is cut out of the line and drawn on its own, dashed like it", () => {
  const dash = [22, 14];
  const trip = drawTrip(graph, steps, 0, dash, [0, 2], [[.5, 1.5]]);
  const xs = trip.points.map(p => p[0]), ys = trip.points.map(p => p[1]);
  // In full along the first half of the first edge and the second half of the second.
  assert.ok(Math.max(...xs.filter((_, i) => ys[i] < 1)) <= 151);
  assert.ok(Math.min(...ys.filter((_, i) => xs[i] > 299)) >= 149);
  assert.ok(trip.pale.points.some(([x, y]) => x > 290 && y < 10));
  assert.ok(Math.abs(trip.pale.points[0][0]-150) < 1 && Math.abs(trip.pale.points.at(-1)[1]-150) < 1);
  assert.equal(trip.d.split("M").filter(Boolean).length, 2);
  const dashes = trip.dashed.split("M").filter(Boolean).map(s => s.match(/-?[\d.]+,-?[\d.]+/g).map(p => p.split(",").map(Number)));
  for (const piece of dashes) for (const [x, y] of piece) assert.ok(x < 151 || y > 149, `${x},${y}`);
  const paleDashes = trip.pale.dashed.split("M").filter(Boolean).map(s => s.match(/-?[\d.]+,-?[\d.]+/g).map(p => p.split(",").map(Number)));
  assert.ok(paleDashes.length > 3);
  for (const piece of paleDashes) for (const [x, y] of piece) assert.ok(x > 149 && y < 151, `${x},${y}`);
  assert.deepEqual(drawTrip(graph, steps, 0, dash).d, drawTrip(graph, steps, 0, dash, [0, 2], []).d);
});

// Landmarks on a 10-unit grid, drawn one way (`from`) and another (`to`), seen through a view whose
// window covers about 280 x 210 units.
const view = {x: 3, y: -4, s: 2, w: 800, h: 600};
const landmarks = [];
for (let x = -300; x <= 300; x += 10) for (let y = -300; y <= 300; y += 10) landmarks.push(x, y);
const redrawn = map => landmarks.map((v, i) => map(v, i%2));
const sameView = (actual, expected) => {
  for (const key of ["x", "y", "s"]) assert.ok(Math.abs(actual[key]-expected[key]) < 1e-9*Math.max(1, Math.abs(expected[key])), `${key}: ${actual[key]}`);
};

test("a view keeps its position and scale when the landmarks are drawn the same way", () => {
  sameView(transferView(landmarks, landmarks, view), view);
});

test("a view follows the landmarks when the whole drawing shifts", () => {
  const shift = [100, -50];
  const moved = transferView(landmarks, redrawn((v, axis) => v+shift[axis]), view);
  sameView(moved, {x: view.x+shift[0], y: view.y+shift[1], s: view.s});
});

test("a view zooms by the factor the landmarks around it were stretched", () => {
  const stretch = 2;
  const moved = transferView(landmarks, redrawn(v => v*stretch), view);
  assert.ok(Math.abs(moved.s*stretch/view.s-1) < .05, `${moved.s}`);
  assert.ok(Math.hypot(moved.x-view.x*stretch, moved.y-view.y*stretch) < 10, `${moved.x},${moved.y}`);
});

test("a view is left alone when there are no landmarks to follow", () => {
  sameView(transferView([], [], view), view);
});
const {geoToMap, insideRings, ringsDistance} = require("../scripts/atlas/network.js");

test("geoToMap interpolates the mesh and refuses points beyond it", () => {
  // A 3×2 mesh 0.01° apart whose nodes sit 1000 map units apart, north up.
  const geo = {lon: 35, lat: 31, step: .01, nx: 3, ny: 2, mesh: [0,1000, 1000,1000, 2000,1000, 0,0, 1000,0, 2000,0]};
  assert.deepEqual(geoToMap(geo, 35.015, 31.005).map(v => Math.round(v)), [1500, 500]);
  assert.deepEqual(geoToMap(geo, 35.02, 31.01).map(v => Math.round(v)+0), [2000, 0]);
  assert.equal(geoToMap(geo, 34.999, 31.005), null);
  assert.equal(geoToMap(geo, 35.01, 31.011), null);
  assert.equal(geoToMap(geo, NaN, 31.005), null);
  assert.equal(geoToMap({...geo, nx: 1}, 35.01, 31.005), null);
});

test("insideRings honours holes and ringsDistance measures to the nearest edge", () => {
  const rings = [[0,0, 100,0, 100,100, 0,100, 0,0], [40,40, 60,40, 60,60, 40,60, 40,40]];
  assert.equal(insideRings(rings, 10, 10), true);
  assert.equal(insideRings(rings, 50, 50), false);
  assert.equal(insideRings(rings, 150, 50), false);
  assert.equal(ringsDistance(rings, 150, 50), 50);
  assert.equal(ringsDistance(rings, 50, 50), 10);
});
