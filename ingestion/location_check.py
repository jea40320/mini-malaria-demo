#checking the lat/long is within malawi (more or less)
import json
import math
from functools import lru_cache
from pathlib import Path

BOUNDARIES = (
    Path(__file__).resolve().parents[1]
    / "data" / "gis" / "outputs" / "malawi_districts.geojson"
)

MARGIN_KM = 5


@lru_cache(maxsize=1)
def _polygons():

    with open(BOUNDARIES, encoding="utf-8-sig") as file:
        features = json.load(file)["features"]

    polygons = []

    for feature in features:
        shape = feature["geometry"]
        parts = shape["coordinates"]

        if shape["type"] == "Polygon":
            parts = [parts]

        for rings in parts:
            xs = [point[0] for point in rings[0]]
            ys = [point[1] for point in rings[0]]
            polygons.append((min(xs), min(ys), max(xs), max(ys), rings))

    return polygons


def _edges(ring):
    return zip(ring, ring[1:] + ring[:1])


def _inside_ring(x, y, ring):

    inside = False

    for a, b in _edges(ring):
        if (a[1] > y) != (b[1] > y):
            if x < (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]) + a[0]:
                inside = not inside

    return inside


def _km_to_edge(x, y, a, b):

    squeeze = math.cos(math.radians(y))
    ax, ay = (a[0] - x) * squeeze, a[1] - y
    dx, dy = (b[0] - a[0]) * squeeze, b[1] - a[1]
    length = dx * dx + dy * dy
    along = 0 if not length else max(0, min(1, -(ax * dx + ay * dy) / length))

    return math.hypot(ax + along * dx, ay + along * dy) * 111.2


@lru_cache(maxsize=5000)
def in_malawi(latitude, longitude):

    x, y = longitude, latitude
    pad = MARGIN_KM / 100

    nearby = [
        rings for left, bottom, right, top, rings in _polygons()
        if left - pad <= x <= right + pad and bottom - pad <= y <= top + pad
    ]

    if any(
        _inside_ring(x, y, rings[0])
        and not any(_inside_ring(x, y, hole) for hole in rings[1:])
        for rings in nearby
    ):
        return True

    return any(
        _km_to_edge(x, y, a, b) <= MARGIN_KM
        for rings in nearby
        for a, b in _edges(rings[0])
    )
