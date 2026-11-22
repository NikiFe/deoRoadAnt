"""Olomouc micro-zones v2 (61 polygons, 91 indicator fields) → data/raw/microzones/.

Catalogue #3. Only layer 2 ("v2") of Agregace_hotovo_v2_gdb; it links each zone to the
traffic profiles and climate points (traffic_profiles, traffic_profile_ids, climate_point_ids,
JSON-like strings). No licence is stated on the service or its ArcGIS item.

Run from pipeline/:  uv run python -I -m deoroadant.ingest.microzones
"""

from __future__ import annotations

import sys

from ..config import raw_dir
from .manifest import Manifest
from .perception import AGOL_PORTAL, LayerSpec, finish, ingest, list_services, make_licence_resolver

ROOT = "https://services1.arcgis.com/AGrMjSBR7fxJYLfU/arcgis/rest/services"
SERVICE = "Agregace_hotovo_v2_gdb"


def main() -> int:
    manifest = Manifest(
        source="microzones",
        title="Mikrozóny Olomouce – agregované ukazatele (v2)",
        provider="EnCLOD / Univerzita Palackého (organiser dataset #3)",
        licence="unstated",
        catalogue_id="#3",
    )
    try:
        listing = list_services(ROOT)
    except Exception as exc:  # noqa: BLE001 - the service itself may still answer
        print(f"WARNING: service listing unavailable ({exc}); probing {SERVICE} directly", file=sys.stderr)
        listing = None
    licence = make_licence_resolver(None, portal=AGOL_PORTAL, unlisted="unstated")
    failures = ingest([LayerSpec(SERVICE, layers={2: "mikrozony_v2"})], root=ROOT, out_dir=raw_dir("microzones"),
                      manifest=manifest, licence=licence, listing=listing)
    return finish(manifest, failures)


if __name__ == "__main__":
    sys.exit(main())
