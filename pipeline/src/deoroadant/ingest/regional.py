"""Olomouc Region open data (gisint OpenData services) → data/raw/regional/.

Catalogue #25/#26 and plan section B: ENCLOD parking zones, traffic-profile and weather-station
locations, public-transport stops and lines, the SSOK winter-maintenance road list and SSOK
tenders, road bridges, and schools / health / social facilities. Region-wide point and line
layers keep only features intersecting config.BBOX (bridges: BBOX + 5 km). The large ENCLOD
count and weather TABLES are ingested by another module, not here.

Licence per layer from the regional catalogue (www.dataok.cz): CC0 for ENCLOD and most
"opendata" layers, "unstated" for layers the catalogue does not list.

Run from pipeline/:  uv run python -I -m deoroadant.ingest.regional
"""

from __future__ import annotations

import sys

from ..config import BBOX, raw_dir
from .manifest import Manifest
from .perception import LayerSpec, bbox_with_margin, finish, ingest, list_services, make_licence_resolver

ROOT = "https://gisint.kr-olomoucky.cz/int/rest/services"
FOLDER = "OpenData"
HUB = "https://www.dataok.cz"
BRIDGE_BOX = bbox_with_margin(BBOX, 5000)


def specs() -> list[LayerSpec]:
    od = f"{FOLDER}/"
    return [
        LayerSpec(od + "parkovací_zóny_v_Olomouci", stem="parkovaci_zony"),
        LayerSpec(od + "dopravní_profily_v_Olomouci", stem="dopravni_profily"),
        LayerSpec(od + "meteostanice_města_Olomouc", stem="meteostanice"),
        LayerSpec(od + "zastávky_hromadné_dopravy_v_Olomouckém_kraji", stem="zastavky_hd", clip=BBOX),
        LayerSpec(od + "linky_hromadné_dopravy_v_Olomouckém_kraji", stem="linky_hd", clip=BBOX),
        LayerSpec(od + "plán_zimní_údržby_silnic_Olomouckého_kraje", stem="plan_zimni_udrzby_silnic"),
        LayerSpec(od + "veřejné_zakázky_Správy_silnic_Olomouckého_kraje", layers={1: "verejne_zakazky_ssok"}),
        LayerSpec(od + "silniční_mosty", stem="silnicni_mosty", clip=BRIDGE_BOX, note="bbox = city BBOX + 5 km"),
        LayerSpec(od + "základní_školy", stem="zakladni_skoly", clip=BBOX),
        LayerSpec(od + "mateřské_školy", stem="materske_skoly", clip=BBOX),
        LayerSpec(od + "střední_školy", stem="stredni_skoly", clip=BBOX),
        LayerSpec(od + "vyšší_odborné_školy", stem="vyssi_odborne_skoly", clip=BBOX),
        LayerSpec(od + "zdravotnická_zařízení", stem="zdravotnicka_zarizeni", clip=BBOX),
        LayerSpec(od + "zařízení_sociálních_služeb_v_Olomouckém_kraji", stem="zarizeni_socialnich_sluzeb", clip=BBOX),
    ]


def main() -> int:
    manifest = Manifest(
        source="regional",
        title="Olomoucký kraj – OpenData (ENCLOD layers, public transport, SSOK roads, bridges, facilities)",
        provider="Olomoucký kraj / Správa silnic Olomouckého kraje / EnCLOD",
        licence="CC0",
        catalogue_id="#25/#26",
    )
    licence = make_licence_resolver(HUB, portal=None, unlisted="unstated", enclod_cc0=True)
    failures = ingest(specs(), root=ROOT, out_dir=raw_dir("regional"), manifest=manifest,
                      licence=licence, listing=list_services(ROOT, FOLDER))
    return finish(manifest, failures)


if __name__ == "__main__":
    sys.exit(main())
