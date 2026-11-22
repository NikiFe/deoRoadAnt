# Co všechno lze v prezentaci říct

Zásobník, ze kterého se podle zvolené struktury vybere pětiminutový výklad. U každého čísla je soubor, ze kterého pochází, aby šlo před odevzdáním ověřit. Plán v `docs/plan.md` je starší než aplikace a část z něj se nepostavila, proto se z něj čísla neberou.

## Co zadání vyžaduje

Organizátoři chtějí v prezentaci sedm věcí: název a složení týmu, název projektu, použitá data, popis řešení se schématem, výstupy s ukázkou, využitelnost a využití AI. Ukázku chtějí nejraději jako nahrávku obrazovky. Na všechno je nejvýš 5 minut a prezentace se nahrává na web.

| Položka zadání | Kde je v zásobníku |
|---|---|
| Název a složení týmu, název projektu | Tým a projekt |
| Použitá data | Data |
| Popis řešení (schéma) | Jak to počítá |
| Výstupy s ukázkou | Co aplikace umí, Ukázka |
| Využitelnost | Komu to slouží |
| Využití AI | Kde pomáhá AI |

## Tým a projekt

- Tým NIL: Jan Holub a Nicolas Zelenda.
- deoRoadAnt je mapa pro plánovače Olomouce. Ukazuje, kolik aut ulicí jezdí a jak se v ní lidé cítí, a spočítá, co se změní, když se ulice zavře nebo upraví.
- Hackathon Olomouckého kraje 2026, 20. až 22. listopadu.

## Otázka, na kterou odpovídáme

- Město má čidla na křižovatkách, sčítání dopravy a pocitové mapy. Každý z těch zdrojů žije zvlášť a žádný neříká, co se stane po zásahu do ulice.
- Plánovač chce před uzavírkou vědět, kam se auta přelijí a komu tím zhorší ulici.
- Příklad, který jde ověřit: Wolkerova. Jezdí po ní 30 000 aut za pracovní den (odpověď aplikace, model dopravy), sčítání ŘSD 2025 tu naměřilo 30 448 vozidel a v říjnu 2026 byla šest dní úplně zavřená.

## Co aplikace umí

Zdroj: `README.md`.

- Mapa ulic. Šířka čáry jsou auta za pracovní den, barva říká, jak lidé ulici vnímají. Vrstvy vnímání jsou čtyři: celkově, v noci, horko a hluk. Mapa má 13 290 úseků (`data/processed/web/roads.geojson`) a světlý i tmavý vzhled.
- Skóre má každá ulice, i ta, kam nikdo značku nedal, protože model se učí i z toho, co je kolem ulice.
- Panel ulice: provoz z modelu a ze sčítání, podíl nákladních aut, správce, pět skóre vnímání a psaný profil se silnými a slabými stránkami. Posuvníky pro osvětlení a zeleň přepočítají skóre hned.
- Scénáře: ulici lze zavřít nebo zúžit na jeden pruh z panelu, nakreslením do mapy nebo větou v češtině. Výsledek ukáže, kudy auta pojedou, kolik jízd se zpomalí nebo přejde na jinou dopravu, jak se změní klid od dopravy a kolik nákladních kilometrů přibude každému správci.
- Provoz v čase: poslední měsíc hodinu po hodině. Ulice mají barvu a šířku podle aut za hodinu, auta jezdí jako tečky a čidla jsou tím větší, čím víc se liší od své obvyklé hodiny. Tři nejneobvyklejší křižovatky mapa pojmenuje. V záznamu je 95 měřených míst: 34 křižovatek se smyčkami, 59 míst CITIQ (103 měřených směrů) a 2 úseky Telraam (`data/processed/web/sensors.json`).
- Stromy a stín: koruny stromů z otevřené mapy výšky stromů po metru. Stín je spočítaný na každém metru ulic pro 15. července hodinu po hodině, z výšek budov a korun stromů.
- Hluk: počítá se z provozu, podílu nákladních aut a povolené rychlosti podle metodiky RLS-90. Průzkum z roku 2015 ho posune nejvýš o 10 bodů.
- Ukázky na jedno kliknutí: uzavírka Pražské, Masarykova třída v jednom pruhu, víc zeleně na Dobrovského, kde by zeleň pomohla nejvíc, záznam objížďky u Krapkovy a ověření na Wolkerově.
- Okno O nástroji ukazuje přesnost každého modelu, načtenou přímo z jeho zprávy.

