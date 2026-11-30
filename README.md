# City bus atlases: Beit Shemesh and Harish

Open the [Beit Shemesh](output/beit-shemesh.html) or [Harish](output/harish.html) bus atlas in a browser. Each city also has a [Chicago-style diagram](#chicago-style-diagram), proposed as an alternative. Each generated HTML file works offline: it includes its map, labels and schedule data, with no server or map tiles to load. The **City** and **Style** pickers in the header open the other pages, so keep the files side by side. On a fresh checkout, [rebuild them](#rebuild) first.

The atlases show scheduled service for **Tuesday, 1 December 2026**:

| City | Local routes | Color families | Directions | Stops | Destinations beyond the city |
|---|---|---|---|---|---|
| Beit Shemesh | 30 | 8, approved | 57 | 564 | 6 |
| Harish | 10 | 4, proposed and pending review | 14 | 102 | 5 |

Intercity routes are not shown. The maps are unofficial; they do not show live service, disruptions or weekend schedules.

## Which routes are local

A route-direction is local when its representative trip makes at least three stops in the city where riders may both board and alight: GTFS `pickup_type` and `drop_off_type` are both 0 or empty. The number of digits and the operator do not matter. Termini where the bus only picks up or only drops off do not count. The threshold and the city definitions are in [cities.py](scripts/cities.py).

In Beit Shemesh, the Har Tuv industrial area (feed locality מפעלי נחם הר טוב) and the Nesher industrial-zone stop (איזור התעשיה נשר) count as part of the city. The police academy stops are already coded as Beit Shemesh in the feed.

A local route with both termini in the city is drawn whole, including stretches outside it, such as the industrial loops of 28 and 28א. A route that starts or ends outside the city is drawn from its first to its last stop in the city, cut at the feed's `shape_dist_traveled` for those stops. Anything it serves between them stays on the map, such as route 31's loop through Yish'i or Harish route 163's loop through Umm al-Qutuf. At each cut end the route's own line runs on and ends in an arrowhead, named for the route's terminus outside the city. Each family's stripe leaves its line end, curves into the arrow's heading and keeps its colour (dashed for limited service), and families going the same way share one striped arrowhead. The arrow turns towards the terminus, so route 35's arrow turns south-west towards Nehusha although the route leaves Ramat Beit Shemesh to the south-east, but never more than a right angle off its line, so it doesn't double back over its own bundle. Where the terminus lies behind the line, the arrow turns the way the route itself turns: route 35 reaches Beit Shemesh station heading west and leaves for Naham by swinging north, so its arrow there points north-west. Lines ending in an arrow take the side of their bundle facing it, and where two arrows from one place can't help crossing, as Hadera's and Binyamina's do at Harish terminal, the upper one is edged in white there. Each name sits by its own arrowhead and never clearly nearer another's, and arrows that start together fan at least 30 degrees apart, so neighbouring exits such as Nehusha and Mate Yehuda can't be read as each other's. A destination is the city where the outbound trip ends. The inbound trip shares that name even where it starts at a different outside stop: route 33 returns from the Kastina terminal, coded as Be'er Tuvia, but both directions are labelled Kiryat Malachi.

The feed sometimes codes a regional-council stop by its council, so route 34's destination appears as Mate Yehuda (מטה יהודה) rather than Giv'ot Eden.

## Use the map

- Zoom out for the corridor-family overview; zoom in for individual routes, stops and street names. Drag to pan, scroll or pinch to zoom, and use **Fit** to return to the whole network. With the map focused, the arrow keys pan, `+` and `-` zoom, and `Home` fits the network.
- Open **Map layout** to adjust corridor straightening. The slider keeps the enlargement of the busiest neighbourhoods. **Actual geography** restores separate carriageways, trip paths and platform positions without rounding or lane offsets. **NYC reference** restores the default without clearing the selection or resetting the zoom.
- Select a route number on the map or in the guide (**Browse** on a phone). Choose a direction for its arrows, ordered stops, termini, scheduled trip counts and first/last departures. For a route that leaves the city, the termini name where it comes from or goes to, and the ordered stops are those in the city. Dashes mark directions with at most 14 trips on this date.
- Open **Beyond the city**, or select a destination arrow, to highlight the routes that continue to that place.
- Pick a **Style** in the header to switch between the NYC-style map and the Chicago-style diagram of the same city. The selected route, direction, stop or destination stays selected.
- Select a stop tick or circle, or search by its Hebrew name, English name or stop code. Stops with the same public code show their platform when the feed supplies one.

## How the lines are drawn

The [renderer](scripts/render_map.py) uses representative Ministry of Transport GTFS shapes for bus itineraries. Streets, rail, parks and neighborhood labels come from OpenStreetMap; English names appear where the sources supply them.

The buses already mark the roads they use, so the map adds only other main roads (trunk to tertiary, with their links) within 450 m of a local stop. A road counts as covered when at least 80% of it lies within 6 m of a bus line. Street names appear on the drawn roads and within 15 m of a bus line.

In atlas mode, [paired carriageways](scripts/road_spines.py) share one road line. Pairing requires matching street identity, road class and level, opposite travel directions and sustained proximity. A small roundabout becomes a junction rather than two arcs. Bus traces use that shared line where their position and heading match the road; unmatched stretches keep their feed geometry.

The [line graph](scripts/map_layout.py) then merges the traces into shared edges between junctions. Each color family has one stripe on an edge, so routes of the same family that run together share a single line, as on the NYC subway map. Both directions of a route also share it, but each keeps its own arrows and ordered stops. The [stripe renderer](scripts/atlas/network.js) keeps the stripes on an edge at a fixed order and spacing through every bend, so routes between the same two points nest like concentric curves. The order on each edge is the one with the fewest crossings at its junctions, counting each exit arrow as one more way out of the junction where its lines end.

Only transit data drives the [layout](scripts/network_layout.py). There is no prior warp of the city: one optimization places every vertex of the line graph together with a coarse mesh (128 m cells) that carries the background, so each street gets one shape that all of its routes follow, and the city around it moves with it. It balances these costs:

- **Geography:** the mesh resists changes of local scale, rotation and shape, and abrupt changes of scale from one cell to the next. It extends 1.5 km past the map frame, so enlarged districts can push outward; the browser fits the drawn network, not the frame. Distortion of empty land costs a twentieth as much as distortion where lines run, so open land absorbs most of it. Lines may depart from the mesh only loosely and in smooth swings.
- **Enlargement:** as the NYC map enlarges Manhattan, each neighbourhood is drawn larger in proportion to how much there is to read in it. That is the geometric mean of its overview-lane ink and its stop count, each averaged over about 300 m and divided by the median over the city's built-up land, up to twice its real size. Neighbourhoods at or below the median keep their scale.
- **Straightness:** every bend along every trip costs roughly its angle, not the square of its size. Back-and-forth wiggles and doglegs therefore disappear, while real corners, loops and long gradual bends stay where the streets put them. The renderer rounds the remaining corners.
- **Clearance:** bundles that do not meet in the network keep their stripes apart: strictly at street-zoom lane widths and, softly, at the wider overview lanes with 24 m of white space. The same rule keeps terminal loops and hairpins open with round heads, because their two sides are far apart along the line even where they are close on the ground.

The rule picks out Beit Shemesh's two dense cores, Ramat Beit Shemesh and the centre of old Beit Shemesh, without being told about them. Measured as the median distance from each stop to its nearest neighbour within 600 m of a district's name (450 m for Kne Bosem), at the NYC setting against actual geography, each fitted to the same screen: Ramat Beit Shemesh A is drawn 1.25 times its real size, Ramat Beit Shemesh C 1.21 times and the area around Kne Bosem 1.21 times. The sparse corridor through Ramat Beit Shemesh B shrinks to 0.88. On the NYC map, Manhattan is about 1.5 times the size of Queens. Near the NYC setting, 95% of built-up mesh cells stretch less than 1.30 to 1 in Beit Shemesh and 1.17 to 1 in Harish. The build solves the layout at five strengths from 0 to 1, and the slider blends the nearest two. Stops attach to the solved lines, and each platform stays on its side of the street. Parks and water follow the mesh, corrected to meet the solved lines; they do not steer the layout. Streets, rail and their names are pegged to the lines: a point of a street within 18 m of a line rides it as a stop does, so a street crosses or leaves a line on the map where it does on the ground, and a street name on a bus street runs along its line. The rest of each street moves with the points pegged along it, interpolated along the street network and easing back to the mesh over about 500 m, so side streets move with the line they leave and streets that meet stay joined. Place names follow the nearest lines the same way. Selecting a platform shows a dotted connector if its serving line is more than six screen pixels away.

The straightening readout measures **excess length**: how much longer a corridor is than the straight line between its ends. For example, if a corridor is 20% longer than its chord in actual geography and 8% longer on the map, its excess length fell by 60%. The default targets a 60% median reduction, estimated from Queens corridors on the [MTA geographic map](https://www.mta.info/map/36946), not an official MTA setting. Qualifying local edges are at least 350 m long in actual geography with 2.5–65% excess length. Beit Shemesh has 66; the NYC reference sets its slider to 50%, and full strength gives a 74% reduction. Harish has only 8, so its figures are rough: the slider sits at 72%, and full strength gives 64%. The readout measures mapped centerlines, before the colored stripes are drawn.

## Chicago-style diagram

Each city has a proposed alternative page, [beit-shemesh-chicago.html](output/beit-shemesh-chicago.html) and [harish-chicago.html](output/harish-chicago.html), after the [CTA 'L' diagram](https://www.transitchicago.com/maps/). Pick it with **Style** in the header. It trades geography for straight lines: every line runs horizontally, vertically or at 45 degrees, and lines are spaced more evenly, so dense districts get more room and empty runs get shorter. Exit arrows snap to the nearest 45 degrees, and arrows that would share a direction from one point take the next one. It has the same guide, selection and search as the NYC-style page. Build it with `uv run python -m scripts.render_map --city harish --style chicago`, which writes `output/<city>-chicago.html`.

The [grid layout](scripts/grid_layout.py) starts from the NYC-setting layout and follows the method of Bast, Brosi and Storandt, "Metro Maps on Octilinear Grid Graphs" (EuroVis 2020):

1. **Fairing:** wiggles on the scale of about 150 m are smoothed out of the lines, with their termini held, so a winding street does not become a staircase of junctions.
2. **Even spacing:** each axis is stretched separately where line ink is thick and shrunk where it is thin, from about half to 1.7 times the average spacing. Being separable, the stretch keeps horizontal and vertical alignments.
3. **Waypoints:** straightening should only give up shape where it makes the diagram simpler. A path is charged for straying from its course only where it goes, so on its own the router would cut a loop down to a flag, or a detour between nearby junctions down to one grid step: fewer bends, but only because the geometry is gone. So each edge is first split, as in Douglas-Peucker simplification, at its farthest point from the line between its ends wherever that point is more than one grid spacing off and the course encloses at least one square spacing with the line, recursively. A loop is first split at its point farthest from its junction. Loops and detours keep their size, while a wiggle, whose lobes enclose little net area, is still drawn straight. Waypoints stay within a spacing of their place, unless a piece finds no free path that way.
4. **Grid routing:** each piece, busiest edge first, becomes the cheapest path through a 250 m grid with horizontal, vertical and diagonal edges. A path pays for its length, for each bend by its angle, and for straying from its course, and a junction pays twice the length it saves for each spacing it moves. Grid edges that another path uses are closed, so bundles never overlap. Junctions closer than 175 m are drawn as one.
5. **Settling:** routing one edge at a time lets the first edge into a junction drag it a spacing off its place to save itself one bend, and the junctions beyond it follow. In Harish this squeezed the Haprahim–Betsavta loop to under 40% of its area. So, in a few sweeps afterwards, each junction and waypoint tries one grid step back toward its place, alone or with the far end of one of its pieces, and its pieces are routed again. A move is kept if what it restores is worth more than the bends it adds. Each loop's area error (weighted by its perimeter) counts in full; the distance between each piece and its course counts a quarter; and a 45-degree bend is worth about one square spacing of either. Loops therefore weigh most, and a junction's position alone rarely earns a bend.

The waypoint and settling rules and their weights were tuned against a measured loop: on Harish, the drawn area of each cycle of the network compared with the NYC-style map, against bends per km and octilinearity as guards, then checked on Beit Shemesh and by a blinded panel of vision models. On Harish, loop-area error fell from 1.26 to 0.22, and no loop is drawn at under half its area (6 were before); Haprahim–Betsavta went from 17% of its area to 85%, with 7% fewer bends per km. On Beit Shemesh, loop-area error fell from 0.72 to 0.29 and half-size loops from 20 to 6, with bends per km within 2% of the original diagram.

In both cities, 97–98% of line length is octilinear and every edge finds a grid path. The **Map layout** slider has three settings: actual geography, the NYC setting and the diagram, which is the default. Parks and water cannot follow the diagram closely (95% of the background mesh is within about 165 m of the lines in Beit Shemesh and 80 m in Harish), but streets and their names are pegged to the lines as on the NYC-style map. The slider's "excess length" note compares each of a handful of near-straight local runs with its geography, so on Harish's 8 runs one octilinear elbow can tip it to "more". Settling adds about a minute to the Beit Shemesh build. Known gaps: Beit Shemesh's southern trunk keeps its wave around Hazon Ovadia, because the loop of routes 15 and 21 hangs inside it, and straightening it would put that loop on the wrong side. On both pages, where a line joins or leaves a bundle partway along a street, as by Hazon Ovadia, the lines beside it shift half a lane to re-centre. Shifting each bundle sideways to hold through lines in place removed about two fifths of those steps on Beit Shemesh but knotted dense junctions such as Ramat Lehi, so it was not adopted.

## Review files

Each city's review files are in `output/<city>/`, for example `output/harish/`.

- `street_runs.csv`: ordered street-name candidates per local route-direction. Distances are measured along the GTFS shape, not the street network.
- `match_coverage.csv`: the proportion of each shape assigned to a road, a named road, or a named road or numbered reference. References are not counted as street names. The file also records disconnected transitions and connected transitions whose paths exceeded the matcher's bounded network search.
- `classified_routes.csv`: route classification, real stops in the city, termini, outside ends, frequency, and representative trip.
- `street_checks.csv`: ordered stop positions and distances from each representative shape, alongside GTFS and candidate OSM street names. Stops more than 50 m from the shape, or that cannot be placed in order, are flagged.
- `config/families/<city>.csv` and `applied_families.csv`: route families and colors for this snapshot.
- `corridor_edges.geojson`: OSM road segments with candidate route sets for each direction along the segment.
- `corridor_graph.geojson`: candidate segments consolidated through degree-two nodes when their street names and directional route sets agree. Properties include the underlying road IDs, directional route sets, and EPSG:2039 endpoint coordinates.

Street matching and stop checks cover each route's section in the city, the part the map draws. The matcher samples shapes every 15 m and scores nearby road segments by distance, direction, and road-network connectivity. It can still select a nearby parallel street or a disconnected transition. A high coverage percentage is **not** proof that a route follows the correct streets. The graph reflects these candidate matches; it preserves separate road segments for one-way pairs and loops but has not been validated against actual bus paths. Stops are aligned together in sequence, with up to 25 m of backward tolerance, rather than greedily assigning each stop to its nearest point on a loop.

Only **18 of 57** Beit Shemesh directions and **none of 14** Harish directions meet the planned 95% named-street threshold; OSM has unnamed segments on many of them. In Beit Shemesh, 25 selected transitions exceed the bounded network search; Harish has none. All representative stop calls (1,937 in Beit Shemesh, 265 in Harish) have an ordered shape candidate, which does not establish that the candidate street is correct. These review files are separate from the displayed GTFS lines; neither they nor the maps have been checked against local knowledge.

## Route families

Beit Shemesh's families were approved for this snapshot. Routes 31, 33, 34 and 35, local under the current rule, joined the family whose lines share the most road with them: 31 and 33 the orange family of 8, 10, 14 and 18 (20–23% of their length), and 34 and 35 the purple family of 4, 4א and 5 (53–74%).

Harish's families are a proposal pending review. They group routes by shared road length in the city, with both directions of a route combined: 60, 60א, 71 and 71א (70–100% shared); 127, 160 and 163 (78–93%); 20 and 20א; and 22 alone. The automatic proposal in `output/harish/proposed_families.csv` compares route-directions instead and splits 60/71 from 60א/71א.

## Rebuild

Every script takes `--city beit-shemesh` (the default) or `--city harish`, and reads and writes that city's paths: `data/processed/<city>/`, `data/raw/osm-<city>.json`, `config/families/<city>.csv`, `output/<city>/` and `output/<city>.html` (or `output/<city>-chicago.html` with `--style chicago`). With dated extraction files and the OSM extract already present, `uv run python -m scripts.render_map --city harish` rebuilds just that HTML. To rebuild from source, install [uv](https://docs.astral.sh/uv/), obtain a GTFS ZIP, and choose a service date covered by that feed. `uv run` installs the locked project dependencies on first use.

```powershell
uv run python -m scripts.extract_gtfs data/raw/israel-public-transportation.zip data/processed/harish 20261201 --city harish
uv run python -m scripts.corridors --city harish --classify-only
uv run python -m scripts.fetch_osm --city harish
uv run python -m scripts.render_map --city harish
uv run python -m scripts.render_map --city harish --style chicago
Start-Process .\output\harish.html
```

To also regenerate the street-match and corridor review files, run `uv run python -m scripts.corridors --city harish --families config/families/harish.csv`. Omitting `--families` generates `output/<city>/proposed_families.csv` for review instead. The atlas uses the families in `config/families/`, not the proposals. The family check detects added, removed and duplicated route numbers, but not changes in their paths; review the families before using a new snapshot. To add a city, add it to `CITIES` in [cities.py](scripts/cities.py), run the steps above and write its families file. Raw downloads, extracted data and generated outputs are ignored by Git. The extractor honors both `calendar.txt` and `calendar_dates.txt` and picks the most common shape per route-direction; inspect `n_shape_variants` when a feed contains multiple shapes.

The [Ministry of Transport GTFS information page](https://www.gov.il/he/pages/gtfs_general_transit_feed_specifications) identifies the national feed. A newer ZIP can be downloaded from `https://gtfs.mot.gov.il/gtfsfiles/israel-public-transportation.zip`; save it under a new name if the current snapshot must be retained. Use an ordinary weekday inside the downloaded feed's service range. A fresh feed or OSM extract can change every result and requires a new review.

Run the build and layout checks with `uv run python -m unittest discover -s tests` and the stripe-drawing checks with `node --test tests/test_network.cjs`.

## Sources and attribution

The current GTFS archive was downloaded in the preceding planning session over HTTP; its claimed publication date was 17 November 2026 and has not been independently verified here. SHA-256: `2ff92298e7eee0282760e7cf45ccbb46a0169da0bcad5fdb1578277b16a6724e`. It should be replaced with a verified HTTPS download before publication.

Street data: © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), available under the Open Database License. For Beit Shemesh, the Overpass response reports `timestamp_osm_base` of `2026-11-27T09:38:35Z`; for Harish, `2026-11-29T12:49:43Z`. The HTML includes this attribution in its footer.
