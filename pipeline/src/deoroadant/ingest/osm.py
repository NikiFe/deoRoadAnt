"""OpenStreetMap: Olomouc Region extract from openstreetmap.fr (daily, ODbL).

The public Overpass servers were at capacity during the hackathon, and the national
Geofabrik file is 909 MB, so the 71 MB regional extract is used instead.
"""

from __future__ import annotations

from ..config import raw_dir
from ..net import download
from .manifest import Manifest

URL = "https://download.openstreetmap.fr/extracts/europe/czech_republic/olomoucky-latest.osm.pbf"
FILE = "olomoucky-latest.osm.pbf"


def main() -> None:
    out = raw_dir("osm")
    path = download(URL, out / FILE)
    m = Manifest(
        source="osm",
        title="OpenStreetMap – Olomoucký kraj extract",
        provider="OpenStreetMap contributors (extract: openstreetmap.fr)",
        licence="ODbL 1.0",
        catalogue_id="#12 / C4",
    )
    m.add(name=FILE, url=URL, note=f"{path.stat().st_size / 1e6:.1f} MB")
    m.save()
    print(f"saved {path} ({path.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
