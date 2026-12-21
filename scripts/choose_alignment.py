"""Choose a city's best alignment: the turn of the Chicago diagram that best fits its lines to the grid.

The grid runs every 45°, so turning the map by more than 22.5° only picks another of the same fits.
Of the turns that fit best within ``LIMIT``, the one that stands the city's main corridor nearest
upright (or level) is taken, as the New York subway map tilts Manhattan.
The turn is measured on the city's built map: the NYC layout the Chicago diagram is routed from.
``--check`` then compares the built aligned diagram with the plain one; a turn is worth keeping
(``cities.City.align``) only where it takes away bends without leaving lines off the grid.
"""

import argparse
import base64
import json
from pathlib import Path

import numpy as np
from shapely.geometry import LineString

from scripts.cities import CITIES, city_argument

LIMIT = 30.
STEP = .5
SIMPLIFY = 30.
MIN_GAIN = .01
"""Turns that bring the lines less than this much (relative) nearer the grid are not worth building."""
MIN_GAIN_CHECK = .1
"""A built turn must take away this share of the bends or the distortion to be kept."""


def load(path, prefix):
    text = Path(path).read_text(encoding="utf-8")
    return json.loads(text.removeprefix(prefix).rstrip().removesuffix(";"))


def decode(text, dtype):
    return np.frombuffer(base64.b64decode(text), dtype).reshape(-1, 2).astype(float)/4


def chicago_index(layout):
    strengths, enlargements = len(layout["strengths"]), len(layout["enlargements"])
    return strengths*(enlargements-1)+int(.5*(strengths-1)+.5)


def segments(edges, X, simplify=SIMPLIFY):
    """Each run of the lines as ``(vector, weight)``: its length times the lines drawn along it."""
    vectors, weights = [], []
    for ids, groups in edges:
        line = LineString(X[ids]).simplify(simplify) if simplify else LineString(X[ids])
        d = np.diff(np.asarray(line.coords), axis=0)
        vectors.append(d)
        weights.append(np.linalg.norm(d, axis=1)*len(groups))
    return np.vstack(vectors), np.concatenate(weights)


def turn(points, degrees):
    """Points turned anticlockwise on screen (y down) by ``degrees``."""
    t = np.radians(degrees)
    return np.asarray(points, dtype=float)@np.array([[np.cos(t), -np.sin(t)], [np.sin(t), np.cos(t)]])


def misfit(vectors, weights, degrees):
    """The weighted mean angle, in degrees, between the runs turned by ``degrees`` and the nearest grid direction."""
    v = turn(vectors, degrees)
    angle = np.degrees(np.arctan2(v[:, 1], v[:, 0])) % 45
    return float(np.sum(weights*np.minimum(angle, 45-angle))/max(weights.sum(), 1e-9))


def corridor(vectors, weights):
    """The direction of the lines' main axis, in degrees from east, anticlockwise on screen, -90 to 90."""
    a = 2*np.arctan2(-vectors[:, 1], vectors[:, 0])
    return float(np.degrees(np.arctan2(np.sum(weights*np.sin(a)), np.sum(weights*np.cos(a)))/2))


def choose(vectors, weights, limit=LIMIT, step=STEP):
    """The best turn within ``limit``, its misfit, and the misfit unturned.

    Of the turns 45° apart that fit equally, the one standing the main corridor nearest upright or level."""
    sweep = np.arange(-22.5, 22.5+step/2, step)
    scores = np.array([misfit(vectors, weights, d) for d in sweep])
    best = float(sweep[np.argmin(scores)])
    axis = corridor(vectors, weights)
    options = [best+k for k in (-45., 0., 45.) if abs(best+k) <= limit+1e-9]
    upright = lambda d: abs((axis+d+45) % 90-45)
    angle = min(options, key=lambda d: (upright(d), abs(d)))
    return angle, float(scores.min()), misfit(vectors, weights, 0.), axis


def bends(edges, X):
    """Bends in the drawn lines per kilometre of line, each line counted once per run."""
    count = length = 0.
    for ids, _ in edges:
        d = np.diff(X[ids], axis=0)
        d = d[np.linalg.norm(d, axis=1) > 1]
        if len(d) < 2:
            length += np.linalg.norm(d, axis=1).sum()
            continue
        a = np.arctan2(d[:, 1], d[:, 0])
        change = np.abs((np.diff(a)+np.pi) % (2*np.pi)-np.pi)
        count += np.sum(change > np.radians(10))
        length += np.linalg.norm(d, axis=1).sum()
    return 1000*count/max(length, 1e-9)


