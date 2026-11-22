"""Czech labels and units for model features (UI, AI fact packets, slides)."""

FEATURE_CS: dict[str, tuple[str, str]] = {
    # name: (label, unit)
    "log_aadt": ("Intenzita automobilové dopravy", "voz./den"),
    "heavy_share": ("Podíl nákladních vozidel", "%"),
    "maxspeed_kmh": ("Povolená rychlost", "km/h"),
    "lanes": ("Počet jízdních pruhů", ""),
    "road_rank": ("Kategorie komunikace", ""),
    "oneway": ("Jednosměrný provoz", ""),
    "signals_on": ("Světelná signalizace na úseku", ""),
    "crossings_on": ("Přechody na úseku", ""),
    "calming_on": ("Prvky zklidnění dopravy", ""),
    "intersections_at_ends": ("Křižovatky na koncích úseku", ""),
    "log_btw_walk": ("Význam pro pěší (síťová poloha)", ""),
    "log_btw_bike": ("Význam pro cyklisty (síťová poloha)", ""),
    "lamps_per_100m": ("Veřejné osvětlení", "lamp/100 m"),
    "sidewalk_m2_per_m": ("Plocha chodníků", "m²/m"),
    "sidewalk_mean_state": ("Stav chodníků (0 bezvadný, 3 nedostatečný)", ""),
    "buildings_30m": ("Počet budov v okolí 30 m", ""),
    "floors_mean_30m": ("Průměrná podlažnost okolní zástavby", "podlaží"),
    "built_share_30m": ("Zastavěnost okolí 30 m", "%"),
    "log_residents": ("Obyvatelé v okolí 150 m", "osob"),
    "share_65plus_150m": ("Podíl seniorů 65+", "%"),
    "share_0_14_150m": ("Podíl dětí do 14 let", "%"),
    "zone_day_pop_density": ("Denní hustota osob (mikrozóna)", "osob/km²"),
    "zone_night_pop_density": ("Noční hustota osob (mikrozóna)", "osob/km²"),
    "poi_150m": ("Služby a cíle v okolí 150 m", ""),
    "schools_300m": ("Školy v okolí 300 m", ""),
    "playgrounds_150m": ("Hřiště v okolí 150 m", ""),
    "pt_departures_150m": ("Odjezdy MHD v okolí 150 m (všední den)", "odj./den"),
    "green_share_50m": ("Podíl zeleně v okolí 50 m", "%"),
    "trees_per_100m": ("Stromy podél ulice (OpenStreetMap)", "stromů/100 m"),
    "canopy_road": ("Koruny stromů nad ulicí", "%"),
    "canopy_15m": ("Koruny stromů do 15 m", "%"),
    "canopy_50m": ("Koruny stromů do 50 m", "%"),
    "trees_aerial_per_100m": ("Stromy podél ulice (letecký snímek)", "stromů/100 m"),
    "crown_15m": ("Koruny stromů do 15 m (letecký snímek)", "%"),
    "green_aerial_50m": ("Zeleň do 50 m (letecký snímek)", "%"),
    "zone_tree_cover": ("Pokryvnost stromů (mikrozóna)", "%"),
    "zone_surface_temp": ("Povrchová teplota (mikrozóna)", "°C"),
    "land_price_czk_m2": ("Cena pozemků (cenová mapa)", "Kč/m²"),
    "dist_brownfield_m": ("Vzdálenost od brownfieldu", "m"),
    "parking_per_100m": ("Parkovací stání podél ulice", "stání/100 m"),
    "acc_25m": ("Dopravní nehody 2023 až 2026 (do 25 m)", ""),
    "acc_pedestrian_25m": ("Nehody s chodci 2023 až 2026", ""),
    "plan_main_network": ("Základní komunikační síť (územní plán)", ""),
    "plan_pedestrian": ("Pěší propojení (územní plán)", ""),
    "plan_cycle": ("Cyklistická komunikace (územní plán)", ""),
    "winter_priority": ("Pořadí zimní údržby", ""),
    "surface_code": ("Povrch vozovky", ""),
    "cycleway_tag": ("Cyklopruh / cyklostezka", ""),
    "is_pedestrian_street": ("Pěší zóna", ""),
}