## Data

Zdroj: `docs/data-sources.md`. Všechna data jsou veřejná. Surová data se do repozitáře neukládají, stahují je moduly v `pipeline/src/deoroadant/ingest/`. Staženo 20. a 21. 11. 2026. Prezentace si nese jen ztenčenou kopii tvarů pro kreslení map (`presentation/data/mesto.js`), proto v ní musí být uvedeny zdroje a licence.

| Zdroj | Co z něj bereme | K čemu slouží | Licence |
|---|---|---|---|
| Portál senzorů Invipo | detektory na 39 světelných křižovatkách po 10 minutách od 1. 4. 2026, události NDIC od prosince 2022 | kontrola modelu dopravy, ověření na uzavírkách, záznam provozu | ODbL |
| CITIQ, dopravní profily a sčítače | počty vozidel po 15 minutách, třídy vozidel | model dopravy, záznam provozu | CC0 a veřejné API |
| Telraam | auta, cyklisté a chodci na 3 úsecích | model dopravy, záznam provozu | CC BY-NC |
| Uzavírky města | dnešní uzavírky s geometrií a termínem | mapa uzavírek, odpovědi | neuvedena |
| Mikrozóny města v2 | denní a noční počet lidí, firmy, služby | poptávka v simulaci, okolí ulic | neuvedena |
| Pocitové mapy Olomouce 2015 až 2025 | přes 30 000 značek | cíl modelu vnímání | CC BY 4.0 |
| Bezpečná cesta 2026 | 345 značek | kontrola modelu vnímání na novějších datech, vyšla slabě (pořadová korelace 0,20) | neuvedena |
| Vrstvy města | obyvatelé podle adres, budovy, lampy, chodníky, body zájmu, cenová mapa, brownfieldy | rysy ulic, poptávka, správce | neuvedena |
| ŘSD, sčítání dopravy 2025 | intenzity po úsecích včetně nákladních | učení modelu dopravy, podíl kamionů | CC BY-SA |
| ŘSD, silniční síť se správci | správce silnice | panel ulice, zátěž podle správce | CC BY-SA |
| Olomoucký kraj, otevřená data | zastávky a linky, zimní údržba, mosty | rysy ulic, správce | CC0 |
| DPMO, jízdní řády GTFS | odjezdy MHD u každé ulice | model vnímání | neuvedena |
| Policie ČR, nehody s polohou | nehody 2023 až 2026 do 25 m od ulice | model vnímání | otevřená data |
| ČHMÚ, Olomouc-Holice | srážky a vítr | počasí pro model dopravy | CC BY |
| OpenStreetMap | síť, pruhy, rychlosti, povrch, omezení pro nákladní auta | graf pro trasování a simulaci | ODbL |
| Meta a WRI, mapa výšky stromů | koruny vyšší než 3 m, rozlišení 1 m | stromy a stín, model vnímání | CC BY 4.0 |

Čísla, která se dobře pamatují:

- 39 křižovatek s detektory, měření po 10 minutách. Záznam provozu jich kreslí 34, na slidu má být to číslo, které odpovídá obrázku.
- Přes 30 000 značek z pocitových map. Přesně 22 709 v hlavní mapě, 5 264 v mapě strachu a 2 203 v mapě pocitu nebezpečí (`data/raw/perception`).
- 12 666 lamp veřejného osvětlení (`data/raw/city/verejne_osvetleni.parquet`).
- Na dnešní mapě je 28 uzavírek a 8 omezení (aplikace, 21. 11. 2026).

