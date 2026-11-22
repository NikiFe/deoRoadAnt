"""Names for unnamed road segments, on a small made-up network (metres)."""

import geopandas as gpd
import pandas as pd
from shapely.geometry import LineString

from deoroadant.features.names import infer_names, road_label


def net(rows):
    return gpd.GeoDataFrame(
        [{"edge_id": i, "u": u, "v": v, "highway": h, "name": n, "ref": r, "junction": j} for i, (u, v, h, n, r, j, _) in enumerate(rows)],
        geometry=[LineString(g) for *_, g in rows], crs=32633)


def test_bridge_takes_the_name_of_the_street_it_continues():
    # Tovární, an unnamed bridge with only the road number, Tovární again; and a side street at an angle
    e = net([
        (1, 2, "secondary", "Tovární", "635", None, [(0, 0), (100, 0)]),
        (2, 3, "secondary", None, "635;646", None, [(100, 0), (160, 0)]),
        (3, 4, "secondary", "Tovární", "635", None, [(160, 0), (260, 0)]),
        (2, 5, "residential", "Boční", None, None, [(100, 0), (100, 80)]),
    ])
    names, kind = infer_names(e)
    assert names[1] == "Tovární" and kind[1] == "next"
    assert kind[0] == "osm" and names[3] == "Boční"


def test_a_chain_of_unnamed_pieces_fills_from_both_ends():
    e = net([
        (1, 2, "tertiary", "Holická", None, None, [(0, 0), (100, 0)]),
        (2, 3, "tertiary", None, None, None, [(100, 0), (150, 0)]),
        (3, 4, "tertiary", None, None, None, [(150, 0), (200, 0)]),
        (4, 5, "tertiary", "Holická", None, None, [(200, 0), (300, 0)]),
    ])
    names, _ = infer_names(e)
    assert list(names) == ["Holická"] * 4


def test_a_side_road_at_a_right_angle_is_not_renamed():
    e = net([
        (1, 2, "residential", "Hlavní", None, None, [(0, 0), (100, 0)]),
        (2, 3, "residential", None, None, None, [(100, 0), (100, 100)]),
    ])
    names, kind = infer_names(e)
    assert pd.isna(names[1]) and pd.isna(kind[1])


def test_ramps_roundabouts_and_road_numbers_get_descriptions():
    e = net([
        (1, 2, "primary", "Velkomoravská", "46", None, [(0, 0), (100, 0)]),
        (3, 2, "primary_link", None, None, None, [(50, 60), (100, 0)]),
        # a roundabout ring of two pieces with Brněnská and Velkomoravská meeting it
        (2, 6, "primary", None, None, "roundabout", [(100, 0), (130, 30)]),
        (6, 2, "primary", None, None, "roundabout", [(130, 30), (100, 0)]),
        (6, 7, "primary", "Brněnská", "35", None, [(130, 30), (200, 100)]),
        (8, 9, "secondary", None, "635", None, [(500, 500), (600, 500)]),
    ])
    names, kind = infer_names(e)
    assert names[1] == "Velkomoravská, nájezd" and kind[1] == "ramp"
    assert names[2] == names[3] and names[2].startswith("Kruhový objezd") and "Brněnská" in names[2]
    assert names[5] == "Silnice II/635" and kind[5] == "road"


def test_road_label():
    assert road_label("635;646") == "Silnice II/635"
    assert road_label("35") == "Silnice I/35"
    assert road_label("4434") == "Silnice III/4434"
    assert road_label("D35") == "Dálnice D35"
    assert road_label(None) is None

