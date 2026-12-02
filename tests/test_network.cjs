const test = require("node:test");
const assert = require("node:assert/strict");
const {roundTrack, trackLength, drawTrip} = require("../scripts/atlas/network.js");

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