Podmínka soutěže, použít data senzorické sítě města, je splněná třemi způsoby. Sčítače CITIQ učí model dopravy (67 úseků z 1 775, většinu dává sčítání ŘSD). Smyčky na křižovatkách model kontrolují na 30 místech, která neviděl, a ověřují simulaci na skutečných uzavírkách. Všechna čidla dohromady nesou záznam provozu.

## Jak to počítá

Zdroj: `README.md`, `docs/data-sources.md`.

- Stavba: stahování a příprava dat v Pythonu, modely v Pythonu, simulace a trasování v Rustu, mapa v Reactu s MapLibre.
- Model dopravy odhaduje auta za pracovní den na každém úseku. Je to LightGBM a učí se ze sčítání ŘSD 2025, čidel CITIQ a Telraam, celkem z 1 775 úseků se známým počtem (`volume_v1.report.json`).
- Model vnímání dává pět skóre od 0 do 100: pohoda, bezpečí ve dne, bezpečí v noci, chládek a klid od dopravy. Je to LightGBM s monotónními omezeními, ověřený po blocích 500 m, které při učení neviděl.
- Simulace provozu: denní jízdy aut a nákladních vozidel mezi 330 buňkami po 400 m a 23 branami na okraji města. Každá jízda jede nejkratší cestou podle časů, které rostou se zácpou, a toky se průměrují, dokud se neustálí.
- Uzavírka přesune jen ty jízdy, které zavřenou ulicí vedly. Objemy na mapě dává model dopravy a simulace k nim dodává změnu.
- Záznam provozu: hodina ulice je její denní provoz krát podíl té hodiny na ulicích stejného druhu, posunutý o to, co čidla do 1,2 km naměřila proti obvyklé hodině.

## Jak přesné to je

Zdroj: `README.md`, `/svc/about`, `data/processed/validation_closure.json`.

- Model dopravy se od sčítání ŘSD liší typicky o 18 %, přes všechny zdroje o 28 %. Na 30 křižovatkách se smyčkami, které neviděl, je 70 % odhadů mezi 0,67násobkem a 1,5násobkem naměřené hodnoty.
- Model vnímání: vážené R² 0,49 pro pohodu a průměrná chyba 13 bodů ze 100. S důvody, které lidé napsali, se zlepšil z 0,46 na 0,49 a v noci z 0,24 na 0,29.
- Simulace na skutečné uzavírce: Wolkerova byla zavřená od 22. do 27. 10. 2026 kvůli opravě křížení železnice a tramvaje. Na nejbližší křižovatce Albertova × Štítného přibylo 15,4 % aut, simulace čekala 21,4 %. Z 11 křižovatek, kde se provoz jasně změnil, odhadla směr správně u 7. Průměrná chyba přes 24 křižovatek je 4,2 procentního bodu.
- Co simulace neumí: řidiče, kteří se oblasti vyhnou už z dálky nebo cestu vynechají, nepočítá. Některé křižovatky mine, třeba Kosmonautů × Wittgensteinova, kde čidla naměřila +13,8 % a simulace +2,6 %.
- Samotná simulace sedí na sčítané úseky slabě (typická chyba 31 %), proto mapa bere objemy z modelu dopravy.

## Kde pomáhá AI

Zdroj: `pipeline/src/deoroadant/service/router.py`, `llm.py`, `/svc/about`, `README.md`.

