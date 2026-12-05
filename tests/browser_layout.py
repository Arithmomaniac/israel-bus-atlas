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

    def test_mobile_sheet_works_in_portrait_and_landscape(self):
        page = self.page
        for width, height in ((320, 700), (390, 844), (844, 390)):
            with self.subTest(width=width, height=height):
                page.set_viewport_size({"width": width, "height": height})
                page.goto(f"{ATLAS}?city=harish")
                expect(page.locator("#locate")).to_be_enabled()
                expect(page.locator("#browse")).to_be_visible()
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
                page.locator("#sheet-size").click()
                expect(page.locator("#guide")).to_have_attribute("data-sheet", "full")
                page.keyboard.press("Escape")
                expect(page.locator("#guide")).to_be_hidden()
                expect(page.locator("#browse")).to_be_focused()


if __name__ == "__main__":
    unittest.main()