def distortion(X, base):
    """How far the diagram ``X`` is from the layout ``base`` it was routed from once moved, turned and
    scaled onto it as a whole: the RMS gap as a share of ``base``'s RMS radius."""
    a, b = X-X.mean(axis=0), base-base.mean(axis=0)
    u, s, vt = np.linalg.svd(a.T@b)
    scale = s.sum()/max((a**2).sum(), 1e-9)
    gap = scale*a@(u@vt)-b
    return float(np.sqrt((gap**2).sum(axis=1).mean()/max((b**2).sum(axis=1).mean(), 1e-9)))


def survey(site, city):
    page = load(Path(site)/city.map_file, "window.atlasPage=")
    layout = page["data"]["layout"]
    raw = decode(layout["vertices"], "<i4" if layout.get("wideVertices") else "<u2")
    X = raw+decode(layout["levels"][chicago_index(layout)]["vertices"], "<i2")
    return choose(*segments(layout["edges"], X))


def check(site, city):
    """Bends per km, distortion, share on the grid and edges off it, plain and aligned, on the Chicago preset."""
    page = load(Path(site)/city.map_file, "window.atlasPage=")
    grid = load(Path(site)/city.grid_file, "window.atlasGrid=")
    layout = page["data"]["layout"]
    raw = decode(layout["vertices"], "<i4" if layout.get("wideVertices") else "<u2")
    k = chicago_index(layout)
    base = raw+decode(layout["levels"][k]["vertices"], "<i2")
    out = {}
    for name, variant in (("plain", grid), ("aligned", grid.get("aligned"))):
        if variant:
            X = raw+decode(variant["levels"][k]["vertices"], "<i2")
            out[name] = dict(bends=bends(layout["edges"], X), distortion=distortion(X, base),
                             octilinear=variant["octilinear"][k], failed=variant["failed"][k],
                             reduction=variant["reductions"][k])
    if "aligned" in out:
        out["aligned"]["angle"] = grid["aligned"]["angle"]
    return out


def worth_it(result):
    """A turn is kept where it takes away a tenth of the bends or of the distortion without adding
    much of the other, straightening the corridors much less, or leaving more of the lines off the grid."""
    plain, aligned = result["plain"], result.get("aligned")
    if not aligned:
        return False
    better = lambda key: aligned[key] <= (1-MIN_GAIN_CHECK)*plain[key]
    no_worse = lambda key: aligned[key] <= (1+MIN_GAIN_CHECK/2)*plain[key]
    return bool((better("bends") or better("distortion")) and no_worse("bends") and no_worse("distortion")
                and aligned["reduction"] >= plain["reduction"]-.05
                and aligned["octilinear"] >= plain["octilinear"]-.01 and aligned["failed"] <= plain["failed"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    city_argument(parser)
    parser.add_argument("--site", type=Path, default=Path("output"), help="Where the built maps are (default: output)")
    parser.add_argument("--check", action="store_true", help="Compare the built aligned diagram with the plain one")
    args = parser.parse_args()
    city = CITIES[args.city]
    if args.check:
        result = check(args.site, city)
        for name, r in result.items():
            print(f"{name}: {r['bends']:.2f} bends/km, {r['distortion']:.1%} distortion, {r['octilinear']:.1%} on the "
                  f"grid, {r['failed']} edges off it, {r['reduction']:.1%} bend-excess reduction")
        if "aligned" not in result:
            raise SystemExit(f"{args.site/city.grid_file} has no aligned diagram; build with --align or City.align")
        print(f"Keep align={result['aligned']['angle']:g}" if worth_it(result) else
              "Not worth keeping: set align=0 and rebuild")
    else:
        angle, best, plain, axis = survey(args.site, city)
        gain = 1-best/plain if plain else 0.
        print(f"Main corridor at {axis:.1f}° from east. Lines {plain:.2f}° off the grid unturned, "
              f"{best:.2f}° at best ({gain:.1%} nearer).")
        if gain < MIN_GAIN:
            print("Suggest align=0: no turn brings the lines clearly nearer the grid.")
        else:
            print(f"Suggest align={angle:g} (anticlockwise on screen); build it and run --check.")
