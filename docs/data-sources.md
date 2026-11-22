# Použitá data

Všechna data jsou veřejná. Nic z nich se neukládá do repozitáře, stahují je moduly v `pipeline/src/deoroadant/ingest/`. Staženo 20. a 21. 11. 2026.

## Senzory a doprava v Olomouci

| Zdroj | Co z něj bereme | Kde v projektu | Licence |
|---|---|---|---|
| Městský portál senzorů Invipo (`olomouc.invipo.cz`) | detektory na 39 světelných křižovatkách po 10 minutách od 1. 4. 2026, dopravní události NDIC od prosince 2022, parkoviště | model dopravy, ověření na skutečných uzavírkách, přehrávání provozu, archiv uzavírek | ODbL |
| CITIQ, dopravní profily a sčítače (`olomouc.citiq.cloud`, krajská vrstva ENCLOD) | počty vozidel po 15 minutách, třídy vozidel | model dopravy, přehrávání provozu | CC0 (krajská data), veřejné API |
| Telraam (`telraam.net`, proxy `olomouc.digital`) | auta, cyklisté a chodci na 3 úsecích | model dopravy, přehrávání provozu | CC BY-NC |
| Dopravní uzavírky města (`api-cmsol1.olomouc.eu/mapa/dopravni-uzavirky`) | dnešní uzavírky s geometrií, typ, termín | mapa uzavírek, odpovědi o uzavírkách | neuvedena |
| Mikrozóny města v2 (ArcGIS města) | denní a noční počet lidí, firmy, služby, parkování | poptávka v simulaci, okolí ulic | neuvedena |
| Pocitové mapy Olomouce 2015 až 2025 (portál města) | přes 30 000 značek: příjemné, nepříjemné, strach ve dne a v noci, horko, hluk | cíl modelu vnímání | CC BY 4.0 |
| Bezpečná cesta 2026 (vrstva města) | 345 značek o nebezpečných místech | kontrola modelu vnímání na novějších datech | neuvedena |
| Vrstvy města (ArcGIS `W4pu2xsRj3cVEctz`) | obyvatelé podle adres 2024, budovy, lampy, pasport chodníků, body zájmu, cenová mapa, brownfieldy, parkovací stání, zimní údržba, územní plán | rysy ulic, poptávka v simulaci, správce silnice | neuvedena |

## Celostátní a krajská data

| Zdroj | Co z něj bereme | Kde v projektu | Licence |
|---|---|---|---|
| ŘSD, celostátní sčítání dopravy 2025 (`geoportal.rsd.cz`, ScitaniDopravy) | intenzity po úsecích včetně nákladních vozidel | trénink modelu dopravy, podíl kamionů | CC BY-SA |
| ŘSD, silniční síť se správci (WMS_ULS) | správce silnice (ŘSD, kraj) | správce v panelu ulice, zátěž kamiony podle správce | CC BY-SA |
| Olomoucký kraj, otevřená data (`gisint.kr-olomoucky.cz`) | zastávky a linky MHD, plán zimní údržby, mosty, zakázky SSOK | rysy ulic, správce | CC0 |
| DPMO, jízdní řády GTFS | odjezdy MHD u každé ulice | rysy modelu vnímání | neuvedena |
| Policie ČR, dopravní nehody s polohou | nehody 2023 až 2026 do 25 m od ulice | rysy modelu vnímání | otevřená data |
| ČHMÚ, stanice Olomouc-Holice | srážky a vítr | kalendář a počasí pro model dopravy | CC BY |
| OpenStreetMap (Geofabrik, Olomoucký kraj) | silniční síť, pruhy, rychlosti, povrch, omezení pro nákladní auta, tramvaje, místa | graf pro trasování a simulaci, mapa | ODbL |
| OpenFreeMap (podklad Positron) | podkladová mapa | mapa v aplikaci | OpenMapTiles a OSM, uvedeno v mapě |
| Meta a WRI, mapa výšky stromů (Tolan a kol. 2024, rozlišení 1 m) | koruny stromů vyšší než 3 m | stromy a stín u ulic, model vnímání | CC BY 4.0 |

## Co z dat počítáme

| Výstup | Metoda | Ověření |
|---|---|---|
| Model dopravy (auta za pracovní den na každém úseku) | LightGBM, učení na sčítání ŘSD, CITIQ a Telraam, skupinová křížová validace | typická chyba 18 % proti sčítání ŘSD a 28 % přes všechny zdroje; na 30 křižovatkách se smyčkami, které model neviděl, je medián poměru 1,13 a 70 % odhadů mezi 0,67× a 1,5× |
| Model vnímání (pohoda, bezpečí ve dne a v noci, horko, klid od dopravy) | LightGBM s monotónními omezeními, prostorová křížová validace po blocích 500 m | vážené R² 0,49 pro pohodu, průměrná chyba 13 bodů ze 100 |
| Simulace provozu | gravitační model poptávky, stochastické přiřazení na síť s kongescí, přesun části jízd na jiné druhy dopravy | uzavírka Wolkerovy v říjnu 2026: správný směr na 7 z 11 křižovatek s jasnou změnou; na nejbližší naměřeno +15,4 %, simulace +21,4 % |
| Stín a výhled na oblohu | výšky budov z registru města a koruny stromů na mřížce 1 m, slunce hodinu po hodině 15. července | |
| Přehrávání provozu | hodinové hodnoty čidel proti obvyklé hodnotě stejné hodiny a typu dne | |
