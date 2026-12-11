"""Run against the checked-in atlas with `python tests/browser_layout.py` (Playwright + Chromium)."""

import unittest
from pathlib import Path

from playwright.sync_api import expect, sync_playwright  # ty: ignore[import-not-found]

ATLAS = (Path(__file__).resolve().parents[1] / "output" / "index.html").as_uri()


class LayoutBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        playwright = sync_playwright().start()
        cls.addClassCleanup(playwright.stop)
        cls.browser = playwright.chromium.launch()
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = self.browser.new_page()
        self.addCleanup(self.page.close)

    def test_sliders_update_before_committing_history(self):
        page = self.page
        page.goto(f"{ATLAS}?city=harish&style=nyc&route=20")
        expect(page.locator("#style")).to_have_value("nyc")
        readout = page.locator("#layout-value")
        before = readout.text_content()
        url = page.url
        page.evaluate("""() => {
            const replace = history.replaceState.bind(history);
            window.layoutWrites = 0;
            history.replaceState = (...args) => { window.layoutWrites++; replace(...args); };
            for (const id of ['bend', 'enlarge']) {
                const input = document.getElementById(id);
                for (const value of [200, 100, 0]) {
                    input.value = value;
                    input.dispatchEvent(new Event('input', {bubbles: true}));
                }
            }
        }""")
        expect(readout).not_to_have_text(before)
        expect(page.locator("#style")).to_have_value("geography")
        self.assertEqual(page.url, url)
        self.assertEqual(page.evaluate("window.layoutWrites"), 0)
        page.locator("#bend").dispatch_event("change")
        self.assertIn("style=geography", page.url)
        self.assertIn("route=20", page.url)
        self.assertEqual(page.evaluate("window.layoutWrites"), 1)
        page.locator("#enlarge").evaluate("""input => {
            input.value = 500;
            input.dispatchEvent(new Event('input', {bubbles: true}));
            input.dispatchEvent(new Event('change', {bubbles: true}));
        }""")
        self.assertIn("e=0.5", page.url)
        self.assertEqual(page.evaluate("window.layoutWrites"), 2)

    def test_leaving_a_pending_grid_ignores_late_completion(self):
        page = self.page
        page.add_init_script("""(() => {
            const append = HTMLHeadElement.prototype.append;
            HTMLHeadElement.prototype.append = function (...nodes) {
                if (nodes[0]?.src?.endsWith('-grid.js')) {
                    window.pendingGrid = nodes[0];
                    return;
                }
                return append.apply(this, nodes);
            };
            window.releaseGrid = () => append.call(document.head, window.pendingGrid);
        })();""")
        for result in ("load", "error"):
            with self.subTest(result=result):
                page.goto(f"{ATLAS}?city=harish&style=chicago&route=20")
                expect(page.locator("#busy")).to_be_visible()
                expect(page.locator("#atlas")).to_be_hidden()
                page.select_option("#style", "geography")
                expect(page.locator("#atlas")).to_be_visible()
                expect(page.locator("#busy")).to_be_hidden()
                url = page.url
                if result == "load":
                    page.evaluate("""() => new Promise(resolve => {
                        window.pendingGrid.addEventListener('load', resolve, {once: true});
                        window.releaseGrid();
                    })""")
                else:
                    page.evaluate("window.pendingGrid.dispatchEvent(new Event('error'))")
                expect(page.locator("#atlas")).to_be_visible()
                expect(page.locator("#busy")).to_be_hidden()
                expect(page.locator("#grid")).to_be_enabled()
                expect(page.locator("#style")).to_have_value("geography")
                self.assertEqual(page.url, url)
                page.select_option("#style", "chicago")
                if result == "error":
                    expect(page.locator("#busy")).to_be_visible()
                    page.evaluate("window.releaseGrid()")
                expect(page.locator("#busy")).to_be_hidden()
                expect(page.locator("#style")).to_have_value("chicago")
                expect(page.locator("#grid")).to_be_checked()

    def test_location_follows_the_loaded_grid_layout(self):
        page = self.page
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.add_init_script("""Object.defineProperty(navigator, 'geolocation', {
            configurable: true,
            value: {getCurrentPosition(resolve) {
                resolve({coords: {longitude: 35.045, latitude: 32.46, accuracy: 60}, timestamp: Date.now()});
            }}
        });""")
        page.goto(f"{ATLAS}?city=harish&style=nyc")
        expect(page.locator("#locate")).to_be_enabled()
        page.locator("#locate").click()
        expect(page.locator("#locate-status")).to_contain_text("You are about here")
        expect(page.locator("#you .dot")).to_have_count(1)
        ring = page.locator("#you .spread")
        before = ring.get_attribute("points")
        page.select_option("#style", "chicago")
        expect(page.locator("#busy")).to_be_hidden()
        expect(page.locator("#grid")).to_be_checked()
        expect(ring).not_to_have_attribute("points", before)
        expect(page.locator("#locate-status")).to_contain_text("You are about here")
        self.assertEqual(errors, [])

    def test_dismissing_location_notice_keeps_the_dot(self):
        page = self.page
        page.add_init_script("""Object.defineProperty(navigator, 'geolocation', {
            configurable: true,
            value: {getCurrentPosition(resolve) {
                resolve({coords: {longitude: 35.045, latitude: 32.46, accuracy: 60}, timestamp: Date.now()});
            }}
        });""")
        page.goto(f"{ATLAS}?city=harish")
        page.locator("#locate").click()
        expect(page.locator("#you .dot")).to_have_count(1)
        page.locator("#locate-status .dismiss").click()
        expect(page.locator("#locate-status")).to_be_hidden()
        expect(page.locator("#you .dot")).to_have_count(1)

    def test_location_remains_visible_above_an_open_mobile_sheet(self):
        page = self.page
        page.set_viewport_size({"width": 390, "height": 844})
        page.add_init_script("""Object.defineProperty(navigator, 'geolocation', {
            configurable: true,
            value: {getCurrentPosition(resolve) {
                resolve({coords: window.testPosition, timestamp: Date.now()});
            }}
        });""")
        page.goto(f"{ATLAS}?city=beit-shemesh&style=chicago")
        page.locator("#browse").click()
        expect(page.locator("#guide")).to_have_attribute("data-sheet", "half")
        page.evaluate("""() => {
            const d=window.atlasPage.data,g=d.geo;
            let best=null;
            for(let j=0;j<g.ny;j++) for(let i=0;i<g.nx;i++) {
                const k=2*(j*g.nx+i), x=g.mesh[k], y=g.mesh[k+1];
                if(insideRings(g.boundary,x,y) && x>=0 && y>=0 && x<=d.w && y<=d.h &&
                    (!best || y>best.y)) best={lon:g.lon+i*g.step,lat:g.lat+j*g.step,x,y};
            }
            if(!best) throw new Error("No in-city georeference point found");
            window.testPosition={longitude:best.lon,latitude:best.lat,accuracy:5};
        }""")
        page.locator("#locate").click()
        expect(page.locator("#you .dot")).to_have_count(1)
        expect(page.locator("#locate-status")).to_contain_text("You are about here")
        self.assertFalse(page.evaluate("""() => {
            const dot=document.querySelector('#you .dot').getBoundingClientRect();
            const notice=document.querySelector('#locate-status').getBoundingClientRect();
            const sheet=document.querySelector('#guide').getBoundingClientRect();
            return dot.bottom>=sheet.top || dot.top<=notice.bottom && dot.bottom>=notice.top &&
                dot.left<=notice.right && dot.right>=notice.left;
        }"""))
        page.select_option("#style", "nyc")
        expect(page.locator("#busy")).to_be_hidden()
        self.assertFalse(page.evaluate("""() => {
            const dot=document.querySelector('#you .dot').getBoundingClientRect();
            const notice=document.querySelector('#locate-status').getBoundingClientRect();
            const sheet=document.querySelector('#guide').getBoundingClientRect();
            return dot.bottom>=sheet.top || dot.top<=notice.bottom && dot.bottom>=notice.top &&
                dot.left<=notice.right && dot.right>=notice.left;
        }"""))

    def test_location_avoids_notice_on_landscape_mobile(self):
        page = self.page
        page.add_init_script("""Object.defineProperty(navigator, 'geolocation', {
            configurable: true,
            value: {getCurrentPosition(resolve) {
                resolve({coords: {longitude: 35.002553, latitude: 31.707158, accuracy: 800}, timestamp: Date.now()});
            }}
        });""")
        for width, height in ((844, 390), (740, 360)):
            with self.subTest(viewport=(width, height)):
                page.set_viewport_size({"width": width, "height": height})
                page.goto(f"{ATLAS}?city=beit-shemesh&style=chicago")
                page.locator("#browse").click()
                expect(page.locator("#guide")).to_have_attribute("data-sheet", "half")
                page.wait_for_timeout(260)
                page.locator("#locate").click()
                expect(page.locator("#you .dot")).to_have_count(1)
                self.assertFalse(page.evaluate("""() => {
                    const dot=document.querySelector('#you .dot').getBoundingClientRect();
                    const notice=document.querySelector('#locate-status').getBoundingClientRect();
                    const sheet=document.querySelector('#guide').getBoundingClientRect();
                    const map=document.querySelector('#atlas').getBoundingClientRect();
                    return dot.bottom>=sheet.top ||
                        dot.left<=notice.right && dot.right>=notice.left &&
                        dot.top<=notice.bottom && dot.bottom>=notice.top ||
                        dot.left<map.left || dot.right>map.right;
                }"""))

    def test_location_avoids_mobile_toolbar(self):
        page = self.page
        page.set_viewport_size({"width": 320, "height": 568})
        page.add_init_script("""Object.defineProperty(navigator, 'geolocation', {
            configurable: true,
            value: {getCurrentPosition(resolve) {
                resolve({coords: {longitude: 35.045, latitude: 32.46, accuracy: 5}, timestamp: Date.now()});
            }}
        });""")
        page.goto(f"{ATLAS}?city=harish")
        page.locator("#browse").click()
        expect(page.locator("#guide")).to_have_attribute("data-sheet", "half")
        page.wait_for_timeout(260)
        page.locator("#locate").click()
        expect(page.locator("#you .dot")).to_have_count(1)
        self.assertFalse(page.evaluate("""() => {
            const dot=document.querySelector('#you .dot').getBoundingClientRect();
            const map=document.querySelector('#atlas').getBoundingClientRect();
            const notice=document.querySelector('#locate-status').getBoundingClientRect();
            const sheet=document.querySelector('#guide').getBoundingClientRect();
            const tools=document.querySelector('#tools').getBoundingClientRect();
            return dot.bottom>=sheet.top ||
                dot.left<=notice.right && dot.right>=notice.left &&
                dot.top<=notice.bottom && dot.bottom>=notice.top ||
                dot.left<=tools.right && dot.right>=tools.left &&
                dot.top<=tools.bottom && dot.bottom>=tools.top ||
                dot.left<map.left || dot.right>map.right;
        }"""))

    def test_location_combines_clear_axes_when_pan_limits_reject_first_candidates(self):
        page = self.page
        page.set_viewport_size({"width": 320, "height": 568})
        page.add_init_script("""Object.defineProperty(navigator, 'geolocation', {
            configurable: true,
            value: {getCurrentPosition(resolve) {
                resolve({coords: {longitude: 35, latitude: 31.69, accuracy: 5}, timestamp: Date.now()});
            }}
        });""")
        page.goto(f"{ATLAS}?city=beit-shemesh&style=nyc")
        page.locator("#browse").click()
        expect(page.locator("#guide")).to_have_attribute("data-sheet", "half")
        page.wait_for_timeout(260)
        page.locator("#locate").click()
        expect(page.locator("#you .dot")).to_have_count(1)
        self.assertFalse(page.evaluate("""() => {
            const dot=document.querySelector('#you .dot').getBoundingClientRect();
            const map=document.querySelector('#atlas').getBoundingClientRect();
            const notice=document.querySelector('#locate-status').getBoundingClientRect();
            const sheet=document.querySelector('#guide').getBoundingClientRect();
            const tools=document.querySelector('#tools').getBoundingClientRect();
            return dot.bottom>=sheet.top ||
                dot.left<=notice.right && dot.right>=notice.left &&
                dot.top<=notice.bottom && dot.bottom>=notice.top ||
                dot.left<=tools.right && dot.right>=tools.left &&
                dot.top<=tools.bottom && dot.bottom>=tools.top ||
                dot.left<map.left || dot.right>map.right;
        }"""))

    def test_dismissing_pending_location_ignores_its_late_callback(self):
        page = self.page
        page.add_init_script("""Object.defineProperty(navigator, 'geolocation', {
            configurable: true,
            value: {getCurrentPosition(resolve) { window.finishLocation=resolve; }}
        });""")
        page.goto(f"{ATLAS}?city=beit-shemesh")
        before = page.locator("#world").get_attribute("transform")
        page.locator("#locate").click()
        expect(page.locator("#locate-status")).to_contain_text("Finding your location")
        expect(page.locator("#locate")).to_have_attribute("aria-busy", "true")
        page.locator("#locate-status .dismiss").click()
        expect(page.locator("#locate-status")).to_be_hidden()
        expect(page.locator("#locate")).not_to_have_attribute("aria-busy", "true")
        page.evaluate("""() => window.finishLocation({
            coords:{longitude:35,latitude:31.69,accuracy:5},timestamp:Date.now()
        })""")
        page.wait_for_timeout(50)
        expect(page.locator("#you .dot")).to_have_count(0)
        expect(page.locator("#locate-status")).to_be_hidden()
        self.assertEqual(page.locator("#world").get_attribute("transform"), before)

    def test_zoomed_location_stays_put_when_switching_layouts(self):
        page = self.page
        page.set_viewport_size({"width": 390, "height": 844})
        page.add_init_script("""Object.defineProperty(navigator, 'geolocation', {
            configurable: true,
            value: {getCurrentPosition(resolve) {
                resolve({coords: {longitude: 35, latitude: 31.69, accuracy: 5}, timestamp: Date.now()});
            }}
        });""")
        page.goto(f"{ATLAS}?city=beit-shemesh&style=chicago")
        page.locator("#browse").click()
        expect(page.locator("#guide")).to_have_attribute("data-sheet", "half")
        page.wait_for_timeout(260)
        for _ in range(12):
            page.locator("#in").click()
        page.evaluate("""() => new Promise(resolve => requestAnimationFrame(() =>
            requestAnimationFrame(() => requestAnimationFrame(resolve))))""")
        page.locator("#locate").click()
        expect(page.locator("#you .dot")).to_have_count(1)
        page.evaluate("""() => new Promise(resolve => requestAnimationFrame(() =>
            requestAnimationFrame(() => requestAnimationFrame(resolve))))""")
        before = page.evaluate("""() => {
            const r=document.querySelector('#you .dot').getBoundingClientRect();
            return [r.x+r.width/2,r.y+r.height/2];
        }""")
        page.select_option("#style", "nyc")
        expect(page.locator("#busy")).to_be_hidden()
        page.evaluate("""() => new Promise(resolve => requestAnimationFrame(() =>
            requestAnimationFrame(() => requestAnimationFrame(resolve))))""")
        after = page.evaluate("""() => {
            const r=document.querySelector('#you .dot').getBoundingClientRect();
            return [r.x+r.width/2,r.y+r.height/2];
        }""")
        self.assertLessEqual(((after[0]-before[0])**2+(after[1]-before[1])**2)**0.5, 1)
        self.assertTrue(page.evaluate("""() => {
            const dot=document.querySelector('#you .dot').getBoundingClientRect();
            const map=document.querySelector('#atlas').getBoundingClientRect();
            const sheet=document.querySelector('#guide').getBoundingClientRect();
            return dot.left>=map.left && dot.right<=map.right && dot.bottom<sheet.top;
        }"""))

    def test_layout_switch_preserves_a_stop_focus_after_location_is_offscreen(self):
        page = self.page
        page.set_viewport_size({"width": 390, "height": 844})
        page.add_init_script("""Object.defineProperty(navigator, 'geolocation', {
            configurable: true,
            value: {getCurrentPosition(resolve) {
                resolve({coords: {longitude: 35, latitude: 31.69, accuracy: 5}, timestamp: Date.now()});
            }}
        });""")
        page.goto(f"{ATLAS}?city=beit-shemesh&style=chicago")
        page.locator("#locate").click()
        expect(page.locator("#you .dot")).to_have_count(1)
        page.locator("#browse").click()
        expect(page.locator("#guide")).to_have_attribute("data-sheet", "half")
        page.wait_for_timeout(260)
        page.locator("#lookup").fill("653")
        page.locator("#matches button").nth(1).click()
        expect(page.locator("#info")).to_contain_text("Stop · 653")
        for _ in range(12):
            page.locator("#in").click()
        page.evaluate("""() => new Promise(resolve => requestAnimationFrame(() =>
            requestAnimationFrame(() => requestAnimationFrame(resolve))))""")
        self.assertTrue(page.evaluate("""() => {
            const dot=document.querySelector('#you .dot').getBoundingClientRect();
            return dot.right<0 || dot.left>innerWidth || dot.bottom<0 || dot.top>innerHeight;
        }"""))
        before = page.evaluate("""() => {
            const id=Object.entries(window.atlasPage.data.stops)
                .find(([,stop]) => String(stop.code) === "653")[0];
            const r=document.querySelector(`[data-stop="${id}"] .target`).getBoundingClientRect();
            return [r.x+r.width/2,r.y+r.height/2];
        }""")
        page.select_option("#style", "nyc")
        expect(page.locator("#busy")).to_be_hidden()
        page.evaluate("""() => new Promise(resolve => requestAnimationFrame(() =>
            requestAnimationFrame(() => requestAnimationFrame(resolve))))""")
        after = page.evaluate("""() => {
            const id=Object.entries(window.atlasPage.data.stops)
                .find(([,stop]) => String(stop.code) === "653")[0];
            const r=document.querySelector(`[data-stop="${id}"] .target`).getBoundingClientRect();
            return [r.x+r.width/2,r.y+r.height/2];
        }""")
        self.assertLessEqual(((after[0]-before[0])**2+(after[1]-before[1])**2)**0.5, 10)

    def test_layout_switch_respects_an_explicit_stop_focus_with_visible_location(self):
        page = self.page
        page.set_viewport_size({"width": 390, "height": 844})
        page.add_init_script("""Object.defineProperty(navigator, 'geolocation', {
            configurable: true,
            value: {getCurrentPosition(resolve) {
                resolve({coords: {longitude: 34.965, latitude: 31.701, accuracy: 5}, timestamp: Date.now()});
            }}
        });""")
        page.goto(f"{ATLAS}?city=beit-shemesh&style=chicago")
        page.locator("#locate").click()
        expect(page.locator("#you .dot")).to_have_count(1)
        page.locator("#browse").click()
        page.wait_for_timeout(260)
        page.locator("#lookup").fill("2175")
        page.locator("#matches button").first.click()
        expect(page.locator("#info")).to_contain_text("2175")
        page.evaluate("""() => new Promise(resolve => requestAnimationFrame(() =>
            requestAnimationFrame(() => requestAnimationFrame(resolve))))""")
        self.assertTrue(page.evaluate("""() => {
            const dot=document.querySelector('#you .dot').getBoundingClientRect();
            const map=document.querySelector('#atlas').getBoundingClientRect();
            return dot.left>=map.left && dot.right<=map.right && dot.top>=map.top && dot.bottom<=map.bottom;
        }"""))
        before = page.evaluate("""() => {
            const id=Object.entries(window.atlasPage.data.stops)
                .find(([,stop]) => String(stop.code) === "2175")[0];
            const r=document.querySelector(`[data-stop="${id}"] .target`).getBoundingClientRect();
            return [r.x+r.width/2,r.y+r.height/2];
        }""")
        page.select_option("#style", "nyc")
        expect(page.locator("#busy")).to_be_hidden()
        page.evaluate("""() => new Promise(resolve => requestAnimationFrame(() =>
            requestAnimationFrame(() => requestAnimationFrame(resolve))))""")
        after = page.evaluate("""() => {
            const id=Object.entries(window.atlasPage.data.stops)
                .find(([,stop]) => String(stop.code) === "2175")[0];
            const r=document.querySelector(`[data-stop="${id}"] .target`).getBoundingClientRect();
            return [r.x+r.width/2,r.y+r.height/2];
        }""")
        self.assertLessEqual(((after[0]-before[0])**2+(after[1]-before[1])**2)**0.5, 10)

    def test_keyboard_pan_releases_location_focus(self):
        page = self.page
        page.set_viewport_size({"width": 1000, "height": 800})
        page.add_init_script("""Object.defineProperty(navigator, 'geolocation', {
            configurable: true,
            value: {getCurrentPosition(resolve) {
                resolve({coords: window.testPosition, timestamp: Date.now()});
            }}
        });""")
        page.goto(f"{ATLAS}?city=beit-shemesh&style=chicago")
        page.evaluate("""() => {
            window.testPosition={longitude:34.998267,latitude:31.703862,accuracy:5};
        }""")
        page.locator("#locate").click()
        expect(page.locator("#you .dot")).to_have_count(1)
        page.locator("#atlas").focus()
        for key in ("ArrowRight", "ArrowRight", "ArrowUp", "ArrowUp"):
            page.keyboard.press(key)
        page.evaluate("""() => new Promise(resolve => requestAnimationFrame(() =>
            requestAnimationFrame(() => requestAnimationFrame(resolve))))""")
        before = page.locator("#you .dot").bounding_box()
        map_box = page.locator("#atlas").bounding_box()
        self.assertTrue(
            map_box["x"] <= before["x"]
            and before["x"] + before["width"] <= map_box["x"] + map_box["width"]
            and map_box["y"] <= before["y"]
            and before["y"] + before["height"] <= map_box["y"] + map_box["height"]
        )
        page.select_option("#style", "geography")
        expect(page.locator("#busy")).to_be_hidden()
        page.evaluate("""() => new Promise(resolve => requestAnimationFrame(() =>
            requestAnimationFrame(() => requestAnimationFrame(resolve))))""")
        after = page.locator("#you .dot").bounding_box()
        self.assertGreater(
            ((after["x"] - before["x"]) ** 2 + (after["y"] - before["y"]) ** 2) ** 0.5,
            25,
        )

    def test_accuracy_ring_preserves_distortion_around_a_stop(self):
        page = self.page
        page.set_viewport_size({"width": 1000, "height": 800})
        page.add_init_script("""Object.defineProperty(navigator, 'geolocation', {
            configurable: true,
            value: {getCurrentPosition(resolve) {
                resolve({coords: {longitude: 35.002553, latitude: 31.707158, accuracy: 250}, timestamp: Date.now()});
            }}
        });""")
        page.goto(f"{ATLAS}?city=beit-shemesh&style=chicago")
        page.locator("#locate").click()
        expect(page.locator("#you .dot")).to_have_count(1)
        contains_nearby_stop = page.evaluate("""() => {
            const polygon=document.querySelector('#you .spread'), ring=[...polygon.points].map(p=>[p.x,p.y]);
            const stop=document.querySelector('[data-stop="8862"] .target'), box=stop.getBoundingClientRect();
            const svg=document.querySelector('#atlas').getBoundingClientRect();
            const point=[box.x+box.width/2-svg.x,box.y+box.height/2-svg.y];
            let inside=false;
            for(let i=0,j=ring.length-1;i<ring.length;j=i++) {
                const [x,y]=ring[i],[px,py]=ring[j];
                if((y>point[1])!==(py>point[1]) && point[0]<(px-x)*(point[1]-y)/(py-y)+x) inside=!inside;
            }
            const dot=document.querySelector('#you .dot');
            const center=[Number(dot.getAttribute('cx')),Number(dot.getAttribute('cy'))];
            let dotInside=false;
            for(let i=0,j=ring.length-1;i<ring.length;j=i++) {
                const [x,y]=ring[i],[px,py]=ring[j];
                if((y>center[1])!==(py>center[1]) && center[0]<(px-x)*(center[1]-y)/(py-y)+x) dotInside=!dotInside;
            }
            return {inside,dotInside};
        }""")
        self.assertTrue(contains_nearby_stop["inside"])
        self.assertTrue(contains_nearby_stop["dotInside"])

    def test_accuracy_ring_keeps_warped_fix_inside_with_marker_clearance(self):
        page = self.page
        page.set_viewport_size({"width": 1000, "height": 800})
        page.add_init_script("""Object.defineProperty(navigator, 'geolocation', {
            configurable: true,
            value: {getCurrentPosition(resolve) {
                resolve({coords: {longitude: 34.998267, latitude: 31.703862, accuracy: 5}, timestamp: Date.now()});
            }}
        });""")
        page.goto(f"{ATLAS}?city=beit-shemesh&style=chicago")
        page.locator("#locate").click()
        expect(page.locator("#you .dot")).to_have_count(1)
        coverage = page.evaluate("""() => {
            const ring=[...document.querySelector('#you .spread').points].map(p=>[p.x,p.y]);
            const dot=document.querySelector('#you .dot'), center=[dot.cx.baseVal.value,dot.cy.baseVal.value];
            let inside=false, clearance=Infinity;
            for(let i=0,j=ring.length-1;i<ring.length;j=i++) {
                const [x,y]=ring[i],[px,py]=ring[j];
                if((y>center[1])!==(py>center[1]) && center[0]<(px-x)*(center[1]-y)/(py-y)+x) inside=!inside;
                const dx=px-x,dy=py-y,u=Math.max(0,Math.min(1,((center[0]-x)*dx+(center[1]-y)*dy)/(dx*dx+dy*dy||1)));
                clearance=Math.min(clearance,Math.hypot(center[0]-x-u*dx,center[1]-y-u*dy));
            }
            return {inside,clearance};
        }""")
        self.assertTrue(coverage["inside"])
        self.assertGreaterEqual(coverage["clearance"], 7)

    def test_location_anchor_transition_is_continuous(self):
        page = self.page
        page.set_viewport_size({"width": 1000, "height": 800})
        page.add_init_script("""Object.defineProperty(navigator, 'geolocation', {
            configurable: true,
            value: {getCurrentPosition(resolve) {
                resolve({coords: window.testPosition, timestamp: Date.now()});
            }}
        });""")
        page.goto(f"{ATLAS}?city=beit-shemesh&style=chicago")
        positions = page.evaluate("""() => {
            const geo=window.atlasPage.data.geo, origin={lon:35.002553,lat:31.707158};
            const at=geoToMap(geo,origin.lon,origin.lat);
            const longitudeAt=distance=>{
                let lo=origin.lon,hi=origin.lon+.001;
                for(let i=0;i<40;i++) {
                    const mid=(lo+hi)/2,p=geoToMap(geo,mid,origin.lat);
                    if(Math.hypot(p[0]-at[0],p[1]-at[1])<distance)lo=mid;else hi=mid;
                }
                return (lo+hi)/2;
            };
            return [24.5,25.5].map(distance=>({longitude:longitudeAt(distance),latitude:origin.lat,accuracy:5}));
        }""")
        offsets = []
        for position in positions:
            page.locator("#you").evaluate("you => you.replaceChildren()")
            page.evaluate("position => window.testPosition=position", position)
            page.locator("#locate").click()
            expect(page.locator("#you .dot")).to_have_count(1)
            offsets.append(page.evaluate("""() => {
                const center=e=>{const b=e.getBoundingClientRect();return [b.x+b.width/2,b.y+b.height/2]};
                const dot=center(document.querySelector('#you .dot')),stop=center(document.querySelector('[data-stop="51104"] .target'));
                return [dot[0]-stop[0],dot[1]-stop[1]];
            }"""))
        self.assertLessEqual(
            ((offsets[1][0]-offsets[0][0])**2+(offsets[1][1]-offsets[0][1])**2)**0.5,
            8,
        )

    def test_exact_stop_location_matches_its_marker_after_layout(self):
        page = self.page
        page.add_init_script("""Object.defineProperty(navigator, 'geolocation', {
            configurable: true,
            value: {getCurrentPosition(resolve) {
                resolve({coords: window.testPosition, timestamp: Date.now()});
            }}
        });""")
        page.set_viewport_size({"width": 1000, "height": 800})
        stops = (
            ("10912", 34.964246, 31.720202),
            ("41174", 34.997206, 31.753436),
        )
        for style in ("geography", "nyc", "chicago"):
            for stop_id, longitude, latitude in stops:
                with self.subTest(style=style, stop_id=stop_id):
                    page.goto(f"{ATLAS}?city=beit-shemesh&style={style}")
                    page.evaluate(
                        f"window.testPosition = {{longitude: {longitude}, latitude: {latitude}, accuracy: 5}}"
                    )
                    page.locator("#locate").click()
                    expect(page.locator("#you .dot")).to_have_count(1)
                    distance = page.evaluate(f"""() => {{
                        const center = element => {{
                            const box = element.getBoundingClientRect();
                            return [box.x + box.width / 2, box.y + box.height / 2];
                        }};
                        const dot = center(document.querySelector('#you .dot'));
                        const target = center(document.querySelector('[data-stop="{stop_id}"] .target'));
                        return Math.hypot(dot[0] - target[0], dot[1] - target[1]);
                    }}""")
                    self.assertLessEqual(distance, 1)

    def test_mobile_sheet_works_in_portrait_and_landscape(self):
        page = self.page
        for width, height in ((320, 700), (390, 844), (844, 390)):
            with self.subTest(width=width, height=height):
                page.set_viewport_size({"width": width, "height": height})
                page.goto(f"{ATLAS}?city=harish")
                expect(page.locator("#locate")).to_be_enabled()
                expect(page.locator("#browse")).to_be_visible()
                expect(page.locator("#key-entry")).to_be_hidden()
                page.wait_for_function("document.querySelector('#scale small').textContent.length > 0")
                self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), width)
                locate = page.locator("#locate").bounding_box()
                scale = page.locator("#scale").bounding_box()
                self.assertFalse(
                    locate["x"] < scale["x"] + scale["width"] and scale["x"] < locate["x"] + locate["width"]
                    and locate["y"] < scale["y"] + scale["height"] and scale["y"] < locate["y"] + locate["height"]
                )
                page.locator("#browse").click()
                expect(page.locator("#guide")).to_have_attribute("data-sheet", "half")
                page.locator("#tab-help").click()
                expect(page.locator("#pane-help")).to_be_visible()
                page.locator("#sheet-size").click()
                expect(page.locator("#guide")).to_have_attribute("data-sheet", "full")
                self.assertTrue(page.locator("#map-panel").evaluate("panel => panel.inert"))
                page.locator("#sheet-size").focus()
                page.keyboard.press("Tab")
                self.assertFalse(page.locator("#map-panel").evaluate("panel => panel.contains(document.activeElement)"))
                page.keyboard.press("Escape")
                expect(page.locator("#guide")).to_be_hidden()
                expect(page.locator("#browse")).to_be_focused()

    def test_escape_closes_mobile_sheet_without_clearing_stop_selection(self):
        page = self.page
        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(f"{ATLAS}?city=harish")
        stop = page.locator("#stops [data-stop]").first
        stop.click()
        self.assertIn("stop=", page.url)
        selected_url = page.url
        page.locator("#sheet-size").click()
        expect(page.locator("#guide")).to_have_attribute("data-sheet", "full")
        page.locator("#atlas").evaluate(
            "svg => svg.dispatchEvent(new KeyboardEvent('keydown', {key:'Escape', bubbles:true}))"
        )
        expect(page.locator("#guide")).to_be_hidden()
        self.assertEqual(page.url, selected_url)

    def test_desktop_scale_does_not_overlap_map_controls(self):
        page = self.page
        for width in (701, 740, 790):
            with self.subTest(width=width):
                page.set_viewport_size({"width": width, "height": 800})
                page.goto(f"{ATLAS}?city=harish")
                scale = page.locator("#scale").bounding_box()
                tools = page.locator("#tools").bounding_box()
                self.assertFalse(
                    scale["x"] < tools["x"] + tools["width"] and tools["x"] < scale["x"] + scale["width"]
                    and scale["y"] < tools["y"] + tools["height"] and tools["y"] < scale["y"] + scale["height"]
                )

    def test_a_destination_from_the_search_fits_the_closed_sheet_viewport(self):
        page = self.page
        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(f"{ATLAS}?city=harish")
        scale = "world => Number(world.getAttribute('transform').match(/scale\\(([^)]+)\\)/)[1])"
        initial_scale = page.locator("#world").evaluate(scale)
        page.locator("#browse").click()
        expect(page.locator("#guide")).to_have_attribute("data-sheet", "half")
        page.locator("#lookup").fill("Hadera")
        page.locator("#matches button").first.click()
        expect(page.locator("#guide")).to_be_hidden()
        self.assertIn("destination=", page.url)
        self.assertAlmostEqual(page.locator("#world").evaluate(scale), initial_scale, places=4)

    def test_unticking_a_route_hides_it_and_choosing_it_shows_it_again(self):
        page = self.page
        line = page.locator('#overview path[data-route="1"]').first
        box = page.locator('#palette .route-item:has([aria-label^="Route 1:"]) input')
        page.goto(f"{ATLAS}?city=karmiel&style=nyc&route=1")
        box.uncheck()
        expect(line).to_be_hidden()
        query = "Object.fromEntries(['route','exclude'].map(k=>[k,new URLSearchParams(location.search).getAll(k)]))"
        self.assertEqual(page.evaluate(query), {"route": [], "exclude": ["1"]})
        page.reload()
        expect(line).to_be_hidden()
        page.locator('#palette .route-entry[aria-label^="Route 1:"]').click()
        expect(line).to_be_visible()
        expect(box).to_be_checked()
        self.assertEqual(page.evaluate(query), {"route": ["1"], "exclude": []})

    def test_a_list_checkbox_turns_its_routes_on_or_off_together(self):
        page = self.page
        shown = """() => [...new Set([...document.querySelectorAll('#overview path[data-route]')]
            .filter(p => getComputedStyle(p).display !== 'none').map(p => p.dataset.route))].sort()"""
        page.goto(f"{ATLAS}?city=karmiel")
        everything = page.evaluate(shown)
        page.locator("#palette .all-routes input").uncheck()
        self.assertEqual(page.evaluate(shown), [])
        page.locator('#palette .route-item:has([aria-label^="Route 65:"]) input').check()
        self.assertTrue(page.evaluate("document.querySelector('#palette .all-routes input').indeterminate"))
        page.locator('#palette .route-item:has([aria-label^="Route 1:"]) input').click(modifiers=["Alt"])
        self.assertEqual(page.evaluate(shown), ["1"])
        page.locator("#reset-visibility").click()
        self.assertEqual(page.evaluate(shown), everything)

    def test_counting_every_stop_draws_more_of_a_line_in_full(self):
        page = self.page
        pale = "() => document.querySelector('#detail path[data-pale][data-route=\"65\"]').getAttribute('d').length"
        page.goto(f"{ATLAS}?city=karmiel&route=65")
        page.wait_for_function(f"({pale})() > 0")
        page.locator("#tab-appearance").click()
        page.locator("input[name=stop-rule][value=all]").check()
        self.assertEqual(page.evaluate(pale), 0)
        self.assertIn("stops=all", page.url)


    def test_ticking_a_route_with_few_stops_shows_it_without_choosing_it(self):
        page = self.page
        sparse = page.locator('#overview path[data-route="634"]').first
        box = page.locator('#sparse-palette .route-item:has([aria-label^="Route 634"]) input')
        page.goto(f"{ATLAS}?city=harish")
        expect(sparse).to_be_hidden()
        page.locator("#sparse-routes summary").click()
        box.check()
        expect(sparse).to_be_visible()
        self.assertFalse(page.evaluate("document.querySelector('#overview path[data-route=\"60\"]').classList.contains('muted')"))
        page.locator('#palette .route-entry[aria-label^="Route 60:"]').click()
        expect(sparse).to_be_visible()
        query = "Object.fromEntries(['route','add'].map(k=>[k,new URLSearchParams(location.search).getAll(k)]))"
        self.assertEqual(page.evaluate(query), {"route": ["60"], "add": ["634"]})
        page.locator("#reset-visibility").click()
        expect(sparse).to_be_hidden()

if __name__ == "__main__":
    unittest.main()