TARGET_CS: dict[str, str] = {
    "overall_neg": "Celkový dojem (nepříjemnost)",
    "fear_day": "Pocit nebezpečí ve dne",
    "fear_night": "Pocit nebezpečí po setmění",
    "heat_neg": "Nepohoda v letním horku",
    "traffic_nuisance": "Obtěžování dopravou a hlukem",
}

# reasons people wrote on the perception maps (features/reasons.py), as labelled by the language model
REASON_CS: dict[str, str] = {
    "lide_bez_domova": "lidé bez domova", "alkohol_drogy": "alkohol a drogy", "obtezovani": "skupiny lidí a obtěžování",
    "kradeze_napadeni": "krádeže a napadení", "osvetleni": "osvětlení a tma", "skryta_mista": "podchody a skrytá místa",
    "automobilova_doprava": "provoz a chování řidičů", "prechody_krizovatky": "přechody a křižovatky",
    "chodniky_povrchy": "chodníky a povrchy", "cyklo_infrastruktura": "cyklistická infrastruktura",
    "cistota_udrzba": "nepořádek a údržba", "zelen_stin": "zeleň a stín", "voda_ochlazeni": "voda a ochlazení",
    "vitr_chlad": "vítr a chlad", "mhd_zastavky": "MHD a zastávky",
}
for _t in ("overall_neg", "fear_day", "fear_night", "heat_neg", "traffic_nuisance"):
    for _c, _label in REASON_CS.items():
        FEATURE_CS[f"rs_{_t}_{_c}"] = (f"V okolí lidé uvádějí: {_label}", "podíl")
    FEATURE_CS[f"rs_{_t}_density"] = ("Počet zmínek v okolí", "")

# What can honestly be offered as a cause for each score (web/src/overview.ts keeps the same lists). The model also
# leans on traits that only tell the kind of place (who lives there, an area's averages, a position in the network);
# those shape its numbers but are never given as a reason. What people wrote is told in its own sentence.
_TRAFFIC = {"log_aadt", "heavy_share", "maxspeed_kmh", "lanes", "road_rank", "calming_on", "signals_on", "crossings_on"}
_BUILT = {"buildings_30m", "built_share_30m", "floors_mean_30m"}
_GREEN = {"green_share_50m", "trees_per_100m", "canopy_road", "canopy_15m", "canopy_50m",
          "trees_aerial_per_100m", "crown_15m", "green_aerial_50m"}
_WALK = {"sidewalk_mean_state", "sidewalk_m2_per_m", "is_pedestrian_street", "lamps_per_100m"}
_SAFETY = {"acc_25m", "acc_pedestrian_25m", "dist_brownfield_m"}
# (departures and shop counts mostly stand for a hub such as the station, so they are not offered as causes)
_ACTIVITY = {"parking_per_100m"}
PLAUSIBLE: dict[str, set[str]] = {
    "pohoda": _TRAFFIC | _BUILT | _GREEN | _WALK | _SAFETY | _ACTIVITY,
    "bezpeci_den": _TRAFFIC | _WALK | _SAFETY | _ACTIVITY | {"built_share_30m", "buildings_30m"},
    "bezpeci_noc": _TRAFFIC | _WALK | _SAFETY | _ACTIVITY | {"built_share_30m", "buildings_30m"},
    "teplo": _GREEN | _BUILT | {"zone_surface_temp", "zone_tree_cover", "sidewalk_m2_per_m"},
    "klid": _TRAFFIC | _BUILT | _GREEN | {"is_pedestrian_street"},
}


def plausible(feature: str, value, key: str) -> bool:
    """A factor the explanations may name for this score: a plausible cause, near enough to matter."""
    if feature not in PLAUSIBLE.get(key, set()) or value is None:
        return False
    return not (feature == "dist_brownfield_m" and value > 400)
