"""The cities the atlas covers, and where each one's files live.

A route-direction is local to a city if it makes at least ``REAL_STOPS`` stops there at which
riders may both board and alight, whatever its number, not counting stops on the city's
``highways``. One that also leaves the city is drawn
only from its first to its last stop in the city, and the map says where it goes. A direction
with at most ``LIMITED_TRIPS`` trips on the service date is limited service, drawn dashed.
"""

from dataclasses import dataclass
from pathlib import Path

REAL_STOPS = 3
LIMITED_TRIPS = 14


@dataclass(frozen=True)
class City:
    slug: str
    he: str
    """The city's name as GTFS ``stop_desc`` gives it."""
    en: str
    areas: tuple = ()
    """Other GTFS localities that count as part of the city."""
    stops: tuple = ()
    """Stop names, in other localities, that count as part of the city."""
    major: tuple = ()
    """Place labels containing any of these names are shown at overview zoom."""
    extent: tuple = ()
    """What ``areas`` and ``stops`` add to the city, in Hebrew and English, for the page's rules."""
    highways: tuple = ()
    """Roads through the city, as GTFS gives a stop's street, whose stops do not count towards a
    route's stops in the city: a route calling only at its junctions passes the city by."""
    passing: tuple = ()
    """``highways`` in Hebrew and English, for the page's rules."""
    boundary: int = 0
    """The OpenStreetMap relation of the city's municipal boundary, for finding a rider on the map."""

    def contains(self, city, stop_name):
        return city == self.he or city in self.areas or stop_name in self.stops

    @property
    def processed(self):
        return Path("data/processed")/self.slug

    @property
    def osm(self):
        return Path("data/raw")/f"osm-{self.slug}.json"

    @property
    def landmarks(self):
        return Path("data/raw")/f"osm-{self.slug}-landmarks.json"

    @property
    def families(self):
        return Path("config/families")/f"{self.slug}.csv"

    @property
    def boundary_file(self):
        return Path("config/boundaries")/f"{self.slug}.geojson"

    @property
    def review(self):
        return Path("output")/self.slug

    @property
    def map_file(self):
        """This city's map, relative to the page (``output/index.html``) that loads it."""
        return Path("maps")/f"{self.slug}.js"

    @property
    def grid_file(self):
        """Its octilinear layouts, which the page loads when the grid is first switched on."""
        return Path("maps")/f"{self.slug}-grid.js"


# Layout presets: Hebrew and English names for the picker, from the truest to the most abstract.
PRESETS = {"geography": ("גאוגרפיה מקורית", "Actual geography"), "nyc": ("מפה בסגנון ניו יורק", "NYC-style map"),
           "chicago": ("תרשים בסגנון שיקגו", "Chicago-style diagram")}
DEFAULT_PRESET = "nyc"


CITIES = {city.slug: city for city in (
    # The north industrial district (Har Tuv and the Nesher works) is part of Beit Shemesh here.
    City("beit-shemesh", "בית שמש", "Beit Shemesh", areas=("מפעלי נחם הר טוב",), stops=("איזור התעשיה נשר",),
         major=("רמת בית שמש", "גבעת שרת"), boundary=1379449,
         extent=("כולל אזור התעשייה הר טוב ותחנת אזור התעשייה נשר.",
                 "Including the Har Tuv industrial area and the Nesher industrial-zone stop.")),
    City("harish", "חריש", "Harish", boundary=1398023),
    # Intercity routes call at the Highway 85 junctions without serving the town.
    City("karmiel", "כרמיאל", "Karmiel", highways=("85",), boundary=1387990,
         passing=("לא נספרות תחנות בכביש 85.", "Stops on Highway 85 do not count.")),
)}
DEFAULT = CITIES["beit-shemesh"]


def city_argument(parser):
    parser.add_argument("--city", choices=sorted(CITIES), default=DEFAULT.slug)
