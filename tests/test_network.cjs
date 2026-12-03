const test = require("node:test");
const assert = require("node:assert/strict");
const {roundTrack, trackLength, drawTrip, transferView} = require("../scripts/atlas/network.js");
const {terminusPosition} = require("../scripts/atlas/map.js");

test("a crowded terminus remains visible outside its eight neighbouring positions", () => {
  const anchor=[300,250], size=[120,50], viewport=[600,500];
  const blocked=(x,y)=>Math.abs(x-anchor[0])<150 && Math.abs(y-anchor[1])<100 ? 1 : 0;
  const [x,y]=terminusPosition(anchor,size,viewport,()=>0,blocked);
  assert.equal(blocked(x,y),0);
  assert.ok(x>=size[0]/2 && x<=viewport[0]-size[0]/2);
  assert.ok(y>=size[1]/2 && y<=viewport[1]-size[1]/2);
});

test("a terminus uses the least obstructed position even when no free position exists", () => {
  const [x,y]=terminusPosition([150,100],[100,40],[300,200],()=>0,(x,y)=>x<100 ? 1 : 2);
  assert.ok(x<100);
  assert.ok(y>=20 && y<=180);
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
