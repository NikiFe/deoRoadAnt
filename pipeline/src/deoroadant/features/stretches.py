"""Street stretches: the unit a planner means by "this street".

Grouping every segment of one name within a kilometre or two glued, for example, the calm boulevard of
17. listopadu by the park to the busy arterial of the same name past Envelopa. A stretch instead follows a
named street only where it goes on straight:
  - at a junction (three or more segments meet) the street continues when it turns less than 35 degrees,
    measured over the first 40 m on each side, so a right-angle turn at a crossroads starts a new stretch;
  - without a junction it follows the road through curves up to 70 degrees;
  - the two carriageways of a dual road (same name, parallel, within 35 m) are one stretch.
Output: data/processed/stretches.parquet with edge_id, stretch (an int id) and the stretch's name.
"""

from __future__ import annotations

from collections import defaultdict

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

JUNCTION_TURN = np.radians(35)
CURVE_TURN = np.radians(70)
LOOK_M = 40.0
TWIN_M = 35.0


def _dir_from(geom, at_start: bool) -> np.ndarray:
    """Unit vector leaving the node along the segment, over its first 40 m."""
    g = geom if at_start else geom.reverse()
    end = g.interpolate(min(LOOK_M, g.length))
    d = np.array([end.x - g.coords[0][0], end.y - g.coords[0][1]])
    return d / (np.linalg.norm(d) or 1.0)


def build(e: gpd.GeoDataFrame) -> pd.DataFrame:
    """e: edge_id, u, v, name, geometry in a metric CRS (already the web's segments, names inferred)."""
    e = e.reset_index(drop=True)
    n = len(e)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    names = e["name"].tolist()
    at = defaultdict(list)  # node -> [(segment, leaves from its start?)]
    for i, (u, v) in enumerate(zip(e.u, e.v)):
        at[u].append((i, True))
        at[v].append((i, False))
    for node, inc in at.items():
        limit = JUNCTION_TURN if len(inc) >= 3 else CURVE_TURN
        for a in range(len(inc)):
            i, si = inc[a]
            if not names[i]:
                continue
            di = _dir_from(e.geometry[i], si)
            for b in range(a + 1, len(inc)):
                j, sj = inc[b]
                if names[j] != names[i]:
                    continue
                dj = _dir_from(e.geometry[j], sj)
                # going straight on: leaving along j is the reverse of arriving along i
                turn = np.arccos(np.clip(float(np.dot(-di, dj)), -1, 1))
                if turn <= limit:
                    union(i, j)
    # twin carriageways
    mids = np.array([[g.interpolate(0.5, normalized=True).x, g.interpolate(0.5, normalized=True).y] for g in e.geometry])
    tree = cKDTree(mids)
    for i, j in tree.query_pairs(TWIN_M):
        if names[i] and names[i] == names[j]:
            c1, c2 = np.asarray(e.geometry[i].coords), np.asarray(e.geometry[j].coords)
            d1, d2 = c1[-1] - c1[0], c2[-1] - c2[0]
            cos = abs(np.dot(d1, d2)) / ((np.linalg.norm(d1) * np.linalg.norm(d2)) or 1)
            if cos > 0.85:
                union(i, j)
    roots = [find(i) for i in range(n)]
    ids = {r: k for k, r in enumerate(dict.fromkeys(roots))}
    return pd.DataFrame({"edge_id": e.edge_id.values, "stretch": [ids[r] for r in roots], "name": names})
