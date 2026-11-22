import { useEffect, useLayoutEffect, useRef } from "react";
import { cz } from "../format";

interface Demo {
  key: string;
  title: string;
  text: string;
}

/** Prepared walkthroughs of each prototype, one click each. */
const DEMOS: Demo[] = [
  { key: "prazska", title: "Uzavírka Pražské", text: "Kudy pojedou auta, kolik jízd se prodlouží a kde přibude nákladních aut." },
  { key: "masarykova", title: "Masarykova třída v jednom pruhu", text: "Zúžení hlavní ulice a jeho dopad na okolí." },
  { key: "zelen", title: "Víc zeleně na Dobrovského", text: "Jak by se změnilo vnímání ulice po výsadbě." },
  { key: "kde-zelen", title: "Kde by zeleň pomohla nejvíc", text: "Pět ulic, kde by zeleň nejvíc přidala chládek." },
  { key: "krapkova", title: "Záznam čidel: objížďka u Krapkovy", text: "Čtvrtek 19. 11., 16:00, kdy čidla zachytila neobvyklý provoz." },
  { key: "wolkerova", title: "Ověření na skutečné uzavírce Wolkerovy", text: "Simulace proti datům z čidel z října 2026." },
];

interface Props {
  busy: boolean;
  onRun: (key: string) => void;
  onClose: () => void;
}

export default function Demos(p: Props) {
  const box = useRef<HTMLDivElement>(null);
  // The menu hangs from its button; where the header has wrapped the button can sit far enough right
  // that the menu would run off the screen, so it shifts left by the overflow before it is painted.
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    el.style.translate = "";
    const r = el.getBoundingClientRect();
    const over = r.right - (window.innerWidth - 10);
    if (over > 0) el.style.translate = `${-Math.min(over, Math.max(0, r.left - 10))}px 0`;
  }, []);
  useEffect(() => {
    box.current?.querySelector("button")?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") p.onClose();
    };
    const onDown = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) p.onClose();
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("mousedown", onDown);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("mousedown", onDown);
    };
  }, [p]);
  return (
    <div ref={box} className="card demos" role="menu" aria-label="Ukázky">
      <p className="demos-h">Ukázky na jedno kliknutí</p>
      {DEMOS.map((d, i) => (
        <button key={d.key} type="button" role="menuitem" className="demo" disabled={p.busy} onClick={() => p.onRun(d.key)}>
          <span className="demo-n">{i + 1}</span>
          <span className="demo-body">
            <strong>{cz(d.title)}</strong>
            <span className="muted small">{cz(d.text)}</span>
          </span>
        </button>
      ))}
    </div>
  );
}
