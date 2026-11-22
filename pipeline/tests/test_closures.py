"""Which road edges a closure line takes out, on a small made-up network (metres)."""

import geopandas as gpd
from shapely.geometry import LineString

from deoroadant.features.closures_clean import covered_edges


def roads():
    rows = [
        # a main road running east, crossed by the closure line at its south end
        (1, "Hlavní", LineString([(-50, 0), (-2, 0)])),
        (2, "Hlavní", LineString([(-2, 0), (2, 0)])),  # the 4 m piece at the junction
        (3, "Hlavní", LineString([(2, 0), (50, 0)])),
        # the residential street running north from the junction, in short pieces
        (4, "Boční", LineString([(0, 0), (0, 40)])),
        (5, "Boční", LineString([(0, 40), (0, 80)])),
        (6, "Boční", LineString([(0, 80), (0, 120)])),
        # a driveway beside the street
        (7, None, LineString([(10, 60), (30, 60)])),
    ]
    hw = {1: "secondary", 2: "secondary", 3: "secondary", 7: "service"}
    return gpd.GeoDataFrame([{"edge_id": i, "name": n, "highway": hw.get(i, "residential"), "geometry": g} for i, n, g in rows], crs=32633)


def test_line_drawn_beside_the_street_closes_the_street_not_the_road_it_crosses():
    drawn = LineString([(15, -5), (15, 120)])  # 15 m off, over the main road at its south end
    assert covered_edges(drawn, False, "Boční", roads()) == [4, 5, 6]


def test_line_on_the_street_leaves_crossing_pieces_open():
    on = LineString([(0, -3), (0, 120)])
    assert covered_edges(on, True, "Boční", roads()) == [4, 5, 6]


def test_unnamed_place_falls_back_to_roads_along_the_line():
    drawn = LineString([(-50, 3), (50, 3)])
    assert covered_edges(drawn, False, "Nedvězí", roads()) == [1, 2, 3]


def test_curved_street_counts_when_it_bends_along_the_line():
    net = gpd.GeoDataFrame([{"edge_id": 8, "name": "Oblouková", "highway": "residential", "geometry": LineString([(0, 0), (40, 0), (70, 30)])}], crs=32633)
    drawn = LineString([(0, 2), (40, 2), (68, 30)])
    assert covered_edges(drawn, True, "Oblouková", net) == [8]


def test_abbreviated_name_and_closed_sidewalk():
    net = gpd.GeoDataFrame([{"edge_id": 9, "name": "tř. Svobody", "highway": "tertiary", "geometry": LineString([(0, 0), (0, 100)])}], crs=32633)
    drawn = LineString([(12, 0), (12, 100)])
    assert covered_edges(drawn, False, "třída Svobody", net) == [9]
    assert covered_edges(drawn, False, "tř. Svobody (chodník)", net) == []


def test_of_two_roads_with_one_name_the_one_along_more_of_the_line():
    # Jižní: a main road and a side street both carry the name; the line runs between them, nearer the main
    # road, but along the side street for longer
    net = gpd.GeoDataFrame([
        {"edge_id": 10, "name": "Jižní", "highway": "secondary", "geometry": LineString([(0, 8), (60, 8)])},
        {"edge_id": 11, "name": "Jižní", "highway": "residential", "geometry": LineString([(0, -17), (60, -17)])},
        {"edge_id": 12, "name": "Jižní", "highway": "residential", "geometry": LineString([(60, -17), (120, -17)])},
    ], crs=32633)
    drawn = LineString([(0, 0), (120, 0)])
    assert covered_edges(drawn, False, "Jižní", net) == [11, 12]
