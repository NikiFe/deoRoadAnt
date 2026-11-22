# Scénář prezentace

Text pro řečníka, krok za krokem. Vzniká ze souboru `verze.js` příkazem `node presentation/tools/scenare.mjs`, takže odpovídá tomu, co při zkoušení ukáže klávesa N. Časy jsou plán: každý krok má aspoň tolik sekund, kolik jeho text zabere při pěti slabikách za sekundu s krátkou pauzou za každou větou, a všechny animace doběhnou dřív (nejdelší, rozhovor s AI, trvá 8 sekund). Nahlas proti stopkám je nikdo nečetl, udělejte to jednou s klávesami N a T. Video má vlastní kapitoly.

## E. Když data promluví

Otevřít: `index.html`. Celkem 4:31, rezerva 29 s.

Dat o městě se dá zeptat česky. Odpověď stojí na modelech a každé číslo v ní má svůj podklad. Umělá inteligence pod kontrolou, tedy letošní téma. Začíná otázkou položenou mapě a hned ukáže, proč se odpovědi dá věřit.

| Krok | Snímek | Délka | Čas | Co říct |
|---|---|---|---|---|
| 1.1 | Titul | 9 s | 0:09 | Dobrý den, jsme tým NIL, Jan Holub a Nicolas Zelenda. deoRoadAnt je mapa Olomouce pro lidi, kteří o ulicích rozhodují. |
| 2.1 | Otázka: když data promluví | 7 s | 0:16 | Motto letošního ročníku zní Když data promluví. Vzali jsme ho doslova a dat jsme se zeptali. |
| 2.2 | Otázka: když data promluví | 11 s | 0:27 | Kolik aut jezdí po Wolkerově? Třicet tisíc za pracovní den podle modelu, sčítání ŘSD naměřilo skoro totéž. Každé číslo má fajfku, protože má svůj podklad. |
| 3.1 | AI, dvě cesty otázky | 11 s | 0:38 | Většinu otázek zodpoví pevné postupy přímo z dat, bez jazykového modelu. Ten dostane jen otázku, kterou nepoznají, a s ní list čísel, která smí použít. |
| 3.2 | AI, kontrola čísla | 9 s | 0:47 | Každé číslo v jeho odpovědi se ověří proti podkladům. Které tam není, nedostane fajfku a odpověď na to upozorní. |
| 3.3 | AI, co AI přečetla předem | 17 s | 1:04 | Jazykový model předem přečetl deset tisíc poznámek z pocitových map a napsal profily jedenácti set ulic, asi za 55 dolarů. Při vývoji nám AI pomáhala s kvalitou dat, radila s algoritmy a psala rozhraní podle našich návrhů. |
| 3.4 | AI, rozhovor | 12 s | 1:16 | Plánovač napíše větou, co chce zkusit. Návrh se nakreslí čárkovaně a spočítá se až po potvrzení. |
| 4.1 | Mapa | 9 s | 1:25 | Tohle je celé město. Šířka čáry jsou auta za pracovní den, barva říká, jak ulici vnímají lidé. |
| 5.1 | Data | 6 s | 1:31 | Z čeho mapa vzniká? Z pěti skupin veřejných dat. |
| 5.2 | Data | 4 s | 1:35 | Základ je silniční síť z OpenStreetMap. |
| 5.3 | Data | 7 s | 1:42 | Auta: senzorická síť města, sčítače CITIQ a Telraam a celostátní sčítání ŘSD. |
| 5.4 | Data | 7 s | 1:49 | Pocity: přes třicet tisíc značek z pocitových map města. Lidé k nim psali i důvody. |
| 5.5 | Data | 5 s | 1:54 | Okolí ulice: lampy, chodníky, budovy, koruny stromů, nehody. |
| 5.6 | Data | 4 s | 1:58 | A uzavírky z mapy města. |
| 5.7 | Data | 7 s | 2:05 | Z toho modely spočítají šířku a barvu každé ulice. I té, kam nikdo značku nedal. |
| 6.1 | Schéma řešení | 14 s | 2:19 | Schéma řešení. Vlevo veřejná data, uprostřed model dopravy, model vnímání a simulace, vpravo to, co vidí plánovač. Čísla počítají modely, jazykový model žádné nepočítá. |
| 7.1 | Ověření | 16 s | 2:35 | Dá se tomu věřit? V říjnu se opravovalo křížení na Wolkerově. Čidla na nejbližší křižovatce naměřila o 15 procent víc aut, simulace čekala 21. Směr změny seděl na 7 z 11 křižovatek. |
| 7.2 | Ověření | 7 s | 2:42 | Model dopravy se od sčítání liší typicky o 18 procent. A co simulace neumí, říkáme taky. |
| 8.1 | Ukázka, video | 80 s | 4:02 | Ukázka aplikace. Text ke každé části videa je v poli KAPITOLY níže a při zkoušení se ukazuje sám. |
| 9.1 | Pro koho | 9 s | 4:11 | Komu to slouží: ŘSD, kraji a městu. Každý vidí, co zásah udělá na jeho silnicích. |
| 9.2 | Pro koho | 6 s | 4:17 | A každý se zeptá po svém, vlastními slovy. |
| 9.3 | Pro koho | 8 s | 4:25 | Stojí to na veřejných datech, takže to jde postavit i pro další město. Provoz stojí haléře. |
| 10.1 | Závěr | 6 s | 4:31 | Děkujeme. Zeptejte se, třeba na svou ulici. |

## Kapitoly videa

Nahrávka `media/demo.mp4`.

| Začátek | Část | Co k tomu říct |
|---|---|---|
| 0:00 | Mapa celého města | Šířka čáry jsou auta za pracovní den a barva říká, jak se lidem v ulici žije, celkově, v noci, v horku a v hluku. |
| 0:09 | Jedna ulice zblízka | Každá ulice má svůj panel s provozem, pěti skóre a profilem a když přidám zeleň, skóre se hned přepočítá. |
| 0:24 | Otázka na zeleň | Zeptám se vlastními slovy, kde by zeleň pomohla nejvíc, a dostanu pět ulic s čísly ověřenými proti datům. |
| 0:35 | Uzavírka Pražské | Napíšu Zavři Pražskou, návrh se nakreslí čárkovaně a po potvrzení simulace ukáže, kam se auta přesunou a komu přibudou nákladní kilometry. |
| 0:58 | Provoz v čase | Záznam z čidel přehraje poslední měsíc hodinu po hodině, auta jezdí jako tečky a čidla hlásí, kde je provoz jiný než obvykle. |
| 1:12 | Zpět na mapu | Všechno to stojí na jedné mapě Olomouce a na veřejných datech. |