- Strojové učení a jazykový model jsou v projektu dvě různé věci. Čísla na mapě počítají modely LightGBM a simulace. Jazykový model žádné číslo nepočítá.
- Na otázky nejdřív odpovídají pevné postupy, je jich 13: uzavírka, jeden pruh, dnešní uzavírky, doporučení, co kdyby, porovnání, pořadí, vysvětlení, provoz, správce, ukázání ulice na mapě, ulice podle jména a nápověda. Odpověď skládají z dat a jazykový model se při tom nevolá.
- Jazykový model Claude dostane jen otázku, kterou žádný postup nepozná. Spolu s ní dostane list čísel, která smí použít, a každé číslo v jeho odpovědi se proti listu ověří. Odpověď se ukládá, takže stejná otázka podruhé nic nestojí. Jedna odpověď vyjde asi na 0,02 USD.
- Jednorázově přečetl 10 445 poznámek z pocitových map (proč se lidé na místě bojí, co jim vadí, co by pomohlo) a roztřídil je do důvodů, které schválil člověk. Stálo to 6,67 USD. Model vnímání z důvodů čerpá.
- Jednorázově napsal profily 1 111 ulic. Každý profil vznikl z listu čísel o ulici a bod, ve kterém bylo číslo mimo list, vypadl. Stálo to 48,51 USD za všechny běhy.
- V aplikaci je odpověď od AI poznat na první pohled: fialová šikmá značka, každé číslo jako štítek s fajfkou, pod odpovědí věta, kdo ji vytvořil, a podklady na rozkliknutí.
- Odpověď nikdy nezmiňuje národnost ani náboženství. Popisuje, co lidé dělají.
- AI při vývoji, tým to řekne ústně: pomáhala posoudit kvalitu velkého množství dat, radila s algoritmy a psala rozhraní podle návrhů členů týmu.

Skutečné odpovědi aplikace, které se dají ukázat:

- „Kolik aut jezdí po Wolkerově?“ Podle modelu 30 000 aut za pracovní den, sčítání 2025 naměřilo 30 448 vozidel, nákladní auta tvoří 6 %, spravuje ji ŘSD. Odpověděly pevné postupy.
- „Zavři Pražskou“ Pražská má na nejrušnějším úseku 19 000 aut za pracovní den a spravuje ji SSOK. K odpovědi přijde návrh scénáře, který se spočítá až po potvrzení.
- „Kde by zeleň pomohla nejvíc?“ Křižíkova +3,1 bodu, Dolní náměstí +2,4 bodu.
- „Kdo spravuje Holickou?“ SSOK 2 km, město Olomouc 0,5 km.
- Otázka, kterou postupy nepoznaly, o Pražské a cyklistech: jazykový model odpověděl se čtyřmi ověřenými čísly (3 pruhy, 50 km/h, 19 000 vozidel, 6 nehod) a označil, že přidal obecnou znalost.

## Komu to slouží

- Odbor dopravy a plánování města: před uzavírkou nebo přestavbou vidí, které ulice dostanou auta navíc.
- Správci silnic: ŘSD, Olomoucký kraj (SSOK) a město. Scénář jim rozdělí nákladní kilometry navíc podle toho, čí silnice je ponesou.
- Lidé, kteří rozhodují o zeleni a osvětlení: mapa řekne, kde by výsadba nebo lampy pomohly nejvíc, a dá k tomu číslo.
- Obyvatelé: značky, které do pocitových map dali, se vracejí jako podklad pro rozhodování, včetně toho, co k nim napsali.
- Jiná města: síť z OpenStreetMap a sčítání ŘSD pokrývají celou republiku. Město k tomu potřebuje vlastní čidla a pocitovou mapu.
- Provoz nástroje je levný. Data se stahují skripty a běžné otázky nestojí nic.

## Co neříkat

- Model parkování, předpověď provozu a třídy opotřebení vozovky byly v plánu, v aplikaci nejsou.
- Rozhovor nevolá nástroje. Jazykový model dostane jeden list čísel a odpoví jednou.
- Stromy z leteckého snímku se spočítat nepodařilo, výsledky se ztratily. Aplikace bere stromy z mapy výšky stromů.
- Simulace běží na 330 buňkách a 23 branách. 61 mikrozón slouží jako zdroj údajů o lidech.
- Ověření je Wolkerova. U Pražské se provoz na žádné křižovatce jasně nezměnil.
- Profilů ulic je 1 111. Číslo 5 033 v souboru s útratou je počet volání.

