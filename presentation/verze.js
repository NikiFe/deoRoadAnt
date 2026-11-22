"use strict";
/* Prezentace a text pro řečníka.
   Pořadí snímků, pořadí kroků na snímku o AI a úvod jsou v objektu hlas. Pole sec říká, pod kterou část
   v hlavičce snímek patří, když se liší od obvyklé. Pole kroky vybírá z kroků snímku jen některé.
   Pole texty přepíše text jednoho prvku na snímku. Poznámky jsou [sekundy, co říct] pro každý krok snímku;
   klávesa N je při zkoušení ukáže dole na plátně. Z téhož souboru vzniká scenare.md (tools/scenare.mjs). */

window.VYCHOZI = "hlas";

window.VERZE = {
  hlas: {
    kod: "E", nazev: "Když data promluví",
    hlavni: "Dat o městě se dá zeptat česky. Odpověď stojí na modelech a každé číslo v ní má svůj podklad.",
    duraz: "Umělá inteligence pod kontrolou, tedy letošní téma. Začíná otázkou položenou mapě a hned ukáže, proč se odpovědi dá věřit.",
    podtitul: "Zeptejte se města česky. Každé číslo v odpovědi má svůj podklad.",
    order: ["titul", "otazka-hlas", "ai", "mapa", "data", "schema", "over", "video", "koho", "zaver"],
    sec: { mapa: 1 },
    kroky: { mapa: [0], "otazka-hlas": [0, 1] },
    texty: { "#m-sub": "Z téhle mapy odpovědi vycházejí. Modré ulice jsou lidem příjemné, červené ne." },
    ai: ["paths", "check", "batch", "chat"],
  },
};

/* Co říct, krok za krokem. Čísla jsou z aplikace a z dokumentace projektu. */
window.POZNAMKY = {
  titul: [[9, "Dobrý den, jsme tým NIL, Jan Holub a Nicolas Zelenda. deoRoadAnt je mapa Olomouce pro lidi, kteří o ulicích rozhodují."]],

  "otazka-hlas": [
    [7, "Motto letošního ročníku zní Když data promluví. Vzali jsme ho doslova a dat jsme se zeptali."],
    [11, "Kolik aut jezdí po Wolkerově? Třicet tisíc za pracovní den podle modelu, sčítání ŘSD naměřilo skoro totéž. Každé číslo má fajfku, protože má svůj podklad."],
    [9, "A druhá otázka: kde by zeleň pomohla nejvíc? Mapa vybere pět ulic a řekne, o kolik."],
  ],

  mapa: [
    [9, "Tohle je celé město. Šířka čáry jsou auta za pracovní den, barva říká, jak ulici vnímají lidé."],
    [8, "Vrstvy jsou čtyři: celkový dojem, bezpečí v noci, horko a hluk."],
  ],
  data: [
    [6, "Z čeho mapa vzniká? Z pěti skupin veřejných dat."],
    [4, "Základ je silniční síť z OpenStreetMap."],
    [7, "Auta: senzorická síť města, sčítače CITIQ a Telraam a celostátní sčítání ŘSD."],
    [7, "Pocity: přes třicet tisíc značek z pocitových map města. Lidé k nim psali i důvody."],
    [5, "Okolí ulice: lampy, chodníky, budovy, koruny stromů, nehody."],
    [4, "A uzavírky z mapy města."],
    [7, "Z toho modely spočítají šířku a barvu každé ulice. I té, kam nikdo značku nedal."],
  ],
  schema: [
    [14, "Schéma řešení. Vlevo veřejná data, uprostřed model dopravy, model vnímání a simulace, vpravo to, co vidí plánovač. Čísla počítají modely, jazykový model žádné nepočítá."],
  ],
  over: [
    [16, "Dá se tomu věřit? V říjnu se opravovalo křížení na Wolkerově. Čidla na nejbližší křižovatce naměřila o 15 procent víc aut, simulace čekala 21. Směr změny seděl na 7 z 11 křižovatek."],
    [7, "Model dopravy se od sčítání liší typicky o 18 procent. A co simulace neumí, říkáme taky."],
  ],
  video: [[80, "Ukázka aplikace. Text ke každé části videa je v poli KAPITOLY níže a při zkoušení se ukazuje sám."]],
  ai: {
    chat: [12, "Plánovač napíše větou, co chce zkusit. Návrh se nakreslí čárkovaně a spočítá se až po potvrzení."],
    paths: [11, "Většinu otázek zodpoví pevné postupy přímo z dat, bez jazykového modelu. Ten dostane jen otázku, kterou nepoznají, a s ní list čísel, která smí použít."],
    check: [9, "Každé číslo v jeho odpovědi se ověří proti podkladům. Které tam není, nedostane fajfku a odpověď na to upozorní."],
    batch: [17, "Jazykový model předem přečetl deset tisíc poznámek z pocitových map a napsal profily jedenácti set ulic, asi za 55 dolarů. Při vývoji nám AI pomáhala s kvalitou dat, radila s algoritmy a psala rozhraní podle našich návrhů."],
  },
  koho: [
    [9, "Komu to slouží: ŘSD, kraji a městu. Každý vidí, co zásah udělá na jeho silnicích."],
    [6, "A každý se zeptá po svém, vlastními slovy."],
    [8, "Stojí to na veřejných datech, takže to jde postavit i pro další město. Provoz stojí haléře."],
  ],
  zaver: [[6, "Děkujeme. Zeptejte se, třeba na svou ulici."]],
};

/* Kapitoly nahrávky media/demo.mp4: [začátek v sekundách, název, co k tomu říct]. Stejné jsou v media/demo.json. */
window.KAPITOLY = [
  [
    0.0,
    "Mapa celého města",
    "Šířka čáry jsou auta za pracovní den a barva říká, jak se lidem v ulici žije, celkově, v noci, v horku a v hluku."
  ],
  [
    8.8,
    "Jedna ulice zblízka",
    "Každá ulice má svůj panel s provozem, pěti skóre a profilem a když přidám zeleň, skóre se hned přepočítá."
  ],
  [
    24.4,
    "Otázka na zeleň",
    "Zeptám se vlastními slovy, kde by zeleň pomohla nejvíc, a dostanu pět ulic s čísly ověřenými proti datům."
  ],
  [
    34.8,
    "Uzavírka Pražské",
    "Napíšu Zavři Pražskou, návrh se nakreslí čárkovaně a po potvrzení simulace ukáže, kam se auta přesunou a komu přibudou nákladní kilometry."
  ],
  [
    57.7,
    "Provoz v čase",
    "Záznam z čidel přehraje poslední měsíc hodinu po hodině, auta jezdí jako tečky a čidla hlásí, kde je provoz jiný než obvykle."
  ],
  [
    72.0,
    "Zpět na mapu",
    "Všechno to stojí na jedné mapě Olomouce a na veřejných datech."
  ]
];
