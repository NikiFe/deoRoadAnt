"""City of Olomouc ArcGIS layers (parking, lamps, sidewalks, buildings, land-use plan …) → data/raw/city/.

Plan section B plus catalogue #20 to #23. Licence per layer: CC BY 4.0 when the layer is in the
opendata.olomouc.eu catalogue (or its ArcGIS item states it), otherwise "unstated (publicly
queryable)". ReKola 2018 holds 4.06 M GPS waypoints; by default only the trip start/end points
are fetched (bike-share OD), pass --rekola-waypoints for the full traces (~4,000 requests).

Run from pipeline/:  uv run python -I -m deoroadant.ingest.city_layers [--rekola-waypoints]
"""

from __future__ import annotations

import argparse
import re
import sys

from ..config import raw_dir
from .manifest import Manifest
from .perception import (
    AGOL_PORTAL,
    CITY_HUB,
    CITY_ROOT,
    LayerSpec,
    ascii_snake,
    finish,
    ingest,
    list_services,
    make_licence_resolver,
)

FIXED = [
    LayerSpec("vrstvy", layers={
        4: "obyv_2024_10_01",  # population per address point, Oct 2024
        5: "budova",
        7: "parkovani_kolme",
        8: "parkovani_plochy",
        9: "parkovani_podelne",
        10: "parkovani_sikme",
        11: "pasport_chodniky",
    }),
    LayerSpec("Verejne_osvetleni_stitky", layers={0: "verejne_osvetleni"}),
    LayerSpec("Data_UZ_ZXA", layers={1: "uzemni_plan_doprava_linie"}),  # DTO_doprava_l: dopr_kateg, Druh_obj
    LayerSpec("Zimní_údržba_komunikací_view", layers={4: "zimni_udrzba_komunikace", 5: "zimni_udrzba_chodniky"}),
    LayerSpec("Oblasti_parkování_20240101", layers={17: "oblasti_parkovani_20240101"}),
    LayerSpec("POI_merged", layers={0: "poi_merged"}),
    LayerSpec("KMC_indikatory", layers={0: "kmc_indikatory"}),
    LayerSpec("Cyklostezky_Olomouc", layers={0: "cyklostezky"}),
    # Bike racks: stojany_OL is the catalogued layer (#21); the SMOl view adds city-owned
    # stands and bike boxes (its layer 2 "Neschválená místa" = rejected sites, not fetched).
    LayerSpec("stojany_OL", layers={0: "stojany_kola"}),
    LayerSpec("Cyklostojany_SMOl_view", layers={0: "cyklostojany_smol_stojany", 1: "cyklostojany_smol_boxy"}),
    LayerSpec("Brownfieldy", layers={0: "brownfieldy"}),
    LayerSpec("Sdílená_cyklodoprava_ReKola_2017", layers={0: "rekola_2017"}),
    LayerSpec("Sdílená_cyklodoprava_ReKola_2018", layers={0: "rekola_2018_start_end"},
              where="type IN ('start','end')", note="trip start/end points only; waypoints via --rekola-waypoints"),
    LayerSpec("Silnice_OA", layers={0: "silnice_oa"}),
]


def discovered(listing: dict[str, set[str]]) -> list[LayerSpec]:
    """Paid-parking zone service(s) by prefix, and the newest land-price map (Cenová mapa)."""
    specs = []
    zps = sorted(n for n in listing if n.startswith("Zóny_placeného_stání"))
    for name in zps:
        specs.append(LayerSpec(name, stem=ascii_snake(name).replace("_olomouc", "") if len(zps) == 1 else ascii_snake(name)))
    if not zps:
        print("WARNING: no service starting with 'Zóny_placeného_stání' in the listing", file=sys.stderr)
    years = {}
    for name in listing:
        m = re.fullmatch(r"(?:Cenová_mapa_|CM_?)(\d{4})", name)
        if m:
            years[int(m.group(1))] = name
    if years:
        newest = max(years)
        specs.append(LayerSpec(years[newest], stem=f"cenova_mapa_{newest}"))
    else:
        print("WARNING: no Cenová mapa service in the listing", file=sys.stderr)
    return specs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--rekola-waypoints", action="store_true", help="also fetch the 4 M ReKola 2018 GPS waypoints")
    args = ap.parse_args(argv)

    listing = list_services(CITY_ROOT)
    specs = FIXED + discovered(listing)
    if args.rekola_waypoints:
        specs.append(LayerSpec("Sdílená_cyklodoprava_ReKola_2018", layers={0: "rekola_2018_waypoints"},
                               where="type = 'waypoint'"))
    manifest = Manifest(
        source="city",
        title="Statutární město Olomouc – ArcGIS layers (parking, lamps, sidewalks, buildings, land use, cycling)",
        provider="Statutární město Olomouc",
        licence="CC BY 4.0",
        catalogue_id="B, #20-#23",
    )
    licence = make_licence_resolver(CITY_HUB, portal=AGOL_PORTAL, unlisted="unstated (publicly queryable)")
    failures = ingest(specs, root=CITY_ROOT, out_dir=raw_dir("city"), manifest=manifest,
                      licence=licence, listing=listing)
    return finish(manifest, failures)


if __name__ == "__main__":
    sys.exit(main())
