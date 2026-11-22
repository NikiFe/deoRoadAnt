# Prezentace deoRoadAnt

Tým NIL (Jan Holub, Nicolas Zelenda), Hackathon Olomouckého kraje 2026.

Prezentace „Když data promluví“: dat o městě se dá zeptat česky a každé číslo v odpovědi má svůj podklad. Podle plánu trvá 4:31. Je to webová stránka, běží bez internetu a bez serveru.

## Tři podoby

| Podoba | Soubor | K čemu je |
|---|---|---|
| na zkoušení | `index.html` | má text pro řečníka (klávesa N) a odpočet pěti minut (klávesa T) |
| k odevzdání | `nahrat/index.html` | jeden soubor se stylem, písmem, daty i skripty uvnitř, bez textu pro řečníka a bez odpočtu |
| záloha | `nahrat/zaloha/deoRoadAnt-NIL.pdf` | 28 stran 16:9 pro případ, že HTML na místě nepůjde pustit |

Odevzdává se celá složka `nahrat/`, má asi 52 MB. Soubor `index.html` v ní potřebuje jen obě videa ve složce `media/` vedle sebe. Všechny odkazy jsou relativní, složku jde proto zkopírovat kamkoli, na jiný počítač i na web, a stačí otevřít `index.html` a zmáčknout F pro celou obrazovku.

V PDF je každý krok prezentace jedna stránka, takže se snímky při listování skládají stejně jako při přehrávání. Video v něm nahrazuje šest záběrů z nahrávky s popiskem.

Po každé změně prezentace složte odevzdávanou kopii znovu a potom i PDF:

```bash
sh presentation/tools/nahrat.sh
```

```bash
python3 presentation/tools/pdf.py
```

## Prohlížeče

Odevzdávaná kopie je vyzkoušená z disku ve třech jádrech: Chromium (Chrome, Edge), Firefox 160 a WebKit, na kterém stojí Safari. Poběží v prohlížečích zhruba od roku 2021: Chrome a Edge 84, Firefox 63, Safari 14.1 a novější.

- Video je H.264 v MP4 bez zvuku, to přehraje každý z nich. Bez videa prezentace běží dál, pod titulkem je pak mapa a na snímku s ukázkou věta, kam video patří.
- Písmo je uvnitř souboru, na počítači nemusí být nainstalované.
- Animace nezávisí na tom, jestli má počítač v systému zapnuté omezení pohybu.
- Plátno má pevný poměr 16:9 a zmenší se do jakéhokoli okna i na projektor s jiným poměrem stran.

## Ovládání

| Klávesa | Co udělá |
|---|---|
| šipka vpravo, mezerník, kliknutí | další krok |
| šipka vlevo | krok zpět |
| F | celá obrazovka |
| 1 až 6 | skok na část z hlavičky |
| mezerník na snímku s videem | zastaví a pustí video |
| N, jen při zkoušení | text pro řečníka dole na plátně, i s plánovaným časem |
| T, jen při zkoušení | odpočet pěti minut v hlavičce, R ho pustí znovu od začátku |

Myš na snímcích nic nezvýrazňuje a stojící ukazatel po dvou sekundách zmizí. Kliknutí kamkoli mimo tlačítka a hledání znamená další krok.

Na posledním snímku je živé hledání ulice: stačí začít psát jméno a vybrat z nabídky.

## Co je ve složce

| Soubor | K čemu je |
|---|---|
| `index.html`, `deck.css`, `deck.js` | snímky, vzhled a přehrávání |
| `mapa.js` | mapa na snímcích, kreslená stejnými pravidly jako mapa v aplikaci |
| `verze.js` | pořadí snímků, text pro řečníka a kapitoly videa |
| `scenare.md` | text pro řečníka, krok za krokem |
| `podklady.md` | všechno, co se dá o projektu říct, s odkazem na zdroj každého čísla |
| `otazky-poroty.md` | otázky, které může porota položit, a připravené odpovědi |
| `data/mesto.js` | ztenčené tvary pro kreslení map, vyrobené z veřejných dat projektu |
| `media/demo.mp4`, `media/smycka.mp4` | nahrávka aplikace a tichá smyčka pod titulkem |
| `assets/fonts` | písmo Source Sans 3 (licence SIL OFL) |
| `tools/` | skripty: `sestav.py` skládá odevzdávanou kopii, `pdf.py` vyrábí PDF, `scenare.mjs` píše `scenare.md`, `build_data.py` a `record_demo.py` vyrábějí data a video, `barvy.py` zkouší barevné stupnice pro lidi s poruchou barvocitu |
| `nahrat/` | to, co se odevzdává |
| `navrhy/` | pracovní tabule s návrhy vzhledu a struktury, do odevzdání nepatří |

Knihovna snímků v `deck.js` a `index.html` obsahuje i snímky, které tahle prezentace nepoužívá (otázka na ulici, zeleň, scénář uzavírky, čidla po hodinách). Při přehrávání se neukážou.

## Jak co znovu vyrobit

```bash
pipeline/.venv/bin/python -I presentation/tools/build_data.py
```

```bash
pipeline/.venv/bin/python -I presentation/tools/record_demo.py
```

```bash
node presentation/tools/scenare.mjs
```

První příkaz přepočítá `data/mesto.js` (potřebuje stažená data projektu, pro výsledek scénáře i běžící službu). Druhý znovu natočí video a smyčku z běžící aplikace. Třetí vypíše `scenare.md` z `verze.js`. Skript `pdf.py` potřebuje Chromium a pythonové balíčky `websockets` a `pillow`.

## Data a licence

OpenStreetMap (ODbL), portál senzorů města Olomouce Invipo (ODbL), CITIQ a Datový portál Olomouckého kraje (CC0), Telraam (CC BY-NC), pocitové mapy města Olomouce (CC BY 4.0), vrstvy města Olomouce, ŘSD (CC BY-SA), mapa výšky stromů Meta a WRI (CC BY 4.0), Policie ČR, ČHMÚ (CC BY), DPMO. Podrobný seznam je v `docs/data-sources.md`.