## Ukázka

Nahrávka je hotová: `media/demo.mp4`, 80 sekund, bez zvuku, natočená z běžící aplikace skriptem `tools/record_demo.py`. Pod titulkem běží tichá smyčka `media/smycka.mp4` se záznamem provozu.

| Začátek | Co je vidět |
|---|---|
| 0:00 | celé město, přepnutí vrstev V noci, Horko, Hluk a zpět |
| 0:09 | hledání Dobrovského, panel ulice s profilem, posuvník zeleně |
| 0:24 | otázka „Kde by zeleň pomohla nejvíc?“, pět ulic s ověřenými čísly |
| 0:35 | „Zavři Pražskou“, návrh čárkovaně, potvrzení, dopad na mapě a nákladní kilometry podle správce |
| 0:58 | Provoz v čase, auta jako tečky |
| 1:12 | zpět na celé město |

V nahrávce je u Dobrovského a Pražské vidět věta o dnešní částečné uzavírce. Je pravdivá, obě silnice spravuje kraj. Stačí ji nekomentovat.

## Tři drobnosti v aplikaci, už opravené

Při procházení 21. 11. se našly tři chyby. V běžící aplikaci už nejsou, ověřeno 22. 11. ráno.

- Okno O nástroji psalo 5 033 profilů ulic, teď píše správně 1 111.
- Otázka „Které ulice jsou nejhlučnější?“ vypisovala Dálnici D35 čtyřikrát, teď je každá ulice jednou.
- V přehledu ulice bylo „jí pomáhá koruny stromů“, teď se sloveso řídí počtem.

## Co o soutěži říká její web

Zdroj: hackathon.upol.cz, čteno 22. 11. 2026.

- Motto ročníku je Když data promluví, téma umělá inteligence v chytrých městech a regionech. Zaměření: doprava a mobilita, udržitelnost a životní prostředí.
- Hodnotí se business potenciál, realizovatelnost, technické provedení, míra invence, vtip a celkový přínos.
- Jedno z navržených témat univerzity zní „Chytré město v datech: hodnocení kvality života v mikrozónách Olomouce s využitím senzorických dat“. deoRoadAnt dělá totéž o úroveň jemněji, po ulicích.
- Mezi mentory jsou lidé z kraje (Datový portál), z města (otevřená data a GIS), z katedry geoinformatiky, ze CITIQ, z CityOne a z OLC Systems.
- Loni vyhrály projekty o silnicích (zátěž a opotřebení vozovek) a cenu EnCLOD dostalo dotazování nad senzorickými daty pomocí AI. Dá se čekat otázka, čím se lišíme.

Jak na ta kritéria odpovídáme:

| Kritérium | Co k němu máme |
|---|---|
| Business potenciál | správci silnic a města jsou jasní uživatelé, provoz stojí haléře, stejný postup jde postavit pro další město |
| Realizovatelnost | běží už teď na veřejných datech, tři procesy na jednom notebooku |
| Technické provedení | dva modely s měřenou chybou, simulace zkontrolovaná na skutečné opravě, testy v repozitáři |
| Míra invence | spojení měřeného provozu s tím, jak ulici vnímají lidé, a odpovědi, kde je každé číslo ověřené |
| Vtip | hledání vlastní ulice naživo, auta jako tečky v záznamu provozu |
| Celkový přínos | plánovač vidí dopad zásahu dřív, než ho udělá |

## Co zbývá rozhodnout

- Prezentace je jedna, „Když data promluví“. Čtyři další verze jsou odložené mimo složku prezentace.
- Jak tým vysvětluje název deoRoadAnt, pokud se na to porota zeptá.
