"""The cities the atlas covers, and where each one's files live.

A route-direction is local to a city if it makes at least ``REAL_STOPS`` stops there at which
riders may both board and alight, whatever its number. One that also leaves the city is drawn
only from its first to its last stop in the city, and the map says where it goes.
"""

from dataclasses import dataclass
from pathlib import Path

REAL_STOPS = 3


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

    def contains(self, city, stop_name):
        return city == self.he or city in self.areas or stop_name in self.stops

    @property
    def processed(self):
        return Path("data/processed")/self.slug

    @property
    def osm(self):
        return Path("data/raw")/f"osm-{self.slug}.json"

    @property
    def families(self):
        return Path("config/families")/f"{self.slug}.csv"

    @property
    def review(self):
        return Path("output")/self.slug

    def page_for(self, style):
        return Path("output")/(f"{self.slug}.html" if style == "nyc" else f"{self.slug}-{style}.html")


# Map styles, each a page per city: Hebrew and English names for the picker.
STYLES = {"nyc": ("מפה גאוגרפית", "NYC-style map"), "chicago": ("תרשים קווים", "Chicago-style diagram")}


CITIES = {city.slug: city for city in (
    # The north industrial district (Har Tuv and the Nesher works) is part of Beit Shemesh here.
    City("beit-shemesh", "בית שמש", "Beit Shemesh", areas=("מפעלי נחם הר טוב",), stops=("איזור התעשיה נשר",),
         major=("רמת בית שמש", "גבעת שרת")),
    City("harish", "חריש", "Harish"),
)}
DEFAULT = CITIES["beit-shemesh"]


def city_argument(parser):
    parser.add_argument("--city", choices=sorted(CITIES), default=DEFAULT.slug)
