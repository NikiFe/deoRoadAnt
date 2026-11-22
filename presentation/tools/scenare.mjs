// Writes presentation/scenare.md from presentation/verze.js: for every version the order of slides,
// what to say at each step and the running time. Run: node presentation/tools/scenare.mjs
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const window = {};
new Function("window", readFileSync(join(root, "verze.js"), "utf8"))(window);
const { VERZE, POZNAMKY, KAPITOLY } = window;

const NAME = { titul: "Titul", "otazka-ulice": "Otázka: vaše ulice", "otazka-data": "Otázka: data, která už máte", "otazka-strom": "Otázka: kam zasadit strom",
  "otazka-oprava": "Otázka: oprava silnice", "otazka-hlas": "Otázka: když data promluví", zelen: "Zeleň", scenar: "Scénář uzavírky", provoz: "Čidla po hodinách",
  mapa: "Mapa", data: "Data", schema: "Schéma řešení", over: "Ověření", video: "Ukázka, video", ai: "AI", koho: "Pro koho", zaver: "Závěr" };
const AI = { chat: "rozhovor", paths: "dvě cesty otázky", check: "kontrola čísla", batch: "co AI přečetla předem" };
const mmss = (s) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;

let out = `# Scénář prezentace\n\nText pro řečníka, krok za krokem. Vzniká ze souboru \`verze.js\` příkazem \`node presentation/tools/scenare.mjs\`, takže odpovídá tomu, co při zkoušení ukáže klávesa N. Časy jsou plán: každý krok má aspoň tolik sekund, kolik jeho text zabere při pěti slabikách za sekundu s krátkou pauzou za každou větou, a všechny animace doběhnou dřív (nejdelší, rozhovor s AI, trvá 8 sekund). Nahlas proti stopkám je nikdo nečetl, udělejte to jednou s klávesami N a T. Video má vlastní kapitoly.\n`;
for (const [key, v] of Object.entries(VERZE)) {
  let t = 0;
  const rows = [];
  v.order.forEach((id, i) => {
    const n = (v.notes && v.notes[id]) || POZNAMKY[id];
    const pick = v.kroky && v.kroky[id];
    const steps = id === "ai" ? v.ai.map((k) => [AI[k], n[k]]) : (pick ? pick.map((k) => n[k]) : n).map((x) => ["", x]);
    steps.forEach(([sub, [s, say]], j) => {
      t += s;
      rows.push(`| ${i + 1}.${j + 1} | ${NAME[id]}${sub ? ", " + sub : ""} | ${s} s | ${mmss(t)} | ${say} |`);
    });
  });
  out += `\n## ${v.kod}. ${v.nazev}\n\nOtevřít: \`index.html\`. Celkem ${mmss(t)}, rezerva ${300 - t} s.\n\n${v.hlavni} ${v.duraz}\n\n| Krok | Snímek | Délka | Čas | Co říct |\n|---|---|---|---|---|\n${rows.join("\n")}\n`;
}
out += `\n## Kapitoly videa\n\nNahrávka \`media/demo.mp4\`.\n\n| Začátek | Část | Co k tomu říct |\n|---|---|---|\n${KAPITOLY.map((k) => `| ${mmss(Math.round(k[0]))} | ${k[1]} | ${k[2]} |`).join("\n")}\n`;
writeFileSync(join(root, "scenare.md"), out);
console.log("scenare.md", out.length, "znaků");
for (const [key, v] of Object.entries(VERZE)) {
  const total = v.order.reduce((a, id) => { const n = (v.notes && v.notes[id]) || POZNAMKY[id], pick = v.kroky && v.kroky[id];
    return a + (id === "ai" ? v.ai.map((k) => n[k]) : pick ? pick.map((k) => n[k]) : n).reduce((b, x) => b + x[0], 0); }, 0);
  console.log(key, mmss(total));
}
